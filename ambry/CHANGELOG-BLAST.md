# BLAST integration changes

The BLAST implementation changes Ambry's writable-partition selection path while preserving Native routing as a
first-class baseline.

## Production paths

- `ambry-api`
  - selector mode, D, weights path, and selector-stat configuration;
  - request-scoped PUT mapping-key propagation.
- `ambry-clustermap`
  - validated BLAST weight loading;
  - deterministic weighted rendezvous hashing shared by Full and D modes;
  - deterministic sampling without replacement for BLAST-D;
  - layout fingerprint validation and selector counters;
  - Native selector remains on the original Ambry path.
- `ambry-router`
  - a logical PUT creates one mapping key;
  - slip PUT/reselection reuses that key;
  - GET and DELETE continue routing from the existing Blob ID and do not select a new partition.

## Modes

- `native`: original Ambry writable-partition selection.
- `blast-full`: score every writable partition with BLAST weights and WRH.
- `blast-d`: deterministically sample `d` distinct writable candidates, then use the same weights and WRH scorer.
- The archived profiles provide `d=7` and `d=20` variants.

## Regression coverage

- `BlastPartitionSelectorTest`
- `BlastStaticLayoutGeneratorTest`
- targeted PUT mapping-key/reselection tests
- targeted GET and DELETE existing-Blob-ID routing tests
- no-MySQL Router regressions

MySQL-backed Repair Requests are not part of the archived experiment protocol.
