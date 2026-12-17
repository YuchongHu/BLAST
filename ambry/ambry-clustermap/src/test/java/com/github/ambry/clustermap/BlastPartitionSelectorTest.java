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

import com.github.ambry.config.ClusterMapConfig;
import com.github.ambry.config.VerifiableProperties;
import com.github.ambry.network.Port;
import com.github.ambry.network.PortType;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import org.json.JSONObject;
import org.junit.Test;
import org.mockito.Mockito;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;
import static org.mockito.Mockito.doReturn;


public class BlastPartitionSelectorTest {
  private static final String CLUSTER_NAME = "blast-selector-test";
  private static final String PARTITION_CLASS = "blast-default";

  @Test
  public void nativeUsesOriginalPathAndDoesNotLoadWeights() throws Exception {
    List<MockPartitionId> partitions = createPartitions();
    ClusterManagerQueryHelper queryHelper = Mockito.mock(ClusterManagerQueryHelper.class);
    doReturn(partitions).when(queryHelper).getPartitions();
    doReturn(false).when(queryHelper).isPartitionFilteringEnabled();
    ClusterMapUtils.PartitionSelectionHelper helper =
        new ClusterMapUtils.PartitionSelectionHelper(queryHelper, "DC0", 3, PARTITION_CLASS, null,
            config(ClusterMapConfig.PARTITION_SELECTOR_MODE_NATIVE, "/not/present", 7, ""));
    assertNotNull(helper.getRandomWritablePartition(PARTITION_CLASS, null));
    assertNotNull(helper.getWritablePartition(PARTITION_CLASS, null, "key"));
  }

