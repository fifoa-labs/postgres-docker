# Backup, restore and retention

Image publication (`make publish` or `make publish-postgres-<major>`) only
updates GHCR tags; it never restarts services, changes databases, modifies
volumes, runs restore, or removes backups. Deployments and recovery remain
separate, explicitly controlled operations.

## Connection and storage configuration

| Variable | Meaning / default |
| --- | --- |
| `POSTGRES_DB` | Required exact database name; also scopes listing and cleanup. |
| `POSTGRES_USER` | Administrative/backup login; falls back to `PGUSER`. |
| `POSTGRES_PASSWORD` | Password, when password authentication is used. |
| `POSTGRES_PASSWORD_FILE` | Alternative secret-file input; do not also set the password. |
| `POSTGRES_HOST` | Falls back to `PGHOST`, then `127.0.0.1`. A Unix socket directory is supported. |
| `POSTGRES_PORT` | Falls back to `PGPORT`, then `5432`. |
| `POSTGRES_MAINTENANCE_DB` | Existing administrative connection database for restore; default `postgres`. |
| `BACKUP_DIR` | Absolute directory outside PGDATA; default `/backups`. |
| `BACKUP_FILE_PREFIX` | Default `backup`; safe filename characters only. |
| `BACKUP_COMPRESSION` | Custom-archive compression level 0-9; default 6. |
| `BACKUP_KEEP_COUNT` | Default retained count for cleanup; default 5, minimum 1. |

Standard libpq settings such as `PGPASSFILE`, `PGSSLMODE`, `PGSSLROOTCERT` and
`PGCONNECT_TIMEOUT` remain available. Passwords are not put in argv or manifests.
The username `postgres` is not treated as a security boundary: any configured role
can be a superuser. The official image initializes `POSTGRES_USER` as a superuser;
application login roles should be created and restricted separately.

Persist `/backups` independently from the data volume. With a host bind mount,
its permissions must permit the Unix user running the maintenance command to write.
The scripts do not recursively chown/chmod your mounted data. Completed files have
mode 0600. Run later maintenance as a user that can read those files. Validate
locking/fsync semantics before using a network filesystem.

## Backup

```bash
docker compose exec postgres backup
docker compose exec postgres backups
docker compose exec -T postgres backups --json
```

`backup` takes a consistent logical dump of the entire selected database, without
filtering schemas, tables, ownership or grants. It uses `pg_dump --format=custom`
and preserves stderr warnings. It is not table-by-table export or a data-only dump.
An explicit `backup --portable` mode is available for PostgreSQL 17/18 sources where TimescaleDB is installed but unused; parallel mode is not included.

Names include the configured prefix, a readable database slug with an identity
hash, UTC time with microseconds, and a random identifier. Multiple backups in one
second do not overwrite one another. One completed backup looks like:

```text
backup_<database>-<identity>_<UTC-timestamp>_<identifier>.dump
backup_<database>-<identity>_<UTC-timestamp>_<identifier>.dump.json
```

The JSON file records source versions, required roles/tablespaces, extensions,
size and SHA-256; it contains no credentials. Keep it with the archive when
copying backups off-host. Stop extension upgrades and relevant DDL during backup;
a detected change in roles/extensions/version causes the operation to fail.

A dump does NOT include cluster-global role definitions/passwords, tablespace
filesystem setup, configuration files, replication slots, or continuous WAL history.
Provision roles/tablespaces separately. This toolkit is not a replacement for
physical backups, point-in-time recovery, offsite storage or restore drills where
those are required. A successful dump is not proof that an untested application
recovery will succeed.

## Restore

Stop the application's web processes, workers and other database clients first.
Choose a filename from `backups`, not a path or wildcard. The target remains the
exact `POSTGRES_DB` configured in that container.

```bash
docker compose exec postgres restore <filename>
```

The prompt requires the database name, not a generic `yes`. For a deliberately
approved noninteractive operation:

```bash
docker compose exec -T postgres restore <filename> --yes --confirm-db <database-name>
```

Before DROP DATABASE, the command checks the backup identity, manifest, size,
SHA-256, complete archive readability, target version, required roles/tablespaces,
and extension availability. It refuses system/maintenance databases, cross-database
substitution, downgrades, cross-major migrations, path traversal and symlinks.
It does not forcibly terminate active connections. A failed drop stops the process.

The restore retains original ownership/grants. Missing roles are not invented;
insufficient privileges are not hidden. For non-Timescale extensions the target's
default version must match the source version. Explicit extension migrations are
outside this restore operation. Source and target should use matching tested
image versions, with the target on the same or a newer patch in the same major.

