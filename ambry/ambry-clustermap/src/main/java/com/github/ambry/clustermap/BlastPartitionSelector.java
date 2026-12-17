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
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;
import org.json.JSONObject;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;


/**
 * Startup-validated deterministic BLAST partition selector.
 *
 * <p>Both BLAST-Full and BLAST-D use the same weighted rendezvous hash:
 * {@code score = weight / -log(U)}, where {@code U} is strictly inside {@code (0, 1)}.  BLAST-D differs only by
 * deterministically choosing at most {@code d} candidates before calling the common scoring routine.</p>
 */
class BlastPartitionSelector {
  static final int SCHEMA_VERSION = 1;
  static final String SELECTOR_VERSION = "blast-wrh-v1";
  static final double WEIGHT_SUM_TOLERANCE = 1e-9;
  private static final double TWO_POW_NEGATIVE_53 = 0x1.0p-53;
  // MurmurHash3 seeds, matching the Ceph prototype (BLAST §5). The two are
  // distinct so that which partitions get sampled stays uncorrelated with
  // which of them scores highest. Both are part of the placement contract:
  // changing either moves existing blobs, so they must never be edited.
  private static final int WRH_SEED = 0x424c5354;    // 'BLST'
  private static final int SAMPLE_SEED = 0x424c5344; // 'BLSD'
  private static final Logger logger = LoggerFactory.getLogger(BlastPartitionSelector.class);

  enum Mode {
    FULL,
    D
  }

  static final class SelectionResult {
    final PartitionId selected;
    final int candidateCount;
    final int scoredPartitionCount;
    final long mappingKeyHash;
    final long candidateSamplingNanos;
    final long wrhScoringNanos;
    final long totalSelectorNanos;

    SelectionResult(PartitionId selected, int candidateCount, int scoredPartitionCount, long mappingKeyHash,
        long candidateSamplingNanos, long wrhScoringNanos, long totalSelectorNanos) {
      this.selected = selected;
      this.candidateCount = candidateCount;
      this.scoredPartitionCount = scoredPartitionCount;
      this.mappingKeyHash = mappingKeyHash;
      this.candidateSamplingNanos = candidateSamplingNanos;
      this.wrhScoringNanos = wrhScoringNanos;
      this.totalSelectorNanos = totalSelectorNanos;
    }
  }

  private final Mode mode;
  private final int d;
  private final Map<String, Double> weights;
  private final Map<String, Long> partitionHashSeeds;
  private final String layoutFingerprint;
  private final String weightsSha256;
  private final String statsFile;
  private final AtomicLong mappingCount = new AtomicLong();
  private final AtomicLong logicalPutCount = new AtomicLong();
  private final AtomicLong scoredPartitionCount = new AtomicLong();
  private final AtomicLong candidateCount = new AtomicLong();
  private final AtomicLong writableFilteringNanos = new AtomicLong();
  private final AtomicLong candidateSamplingNanos = new AtomicLong();
  private final AtomicLong wrhScoringNanos = new AtomicLong();
  private final AtomicLong mappingNanos = new AtomicLong();
  private final AtomicLong fallbackCount = new AtomicLong();
  private final AtomicLong invalidCandidateWeightCount = new AtomicLong();
  private final ConcurrentHashMap<String, AtomicLong> selectionCounts = new ConcurrentHashMap<>();

  BlastPartitionSelector(ClusterMapConfig config, Collection<? extends PartitionId> partitions) {
    if (config.partitionSelectorMode.equals(ClusterMapConfig.PARTITION_SELECTOR_MODE_NATIVE)) {
      throw new IllegalArgumentException("Native mode must not instantiate BlastPartitionSelector");
    }
    mode = config.partitionSelectorMode.equals(ClusterMapConfig.PARTITION_SELECTOR_MODE_BLAST_FULL) ? Mode.FULL : Mode.D;
    d = config.blastPartitionSelectorD;
    statsFile = config.blastPartitionSelectionStatsFile;
    try {
      Path weightsPath = Paths.get(config.blastPartitionWeightsFile).toAbsolutePath().normalize();
      byte[] fileBytes = Files.readAllBytes(weightsPath);
      weightsSha256 = sha256Hex(fileBytes);
      JSONObject root = new JSONObject(new String(fileBytes, StandardCharsets.UTF_8));
      layoutFingerprint = computeLayoutFingerprint(partitions);
      weights = Collections.unmodifiableMap(loadAndValidate(config, partitions, root, layoutFingerprint));
      Map<String, Long> seeds = new HashMap<>();
      for (PartitionId partition : partitions) {
        String id = partition.toPathString();
        seeds.put(id, wrhLong(
            SELECTOR_VERSION + "\0" + layoutFingerprint + "\0" + id));
      }
      partitionHashSeeds = Collections.unmodifiableMap(seeds);
    } catch (Exception exception) {
      throw new IllegalArgumentException(
          "Cannot initialize " + config.partitionSelectorMode + " selector from "
              + config.blastPartitionWeightsFile, exception);
    }
    if (!statsFile.isEmpty()) {
      Runtime.getRuntime().addShutdownHook(new Thread(this::writeStatsSafely, "blast-partition-stats-writer"));
    }
    logger.info("Initialized {} selector with {} weights (sha256:{}) and d={}", mode, weights.size(),
        weightsSha256, d);
  }

