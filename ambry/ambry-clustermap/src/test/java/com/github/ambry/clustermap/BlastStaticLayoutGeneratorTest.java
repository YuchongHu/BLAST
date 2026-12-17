/**
 * Copyright 2026 LinkedIn Corp. All rights reserved.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package com.github.ambry.clustermap;

import com.codahale.metrics.MetricRegistry;
import com.github.ambry.config.ClusterMapConfig;
import com.github.ambry.config.VerifiableProperties;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Random;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.junit.Test;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assume.assumeTrue;


/**
 * Generates deterministic, Ambry-validated static layouts for the BLAST mapping-layer experiment.
 *
 * <p>This is intentionally test-only. Production {@link StaticClusterManager} allocation and router PUT code remain
 * unchanged. The placement loop is a seeded form of the two-choice policy used by
 * {@link StaticClusterManager}: sample two eligible nodes and choose the disk with the most remaining capacity.</p>
 */
public class BlastStaticLayoutGeneratorTest {
  private static final int REPLICATION_FACTOR = 3;
  private static final int NUM_CHOICES = 2;
  private static final int[] MAPPING_SCALE_PARTITION_COUNTS = {256, 512, 1024};
  private static final int[] CAPACITY_REALISTIC_PARTITION_COUNTS = {95, 96, 97};
  private static final int[] CLUSTER_SCALE_NODE_COUNTS = {8, 12, 16};
  private static final long[] SEEDS = {1L, 7L, 42L, 2024L, 65537L};
  private static final long GIB = 1024L * 1024 * 1024;
  private static final long ONE_TIB_BYTES = 1024L * GIB;
  private static final String PARTITION_CLASS = "blast-default";
  private static final String DATACENTER_NAME = "DC0";
  private static final String PLACEMENT_ALGORITHM = "seeded-static-cluster-manager-two-choice";
  private static final String AMBRY_COMMIT = "2ff84c464bdf935197c0de19fa77ccc1ecc44c8d";

  /**
   * Generate every partition-count/seed combination under the directory specified by BLAST_LAYOUT_OUTPUT_DIR.
   */
  @Test
  public void generateLayouts() throws Exception {
    String outputDirectory = System.getenv("BLAST_LAYOUT_OUTPUT_DIR");
    assumeTrue("BLAST_LAYOUT_OUTPUT_DIR is not configured; skipping the explicit BLAST layout generator",
        outputDirectory != null && !outputDirectory.trim().isEmpty());
    Path outputPath = Paths.get(outputDirectory).toAbsolutePath().normalize();
    Files.createDirectories(outputPath);

    int generated = generateFamily(outputPath, "mapping-scale-sensitivity", 32, 1, ONE_TIB_BYTES, GIB,
        MAPPING_SCALE_PARTITION_COUNTS);
    generated += generateFamily(outputPath.resolve("capacity_realistic"), "capacity-realistic", 8, 4, ONE_TIB_BYTES,
        100_000_000_000L, CAPACITY_REALISTIC_PARTITION_COUNTS);
    Path clusterScalePath = outputPath.resolve("cluster_scale_sensitivity");
    for (int nodeCount : CLUSTER_SCALE_NODE_COUNTS) {
      int centerPartitionCount = nodeCount * 4 * 3;
      generated += generateFamily(clusterScalePath, "cluster-scale-sensitivity", nodeCount, 4, ONE_TIB_BYTES,
          100_000_000_000L,
          new int[]{centerPartitionCount - 1, centerPartitionCount, centerPartitionCount + 1});
    }
    int expectedLayoutCount =
        (MAPPING_SCALE_PARTITION_COUNTS.length + CAPACITY_REALISTIC_PARTITION_COUNTS.length) * SEEDS.length
            + CLUSTER_SCALE_NODE_COUNTS.length * 3 * SEEDS.length;
    assertEquals(expectedLayoutCount, generated);

    // Regenerate one representative layout and require byte-for-byte stability in the same JVM.
    Path reproducibilityPath = clusterScalePath.resolve("nodes12_disks04_partitions144_seed00042.json");
    byte[] firstGeneration = Files.readAllBytes(reproducibilityPath);
    generateLayout(clusterScalePath, "cluster-scale-sensitivity", 12, 4, ONE_TIB_BYTES, 100_000_000_000L, 144, 42L);
    assertTrue("A fixed seed did not reproduce the same layout",
        java.util.Arrays.equals(firstGeneration, Files.readAllBytes(reproducibilityPath)));
  }

