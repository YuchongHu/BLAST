import numpy as np
import cvxpy as cp

import mmh3
import math
import copy
import json
import random
import numpy as np
# from goto import with_goto
import time
import sys
from crush import Crush
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import utils

import hashlib

from scipy.sparse import lil_matrix
from scipy.sparse.linalg import lsqr


class Logger:
    """Writes messages to both stdout and an append-mode log file."""

    def __init__(self, path):
        self.fo = open(path, "a")
        msg = "========== start logging at " + time.asctime( time.localtime(time.time()) ) + " =========="
        self.log(msg)

    def __del__(self):
        msg = "========== stop logging at " + time.asctime( time.localtime(time.time()) ) + " =========="
        self.log(msg)
        self.fo.close()

    def log(self, msg):
        """Print msg to stdout and append it to the log file."""
        print(msg)
        msg = str(msg)
        msg += '\n'
        self.fo.write(msg)


class Incremental:
    def __init__(self):
        self.old_pg_upmap_items = []
        self.new_pg_upmap_items = {}


class OSDMap:
    def __init__(self):
        self.pg_upmap = {}
        self.pg_upmap_items = {}


class rendezvousNode:
    """Class representing a node that is assigned keys as part of a weighted rendezvous hash."""
    def __init__(self, id, weight):
        self.id = id
        self.weight = weight

    def compute_weighted_score(self, key):
        """Return weight * (-1/log(hash)) so higher-weight nodes win more often."""
        score = hash_to_unit_interval("%d: %s" % (self.id, key))
        log_score = 1.0 / -math.log(score)
        # print("pg id:", self.id, "score:", score, "log score:", log_score)
        return self.weight * log_score

def hash_to_unit_interval(id):
    """Hashes a string onto the unit interval (0, 1]"""
    return (float(mmh3.hash128(id)) + 1) / 2**128

def determine_responsible_node(nodes, key):
    """Determines which node of a set of nodes of various weights is responsible for the provided key."""
    return max(nodes, key=lambda node: node.compute_weighted_score(key)) if nodes else None


