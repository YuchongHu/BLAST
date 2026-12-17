# Archive Validation Record

Validation date: 2026-08-23 (Asia/Shanghai)

## PASSED_CRITICAL_TESTS

- Modified Ambry/BLAST modules compiled successfully.
- `BlastPartitionSelectorTest`: 10/10 passed.
- `BlastStaticLayoutGeneratorTest`: 2/2 executed and passed, `skipped=0`.
- Router no-MySQL regression classes `PutOperationTest`, `GetBlobOperationTest`, and `DeleteManagerTest`: zero failures.
- PUT mapping-key lifecycle and slip-put/reselection regressions passed.
- GET/DELETE existing-Blob-ID routing regressions passed.
- Disk-fault-domain profiles 8/P96, 12/P144, and 16/P192 generated and validated successfully.
- All Ansible playbooks passed `ansible-playbook --syntax-check`.
- Python scripts passed `py_compile`; shell scripts passed `bash -n`.
- Gradle `allJar` completed successfully. The validation candidate JAR SHA-256 was `78f4f5b992980a7b42f0f3042eae056fe6295a5933d02832f37bcef376bfbf50`.

The candidate JAR was used only for validation and is not retained in the source archive. The build used OpenJDK 11.0.31 and Gradle wrapper 7.6.6.

## EXPECTED_SKIPS

Upstream Router test classes contain conditional/parameterized skips unrelated to the BLAST paths. Critical BLAST static-layout tests have no skips.

## NOT_RUN_EXTERNAL_FIXTURE

- MySQL-backed Repair Requests tests.
- Database-persistence tests.

The experiment did not install, start, or configure MySQL. A complete `allJar` build compiles Ambry's existing upstream MySQL modules, but formal runtime properties do not load those features.

## FAILURES

None.
