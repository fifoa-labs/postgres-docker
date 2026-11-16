# Changelog

## Unreleased — first implementation

- Fresh repository with one parameterized, multi-stage Dockerfile for PostgreSQL 15-18.
- Plain PostgreSQL tags and separately compatibility-gated TimescaleDB variants.
- wal2json source pinned to a commit and rebuilt against exact server headers.
- Four maintenance commands: backup, backups, restore and remove-old-backups.
- Compressed full-database archives, completion manifests, SHA-256, file locks,
  restore preflight/confirmation and scoped dry-run retention.
- No portable/parallel command families or historical source directories.
- Native local builds, disposable integration tests, two-architecture candidate
  verification and explicit promotion without rebuilding tested artifacts.
- Standard-library regression tests, read-only CI, engineering/operational docs.
- No images published; actual container validation remains a release prerequisite.

### Fixed

- Compare the configured backup directory with its resolved path in tests, fixing
  the macOS `/var` versus `/private/var` temporary-directory assertion failure.
- Add real-filesystem regressions for symlinked parent directories, direct backup
  directory symlinks and PGDATA containment; production safety behavior is unchanged.
- Give `POSTGRES_IMAGE` a valid Dockerfile default, resolving the two
  `InvalidDefaultArgInFrom` warnings without suppressing Docker build checks.
- Guard default/base-matrix synchronization and explicit per-major build arguments
  with regression tests; image selection and maintenance behavior are unchanged.