class Balancer:
    """Simulates a Ceph-like cluster: builds a CRUSH topology, maps PGs to OSDs,
    and provides write-simulation methods for baseline and BLAST-optimized placement."""

    def __init__(self, host_num, disk_num, pg_num, overall_used_capacity, type, k, m):
        """Initialize cluster parameters and generate a CRUSH map."""
        self.n_host = host_num
        self.n_disk = disk_num

        # self.crush_type = config['type']
        self.crush_type = type

        # For EC: replication_count = k + m; for replication: fixed at 3
        if self.crush_type == 'ec':
            self.k = k
            self.m = m
            self.replication_count = self.k + self.m
        elif self.crush_type == 'rep':
            self.replication_count = 3

        self.obj_size = 4    # object size in MB
        self.disk_size = 1024 # disk capacity in GB

        # self.power = power

        # self.overall_used_capacity = config['overall_used_capacity']
        self.overall_used_capacity = overall_used_capacity
        self.disk_num = self.n_host*self.n_disk  # total OSD count
        # engine_num = disk_num, Each engine corresponds to one osd.
        # self.engine_num = self.disk_num
        # self.engine_id = [i for i in range(self.engine_num)]
        # self.obj_in_engine = {}


        # self.pg_num = int(100 * self.disk_num * self.overall_used_capacity / self.replication_count)  # Suggest PG Count = (Target PGs per OSD) x (OSD#) x (%Data) / (Size)
        # self.pg_num = 1 << (self.pg_num.bit_length() - 1)
        # self.pg_num = config['pg_num']
        self.pg_num = pg_num

        # pgp_num_mask is used by ceph_stable_mod to map a hash value to a valid PG id
        self.pg_num_mask = self.compute_pgp_num_mask()

        # print("pg num:", bin(self.pg_num), " pg num mask:", bin(self.pg_num_mask))

        # Build and load the in-memory CRUSH map
        self.crushmap = self.gen_crushmap(self.n_host, self.n_disk)
        # print(self.crushmap)
        self.c = Crush()
        # self.crushmap_json = json.loads(self.crushmap)
        # print("crushmap:", self.crushmap)
        # with open('crushmap.json', 'w') as f:
        #   json.dump(self.crushmap, f)
        self.c.parse(self.crushmap)

        # self.pg_pri_in_osd = {}
        # self.pg_rep_in_osd = {}
        # pg_in_osd[osd] -> list of PG ids mapped to that OSD
        self.pg_in_osd = {}
        # pg_to_osds[pg] -> list of OSD ids that hold that PG
        self.pg_to_osds = {}
        self.osd_used_capacity = {}  # osd -> accumulated written data (MB)
        self.obj_in_pg = {}          # pg  -> list of object keys placed there
        self.obj_num_in_pg = {}      # pg  -> object count (used by ideal_write)

        # Balancer tuning knobs (currently unused placeholders)
        self.max_optimizations = self.pg_num
        self.max_deviation = 1
        self.aggressive = True
        self.fast_aggressive = True
        self.local_fallback_retries = 100
        self.osdmap = OSDMap()

        self.pg_weight = {}           # pg -> weight assigned by least-squares or cal_pg_weight
        self.pg_Rendezvous_node = {}  # pg -> rendezvousNode, built from pg_weight before each write simulation

        self.grouped_data = {}
        self.group_Rendezvous_node = {}


    def compute_pgp_num_mask(self):
        # Calculate the pgp_num_mask for given pgp_num
        return (1 << (self.pg_num - 1).bit_length()) - 1
    
    def gen_crushmap(self, n_host, n_disk):
        """Build a CRUSH map dict with a two-level hierarchy: root → hosts → OSDs."""
        device_id = 0
        host_id = -2  # bucket IDs are negative; -1 is reserved for root
        children = []
        for host in range(n_host):
            host_dict = {}
            host_dict["type"] = "host"
            host_dict["name"] = "host" + str(host)
            host_dict["id"] = host_id
            host_id -= 1
            host_dict_children = []
            for i in range(n_disk):
                disk_dict = {}
                disk_dict["id"] = device_id       # OSD ids are non-negative integers
                disk_dict["name"] = "device" + str(device_id)
                disk_dict["weight"] = 1            # uniform weight; heterogeneous weights handled via pg_weight
                device_id += 1
                host_dict_children.append(disk_dict)
            host_dict["children"] = host_dict_children

            children.append(host_dict)

        trees = []
        trees_dict = {}
        trees_dict["type"] = "root"
        trees_dict["name"] = "default"
        trees_dict["id"] = -1
        trees_dict["children"] = children
        trees.append(trees_dict)

        rules = {}
        # if the failure domain is osd, change the "host" to 0
        # rep rule: chooseleaf picks one OSD per host, ensuring host-level fault tolerance
        default_rule_rep = [["take", "default"], ["chooseleaf", "firstn", 0, "type", "host"], ["emit"]]
        # default_rule_ec = [["take", "default"], ["choose", "indep", 5, "type", "host"], ["chooseleaf", "indep", 2, "type", 0], ["emit"]]
        # ec rule: chooseleaf over individual OSDs (type 0), spreading k+m chunks across OSDs
        default_rule_ec = [["take", "default"], ["chooseleaf", "indep", 0, "type", 0], ["emit"]]

        if self.crush_type == 'ec':
            rules["default_rule"] = default_rule_ec
        elif self.crush_type == 'rep':
            rules["default_rule"] = default_rule_rep

        types = [{"type_id": 2, "name": "root"}, {"type_id": 1, "name": "host"}]

        crushmap = {}
        crushmap["trees"] = trees
        crushmap["rules"] = rules
        crushmap["types"] = types

        return crushmap

    def crush_pg_to_osds(self):
        """Populate pg_to_osds and pg_in_osd by running CRUSH for every PG."""
        self.pg_in_osd.clear()
        self.pg_to_osds.clear()
        for pg_no in range(self.pg_num):
            # Derive the CRUSH input hash from the PG id and pool number (3)
            pps = np.int32(
                utils.crush_hash32_rjenkins1_2(utils.ceph_stable_mod(pg_no, self.pg_num, self.pg_num_mask), 3))  # 3 is pool no., not rep count
            osds = self.c.map(rule="default_rule", value=pps, replication_count=self.replication_count)
            self.pg_to_osds[pg_no] = osds
            for i in range(len(osds)):
                if osds[i] >= self.disk_num or osds[i] < 0:
                    print("osd id:", osds[i])
                # Append this PG to the OSD's PG list
                pgs = self.pg_in_osd.get(osds[i], [])
                pgs.append(pg_no)
                self.pg_in_osd[osds[i]] = pgs
    
    def print_pg_in_osd(self):
        """Log PG-count statistics per OSD and return the (max, min) OSD IDs."""
        # print("pg in osd:", self.pg_in_osd)
        max_pg_num = 0
        max_osdid = 0
        min_pg_num = sys.maxsize
        min_osdid = 0
        avg_pg_num = float(self.pg_num * self.replication_count) / self.disk_num
        for osd, pgs in self.pg_in_osd.items():
            pg_num = len(pgs)
            if pg_num >= max_pg_num:
                max_pg_num = pg_num
                max_osdid = osd
            if pg_num <= min_pg_num:
                min_pg_num = pg_num
                min_osdid = osd
            # logger.log("(osd, pg num):" + str(osd) + "," + str(len(pgs)))
        logger.log("pg num in osd , MAX/MIN/AVG:" + str(max_pg_num) + " / " + str(min_pg_num) + " / " + str(avg_pg_num))
        logger.log("pg num in osd deviation, MAX/MIN:" + str(max_pg_num/avg_pg_num) + " / " + str(min_pg_num/avg_pg_num))
        logger.log("pg num in osd  MAX/MIN osd id:" + str(max_osdid) + " / " + str(min_osdid))
        return max_osdid, min_osdid

    def write_obj(self, inode_num, inode_size):
        """Baseline Ceph write: hash each object key to a PG with no weight adjustment."""
        for inode_no in range(inode_num):
            # print(inode_num-inode_no)
            for block_no in range(inode_size):
                # key format: "10000000001.00000002"
                key = "100" + str('%08x' % inode_no) + '.' + str('%08x' % block_no)
                # Hash the key to get the raw PG id, then apply stable mod to fit within pg_num
                raw_pg_id = self.c.c.ceph_str_hash_rjenkins(key, len(key))
                pg_id = utils.ceph_stable_mod(raw_pg_id, self.pg_num, self.pg_num_mask)
                # append to obj_in_pg
                objs = self.obj_in_pg.get(pg_id, [])
                objs.append(key)
                self.obj_in_pg[pg_id] = objs
                # look up which OSDs hold this PG, then update their used capacity
                osds = self.pg_to_osds.get(pg_id, [])
                assert len(osds) == self.replication_count
                for i in range(len(osds)):
                    used_capacity = self.osd_used_capacity.get(osds[i], 0)
                    # EC stores one chunk of size obj_size/k per OSD; rep stores the full object
                    if self.crush_type == 'ec':
                        used_capacity += (self.obj_size / self.k)
                    elif self.crush_type == 'rep':
                        used_capacity += self.obj_size
                    # if used_capacity >= self.disk_size*1024:
                        # print("overflow! osd id:", osds[i])
                    self.osd_used_capacity[osds[i]] = used_capacity

    
    
    def cal_pg_weight(self, power):
        """Set pg_weight[pg] = (1 / avg_pg_per_osd)^power; used as a motivation example to least-squares weighting."""
        # Calculate the average pg num of the osd corresponding to each pg
        pg_to_avg = {}
        for pg, osds in self.pg_to_osds.items():
            total_pg = 0
            for osd in osds:
                # print("osd:", osd, "pg num:", len(self.pg_in_osd[osd]))
                total_pg += len(self.pg_in_osd[osd])
            # print("pg:", pg, "total_pg:", total_pg, "osd num:", len(osds))
            # Average PG load across the OSDs that hold this PG
            pg_to_avg[pg] = total_pg / len(osds)

        # PGs on more-loaded OSDs get lower weight, steering objects away from hotspots
        for pg, v in pg_to_avg.items():
            self.pg_weight[pg] = (1/v) ** power
            

    def init_pg_Rendezvous_node(self):
        """Create a rendezvousNode for every PG using the pre-computed pg_weight values."""
        assert len(self.pg_weight) > 0
        for pgid, v in self.pg_weight.items():
            # print("pgid: ", pgid, " weight: ", v)
            self.pg_Rendezvous_node[pgid] = rendezvousNode(pgid, v)

    def write_obj_with_Rendezvous(self, inode_num, inode_size):
        """BLAST-full: assign each object to the best-scoring PG across all pg_num candidates — optimal but O(pg_num) per object."""
        self.osd_used_capacity.clear()
        # self.cal_pg_weight(3)
        # Build rendezvous nodes from the pre-computed PG weights
        self.init_pg_Rendezvous_node()
        count = 0
        for inode_no in range(inode_num):
            # print(inode_num-inode_no)
            for block_no in range(inode_size):
                count = count + 1
                if count % 10000 == 0:
                    sys.stdout.write("\r%d" % count)
                    sys.stdout.flush()

                # key format: "10000000001.00000002"
                key = "100" + str('%08x' % inode_no) + '.' + str('%08x' % block_no)
                # Evaluate all PGs and pick the one with the highest weighted rendezvous score
                pg_node = determine_responsible_node(self.pg_Rendezvous_node.values(), key)
                pg_id = pg_node.id

                # append to obj_in_pg
                objs = self.obj_in_pg.get(pg_id, [])
                objs.append(key)
                self.obj_in_pg[pg_id] = objs

                # start crush
                osds = self.pg_to_osds.get(pg_id, [])
                assert len(osds) == self.replication_count
                for i in range(len(osds)):
                    used_capacity = self.osd_used_capacity.get(osds[i], 0)
                    if self.crush_type == 'ec':
                        used_capacity += (self.obj_size / self.k)
                    elif self.crush_type == 'rep':
                        used_capacity += self.obj_size
                    # if used_capacity >= self.disk_size*1024:
                        # print("overflow! osd id:", osds[i])
                    self.osd_used_capacity[osds[i]] = used_capacity
        self.print_osd_used_capacity(0, 0)
    
    def ideal_write(self, obj_num):
        """Analytically distribute obj_num objects to PGs proportional to their weights (no actual hashing)."""
        self.osd_used_capacity.clear()
        weight_sum = sum(self.pg_weight.values())
        write_sum = 0
        max_weight = max(self.pg_weight.values())
        max_weight_pg = 0
        for pg, weight in self.pg_weight.items():
            obj_num_in_pg = obj_num * (weight / weight_sum)
            if weight == max_weight:
                obj_num_in_pg *= 0.9
            write_sum += obj_num_in_pg
            self.obj_num_in_pg[pg] = obj_num_in_pg
            # start crush
            osds = self.pg_to_osds.get(pg, [])
            assert len(osds) == self.replication_count
            for i in range(len(osds)):
                used_capacity = self.osd_used_capacity.get(osds[i], 0)
                if self.crush_type == 'ec':
                    used_capacity += (self.obj_size / self.k) * obj_num_in_pg
                elif self.crush_type == 'rep':
                    used_capacity += self.obj_size * obj_num_in_pg
                # if used_capacity >= self.disk_size*1024:
                    # print("overflow! osd id:", osds[i])
                self.osd_used_capacity[osds[i]] = used_capacity
        print("obj num: ", obj_num, " write sum:", write_sum)

        self.print_osd_used_capacity(0, 0)

    # Alternative hash functions for mapping a key to a PG id (used for experimentation)
    def hash1(self, key):
        """Ceph rjenkins hash (same algorithm used in production Ceph)."""
        raw_pg_id = self.c.c.ceph_str_hash_rjenkins(key, len(key))
        return utils.ceph_stable_mod(raw_pg_id, self.pg_num, self.pg_num_mask)

    def hash2(self, key):
        """MurmurHash3 (mmh3) mod pg_num."""
        return mmh3.hash(key) % self.pg_num

    def hash3(self, key):
        """Python built-in hash mod pg_num (non-deterministic across processes)."""
        return hash(key) % self.pg_num

    def hash4(self, key):
        """MD5 mod pg_num."""
        md5_hash = hashlib.md5(key.encode('utf-8')).hexdigest()
        hashed_value_mod = int(md5_hash, 16) % self.pg_num
        return hashed_value_mod

    def hash5(self, key):
        """SHA-1 mod pg_num."""
        hash = hashlib.sha1(key.encode('utf-8')).hexdigest()
        hashed_value_mod = int(hash, 16) % self.pg_num
        return hashed_value_mod

    def hash6(self, key):
        """SHA-256 mod pg_num."""
        hash = hashlib.sha256(key.encode('utf-8')).hexdigest()
        hashed_value_mod = int(hash, 16) % self.pg_num
        return hashed_value_mod

    def hash7(self, key):
        """SHA-384 mod pg_num."""
        hash = hashlib.sha384(key.encode('utf-8')).hexdigest()
        hashed_value_mod = int(hash, 16) % self.pg_num
        return hashed_value_mod
    
    def write_obj_with_Rendezvous_power_2(self, inode_num, inode_size, d):
        """BLAST-d: sample d random PGs per object and pick the best by weighted rendezvous score — near-optimal at O(d) per object."""
        self.osd_used_capacity.clear()
        # Build rendezvous nodes from the pre-computed PG weights
        self.init_pg_Rendezvous_node()
        # hash_funcs = [self.hash1, self.hash2, self.hash3, self.hash4, self.hash5, self.hash6, self.hash7]

        # print("hash func num:", d)
        # collision_num = 0
        count = 0
        total_obj_num = inode_num * inode_size
        for inode_no in range(int(inode_num)):
            # print(inode_num-inode_no)
            for block_no in range(inode_size):
                count = count + 1
                # if count % 10000 == 0:
                #     sys.stdout.write("\r%d" % count)
                #     sys.stdout.flush()

                # key format: "10000000001.00000002"
                key = "100" + str('%08x' % inode_no) + '.' + str('%08x' % block_no)

                # randomly select d distinct PGs as candidates
                pg_ids = set()
                while len(pg_ids) < d:
                    elem = random.randint(0, self.pg_num - 1)
                    if elem in pg_ids:
                        # collision_num += 1
                        continue
                    pg_ids.add(elem)

                # Fetch the rendezvous node for each candidate PG
                pg_nodes = []
                for pg_id in pg_ids:
                    pg_nodes.append(self.pg_Rendezvous_node[pg_id])

                # choose the biggest: PG with the highest weighted rendezvous score wins
                max_pg_node = max(pg_nodes, key=lambda x: x.compute_weighted_score(key))
                pg_id = max_pg_node.id

                # append to obj_in_pg
                objs = self.obj_in_pg.get(pg_id, [])
                objs.append(key)
                self.obj_in_pg[pg_id] = objs

                # look up which OSDs hold this PG, then update their used capacity
                osds = self.pg_to_osds.get(pg_id, [])
                assert len(osds) == self.replication_count
                for i in range(len(osds)):
                    used_capacity = self.osd_used_capacity.get(osds[i], 0)
                    if self.crush_type == 'ec':
                        used_capacity += (self.obj_size / self.k)
                    elif self.crush_type == 'rep':
                        used_capacity += self.obj_size
                    # if used_capacity >= self.disk_size*1024:
                        # print("overflow! osd id:", osds[i])
                    self.osd_used_capacity[osds[i]] = used_capacity
        self.print_osd_used_capacity(0, 0)
        # print("collision num:", collision_num)

    
    def print_osd_used_capacity(self, max_osd_id, min_osd_id):
        """Log MAX/MIN used-capacity deviation across all OSDs relative to the average."""
        max_used_capacity = 0
        max_osdid = 0
        min_used_capacity = sys.maxsize
        min_osdid = 0
        obj_sum = 0
        for osd, used in self.osd_used_capacity.items():
            obj_sum += used
            # used_capacity = used/(self.disk_size * 1024)
            # print("osd id:", osd, "used capacity:", used_capacity)
            if max_used_capacity <= used:
                max_used_capacity = used
                max_osdid = osd
            if used <= min_used_capacity:
                min_used_capacity = used
                min_osdid = osd
        avg_capacity = float(obj_sum) / self.disk_num
        # logger.log("MAX/MIN used capacity: " + str(float(max_used_capacity)/(self.disk_size * 1024))+ " / " + str(float(min_used_capacity)/(self.disk_size * 1024)))
        # print("max used capacity:", float(max_used_capacity)/(self.disk_size * 1024), "min used capacity:", float(min_used_capacity)/(self.disk_size * 1024))
        logger.log("MAX/MIN used capacity deviation: " + str(max_used_capacity/avg_capacity)+ " / " + str(min_used_capacity/avg_capacity))
        # print("max used capacity deviation:", max_used_capacity/avg_capacity, "min used capacity deviation:", min_used_capacity/avg_capacity)
        # print("max used osd id:", max_osdid, "min used osd id:", min_osdid)
        # logger.log("MAX/MIN pg osd's used deviation: " + str(float(self.osd_used_capacity[max_osd_id]) / avg_capacity)+ " / " + str(float(self.osd_used_capacity[min_osd_id]) / avg_capacity))
        # print("max_pg_osd's used deviation:", float(self.osd_used_capacity[max_osd_id]) / avg_capacity)
        # print("min_pg_osd's used deviation:", float(self.osd_used_capacity[min_osd_id]) / avg_capacity)

        # std = -np.std(list(self.osd_used_capacity.values()))
        # logger.log("standard deviation: "+ str(std))
    
    def print_obj_in_pg_number(self):
        """Log object-count per PG normalized by PG weight (measures placement fairness)."""
        max_obj = 0
        min_obj = sys.maxsize
        obj_sum = 0
        for pgid, objs in self.obj_in_pg.items():
            obj_count = len(objs)
            obj_to_weight = obj_count / self.pg_weight[pgid]
            max_obj = max(max_obj, obj_to_weight)
            min_obj = min(min_obj, obj_to_weight)
            obj_sum += obj_count
            # logger.log("pgid:" + str(pgid) + " object count:" + str(obj_count))
        avg_obj = float(obj_sum) / self.pg_num
        logger.log("objects in PGs MIN/MAX/AVG objects number: " + str(min_obj) + "/" + str(max_obj) + "/" + str(avg_obj))
        
    def calc_inode_num(self):
        """Compute the number of inodes to write to reach the target cluster utilization."""
        inode_size = 4096                                    # blocks per inode
        disk_capacity = self.disk_num * self.disk_size       # total raw capacity in GB

        # Convert to MB and apply utilization ratio to get the effective data volume
        target_capacity = disk_capacity * self.overall_used_capacity * 1024
        if self.crush_type == 'rep':
            # Replication: each object is stored replication_count times
            obj_load_num = int(target_capacity / self.replication_count / self.obj_size)
        elif self.crush_type == 'ec':
            # EC: storage overhead = (k + m) / k
            redun = (self.k + self.m) / self.k
            obj_load_num = int(target_capacity / redun / self.obj_size)

        print("object load number:", obj_load_num)
        inode_num = int(obj_load_num / inode_size)
        return inode_num
    