  /**
   * Parse and validate a generated scale16 layout with Ambry's production layout classes when explicitly requested.
   */
  @Test
  public void validateScale16Layout() throws Exception {
    String layoutDirectory = System.getenv("BLAST_SCALE16_LAYOUT_DIR");
    assumeTrue("BLAST_SCALE16_LAYOUT_DIR is not configured; skipping scale16 validation",
        layoutDirectory != null && !layoutDirectory.trim().isEmpty());
    Path root = Paths.get(layoutDirectory).toAbsolutePath().normalize();
    JSONObject hardwareJson =
        new JSONObject(new String(Files.readAllBytes(root.resolve("HardwareLayout.json")), StandardCharsets.UTF_8));
    JSONObject partitionJson =
        new JSONObject(new String(Files.readAllBytes(root.resolve("PartitionLayout.json")), StandardCharsets.UTF_8));
    ClusterMapConfig config = buildClusterMapConfig(hardwareJson.getString("clusterName"));
    HardwareLayout hardwareLayout = new HardwareLayout(hardwareJson, config);
    PartitionLayout partitionLayout = new PartitionLayout(hardwareLayout, partitionJson, config);
    StaticClusterManager manager = new StaticClusterManager(partitionLayout, DATACENTER_NAME, new MetricRegistry());
    String clusterName = hardwareJson.getString("clusterName");
    String expectedDataSuffix = clusterName.contains("-profile-a-") ? "/ambry-scale16-data/profile-a"
        : clusterName.contains("-profile-b-") ? "/ambry-scale16-data/profile-b" : "/ambry-scale16-data";
    assertEquals(16, manager.getDataNodeIds().size());
    assertEquals(64, hardwareLayout.getDiskCount());
    assertEquals(partitionJson.getJSONArray("partitions").length(), manager.getAllPartitionIds(null).size());
    for (PartitionId partition : manager.getAllPartitionIds(null)) {
      assertEquals(REPLICATION_FACTOR, partition.getReplicaIds().size());
      Set<String> hosts = new HashSet<>();
      for (ReplicaId replica : partition.getReplicaIds()) {
        assertTrue("Scale16 partition repeats a physical host", hosts.add(replica.getDataNodeId().getHostname()));
        assertTrue("Scale16 layout references protected historical data",
            replica.getMountPath().endsWith(expectedDataSuffix));
        assertTrue("Scale16 layout references protected historical ambry-data",
            !replica.getMountPath().contains("/ambry-data"));
      }
    }
    // d7_golden_vectors.json is the archived SHA-256/mix64 selector fixture.
    Path vectorPath = root.resolve("d7_murmur3_vectors.json");
    assertTrue("Missing current D7 reference vectors", Files.isRegularFile(vectorPath));
    Properties blastProperties = new Properties();
    blastProperties.setProperty("clustermap.cluster.name", hardwareJson.getString("clusterName"));
    blastProperties.setProperty("clustermap.datacenter.name", DATACENTER_NAME);
    blastProperties.setProperty("clustermap.host.name", "client01");
    blastProperties.setProperty("clustermap.default.partition.class", PARTITION_CLASS);
    blastProperties.setProperty(ClusterMapConfig.PARTITION_SELECTOR_MODE,
        ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_D);
    blastProperties.setProperty(ClusterMapConfig.BLAST_PARTITION_SELECTOR_D, "7");
    blastProperties.setProperty(ClusterMapConfig.BLAST_PARTITION_SELECTOR_WEIGHTS_FILE,
        root.resolve("weights.json").toString());
    BlastPartitionSelector selector =
        new BlastPartitionSelector(new ClusterMapConfig(new VerifiableProperties(blastProperties)),
            manager.getAllPartitionIds(null));
    JSONObject reference = new JSONObject(new String(Files.readAllBytes(vectorPath), StandardCharsets.UTF_8));
    assertEquals(BlastPartitionSelector.SELECTOR_VERSION, reference.getString("selectorVersion"));
    assertEquals("MurmurHash3-x64-128", reference.getString("hash"));
    assertEquals(7, reference.getInt("d"));
    JSONArray vectors = reference.getJSONArray("vectors");
    assertEquals(100, vectors.length());
    for (int index = 0; index < vectors.length(); index++) {
      JSONObject vector = vectors.getJSONObject(index);
      assertEquals("Python/Java deterministic selector parity failed",
          vector.getString("selectedPartition"),
          selector.select(new ArrayList<>(manager.getAllPartitionIds(null)),
              vector.getString("mappingKey")).selected.toPathString());
    }
  }

