# PostgreSQL Docker Images

Custom PostgreSQL images for FIFOA Labs, with a small, dependable maintenance
interface and optional TimescaleDB. Source: `fifoa-labs/postgres-docker`.
Images use **`ghcr.io/fifoa-labs/postgres`** in GitHub Container Registry (GHCR),
owned by the `fifoa-labs` organization.

**Functional verification and security/release approval are separate.**
See the [validation record](docs/VALIDATION.md) for the initial eight
PostgreSQL/platform results and their evidence boundaries, and
[image security](docs/SECURITY.md) for the startup-helper update and remaining
security review. No running databases are changed by checking out this repository.

## Publish images (simple workflow)

With up-to-date local `main`, use **one command**:

```bash
make publish-postgres-18  # PostgreSQL 18.7, 18 and latest
make publish-postgres-16  # PostgreSQL 16.16 and 16
make publish              # All plain PostgreSQL majors (15, 16, 17, 18)
make publish-timescaledb  # All TimescaleDB variants (15, 16, 17, 18)
make publish-all          # Both variants, all four majors
```

Each command builds AMD64 and ARM64 with the reviewed version matrix, runs
repository checks and unit tests, pushes directly to GHCR stable tags, and
inspects the resulting multiarchitecture manifest. It does **not** create RC
tags, release identifiers or require confirmation flags. It does **not** run
post-push per-architecture database integration tests or vulnerability scans;
those are separate validation activities. Use `make build-postgres-18` for a
local-only image. `make push` currently aliases image publishing, **not Git
push**. As of November 20, 2026, the maintainer reports completing `make publish-all`
for both plain and TimescaleDB variants of PostgreSQL 15–18. The final
`18.7-timescaledb` OCI index was observed with AMD64 and ARM64 manifests.
Reconfirm registry tags/digests before a new deployment; this record is not
an independent per-digest runtime test.

## Start here

Requirements: Python **3.11+**, Git, Make, and Docker with Compose v2 and Buildx.
Python tooling uses only the standard library: no pip installation or virtualenv
is required. On a Mac, start Docker Desktop before the image steps.

```bash
make check
make build-postgres-18
make test-postgres-18
```

`build-postgres-18` builds/loads a native-architecture **development** image;
it does not push to a registry or update `latest`. `test-postgres-18` creates its
own containers and volumes, runs destructive tests only there, then removes
those test resources. It does not use your application database or `.env`.

The same interface works for PostgreSQL 15, 16 and 17. `make matrix` shows exact
versions; `make help` lists the supported commands. All majors share one
multi-stage `postgres/Dockerfile`.

## Image contents and naming

The ordinary image contains PostgreSQL, wal2json compiled from pinned source
against the exact server headers, `pg_stat_statements`, `auto_explain`, and the
maintenance tools. It does **not** include or initialize TimescaleDB, create
application roles, or impose application tuning.

The startup helper is independently pinned to official `gosu 1.20`, with verified
AMD64/ARM64 downloads. Every image test checks its actual binary checksum and
user-switching behavior before running the database suite. No application-specific
behavior or additional runtime service is introduced. See [image security](docs/SECURITY.md).

Local builds use `ghcr.io/fifoa-labs/postgres:<version>-dev`. Normal publishing
uses `ghcr.io/fifoa-labs/postgres:<version>` and its major alias; PostgreSQL 18
also updates `latest`. An earlier PostgreSQL 18.7 release has an immutable
revision tag and an obsolete RC tag sharing its digest; do not delete that GHCR
package version to remove the RC tag. Optional TimescaleDB releases
use `ghcr.io/fifoa-labs/postgres:<version>-timescaledb`. There is no `-standard` suffix.
A reviewed same-version rebuild can replace the normal `:18.7` tag with a
new digest, but does not create a different image family or server version.
The direct publisher does **not** generate release receipts: capture important
image digests separately for traceability and rollback.

