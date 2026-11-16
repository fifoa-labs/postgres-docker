# Development and testing

Start with AGENTS.md. Develop on `feature/postgres-image-hardening` (or a later
feature branch), review through a pull request, and merge only after validation.
Do not bring source archives or historical implementation folders into this tree.

## Fast checks

```bash
python3 --version  # 3.11 or newer
make check
```

The checker validates the version matrix, required project files and Python
syntax. The unittest suite exercises real temporary files and faked PostgreSQL
process calls. It covers atomic completion, scoped filenames, checksums, invalid
metadata, locks, credentials, quoting, destructive confirmation, restore failures,
Timescale hooks, retention safeguards and publication gates. It does not validate
PostgreSQL binaries or Docker builds. No coverage percentage is claimed.

Filesystem assertions compare canonical paths: temporary directories can have
symlinked parents, including `/var` resolving to `/private/var` on macOS. Tests
create real symlinked parent directories on Linux and macOS rather than mocking
`Path.resolve()`. They verify canonicalization for existing and future backup
directories, rejection when `BACKUP_DIR` itself is a symlink, and PGDATA containment
checks through either setting's symlinked parents. Do not remove path resolution
or bypass safety checks just to make a platform-specific assertion pass.

The fake PostgreSQL process layer must reproduce option-dependent TOC selection:
`pg_restore --list` hides database-level entries, while `--create --list` includes
them. It must not return an identical hardcoded list for both commands or call the
production parser to derive its expected result. Regressions cover database-only
archives, properties-only archives, populated archives, invalid TOCs, publication
validation and failure before DROP DATABASE. Read-only `--create --list` or
`--create --file` inspection is not a destructive database operation; tests must
distinguish it from `pg_restore --dbname=...` execution.

## Actual images

```bash
make build-postgres-18
make test-postgres-18
```

The Dockerfile's global `POSTGRES_IMAGE` argument has a valid default so Docker's
`InvalidDefaultArgInFrom` check succeeds without suppressing build checks. That
fallback mirrors `versions.json`'s `default_major` base image; `make check` rejects
a missing or drifting default. Update the fallback when that matrix entry changes,
including when pinning its digest. Makefile builds always pass the selected matrix
entry explicitly, so building another major never relies on the fallback. Keep
using the Makefile to supply the exact expected version and extension commits.

Builds are native by default. On an Apple Silicon Mac, this normally means ARM64.
The test runner creates a unique container and two unique Docker volumes. It
publishes no host port and never mounts a project data directory. A fresh random
password is passed through environment variables, not command arguments.

The container suite first backs up a pristine database, confirms the difference
between ordinary and create-aware TOC listings, adds a table, and restores the
empty archive. A second round trip restores a database with only a comment,
settings and database ACLs. Both verify owner, encoding, collation, tablespace and
extensions. The suite then returns to its pristine fixture before testing populated
data. It removes only archives that it created in its own disposable volume.

Checks include exact server version, the application's command overrides,
`pg_stat_statements`/`auto_explain`, actual wal2json output, schema/data/sequence/
large-object/ACL/database-property restore, failed confirmation, checksum failure,
retention behavior, and persistence after container deletion/recreation. Optional
Timescale runs add a real hypertable round trip. Resources owned by that test run
are removed in its finally block. A killed host/daemon can still leave test
resources; inspect their `io.fifoa.test` labels before manual cleanup.

Milestones are flushed immediately, including when redirecting output to a log.
On failure, container logs appear first and the `INTEGRATION FAILED` summary plus
captured command error appear last. After changing `postgres/maintenance.py`,
rebuild the image before running integration tests; pulling Python source alone
does not update a built image or a running development container.

Build first, then test; test targets never silently build or publish. Buildx and
the Docker daemon must be running. To explicitly test the other CPU architecture
on a Docker installation that supports emulation:

```bash
make build-postgres-18 PLATFORM=linux/amd64
make test-postgres-18 PLATFORM=linux/amd64
```

This replaces the local development tag with that platform's image; rebuild
natively afterward if needed. For a full native matrix, run the GitHub Actions
workflow manually. It uses `ubuntu-24.04` and `ubuntu-24.04-arm` for each major;
organization runner availability/billing applies. No release is produced.

## Optional development stack

Copy `.env.example` to `.env`, replace its password and use `make pg-up`.
`PG_MAJOR` and `VARIANT` select the image. The local development image must already
be built; Compose has `pull_policy: never`. `ENV_FILE` selects the actual container
environment file, not merely interpolation metadata. `pg-down` preserves volumes.

The development stack is deliberately not the integration-test fixture. Never
point a test at this stack or at a real application just to get a green result.

## Engineering conventions

Use standard-library Python with types on public helpers, small functions and
explicit exceptions. Preserve the four command names. Use native PostgreSQL tools
instead of parsing or exporting rows in Python. No shell-evaluated command strings,
blanket exception swallowing, executable configuration files or dynamic SQL without
quoting. Treat backup inputs as untrusted filesystem data, even in a private repo.

Add regression tests before correcting a safety defect. Keep docs and flags in
sync. An external package problem must fail clearly, not fall back to another
version. Do not suppress PostgreSQL warnings to make a test look cleaner.

Report precisely: fast checks passed, image build passed, container integration
passed, architecture tested, and any external compatibility gate. Do not conflate
them. The first implementation was prepared without a Docker daemon in the
assistant's environment. The maintainer subsequently reported successful local
integration runs for all eight plain PostgreSQL version/platform combinations.
See [Validation](VALIDATION.md) for the source checkpoint, CI evidence, limitations
and remaining release gates. Local development-image passes do not substitute for
verification of the exact release-candidate digest.