  private int generateFamily(Path outputPath, String experimentFamily, int nodeCount, int disksPerNode,
      long diskCapacityBytes, long replicaCapacityBytes, int[] partitionCounts) throws Exception {
    Files.createDirectories(outputPath);
    int generated = 0;
    for (int partitionCount : partitionCounts) {
      for (long seed : SEEDS) {
        generateLayout(outputPath, experimentFamily, nodeCount, disksPerNode, diskCapacityBytes, replicaCapacityBytes,
            partitionCount, seed);
        generated++;
      }
    }
    return generated;
  }

  private void generateLayout(Path outputPath, String experimentFamily, int nodeCount, int disksPerNode,
      long diskCapacityBytes, long replicaCapacityBytes, int partitionCount, long seed) throws Exception {
    String clusterName = "blast-" + experimentFamily + "-p" + partitionCount + "-seed" + seed;
    TestUtils.TestHardwareLayout testHardwareLayout =
        new TestUtils.TestHardwareLayout(clusterName, disksPerNode, diskCapacityBytes, nodeCount, 1, 40000, nodeCount,
            false);
    HardwareLayout hardwareLayout = testHardwareLayout.getHardwareLayout();
    ClusterMapConfig clusterMapConfig = buildClusterMapConfig(clusterName);
    PartitionLayout partitionLayout = new PartitionLayout(hardwareLayout, clusterMapConfig);
    List<DataNode> nodes = testHardwareLayout.getAllExistingDataNodes();
    assertEquals(nodeCount, nodes.size());
    nodes.forEach(node -> assertEquals(disksPerNode, node.getDisks().size()));

    Map<Disk, Integer> allocatedReplicaCounts = new HashMap<>();
    Random random = new Random(seed);
    for (int partitionIndex = 0; partitionIndex < partitionCount; partitionIndex++) {
      List<Disk> disks =
          chooseReplicaDisks(nodes, allocatedReplicaCounts, random, diskCapacityBytes, replicaCapacityBytes);
      assertEquals(REPLICATION_FACTOR, disks.size());
      partitionLayout.addNewPartition(disks, replicaCapacityBytes, PARTITION_CLASS);
      disks.forEach(disk -> allocatedReplicaCounts.merge(disk, 1, Integer::sum));
    }

    // Instantiate the real static manager and export only through public ClusterMap/PartitionId/ReplicaId APIs.
    StaticClusterManager clusterManager =
        new StaticClusterManager(partitionLayout, DATACENTER_NAME, new MetricRegistry());
    List<PartitionId> partitions = clusterManager.getAllPartitionIds(null);
    assertEquals(partitionCount, partitions.size());
    validateLayout(partitions, diskCapacityBytes, replicaCapacityBytes);

    JSONObject output = new JSONObject();
    output.put("schema_version", 1);
    output.put("experiment_family", experimentFamily);
    output.put("cluster_name", clusterName);
    output.put("generator",
        "Ambry TestHardwareLayout + PartitionLayout.addNewPartition + seeded StaticClusterManager two-choice policy");
    output.put("placement_algorithm", PLACEMENT_ALGORITHM);
    output.put("ambry_commit", AMBRY_COMMIT);
    output.put("seed", seed);
    output.put("layout_seed", seed);
    output.put("node_count", nodeCount);
    output.put("disks_per_node", disksPerNode);
    output.put("disk_count", nodeCount * disksPerNode);
    output.put("replication_factor", REPLICATION_FACTOR);
    output.put("partition_count", partitionCount);
    output.put("partition_class", PARTITION_CLASS);
    output.put("disk_capacity_bytes", diskCapacityBytes);
    output.put("replica_capacity_bytes", replicaCapacityBytes);
    output.put("partitions", exportPartitions(partitions));

    String fileName = experimentFamily.equals("cluster-scale-sensitivity")
        ? String.format("nodes%02d_disks%02d_partitions%03d_seed%05d.json", nodeCount, disksPerNode, partitionCount, seed)
        : String.format("p%04d_seed%05d.json", partitionCount, seed);
    Files.write(outputPath.resolve(fileName), output.toString(2).getBytes(StandardCharsets.UTF_8));
  }