**TimescaleDB local builds are enabled** with pinned 2.28.5 for PostgreSQL 15 and 2.32.1 for PostgreSQL 16–18. Use `make build-timescaledb-18` and `make test-timescaledb-18` to validate locally. `make publish-timescaledb` publishes stable multiarch variants directly, without RC tags. Image-specific startup and hypertable integration checks were performed on both
architectures as reported by the maintainer; application-specific cross-image
TimescaleDB restoration remains separate. See [TimescaleDB](docs/TIMESCALEDB.md)
and the [portable migration runbook](docs/PORTABLE_MIGRATION.md).

## Registry and authentication

`versions.json` is the source of truth for the output repository. The
Makefile commands use `ghcr.io/fifoa-labs/postgres` for local development tags,
optional legacy candidates, digest inspection and stable release tags. Explicit
`IMAGE_REPOSITORY` overrides remain supported; unset an old shell override before
using the default. Official `docker.io/postgres` base images are unchanged.

Local builds do not require a GHCR login. Publishing and pulling private packages
do: authenticate to `ghcr.io` with your GitHub username, not the organization name.
See [GHCR access and first publication](docs/RELEASING.md#ghcr-access-and-first-publication)
for token permissions, package access, login and candidate verification.

Existing local image tags and running containers are not renamed automatically.
Build the desired image again before using the new development tag. This change
does not move or delete previously published images, change package visibility,
or update application deployments. The initial validation matrix predates this
registry change; it is not evidence of a successful GHCR push or pull.

## The four maintenance commands

Run these inside a container configured with your application's `POSTGRES_*`
variables and a persistent `/backups` mount:

```bash
backup
backups
restore <filename-from-backups>
remove-old-backups --keep 5
```

| Command | Contract |
| --- | --- |
| `backup` | One complete, compressed custom-format logical archive of `POSTGRES_DB`, plus a JSON manifest. Prints the completed filename. |
| `backups` | Lists completed backups for this database and filename prefix, newest first. `--json` is available. |
| `restore <filename>` | Restores managed archives or historical `huydbui/postgres` `.sql.gz` backups after format-specific preflight, exact database confirmation, and compatibility checks. |
| `remove-old-backups --keep N` | Previews removal of older managed backups. Add `--yes` to apply. Always retains at least one. |

Example in one of your projects:

```bash
docker compose exec postgres backup
docker compose exec postgres backups
docker compose exec postgres restore <filename-from-backups>
```

For explicitly approved noninteractive recovery:

```bash
docker compose exec -T postgres restore <filename> --yes --confirm-db <exact-database-name>
```

Restore is destructive. Stop application workers and connections first. The
script does not forcibly terminate sessions and does not pretend a failed restore
can automatically roll back the old database. Only restore trusted archives.

**Keep each `.dump` and its `.dump.json` together.** The manifest contains the
checksum, source version, required roles/tablespaces, and extension versions.
Incomplete files are not advertised as completed backups. Old `.sql.gz` files,
external dumps without manifests, unrelated files and directories are not managed
or deleted by this implementation.

A database dump includes its schema, data, large objects, sequences, ownership,
object grants, and database creation/settings information. It is **not** a full
cluster backup: global role definitions, passwords, physical files, replication
slots, server configuration and point-in-time recovery are outside this command's
scope. Required roles/tablespaces must already exist on the destination.

Read [Operations](docs/OPERATIONS.md) before using restore or retention on real data.

## Your application Compose contract

For PostgreSQL 18, keep your established volume layout:

```yaml
services:
  postgres:
    image: ghcr.io/fifoa-labs/postgres:<approved-tag>
    env_file:
      - ./.envs/.local/.postgres
    volumes:
      - local_postgres_data:/var/lib/postgresql
      - ./data/backups/dbs:/backups
    ports:
      - '127.0.0.1:54322:5432'
    command:
      - postgres
      - -c
      - wal_level=logical
      - -c
      - shared_preload_libraries=pg_stat_statements,auto_explain
      - -c
      - output_plugin_libraries=pgoutput,test_decoding,wal2json
      - -c
      - compute_query_id=on
      - -c
      - max_replication_slots=9
      - -c
      - max_wal_senders=9
volumes:
  local_postgres_data: {}
```

This is a template: select a release only after validation/publication. For an
exact artifact use `ghcr.io/fifoa-labs/postgres@sha256:<verified-digest>` instead
of a tag. Authenticate each pulling machine if the package is private. Connection
limits, logging, timeouts, networks, healthcheck overrides, and backup scheduling
remain application responsibilities. `pg_stat_statements` must be enabled per
database with `CREATE EXTENSION pg_stat_statements` when needed.

For PostgreSQL **15-17**, the upstream data mount is
`/var/lib/postgresql/data`; for **18**, it is `/var/lib/postgresql`. Never reuse
one major version's data volume with a different major merely by changing a tag.

**Before switching from the old combined image:** inspect every existing
database's `pg_extension`, not just whether you intentionally used TimescaleDB.
Remove `timescaledb` from the preload setting only when selecting the plain image
and after reviewing installed extension dependencies. Do not drop extensions with
`CASCADE` as a shortcut. Existing data/roles are not changed by this repository.

## Optional persistent development stack

```bash
cp .env.example .env
# Edit .env and set your local password.
make build-postgres-18
make pg-up
make pg-logs
make pg-down
```

`pg-down` does not delete volumes. Select another major with `PG_MAJOR=17`.
The tooling assigns separate development volume namespaces and backup paths by
major and variant. Tests remain separate from this stack.

## Development and release process

Before pushing a feature branch, run:

```bash
make pre-push
```

This checks branch safety, unstaged/staged/committed branch patches, the existing
fast checks and unit tests, and the example Compose configuration for PostgreSQL
15-18. It needs Git, Make, Python and Docker CLI with Compose v2, but **no running
Docker daemon or private `.env`**. `origin/main` must be available locally; run
`git fetch origin main` separately when needed. It does not fetch, stage, commit,
push, format files, build images, or run database integration tests. It is not an
automatically installed Git hook. See [Development](docs/DEVELOPMENT.md#pre-push-safeguards)
for scope, untracked-file handling and troubleshooting.

Read [AGENTS.md](AGENTS.md) first, then the [architecture](docs/ARCHITECTURE.md)
and [development standards](docs/DEVELOPMENT.md). GitHub Actions run branch-neutral
Git patch, fast-test and example Compose checks on pushes, plus a PostgreSQL 18
container test on pull requests. A manual workflow
runs PostgreSQL 15-18 on AMD64 and ARM64. No workflow publishes images.
Pull requests changing image inputs, tooling or tests additionally run that full
native matrix through `.github/workflows/image-inputs.yml`.

The preferred publishing path is `make publish-postgres-<major>` or `make publish`
after review and explicit maintainer approval. Legacy candidate/verify/promote
commands remain available but are not required. Publishing verifies the registry
manifest, not runtime behavior of each published architecture; see
[Releasing](docs/RELEASING.md) and [Validation](docs/VALIDATION.md).

**Mandatory interoperability:** the updated legacy `huydbui/postgres` image
can write the same managed format with `backup --modern`, or preserve its
historical `.sql.gz` output with `backup`. Both updated image families use
the identical versioned maintenance engine for managed archives. This FIFOA
`restore` also reads historical `.sql.gz` backups, subject to matching
PostgreSQL major, source-extension compatibility, and exact database
confirmation. See [operations](docs/OPERATIONS.md#interoperability-with-legacy-huydbuipostgres).

A plain image cannot faithfully restore TimescaleDB-dependent backups. The
[portable migration runbook](docs/PORTABLE_MIGRATION.md) distinguishes an image
that merely contains TimescaleDB from a database that has the extension
installed or actually uses hypertables/jobs. PostgreSQL 17/18 support a guarded
`backup --portable` export when an installed TimescaleDB extension is unused;
PostgreSQL 15/16 do not support that exclusion. Historical SQL containing the
extension requires its exact source version on a compatible preloaded target.

A real ~6.4 GB Atlas managed backup from `huydbui/postgres:18.7` was restored
successfully into FIFOA `18.7-timescaledb` on November 20, 2026 (no
TimescaleDB extension in the source database). This does **not** yet validate
a restored portable export into a **plain** image, or legacy hypertable data.
See [Validation](docs/VALIDATION.md).
