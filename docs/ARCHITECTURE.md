# Architecture

## Boundaries

One multi-stage Dockerfile builds the PostgreSQL 15-18 family. The `postgres`
target is the ordinary image. The `timescaledb` target extends it when a
compatible source commit is approved in `versions.json`; the November 2026
matrix enables PostgreSQL 15–18 TimescaleDB variants. A missing optional
variant fails explicitly; it never silently substitutes a different version.

The official image owns PostgreSQL installation, PGDATA, initialization, its
entrypoint and Unix-user switching. We retain those contracts. Applications own
roles, extension creation, memory/connections, logging, logical-replication policy,
network exposure, volumes and backup scheduling. No initialization SQL is installed
by this repository. Existing clusters are never altered merely because an image
contains new tooling.

## Native code

wal2json is built from an exact Git commit with headers from the exact PostgreSQL
Debian package version in the base image. Build tools stay in intermediate stages.
The runtime includes upstream `pg_stat_statements` and `auto_explain` libraries;
build-time checks require their presence. Application configuration decides whether
to preload them. wal2json is an output plugin, not an extension to create with SQL.

`versions.json` controls PostgreSQL patch versions, base-image references,
wal2json source, optional TimescaleDB source, registry namespace and CPU matrix.
Base references currently use exact patch/Bookworm tags; they can also carry a
manifest-list digest. APT dependencies are not a historical package snapshot:
these builds are traceable but are not advertised as bit-for-bit reproducible.
For reproducible deployments prefer a recorded digest; stable tags are movable.
The new simple publishing path does not create revision tags.

## Maintenance implementation

The user interface is four executables installed in `/usr/local/bin`. They point
to one small Python standard-library module. This keeps authentication, safe
filename handling, locking, metadata validation and error behavior consistent.
Python does not process database rows: `pg_dump` and `pg_restore` do the data work.
Archives are written directly to disk. Checksums use bounded 1 MiB reads.
There are no pip dependencies or runtime network services in the maintenance layer.

A successful backup consists of a custom-format archive and a JSON manifest.
The archive and manifest are prepared in a private directory on the backup
filesystem, flushed, and renamed into place. The manifest is the final completion
marker. Two separate filenames are not an atomic pair; a crash in the short gap
can leave an orphan archive, but it cannot advertise that archive as complete.

All cooperative maintenance operations take an OS file lock on that backup
directory. Different databases sharing a directory therefore serialize operations.
Consumers should normally use a separate directory for each deployment, as in the
existing application Compose pattern. Symlinks and hardlinked managed files are
rejected. The backup directory must not be inside PGDATA.

Listing reads metadata and size, not every archive's contents. Restore verifies
the checksum and decodes the entire archive before changing a database. Cleanup
verifies the backups it will retain before deleting older managed pairs. This
prioritizes reliable recovery while avoiding full reads during ordinary listing.

## Portable archive semantics

`backup --portable` only changes backup contents if the source database
has an installed, unused TimescaleDB extension. The engine checks hypertables,
custom jobs and dependencies before excluding it using PostgreSQL 17/18's
native `pg_dump --exclude-extension`; PostgreSQL 15/16 cannot exclude an
installed TimescaleDB extension through this path. The source DB is never
modified. The manifest records excluded extensions and the normal restore
preflight still enforces database identity, roles, version and supported
remaining extensions. See [Portable migration](PORTABLE_MIGRATION.md).

## Archive selection

`pg_restore --list` lists selected entries, not an unconditional dump of every
archive entry. Without `--create`, PostgreSQL omits DATABASE, DATABASE PROPERTIES,
and database comments/ACLs/security labels. Backup validation and restore planning
therefore use `pg_restore --create --list`. Exactly one DATABASE entry is required;
zero user-object entries is valid. Missing/duplicate database entries and malformed
or duplicate TOC lines stop the operation before publication or database replacement.

Restore also uses `--create --file=/dev/null` to decode the complete selected
archive, including database-level SQL. This pass has no `--dbname`, connects to no
database, and executes no SQL. The later restore phases alone connect to PostgreSQL.
For a database-only archive, database creation/properties are replayed normally;
the object replay phase is skipped rather than requiring nonexistent user tables.
Existing managed archive/manifest pairs use the same format and remain readable.

## Restore phases

1. Validate explicit database identity/confirmation and managed filename.
2. Check manifest, checksum and full archive decoding.
3. Validate server major/minor, extension versions, referenced roles and tablespaces.
4. Require a terminal confirmation or `--yes --confirm-db <exact name>`.
5. Drop the configured application database without forcing connections closed.
6. Restore database creation, ownership, ACLs and settings from its archive TOC.
7. Restore database objects and data; use Timescale pre/post hooks only when the
   source metadata actually contains that extension. No parallel restore.
8. Verify installed extension versions and refresh planner statistics with ANALYZE.

There is no transactional rollback across DROP DATABASE and CREATE DATABASE.
A failure after replacement begins leaves the target potentially partial and
returns nonzero. The source backup is never deleted by restore.

## Repository layout

```text
postgres/Dockerfile             Shared image stages
postgres/maintenance.py         Four production maintenance commands
versions.json                  Build/version matrix
Makefile                       Stable developer interface
tools/images.py                Local builds, disposable tests, direct stable publishing and legacy release gates
tools/check.py                 Repository structure/syntax validation
tools/pre_push.py              Read-only branch, Git patch and example Compose safeguards
tests/test_*.py                 Fast regression tests; fake PostgreSQL subprocesses
tests/integration.py            Real Docker/PostgreSQL end-to-end tests
compose.yaml                   Optional persistent development stack
docs/                          Operational, engineering and release contracts
.github/workflows/validate.yml  Validation only; never publishes images
```