  /**
   * A deterministic variant of StaticClusterManager's two-choice disk allocation. Each partition replica is placed on a
   * distinct node. Within a sampled node, the disk with the most free capacity is used; sampled nodes are compared by
   * total remaining capacity.
   */
  private List<Disk> chooseReplicaDisks(List<DataNode> nodes, Map<Disk, Integer> allocatedReplicaCounts, Random random,
      long diskCapacityBytes, long replicaCapacityBytes) {
    List<DataNode> workingNodes = new ArrayList<>(nodes);
    Set<DataNode> usedNodes = new HashSet<>();
    List<Disk> selectedDisks = new ArrayList<>(REPLICATION_FACTOR);
    for (int replicaIndex = 0; replicaIndex < REPLICATION_FACTOR; replicaIndex++) {
      Disk bestDisk = chooseBestDiskCandidate(workingNodes, usedNodes, allocatedReplicaCounts, random,
          diskCapacityBytes, replicaCapacityBytes);
      assertNotNull("Could not find a distinct node for replica " + replicaIndex, bestDisk);
      selectedDisks.add(bestDisk);
      usedNodes.add((DataNode) bestDisk.getDataNodeId());
    }
    return selectedDisks;
  }

  private Disk chooseBestDiskCandidate(List<DataNode> nodes, Set<DataNode> usedNodes,
      Map<Disk, Integer> allocatedReplicaCounts, Random random, long diskCapacityBytes, long replicaCapacityBytes) {
    int found = 0;
    int selectionBound = nodes.size();
    Disk bestDisk = null;
    while (selectionBound > 0 && found < NUM_CHOICES) {
      int selectionIndex = random.nextInt(selectionBound);
      DataNode candidate = nodes.get(selectionIndex);
      if (!usedNodes.contains(candidate)) {
        Disk candidateDisk =
            getDiskWithMostRemainingCapacity(candidate, allocatedReplicaCounts, diskCapacityBytes, replicaCapacityBytes);
        // Match StaticClusterManager's >= remaining-capacity tie behavior: the later equal candidate wins.
        if (candidateDisk != null && (bestDisk == null
            || getNodeRemainingCapacity(candidate, allocatedReplicaCounts, diskCapacityBytes, replicaCapacityBytes)
            >= getNodeRemainingCapacity((DataNode) bestDisk.getDataNodeId(), allocatedReplicaCounts, diskCapacityBytes,
                replicaCapacityBytes))) {
          bestDisk = candidateDisk;
        }
        if (candidateDisk != null) {
          found++;
        }
      }
      selectionBound--;
      DataNode tail = nodes.get(selectionBound);
      nodes.set(selectionBound, candidate);
      nodes.set(selectionIndex, tail);
    }
    return bestDisk;
  }

