# Upstream provenance

This directory is a clean source snapshot of LinkedIn Ambry with the BLAST integration applied.

- Upstream repository: `https://github.com/linkedin/ambry.git`
- Upstream base commit: `2ff84c464bdf935197c0de19fa77ccc1ecc44c8d`
- Snapshot date: 2026-08-23
- License: Apache License 2.0; see `LICENSE` and `NOTICE`
- Previously validated candidate JAR SHA-256: `a4638ed2b98f2af3125a137858288a396fb4e7faf2e6a6931fa099f40d5cfc58`

The source snapshot intentionally excludes the original `.git` directory, Gradle caches, compiled classes, JARs,
heap dumps, GC/application logs, and experiment data directories. `README-UPSTREAM.md` preserves the upstream
README that accompanied the base source tree.

See `CHANGELOG-BLAST.md` for the production and test paths changed by this research implementation.