  @Test
  public void fullIsDeterministicAndScoresAllWritablePartitions() throws Exception {
    List<MockPartitionId> partitions = createPartitions();
    Path weights = writeWeights(partitions, new double[]{0.1, 0.2, 0.7}, null);
    BlastPartitionSelector selector =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL, weights, 7, partitions);
    BlastPartitionSelector.SelectionResult first = selector.select(asPartitionIds(partitions), "fixed-key");
    assertEquals(0, first.candidateSamplingNanos);
    assertTrue(first.wrhScoringNanos >= 0);
    assertTrue(first.totalSelectorNanos >= first.wrhScoringNanos);
    for (int index = 0; index < 100; index++) {
      BlastPartitionSelector.SelectionResult current = selector.select(asPartitionIds(partitions), "fixed-key");
      assertEquals(first.selected, current.selected);
      assertEquals(3, current.candidateCount);
      assertEquals(3, current.scoredPartitionCount);
    }
  }

  @Test
  public void fullFrequencyMatchesWeights() throws Exception {
    List<MockPartitionId> partitions = createPartitions();
    Path weights = writeWeights(partitions, new double[]{0.1, 0.2, 0.7}, null);
    BlastPartitionSelector selector =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL, weights, 7, partitions);
    int[] counts = sample(selector, partitions, 200_000);
    assertFrequency(counts, new double[]{0.1, 0.2, 0.7}, 0.01);
  }

  @Test
  public void dSamplingIsUniqueDeterministicAndOrderIndependent() throws Exception {
    List<MockPartitionId> partitions = createPartitions(12);
    Path weights = writeUniformWeights(partitions);
    BlastPartitionSelector selector =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_D, weights, 7, partitions);
    List<PartitionId> ordered = asPartitionIds(partitions);
    ordered.sort(java.util.Comparator.comparing(PartitionId::toPathString));
    long keyHash = BlastPartitionSelector.hashMappingKey("object-42");
    List<PartitionId> first = selector.sampleWithoutReplacement(ordered, keyHash, 7);
    List<PartitionId> second = selector.sampleWithoutReplacement(ordered, keyHash, 7);
    assertEquals(first, second);
    assertEquals(7, first.size());
    assertEquals(7, new HashSet<>(first).size());
    assertTrue(new HashSet<>(partitions).containsAll(first));

    java.util.Collections.reverse(ordered);
    ordered.sort(java.util.Comparator.comparing(PartitionId::toPathString));
    assertEquals(first, selector.sampleWithoutReplacement(ordered, keyHash, 7));
  }

  @Test
  public void dOneAndDAtLeastPartitionCountBehaveCorrectly() throws Exception {
    List<MockPartitionId> partitions = createPartitions();
    Path weights = writeWeights(partitions, new double[]{0.1, 0.2, 0.7}, null);
    BlastPartitionSelector dOne =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_D, weights, 1, partitions);
    BlastPartitionSelector.SelectionResult dOneResult = dOne.select(asPartitionIds(partitions), "key");
    assertEquals(1, dOneResult.scoredPartitionCount);
    assertTrue(dOneResult.candidateSamplingNanos >= 0);
    assertTrue(dOneResult.wrhScoringNanos >= 0);

    BlastPartitionSelector full =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL, weights, 7, partitions);
    for (int d : new int[]{partitions.size(), partitions.size() + 10}) {
      BlastPartitionSelector dSelector =
          selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_D, weights, d, partitions);
      assertEquals(full.getWeightsSha256(), dSelector.getWeightsSha256());
      for (int index = 0; index < 10_000; index++) {
        String key = "same-corpus-" + index;
        assertEquals(full.select(asPartitionIds(partitions), key).selected,
            dSelector.select(asPartitionIds(partitions), key).selected);
      }
    }
  }

  @Test
  public void selectorRebuildIsDeterministicAndDifferentKeysVary() throws Exception {
    List<MockPartitionId> partitions = createPartitions(12);
    Path weights = writeUniformWeights(partitions);
    BlastPartitionSelector first =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_D, weights, 7, partitions);
    BlastPartitionSelector rebuilt =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_D, weights, 7, partitions);
    Set<PartitionId> selected = new HashSet<>();
    for (int index = 0; index < 1_000; index++) {
      String key = "logical-put-" + index;
      PartitionId expected = first.select(asPartitionIds(partitions), key).selected;
      assertEquals(expected, rebuilt.select(asPartitionIds(partitions), key).selected);
      selected.add(expected);
    }
    assertTrue("Different logical object keys should not all collapse to one partition", selected.size() > 1);
  }

  @Test
  public void wrhGoldenVectorIsFiniteAndStable() {
    long keyHash = BlastPartitionSelector.hashMappingKey("golden-object");
    long partitionSeed = BlastPartitionSelector.wrhLong(
        BlastPartitionSelector.SELECTOR_VERSION + "\0sha256:golden-layout\0" + "17");
    double score = BlastPartitionSelector.wrhScore(0.125, keyHash, partitionSeed);
    assertTrue(Double.isFinite(score));
    assertEquals(0.051960052984111646, score, 0.0);
  }

  /**
   * Placement depends on these digests byte for byte, so they are pinned
   * against values taken from an independent MurmurHash3 implementation. The
   * Ceph prototype computes the same values for the same inputs; see
   * src/test/osd/TestMurmur3.cc.
   */
  @Test
  public void murmurHashesMatchReferenceVectors() {
    assertEquals(Long.parseUnsignedLong("17541840417901329704"),
        BlastPartitionSelector.hashMappingKey("golden-object"));
    assertEquals(Long.parseUnsignedLong("4580173246087833957"),
        BlastPartitionSelector.wrhLong(
            BlastPartitionSelector.SELECTOR_VERSION + "\0sha256:golden-layout\0" + "17"));
    assertEquals(Long.parseUnsignedLong("11697757465275471240"),
        BlastPartitionSelector.samplePair(0L, 0L));
    assertEquals(Long.parseUnsignedLong("1178799008166795109"),
        BlastPartitionSelector.samplePair(1L, 0L));
    assertEquals(Long.parseUnsignedLong("7841137486615605325"),
        BlastPartitionSelector.samplePair(-1L, -1L));
  }

  @Test
  public void invalidModeDAndWeightFilesFailStartup() throws Exception {
    expectConfigFailure("not-a-mode", 7);
    expectConfigFailure(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_D, 0);

    List<MockPartitionId> partitions = createPartitions();
    List<Path> invalid = Arrays.asList(
        writeWeights(partitions, new double[]{-0.1, 0.4, 0.7}, null),
        writeWeights(partitions, new double[]{0, 0.3, 0.7}, null),
        writeWeights(partitions, new double[]{0.1, 0.2, 0.7}, "sha256:wrong"),
        writeRaw("{broken"));
    for (Path path : invalid) {
      try {
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL, path, 7, partitions);
        fail("Invalid BLAST file must fail startup: " + path);
      } catch (IllegalArgumentException expected) {
        assertTrue(expected.getMessage().contains("Cannot initialize"));
      }
    }
  }

  @Test
  public void missingPartitionNanAndWeightSumToleranceAreValidated() throws Exception {
    List<MockPartitionId> partitions = createPartitions();
    String fingerprint = BlastPartitionSelector.computeLayoutFingerprint(partitions);
    Path missing = writeRaw(baseRoot(partitions, fingerprint)
        .put("weights", new JSONObject().put("1", 0.5).put("2", 0.5)).toString());
    Path nan = writeRaw("{\"schemaVersion\":1,\"clusterName\":\"" + CLUSTER_NAME
        + "\",\"partitionCount\":3,\"replicationFactor\":3,\"layoutFingerprint\":\"" + fingerprint
        + "\",\"weights\":{\"1\":NaN,\"2\":0.2,\"3\":0.8}}");
    Path infinity = writeRaw("{\"schemaVersion\":1,\"clusterName\":\"" + CLUSTER_NAME
        + "\",\"partitionCount\":3,\"replicationFactor\":3,\"layoutFingerprint\":\"" + fingerprint
        + "\",\"weights\":{\"1\":Infinity,\"2\":0.2,\"3\":0.8}}");
    Path outsideTolerance = writeWeights(partitions, new double[]{0.1, 0.2, 0.70000001}, null);
    for (Path path : Arrays.asList(missing, nan, infinity, outsideTolerance)) {
      try {
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL, path, 7, partitions);
        fail("Invalid weights should be rejected");
      } catch (IllegalArgumentException expected) {
        // expected
      }
    }
    Path insideTolerance = writeWeights(partitions, new double[]{0.1, 0.2, 0.7000000005}, null);
    assertNotNull(selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL, insideTolerance, 7, partitions));
  }

  @Test
  public void runtimeInvalidCandidateAndStatsAreCounted() throws Exception {
    List<MockPartitionId> partitions = createPartitions();
    Path weights = writeWeights(partitions, new double[]{0.1, 0.2, 0.7}, null);
    BlastPartitionSelector selector =
        selector(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL, weights, 7, partitions);
    List<MockPartitionId> other = createPartitions(4);
    try {
      selector.select(Arrays.asList(other.get(3)), "key");
      fail("Unknown writable partition must not silently fall back");
    } catch (IllegalStateException expected) {
      assertEquals(1, selector.getInvalidCandidateWeightCount());
      assertEquals(0, selector.getFallbackCount());
    }
    selector.recordLogicalPut("valid-key");
    selector.recordFilteringNanos(123);
    selector.select(asPartitionIds(partitions), "valid-key");
    Path stats = Files.createTempFile("blast-stats", ".csv");
    selector.writeStats(stats);
    String csv = new String(Files.readAllBytes(stats), StandardCharsets.UTF_8);
    assertTrue(csv.contains("#mapping_count,1"));
    assertTrue(csv.contains("#logical_put_count,1"));
    assertTrue(csv.contains("#reselection_excess,0"));
    assertTrue(csv.contains("#scored_partition_count,3"));
    assertTrue(csv.contains("#writable_filtering_nanos,123"));
    assertTrue(csv.contains("#candidate_sampling_nanos,0"));
    assertTrue(csv.contains("#wrh_scoring_nanos,"));
    assertTrue(csv.contains("#fallback_count,0"));
  }

  private static void expectConfigFailure(String mode, int d) {
    try {
      config(mode, "/tmp/unused", d, "");
      fail("Expected invalid selector configuration");
    } catch (IllegalArgumentException expected) {
      // expected
    }
  }

  private static BlastPartitionSelector selector(String mode, Path weights, int d,
      List<MockPartitionId> partitions) {
    return new BlastPartitionSelector(config(mode, weights.toString(), d, ""), partitions);
  }

  private static ClusterMapConfig config(String mode, String weightFile, int d, String statsFile) {
    Properties properties = new Properties();
    properties.setProperty("clustermap.cluster.name", CLUSTER_NAME);
    properties.setProperty("clustermap.datacenter.name", "DC0");
    properties.setProperty("clustermap.host.name", "localhost");
    properties.setProperty("clustermap.default.partition.class", PARTITION_CLASS);
    properties.setProperty(ClusterMapConfig.PARTITION_SELECTOR_MODE, mode);
    properties.setProperty(ClusterMapConfig.BLAST_PARTITION_SELECTOR_D, Integer.toString(d));
    if (weightFile != null) {
      properties.setProperty(ClusterMapConfig.BLAST_PARTITION_SELECTOR_WEIGHTS_FILE, weightFile);
    }
    properties.setProperty(ClusterMapConfig.BLAST_PARTITION_SELECTION_STATS_FILE, statsFile);
    return new ClusterMapConfig(new VerifiableProperties(properties));
  }

  private static List<MockPartitionId> createPartitions() {
    return createPartitions(3);
  }

  private static List<MockPartitionId> createPartitions(int count) {
    List<MockDataNodeId> nodes = Arrays.asList(node(6801), node(6802), node(6803));
    List<MockPartitionId> partitions = new ArrayList<>();
    for (int index = 1; index <= count; index++) {
      partitions.add(new MockPartitionId(index, PARTITION_CLASS, nodes, 0));
    }
    return partitions;
  }

  private static MockDataNodeId node(int port) {
    return new MockDataNodeId("localhost", Arrays.asList(new Port(port, PortType.PLAINTEXT)),
        Arrays.asList("/tmp/blast-" + port), "DC0");
  }

  private static Path writeUniformWeights(List<MockPartitionId> partitions) throws Exception {
    double[] weights = new double[partitions.size()];
    Arrays.fill(weights, 1.0 / partitions.size());
    return writeWeights(partitions, weights, null);
  }

  private static Path writeWeights(List<MockPartitionId> partitions, double[] weights, String fingerprint)
      throws Exception {
    JSONObject values = new JSONObject();
    for (int index = 0; index < partitions.size(); index++) {
      values.put(partitions.get(index).toPathString(), weights[index]);
    }
    JSONObject root = baseRoot(partitions,
        fingerprint == null ? BlastPartitionSelector.computeLayoutFingerprint(partitions) : fingerprint);
    root.put("weights", values);
    return writeRaw(root.toString());
  }

  private static JSONObject baseRoot(List<MockPartitionId> partitions, String fingerprint) {
    return new JSONObject().put("schemaVersion", 1)
        .put("clusterName", CLUSTER_NAME)
        .put("partitionCount", partitions.size())
        .put("replicationFactor", 3)
        .put("layoutFingerprint", fingerprint);
  }

  private static Path writeRaw(String content) throws Exception {
    Path path = Files.createTempFile("blast-weights", ".json");
    Files.write(path, content.getBytes(StandardCharsets.UTF_8));
    return path;
  }

  private static int[] sample(BlastPartitionSelector selector, List<MockPartitionId> candidates, int count) {
    int[] result = new int[candidates.size()];
    for (int index = 0; index < count; index++) {
      int partition = Integer.parseInt(
          selector.select(asPartitionIds(candidates), "object-" + index).selected.toPathString());
      result[partition - 1]++;
    }
    return result;
  }

  private static void assertFrequency(int[] counts, double[] expected, double tolerance) {
    int total = Arrays.stream(counts).sum();
    for (int index = 0; index < counts.length; index++) {
      assertEquals(expected[index], (double) counts[index] / total, tolerance);
    }
  }

  private static List<PartitionId> asPartitionIds(List<? extends PartitionId> partitions) {
    return new ArrayList<>(partitions);
  }
}