  private Disk getDiskWithMostRemainingCapacity(DataNode node, Map<Disk, Integer> allocatedReplicaCounts,
      long diskCapacityBytes, long replicaCapacityBytes) {
    Disk bestDisk = null;
    long bestRemainingCapacity = Long.MIN_VALUE;
    for (Disk disk : node.getDisks()) {
      long remainingCapacity = diskCapacityBytes
          - allocatedReplicaCounts.getOrDefault(disk, 0) * replicaCapacityBytes;
      // Match StaticClusterManager's strict > disk comparison, which keeps the first disk on a tie.
      if (remainingCapacity >= replicaCapacityBytes && remainingCapacity > bestRemainingCapacity) {
        bestDisk = disk;
        bestRemainingCapacity = remainingCapacity;
      }
    }
    return bestDisk;
  }

  private long getNodeRemainingCapacity(DataNode node, Map<Disk, Integer> allocatedReplicaCounts,
      long diskCapacityBytes, long replicaCapacityBytes) {
    long remainingCapacity = 0;
    for (Disk disk : node.getDisks()) {
      remainingCapacity +=
          diskCapacityBytes - allocatedReplicaCounts.getOrDefault(disk, 0) * replicaCapacityBytes;
    }
    return remainingCapacity;
  }

  private void validateLayout(List<PartitionId> partitions, long diskCapacityBytes, long replicaCapacityBytes) {
    Set<String> partitionIds = new HashSet<>();
    Map<DiskId, Integer> replicaCountsByDisk = new HashMap<>();
    for (PartitionId partition : partitions) {
      assertTrue("Duplicate partition id", partitionIds.add(partition.toPathString()));
      assertEquals(PartitionState.READ_WRITE, partition.getPartitionState());
      assertEquals(PARTITION_CLASS, partition.getPartitionClass());
      assertEquals(REPLICATION_FACTOR, partition.getReplicaIds().size());
      Set<DataNodeId> replicaNodes = new HashSet<>();
      Set<DiskId> replicaDisks = new HashSet<>();
      for (ReplicaId replica : partition.getReplicaIds()) {
        assertEquals(replicaCapacityBytes, replica.getCapacityInBytes());
        assertTrue("A partition has two replicas on one node", replicaNodes.add(replica.getDataNodeId()));
        assertTrue("A partition has two replicas on one disk", replicaDisks.add(replica.getDiskId()));
        replicaCountsByDisk.merge(replica.getDiskId(), 1, Integer::sum);
      }
    }
    replicaCountsByDisk.forEach((disk, count) ->
        assertTrue("Replica allocation exceeds disk capacity", count * replicaCapacityBytes <= diskCapacityBytes));
  }

  private JSONArray exportPartitions(List<PartitionId> partitions) throws JSONException {
    JSONArray partitionArray = new JSONArray();
    partitions.sort(PartitionId::compareTo);
    for (PartitionId partition : partitions) {
      JSONObject partitionJson = new JSONObject();
      partitionJson.put("partition_id", partition.toPathString());
      JSONArray replicas = new JSONArray();
      for (ReplicaId replica : partition.getReplicaIds()) {
        DataNodeId node = replica.getDataNodeId();
        JSONObject replicaJson = new JSONObject();
        replicaJson.put("node", node.getHostname() + ":" + node.getPort());
        replicaJson.put("hostname", node.getHostname());
        replicaJson.put("port", node.getPort());
        replicaJson.put("datacenter", node.getDatacenterName());
        replicaJson.put("disk", replica.getDiskId().getMountPath());
        replicas.put(replicaJson);
      }
      partitionJson.put("replicas", replicas);
      partitionArray.put(partitionJson);
    }
    return partitionArray;
  }

  private ClusterMapConfig buildClusterMapConfig(String clusterName) throws IOException {
    Properties properties = new Properties();
    properties.setProperty("clustermap.cluster.name", clusterName);
    properties.setProperty("clustermap.datacenter.name", DATACENTER_NAME);
    properties.setProperty("clustermap.host.name", "localhost");
    // Use the literal storage names embedded in the fixture, as the archived profiles do.
    properties.setProperty(ClusterMapConfig.CLUSTERMAP_RESOLVE_HOSTNAMES, "false");
    properties.setProperty("clustermap.default.partition.class", PARTITION_CLASS);
    return new ClusterMapConfig(new VerifiableProperties(properties));
  }
}