  Mode getMode() {
    return mode;
  }

  int getD() {
    return d;
  }

  String getWeightsSha256() {
    return weightsSha256;
  }

  /**
   * Select from candidates that have already passed Ambry partition class, state, exclusion, and replica-health rules.
   */
  SelectionResult select(List<PartitionId> candidates, String mappingKey) {
    if (candidates == null || candidates.isEmpty()) {
      return new SelectionResult(null, 0, 0, hashMappingKey(mappingKey), 0, 0, 0);
    }
    if (mappingKey == null || mappingKey.isEmpty()) {
      throw new IllegalArgumentException("BLAST mapping key must not be null or empty");
    }
    long startNanos = System.nanoTime();
    List<PartitionId> ordered = new ArrayList<>(candidates);
    ordered.sort(Comparator.comparing(PartitionId::toPathString));
    validateCandidateWeights(ordered);
    long keyHash = hashMappingKey(mappingKey);
    long samplingStartNanos = System.nanoTime();
    List<PartitionId> selectedCandidates =
        mode == Mode.FULL || d >= ordered.size() ? ordered : sampleWithoutReplacement(ordered, keyHash, d);
    long samplingElapsedNanos =
        mode == Mode.FULL || d >= ordered.size() ? 0 : System.nanoTime() - samplingStartNanos;
    long scoringStartNanos = System.nanoTime();
    PartitionId selected = selectHighestScore(selectedCandidates, keyHash);
    long scoringElapsedNanos = System.nanoTime() - scoringStartNanos;
    long elapsedNanos = System.nanoTime() - startNanos;
    mappingCount.incrementAndGet();
    candidateCount.addAndGet(selectedCandidates.size());
    scoredPartitionCount.addAndGet(selectedCandidates.size());
    candidateSamplingNanos.addAndGet(samplingElapsedNanos);
    wrhScoringNanos.addAndGet(scoringElapsedNanos);
    mappingNanos.addAndGet(elapsedNanos);
    selectionCounts.computeIfAbsent(selected.toPathString(), ignored -> new AtomicLong()).incrementAndGet();
    logger.debug(
        "BLAST mapping selector_mode={} d={} candidate_count={} scored_partition_count={} selected_partition={} "
            + "mapping_key_hash={}",
        mode, d, selectedCandidates.size(), selectedCandidates.size(), selected.toPathString(),
        String.format(Locale.ROOT, "%016x", keyHash));
    return new SelectionResult(selected, selectedCandidates.size(), selectedCandidates.size(), keyHash,
        samplingElapsedNanos, scoringElapsedNanos, elapsedNanos);
  }

  void recordLogicalPut(String mappingKey) {
    if (mappingKey == null || mappingKey.isEmpty()) {
      throw new IllegalArgumentException("BLAST logical PUT mapping key must not be null or empty");
    }
    logicalPutCount.incrementAndGet();
  }

  void recordFilteringNanos(long elapsedNanos) {
    if (elapsedNanos < 0) {
      throw new IllegalArgumentException("Filtering time must not be negative");
    }
    writableFilteringNanos.addAndGet(elapsedNanos);
  }

  private void validateCandidateWeights(List<PartitionId> candidates) {
    for (PartitionId candidate : candidates) {
      Double weight = weights.get(candidate.toPathString());
      if (weight == null || !Double.isFinite(weight) || weight <= 0) {
        invalidCandidateWeightCount.incrementAndGet();
        throw new IllegalStateException("Missing or invalid BLAST weight for writable partition "
            + candidate.toPathString());
      }
    }
  }

