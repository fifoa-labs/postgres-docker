# Repository instructions

Read this file first, then `docs/ARCHITECTURE.md`, `docs/DEVELOPMENT.md`,
`docs/OPERATIONS.md`, and `docs/RELEASING.md`. Read `docs/SECURITY.md` before
changing image inputs or promoting a replacement build. Read `docs/TIMESCALEDB.md` and `docs/PORTABLE_MIGRATION.md`
before changing optional-extension behavior or plain-image migration. `versions.json` is the build version source.

## Non-negotiable contracts

This is the canonical image implementation, not a migration staging area.
Preserve the narrowly scoped, tested compatibility reader for historical
`huydbui/postgres` `.sql.gz` backups. Do not copy the legacy image stack
or introduce a second independent maintenance implementation. The exact
maintenance commands remain `backup`, `backups`, `restore`, and
`remove-old-backups`, with an explicit opt-in `--portable` export flag;
no parallel or additional command families. Preserve `/backups`, `POSTGRES_*`
connection settings, and simple `make build-postgres-15` through `-18` targets.
Local `build-postgres-*` targets never publish; `make publish-postgres-<major>`
builds and publishes one major, and `make publish` publishes all four plain variants. `make publish-timescaledb`
publishes all four TimescaleDB variants; `make publish-all` publishes both
families. The simple publishing interface stays one command, without RC tags,
release IDs or confirmation flags. `make push` is currently a compatibility alias for image
publication, not a Git push. Never silently redefine it as a Git operation.

The default output repository is `ghcr.io/fifoa-labs/postgres`, owned by the
GitHub organization. Keep image references and publishing docs aligned with
`versions.json`; upstream `docker.io/postgres` base images are a separate input.
Plain images have no `-standard`, `-base`, or `-core` tag suffix. TimescaleDB is
optional and has the `-timescaledb` suffix. Never turn on an unverified matrix
combination, silently install a floating extension version, or bypass PostgreSQL
security restrictions. Keep the official entrypoint and data layouts intact.

## Work and verification

Work on a feature branch, never write directly to main. Keep commits reviewable.
Run `make check` after edits and `make pre-push` before pushing a feature branch.
Pre-push is a manual, validation-only Make target, not an installed Git hook. It
checks branch/Git patches, reuses `make check`, then validates example Compose
configurations. Never add automatic fixes, Git writes, builds, or integration tests
to it. `make check`, `make check-git-diff`, and `make check-compose` remain usable
on main and detached CI checkouts; only `check-branch` rejects those contexts.
Run `make build-postgres-18` then
`make test-postgres-18` when Docker is available. Validate the complete major/CPU
matrix before a release; distinguish local integration results from checks of
published digests. Direct stable publishing is intentionally simpler than the
legacy candidate workflow and does not itself prove post-push runtime testing. Report separately which unit tests, image builds,
integration tests, and architecture combinations actually ran. Never infer that
an image is tested because a mocked subprocess test passed.

Database tests must create disposable containers and uniquely named volumes.
Never point tests at application Compose services or existing data. Never use
`docker compose down -v`, broad Docker pruning, or global cleanup in automation.
Never run or publish a release on the user's behalf without explicit approval.

## Coding and safety

Use Python 3.11+ and its standard library for maintenance and build orchestration;
use native PostgreSQL binaries for data work. Do not introduce pip dependencies
into the image for convenience. No shell=True, eval, or SQL string concatenation
without explicit quoting. Never put credentials in command arguments, logs,
metadata, Git, or Docker build context.

Interoperability with the updated `huydbui/postgres` image and its
historical `.sql.gz` backups is a mandatory migration/release contract, not
an optional convenience. Keep the compatibility engine copied into that
repository byte-identical; coordinate code, regression tests and docs before
any release. The legacy format lacks verifiable identity and extension
versions. A TimescaleDB SQL restore requires the exact independently verified
source extension version and a compatible preloaded destination. Never infer
extension installation from arbitrary mentions in SQL comments or data.
Cross-image disposable restore tests (both managed directions plus legacy
SQL) are important compatibility evidence; mocked tests alone do not
establish success. Keep the actual Atlas legacy-to-FIFOA recovery checkpoint
separate from the still-untested installed-but-unused-TimescaleDB-to-plain
and legacy hypertable pathways. See `docs/VALIDATION.md`.

An archive is complete only after its JSON manifest is published. Preserve
ownership and grants. Restore must validate identity, checksum, archive decoding,
roles, tablespaces, version and extension compatibility BEFORE dropping anything.
Require exact database confirmation; do not kill application connections. Failures
must return nonzero. Cleanup is scoped, nonrecursive, locked and dry-run by default.

Add failure-path regression tests with every safety change. Update the relevant
documentation alongside behavior. No pretend coverage numbers, placeholder
success paths, automatic registry pushes, or silent production configuration changes.