Only managed custom archives with their manifests are accepted. Arbitrary dumps
and `.sql.gz` files are outside this fresh toolkit's contract. Existing files are
left untouched; use the original tooling in an isolated recovery environment when
recovering an older backup format.

**Only restore trusted backups.** SHA-256 detects accidental damage; it is not a
signature and does not prevent an attacker who can replace both files. PostgreSQL
archives can contain executable SQL. Filesystem write access is a trust boundary.

If restore fails after replacement begins, the target can be incomplete. Keep
applications stopped, retain the backup and the error output, correct the cause,
and rerun the complete restore. No success message is printed on failure. For
TimescaleDB, a failure may deliberately leave restoring mode enabled; do not turn
background jobs back on and assume recovery is complete.

## Inspecting an archive without restoring it

Run inside the container, using an exact filename returned by `backups`:

```bash
pg_restore --create --list /backups/<filename>.dump
```

Here `--create` selects the database-level entries in the listing; `--list` does
not create, drop, or connect to a database. Without `--create`, those entries are
hidden. A fresh database may therefore show no selected entries in an ordinary
`pg_restore --list` output even though its archive includes database creation.
That output alone does not establish corruption or a missing DATABASE entry.

Empty databases are supported, including databases that contain only comments,
permissions and per-database settings. The archive must still contain exactly one
DATABASE entry. Restore does not require user tables or bypass other preflight
checks. Backup validates the create-aware TOC before marking an archive complete.
The archive/manifest format has not changed; already-created managed backups do
not need conversion or deletion for this correction.

## Retention

```bash
remove-old-backups --keep 7        # Preview only
remove-old-backups --keep 7 --yes  # Apply the displayed class of operation
```

Only completed backup/manifest pairs for the current database AND prefix are
eligible. Other databases, raw files, folders, incomplete writes and external
backup formats are never recursively deleted. The newest retained archives are
checksum-verified before anything is removed. A damaged retained backup blocks
cleanup instead of sacrificing the older recovery history. A malformed matching
manifest also stops the operation for inspection.

There is no automatic retention after `backup`. Schedule it separately and keep
an independent off-host copy. Retention by count is not a recovery-point policy.

## Source documentation

- PostgreSQL: https://www.postgresql.org/docs/18/app-pgdump.html
- PostgreSQL: https://www.postgresql.org/docs/18/app-pgrestore.html
- PostgreSQL: https://www.postgresql.org/docs/18/backup.html
- Timescale logical backup: https://www.tigerdata.com/docs/deploy/self-hosted/backup-and-restore/logical-backup


## Interoperability with legacy huydbui/postgres

The default `backup` continues to produce a **complete** managed `.dump` and
`.dump.json` manifest, preserving installed extensions. The `restore` command
additionally accepts legacy `pg_dump` `.sql.gz` files from the **same PostgreSQL
major version**, provided the target minor version is not older. Legacy plain SQL
lacks a managed integrity manifest and database-level properties; keep source
backups intact and test on an isolated target.

To migrate a database where TimescaleDB was automatically installed but unused,
run `backup --portable` on the updated legacy image (PostgreSQL 17/18), copy
the resulting `.sql.gz` to Fifoa's `/backups`, and test restoring it there:

```bash
backup --portable
restore backup_YYYY_MM_DDTHH_MM_SS.sql.gz --yes --confirm-db my_database
```

Fifoa's `backup --portable` also supports PostgreSQL 17/18 sources with installed
TimescaleDB. It uses `pg_dump --exclude-extension=timescaledb` after checking
for hypertables, custom TimescaleDB jobs, and dependencies on extension objects.
It never alters the source database. The managed `.dump.json` manifest records
`excluded_extensions` independently from extensions required by restoration.

This is **not** an automatic conversion guarantee. Verify the resulting export
on a disposable plain Fifoa instance and compare application schema, rows,
sequences, large objects, ownership and grants. PostgreSQL 15 and 16 lack native
`pg_dump --exclude-extension`; a portable export with installed TimescaleDB is
refused. Use an extension-aware target or plan a separate controlled migration.

Historic `.sql.gz` files containing TimescaleDB and managed `.dump` archives
whose manifest lists TimescaleDB still require a compatible TimescaleDB image.
Restore never silently removes the extension from existing backup files.
Both restore paths perform preflight checks before database replacement, but
once replacement begins a SQL or permission error can leave a partial target.
Stop applications, preserve independent backups, and validate a complete
restore off-production before changing a live database.
