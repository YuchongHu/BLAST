import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from ae.analysis import plot, stats
from ae.cloud import deploy, experiments, ops, run


def client(n, latency, tag='x'):
    io = dict(io_bytes=n*4194304,total_ios=n, runtime=60000, clat_ns={'bins':{latency:n}})
    return dict(version='test', start=1, end=61, image=tag,
                fio=dict(jobs=[dict(error=0,read=io)]))


class TestAggregation(unittest.TestCase):
    def test_pooled(self):
        jobs = [client(990,1000000),client(10,100000000)]
        self.assertEqual(stats.aggregate(jobs,'read',60),(1000/60,1.0))
        jobs[0]['end'] += 5
        with self.assertRaises(ValueError):
            stats.aggregate(jobs,'read',60)

    def test_histogram(self):
        c = client(42,1000)
        c['fio']['jobs'][0]['read']['clat_ns']['bins'][1000] = 41
        with self.assertRaises(ValueError):
            stats.aggregate([c],'read',60)

    def test_failed(self):
        c = client(42,1000)
        c['fio']['jobs'][0]['error'] = 5
        with self.assertRaises(ValueError):
            stats.aggregate([c],'read',60)

    def test_capacity(self):
        df = dict(nodes=[dict(type='osd',id=i,kb=size,kb_used=used,status='up')
                         for i,(size,used) in enumerate([(20,10),(10,0),(10,5)])])
        self.assertAlmostEqual(stats.utilization(df,3)[1],50)
        with self.assertRaises(ValueError):
            stats.utilization(df,4)

    def test_intervals(self):
        r = dict(wall_iops=1,pooled_clat_p99_ms=2,final_imbalance_pct=3)
        self.assertNotIn('ci95_half_width',stats.summary([r])['wall_iops'])
        self.assertEqual(stats.summary([r]*10)['wall_iops']['ci95_half_width'],0)

    def test_sample_set(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            p = run.plan(run.template(3,1))
            run.save(out/'plan.json',p)
            run.save(out/'finished.json',dict(samples=3,planned_start=1))
            job = p['jobs']['ae-c00']
            c = client(3000,1000000,job['image'])
            c.update(hashes=job['libraries'],argv=job['argv'])
            run.save(out/'io-ae-c00.json',c)
            for i,start in enumerate([0,30,62]):
                sample = dict(start=start,end=start+0.1,
                              pool=dict(pg_weight_versions=[dict(hash_func_num=8)]),
                              df=dict(nodes=[dict(id=k,type='osd',kb=100,kb_used=40,status='up')
                                             for k in range(12)]))
                run.save(out/f'sample-{i:04d}.json',sample)
            row,_ = stats.measure(out)
            self.assertEqual(row['d_choices'],'8')
            self.assertEqual(row['wall_iops'],50)
            self.assertEqual(row['phase'],'unverified')


class TestCloud(unittest.TestCase):
    def test_plans(self):
        for n in [8,12,16]:
            p = run.plan(run.template(n,4))
            self.assertEqual(len({j['image'] for j in p['jobs'].values()}),4)
            self.assertTrue(all('--readonly' in j['argv'] and '--iodepth=128' in j['argv']
                                for j in p['jobs'].values()))

    def test_reject(self):
        for changes in [dict(layout='ec42'),dict(clients=['-oX']),dict(clients=['ae-s00']),
                        dict(fsid='bad'),dict(tag='../test'),dict(password='invalid'),
                        dict(seconds=-1),dict(mode='full')]:
            with self.assertRaises(ValueError):
                run.plan(dict(run.template(3,1),**changes))

    def test_no_write(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t)/'test.json'
            run.save(cfg,dict(run.template(8,1),direction='write'))
            with patch.object(sys,'argv',['run.py','io',str(cfg),'--execute','--out',t]), \
                 patch.object(run,'collect') as collect:
                with self.assertRaises(ValueError):
                    run.main()
                collect.assert_not_called()

    def test_phase_classification(self):
        def make_sample(state, up, acting, misplaced=0, rec_ops=0, bal=False):
            return dict(
                balancer=dict(active=bal),
                status=dict(pgmap=dict(misplaced_objects=misplaced, degraded_objects=0,
                                       recovering_objects_per_sec=rec_ops)),
                pg=dict(pg_stats=[dict(pgid='1.0', state=state, up=up, acting=acting)]),
            )
        clean = [make_sample('active+clean', [0, 1, 2], [0, 1, 2]) for _ in range(3)]
        self.assertEqual(ops.classify_phase(clean, 'auto'), 'blast-auto-steady')
        self.assertEqual(ops.classify_phase(clean, 'off'), 'native-off-steady')
        self.assertEqual(ops.classify_phase(clean, 'on'), 'native-on-after')

        # Active migration throughout concurrent samples with decreasing misplaced objects
        during = [
            make_sample('active+remapped+backfilling', [0, 1, 3], [0, 1, 2], misplaced=200, rec_ops=5, bal=True),
            make_sample('active+remapped+backfilling', [0, 1, 3], [0, 1, 2], misplaced=150, rec_ops=5, bal=True),
            make_sample('active+remapped+backfilling', [0, 1, 3], [0, 1, 2], misplaced=100, rec_ops=4, bal=True),
            make_sample('active+remapped+backfilling', [0, 1, 3], [0, 1, 2], misplaced=60, rec_ops=4, bal=True),
        ]
        self.assertEqual(ops.classify_phase(during, 'on'), 'native-on-during')

        # Transition mid-window must be rejected
        drained = [
            make_sample('active+remapped+backfilling', [0, 1, 3], [0, 1, 2], misplaced=50, rec_ops=5, bal=True),
            make_sample('active+clean', [0, 1, 3], [0, 1, 3], misplaced=0, rec_ops=0, bal=True),
            make_sample('active+clean', [0, 1, 3], [0, 1, 3], misplaced=0, rec_ops=0, bal=True),
        ]
        self.assertEqual(ops.classify_phase(drained, 'on'), 'invalid-no-verified-migration-overlap')

        # Balancer active during auto/off must be rejected
        bad_auto = [make_sample('active+clean', [0, 1, 2], [0, 1, 2], bal=True) for _ in range(3)]
        self.assertEqual(ops.classify_phase(bad_auto, 'auto'), 'invalid-balancer-active-for-auto')

    def test_cloud_ops_plans(self):
        p = run.plan(run.template(8, 4))
        bcmds = ops.bundle_commands(p, Path('/tmp/blast-ceph-bundle.tar.gz'))
        self.assertEqual(len(bcmds), 12)
        pcmds = ops.pool_setup_commands(p, 128)
        self.assertTrue(any('--weighted-hash' in line for line in pcmds))
        self.assertTrue(any('mon_blast_imbalance_threshold 0.02' in line for line in pcmds))

    def test_plotter_handles_evidence(self):
        ev = Path(__file__).resolve().parents[1] / 'evidence'
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / 'figs'
            manifest = plot.generate_all(ev, out)
            self.assertGreaterEqual(len(manifest['produced']), 5)
            self.assertTrue((out / 'index.html').is_file())
            self.assertTrue((out / 'manifest.json').is_file())
            for item in manifest['produced']:
                svg = (out / item['figure']).read_text(encoding='utf-8')
                self.assertIn('<svg', svg)
                self.assertIn(item['provenance'], svg)

    def test_deploy_and_experiment_planners(self):
        profiles = sorted((Path(__file__).resolve().parents[1] / 'profiles').glob('cloud-*.json'))
        self.assertEqual(len(profiles), 6)
        for prof in profiles:
            p = run.plan(json.loads(prof.read_text(encoding='utf-8')))
            self.assertEqual(len(deploy.install_deps_plan(p)), len(p['config']['storage']) + 4)
            bp = deploy.bootstrap_plan(
                p, '198.51.100.10', ['/dev/nvme1n1', '/dev/nvme2n1', '/dev/nvme3n1', '/dev/nvme4n1']
            )
            self.assertEqual(bp['osds'], p['osds'])
            self.assertEqual(bp['steps'][0]['stage'], 'verify-blank-disks')

            bal = experiments.balance_plan(p, target_peak_pct=85.0, batch_gib=8)
            self.assertEqual(bal['target_peak_pct'], 85.0)
            fp = experiments.failure_plan(p, [0, 1])
            self.assertEqual(fp['victims'], [0, 1])
            ep = experiments.expansion_plan(p, ['ae-s99'], ['/dev/nvme1n1', '/dev/nvme2n1', '/dev/nvme3n1', '/dev/nvme4n1'])
            self.assertEqual(ep['new_osds'], p['osds'] + 4)
            tp = experiments.trace_plan(p, Path('/data/scaled24'))
            self.assertEqual(tp['image_count'], 24)

        # Safety guardrails must reject unsafe devices, duplicate devices, bad IPs, and invalid victims
        p8 = run.plan(run.template(8, 4))
        for bad_devs in [
            ['/dev/sda', '/dev/sdb', '/dev/sdc', '/dev/sdd'],
            ['/dev/nvme1n1p1', '/dev/nvme2n1', '/dev/nvme3n1', '/dev/nvme4n1'],
            ['/dev/nvme1n1', '/dev/nvme1n1', '/dev/nvme3n1', '/dev/nvme4n1'],
        ]:
            with self.assertRaises(ValueError):
                deploy.bootstrap_plan(p8, '198.51.100.10', bad_devs)
        with self.assertRaises(ValueError):
            deploy.bootstrap_plan(p8, '999.0.0.1', ['/dev/nvme1n1', '/dev/nvme2n1', '/dev/nvme3n1', '/dev/nvme4n1'])
        with self.assertRaises(ValueError):
            experiments.failure_plan(p8, [0, 1, 2])
        with self.assertRaises(ValueError):
            experiments.failure_plan(p8, [32])