  List<PartitionId> sampleWithoutReplacement(List<PartitionId> ordered, long keyHash, int count) {
    List<PartitionId> result = new ArrayList<>(count);
    Set<Integer> indexes = new HashSet<>(count * 2);
    long streamSeed = sampleLong(
        SELECTOR_VERSION + "\0" + layoutFingerprint + "\0candidates");
    long keyStream = keyHash ^ streamSeed;
    long draw = 0;
    while (result.size() < count) {
      int index = (int) Long.remainderUnsigned(samplePair(keyStream, draw++), ordered.size());
      if (indexes.add(index)) {
        result.add(ordered.get(index));
      }
    }
    return result;
  }

  private PartitionId selectHighestScore(List<PartitionId> candidates, long keyHash) {
    PartitionId best = null;
    double bestScore = Double.NEGATIVE_INFINITY;
    for (PartitionId candidate : candidates) {
      String id = candidate.toPathString();
      double score = wrhScore(weights.get(id), keyHash, partitionHashSeeds.get(id));
      if (!Double.isFinite(score)) {
        invalidCandidateWeightCount.incrementAndGet();
        throw new IllegalStateException("Non-finite BLAST WRH score for partition " + id);
      }
      if (best == null || score > bestScore
          || (Double.compare(score, bestScore) == 0 && id.compareTo(best.toPathString()) < 0)) {
        best = candidate;
        bestScore = score;
      }
    }
    return best;
  }

  static double wrhScore(double weight, long mappingKeyHash, long partitionHashSeed) {
    long hash = wrhPair(mappingKeyHash, partitionHashSeed);
    long mantissa = hash >>> 11;
    double unit = (mantissa + 0.5) * TWO_POW_NEGATIVE_53;
    return weight / -Math.log(unit);
  }

  static long hashMappingKey(String mappingKey) {
    if (mappingKey == null) {
      throw new IllegalArgumentException("mappingKey must not be null");
    }
    return wrhLong(SELECTOR_VERSION + "\0key\0" + mappingKey);
  }

  /** Low 64 bits of the MurmurHash3 digest of {@code input}, under the scoring seed. */
  static long wrhLong(String input) {
    return Murmur3Hash.hashString(input, WRH_SEED);
  }

  /** Low 64 bits of the MurmurHash3 digest of {@code input}, under the sampling seed. */
  static long sampleLong(String input) {
    return Murmur3Hash.hashString(input, SAMPLE_SEED);
  }

  /**
   * Low 64 bits of the MurmurHash3 digest of two longs laid out little-endian. Byte-for-byte identical to the Ceph
   * prototype's {@code ceph_pg_sample::detail::draw} for the same seed and inputs.
   */
  static long wrhPair(long first, long second) {
    return Murmur3Hash.hashLongPair(first, second, WRH_SEED);
  }

  static long samplePair(long first, long second) {
    return Murmur3Hash.hashLongPair(first, second, SAMPLE_SEED);
  }

  private Map<String, Double> loadAndValidate(ClusterMapConfig config,
      Collection<? extends PartitionId> partitions, JSONObject root, String actualFingerprint) {
    if (root.getInt("schemaVersion") != SCHEMA_VERSION) {
      throw new IllegalArgumentException("Unsupported BLAST weight schemaVersion");
    }
    if (!config.clusterMapClusterName.equals(root.getString("clusterName"))) {
      throw new IllegalArgumentException("BLAST clusterName does not match clustermap.cluster.name");
    }
    if (root.getInt("partitionCount") != partitions.size()) {
      throw new IllegalArgumentException("BLAST partitionCount does not match the loaded layout");
    }
    if (root.getInt("replicationFactor") != getReplicationFactor(partitions)) {
      throw new IllegalArgumentException("BLAST replicationFactor does not match the loaded layout");
    }
    if (!actualFingerprint.equals(root.getString("layoutFingerprint"))) {
      throw new IllegalArgumentException("BLAST layoutFingerprint does not match the loaded layout");
    }
    JSONObject weightObject = root.getJSONObject("weights");
    Set<String> expectedIds = new HashSet<>();
    for (PartitionId partition : partitions) {
      expectedIds.add(partition.toPathString());
    }
    if (!weightObject.keySet().equals(expectedIds)) {
      throw new IllegalArgumentException("BLAST partition ID set does not match the loaded layout");
    }
    Map<String, Double> result = new HashMap<>();
    double sum = 0;
    for (String partitionId : expectedIds) {
      double weight = weightObject.getDouble(partitionId);
      if (!Double.isFinite(weight) || weight <= 0) {
        throw new IllegalArgumentException("BLAST weight is non-positive or non-finite for partition " + partitionId);
      }
      result.put(partitionId, weight);
      sum += weight;
    }
    if (!Double.isFinite(sum) || Math.abs(sum - 1.0) > WEIGHT_SUM_TOLERANCE) {
      throw new IllegalArgumentException("BLAST weights do not sum to one: " + sum);
    }
    return result;
  }

