# Safety Boundary and Archive Checks

## Deployment safety

- Layout generation and builds are local and do not access remote data.
- `preflight` is read-only and fails on active Ambry services or occupied experiment ports.
- `deploy` writes only `/opt/ambry-blast` and profile-specific data subdirectories.
- Scripts never execute mkfs, wipefs, fdisk/parted writes, fstab edits, mount/umount, package installation, MySQL operations, or data deletion.
- No automatic data-wipe entry point is provided. Cleanup requires explicit authorization after verifying hostname, mount source, filesystem, and the exact profile-specific directory.
- Never use `/mnt/ambry-diskN` itself as a deletion target.

## Repository publication checks

```bash
find . -type f \( -name '*.log' -o -name '*.hprof' -o -name '*.jar' \
  -o -name '*.class' -o -name 'requests.csv' -o -name 'blobs.csv' \)
rg -n 'BEGIN .*PRIVATE KEY|ansible_host=192\.168\.|/root/\.ssh' . \
  --glob '!README-UPSTREAM.md' --glob '!docs/SAFETY.md'
rg -n -P '[\x{3400}-\x{4DBF}\x{4E00}-\x{9FFF}\x{F900}-\x{FAFF}]' .
```

The JAR scan may return only `gradle/wrapper/gradle-wrapper.jar`. The repository must otherwise contain no real inventory, key, credential, private address, raw request record, blob data, compiled artifact, build directory, Gradle cache, runtime log, heap dump, or CJK ideograph. Compact results, control-variable audits, summary Markdown, and layout hashes are suitable for publication.