def compute_pg_weights_lsqr(balancer, osd_caps, replication_factor, lsqr_damp):
    """Solve for PG weights via least-squares so that A·w ≈ b (target per-OSD load).

    Returns a dict {pg_id: weight} with non-negative weights normalized to sum 1.
    """
    # Build sparse incidence matrix A (n_osd x n_pg): A[osd, pg] = 1 if pg maps to that osd
    A_sparse = lil_matrix((balancer.disk_num, balancer.pg_num))
    for i in range(balancer.pg_num):
        osds = balancer.pg_to_osds.get(i, [])
        assert osds != [], f"PG {i} has no OSDs assigned"
        for osd in osds:
            A_sparse[osd, i] = 1
    A_sparse = A_sparse.tocsr()

    # Target load: each OSD's ideal share scaled by the replication factor
    b = replication_factor * osd_caps / osd_caps.sum()
    # print("target load b:", b)

    # Solve min ||A·w - b||^2 with Tikhonov damping; avoids forming the dense A^T·A matrix
    result = lsqr(A_sparse, b, damp=lsqr_damp)
    optimal_w = result[0]

    # Clip solver-introduced negatives, then normalize to a valid probability distribution
    optimal_w = np.clip(optimal_w, 1e-9, None)
    optimal_w /= optimal_w.sum()

    print("optimal PG weights:", optimal_w[:10])
    print("max weight:", max(optimal_w), " min weight:", min(optimal_w), " avg weight:", sum(optimal_w) / len(optimal_w))
    print("max/avg:", max(optimal_w) / (sum(optimal_w) / len(optimal_w)), " min/avg:", min(optimal_w) / (sum(optimal_w) / len(optimal_w)))

    # Verify: actual load A·w should be close to target b
    b_actual = A_sparse @ optimal_w
    avg_load = b_actual.mean()
    print("\n====== least-squares verification ======")
    print("target load b   MAX/MIN/AVG: %.6f / %.6f / %.6f" % (b.max(), b.min(), b.mean()))
    print("actual load Aw  MAX/MIN/AVG: %.6f / %.6f / %.6f" % (b_actual.max(), b_actual.min(), avg_load))
    print("Aw load deviation  MAX/AVG: %.4f  MIN/AVG: %.4f" % (b_actual.max() / avg_load, b_actual.min() / avg_load))
    print("========================================\n")

    return {i: w for i, w in enumerate(optimal_w)}