  static String computeLayoutFingerprint(Collection<? extends PartitionId> partitions)
      throws NoSuchAlgorithmException {
    List<PartitionId> orderedPartitions = new ArrayList<>(partitions);
    orderedPartitions.sort(Comparator.comparing(PartitionId::toPathString));
    StringBuilder canonical = new StringBuilder();
    for (PartitionId partition : orderedPartitions) {
      List<String> replicaLocations = new ArrayList<>();
      for (ReplicaId replica : partition.getReplicaIds()) {
        DataNodeId node = replica.getDataNodeId();
        replicaLocations.add(node.getHostname() + ":" + node.getPort() + ":" + replica.getMountPath());
      }
      replicaLocations.sort(String::compareTo);
      canonical.append(partition.toPathString())
          .append('|')
          .append(String.join(",", replicaLocations))
          .append('\n');
    }
    return "sha256:" + sha256Hex(canonical.toString().getBytes(StandardCharsets.UTF_8));
  }

  private static String sha256Hex(byte[] value) throws NoSuchAlgorithmException {
    byte[] digest = MessageDigest.getInstance("SHA-256").digest(value);
    StringBuilder hex = new StringBuilder();
    for (byte current : digest) {
      hex.append(String.format(Locale.ROOT, "%02x", current & 0xff));
    }
    return hex.toString();
  }

  private static int getReplicationFactor(Collection<? extends PartitionId> partitions) {
    int replicationFactor = -1;
    for (PartitionId partition : partitions) {
      int current = partition.getReplicaIds().size();
      if (replicationFactor < 0) {
        replicationFactor = current;
      } else if (replicationFactor != current) {
        throw new IllegalArgumentException("BLAST requires one replication factor across all partitions");
      }
    }
    if (replicationFactor <= 0) {
      throw new IllegalArgumentException("BLAST cannot load an empty layout");
    }
    return replicationFactor;
  }

  long getMappingCount() {
    return mappingCount.get();
  }

  long getLogicalPutCount() {
    return logicalPutCount.get();
  }

  long getScoredPartitionCount() {
    return scoredPartitionCount.get();
  }

  long getFallbackCount() {
    return fallbackCount.get();
  }

  long getInvalidCandidateWeightCount() {
    return invalidCandidateWeightCount.get();
  }

  private void writeStatsSafely() {
    try {
      writeStats(Paths.get(statsFile).toAbsolutePath().normalize());
    } catch (Exception exception) {
      logger.error("Could not write BLAST partition selection statistics to {}", statsFile, exception);
    }
  }

  void writeStats(Path path) throws IOException {
    Path parent = path.getParent();
    if (parent != null) {
      Files.createDirectories(parent);
    }
    long totalSelections = mappingCount.get();
    List<String> partitionIds = new ArrayList<>(weights.keySet());
    partitionIds.sort(String::compareTo);
    List<String> lines = new ArrayList<>();
    lines.add("partition_id,target_weight,observed_count,observed_frequency");
    for (String partitionId : partitionIds) {
      long count = selectionCounts.getOrDefault(partitionId, new AtomicLong()).get();
      double observed = totalSelections == 0 ? 0 : (double) count / totalSelections;
      lines.add(partitionId + "," + weights.get(partitionId) + "," + count + "," + observed);
    }
    lines.add("#selector_mode," + mode);
    lines.add("#selector_version," + SELECTOR_VERSION);
    lines.add("#d," + d);
    lines.add("#weights_sha256," + weightsSha256);
    lines.add("#layout_fingerprint," + layoutFingerprint);
    lines.add("#mapping_count," + totalSelections);
    lines.add("#logical_put_count," + logicalPutCount.get());
    lines.add("#reselection_excess," + Math.max(0, totalSelections - logicalPutCount.get()));
    lines.add("#candidate_count," + candidateCount.get());
    lines.add("#scored_partition_count," + scoredPartitionCount.get());
    lines.add("#writable_filtering_nanos," + writableFilteringNanos.get());
    lines.add("#candidate_sampling_nanos," + candidateSamplingNanos.get());
    lines.add("#wrh_scoring_nanos," + wrhScoringNanos.get());
    lines.add("#mapping_nanos," + mappingNanos.get());
    lines.add("#fallback_count," + fallbackCount.get());
    lines.add("#invalid_candidate_weight_count," + invalidCandidateWeightCount.get());
    Files.write(path, lines, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.TRUNCATE_EXISTING);
  }
}
