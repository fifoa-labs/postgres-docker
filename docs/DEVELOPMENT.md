# Development and testing

Start with AGENTS.md. Develop on a current feature branch, review through a
pull request, and merge only after validation. The earlier
`fix/simple-push-no-rc` branch and PR #4 are historical and merged.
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

## Pre-push safeguards

```bash
make pre-push
```

This is a manual Makefile target, not an automatically installed Git hook. It runs
these stages in order and stops at the first failure, including under `make -j`:

1. `make check-branch`: require a committed feature branch, not `main` or detached HEAD.
2. `make check-git-diff`: reject unresolved merges and whitespace/conflict-marker
   errors in unstaged patches, staged patches, and the aggregate committed branch
   diff from the merge base with the locally fetched `origin/main`.
3. `make check`: reuse repository/syntax/matrix validation and the full fast unit
   suite. These tests include disposable local Git fixtures and mocked Compose
   calls; no PostgreSQL container is started.
4. `make check-compose`: use `docker compose config --quiet` for each plain
   PostgreSQL major in the version matrix. Validate the version-appropriate volume
   layout, explicit local image and repository `.env.example`. No daemon, images,
   registry login or private `.env` is needed. The Compose check exercises **plain** images; TimescaleDB build variants are
now enabled, but they are not exercised by this Compose-only check.

The individual targets are available for diagnosis. `make check` still requires
no Docker installation, and does not restrict the branch. `check-git-diff` and
`check-compose` are also branch-neutral so CI and release work on `main` or a
detached checkout can use them without bypass flags. Only the pre-push branch
stage rejects those contexts. No Git hooks are installed automatically.

Git whitespace checks use the last fetched `origin/main`; they never fetch,
rebase, or require network access. A missing ref or missing common ancestor is an
error, not a skipped check. Run `git fetch origin main` separately to refresh it;
shallow checkouts may need more history. This checks the net branch diff, not
every intermediate commit or files untouched by the branch. Git's configured
whitespace rules apply. Untracked nonignored files are reported but not staged
or treated as checked patches: review and stage intended files, then rerun.
Valid staged/unstaged changes are allowed; a clean tree is not required here.

Compose validation strips inherited application/secrets and Compose-selection
variables, uses an explicit `compose.yaml` and `.env.example` for both interpolation
and service environment, and sets a validation-only project name. It ignores
`ENV_FILE`, `IMAGE_REPOSITORY`, `COMPOSE_FILE`, profiles and deployment overrides
from your shell. A missing Docker CLI/Compose plugin or invalid configuration
fails clearly; it is never silently skipped. These are static configuration
checks, not proof that PostgreSQL starts or that a TimescaleDB combination works.

The target does not format, stage, stash, commit, fetch, rebase, push, build or
publish. It creates no database containers/volumes and does not prune anything.
Python checks use `-B` to avoid writing bytecode into the checkout. Unit tests
create and clean their own temporary files/Git repositories outside the checkout.
The success banner explicitly says Docker integration tests were NOT run.

GitHub's quality job runs the branch-neutral Git, fast-test and Compose targets;
it fetches sufficient history for the merge-base check. Do not call `pre-push`
from detached/main CI jobs or add branch-guard bypasses. Image integration and published-digest verification are distinct from fast checks.
The recommended publishing workflow does not use release candidates.

References: [Git diff](https://git-scm.com/docs/git-diff),
[Compose config](https://docs.docker.com/reference/cli/docker/compose/config/).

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

## Publishing after review

On reviewed, clean `main`, publish one plain major with
`make publish-postgres-15`, `-16`, `-17` or `-18`; use `make publish`
for all plain majors, `make publish-timescaledb` for all four optional
TimescaleDB variants, or `make publish-all` for both families.
`make push` remains a compatibility alias for image publishing, not Git pushing.
These commands run checks/unit tests, build both platforms with provenance/SBOM,
push stable tags, and inspect the registry manifest. They do not create RC tags,
release receipts or revision tags. They do not run the real PostgreSQL integration
suite on each published platform or perform a vulnerability scan. `make pre-push`
is for feature branches and deliberately fails on `main`; use `make check` on
`main`. A clean working tree is required for publishing. No command deploys or
restarts an application database.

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
them. The initial implementation was prepared without a Docker daemon in the
assistant's environment. The maintainer subsequently reported successful
local integration runs for all eight plain PostgreSQL version/platform
combinations, and by November 20 reported the corresponding TimescaleDB
variants passing on both architectures.
See [Validation](VALIDATION.md) for the source checkpoint, CI evidence, limitations
and remaining release gates. Local development-image passes do not substitute for
verification of the exact published digest.

## Migrating to plain images without losing TimescaleDB data

Use [Portable migration](PORTABLE_MIGRATION.md) rather than assuming a
TimescaleDB **image** means the extension is installed or used in a database.
For PostgreSQL 17/18, a new `backup --portable` can omit an installed but
unused TimescaleDB extension; no installed extension means a regular backup
already works. On PostgreSQL 15/16 an **installed** TimescaleDB extension
cannot be omitted by the current native export; retain a TimescaleDB-enabled
target pending a separately verified migration. Unit tests cover exclusion
and refusals, but the source-to-plain real-data drill remains outstanding.