def load_config(path):
    """Load a JSON config file relative to this script's directory."""
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    with open(config_path) as f:
        return json.load(f)


def main():
    cfg = load_config("config.json")
    balance_method       = cfg.get("balance_method", "BLAST-d") # 'BLAST-full' | 'BLAST-d' | other (baseline)
    host_num             = cfg["host_num"]              # number of hosts in the cluster
    disk_num             = cfg["disk_num"]              # number of OSDs per host
    overall_used_capacity= cfg["overall_used_capacity"] # target cluster utilization ratio (0.0 – 1.0)
    crush_type           = cfg["type"]                  # 'rep' for replication, 'ec' for erasure coding
    k                    = cfg["k"]                     # EC data chunks (ignored for 'rep')
    m                    = cfg["m"]                     # EC parity chunks (ignored for 'rep')
    pg_num               = cfg["pg_num"]                # total PG count; must be a power of 2
    d                    = cfg["d"]                     # candidate pool size for d-choice rendezvous hashing
    lsqr_damp            = cfg["lsqr_damp"]             # Tikhonov damping for the least-squares solver

    # Build CRUSH topology and map each PG to its target OSDs
    balancer = Balancer(host_num, disk_num, pg_num, overall_used_capacity, crush_type, k, m)
    balancer.crush_pg_to_osds()
    inode_num = balancer.calc_inode_num()

    if balance_method != "BLAST-full" and balance_method != "BLAST-d":
        # Baseline: standard Ceph with no weight optimization
        balancer.write_obj(inode_num, 4096)
        return

    # Use per-OSD capacities from config if provided, otherwise assume uniform capacity.
    # To specify heterogeneous OSDs, set "osd_caps" in config.json to a list of length host_num * disk_num.
    raw_caps = cfg.get("osd_caps")
    if raw_caps is not None:
        osd_caps = np.array(raw_caps, dtype=float)
        assert len(osd_caps) == balancer.disk_num, (
            f"osd_caps length {len(osd_caps)} != disk_num {balancer.disk_num}"
        )
    else:
        osd_caps = np.full(balancer.disk_num, balancer.disk_size)
    # print("OSD capacity (GB):", osd_caps)
    print("pg num:", pg_num)

    # Feed least-square weights into the balancer for object placement simulation
    balancer.pg_weight = compute_pg_weights_lsqr(balancer, osd_caps, balancer.replication_count, lsqr_damp)

    if balance_method == "BLAST-full":
        # BLAST-full: evaluate all PGs for every object — optimal balance, higher cost O(pg_num) per object
        balancer.write_obj_with_Rendezvous(inode_num, 4096)
    elif balance_method == "BLAST-d":
        # BLAST-d: sample d candidate PGs per object — near-optimal balance at O(d) cost per object
        balancer.write_obj_with_Rendezvous_power_2(inode_num, 4096, d)
        

logger = Logger("BLAST.txt")

if __name__ == '__main__':
    main()