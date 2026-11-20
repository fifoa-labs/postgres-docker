# Optional TimescaleDB images

TimescaleDB is not installed in the ordinary PostgreSQL image. It is an optional
image target, not another database service. Plain tags remain plain; the optional
tag suffix is `-timescaledb`. Neither variant creates the extension automatically.

## Pinned compatibility matrix — November 20, 2026

TimescaleDB 2.32.1 is officially released and compatible with PostgreSQL
16.16, 17.12 and 18.7. PostgreSQL 15.20 uses the separate supported 2.28.5
series, as already validated in the legacy image family.

| PostgreSQL | TimescaleDB | Local development image |
| --- | --- | --- |
| 15.20 | 2.28.5 | `ghcr.io/fifoa-labs/postgres:15.20-timescaledb-dev` |
| 16.16 | 2.32.1 | `ghcr.io/fifoa-labs/postgres:16.16-timescaledb-dev` |
| 17.12 | 2.32.1 | `ghcr.io/fifoa-labs/postgres:17.12-timescaledb-dev` |
| 18.7 | 2.32.1 | `ghcr.io/fifoa-labs/postgres:18.7-timescaledb-dev` |

Each entry in `versions.json` pins an exact upstream Git release commit.
All four variants are enabled for local builds and direct stable publication.
The maintainer reported successful ARM64/AMD64 local image integration runs
and a `make publish-all` release on November 20, 2026. Use
`make build-timescaledb-18` and `make test-timescaledb-18` (or 15/16/17)
to build and exercise disposable images without publication. Use
`make publish-timescaledb` or `make publish-all` only when intentionally
publishing stable multiarch tags; no RC tags are required.

A legacy `huydbui/postgres` database may have the extension installed
automatically, but this image deliberately does **not** auto-create it.
Existing data volumes preserve their extension catalog. New database
initialization must explicitly create the extension if needed.

The disposable FIFOA TimescaleDB integration suite **does** create an actual
hypertable, insert rows, and verify a managed backup/restore round trip and
volume recreation. It does **not** exercise custom TimescaleDB background jobs
or prove that TimescaleDB-bearing **legacy** backups restore into FIFOA.
Check installed extension versions, preload settings, and real application
data separately. The generic cross-image drill tests the plain-image path,
not TimescaleDB-to-TimescaleDB restoration.

## Updating a version in the future

For future upstream releases, verify support and review the matrix entry:

```json
{
  "version": "verified TimescaleDB release",
  "commit": "the exact reviewed 40-character source commit",
  "compatibility_source": "official release note or support statement"
}
```

These are explanatory placeholders, not a valid build configuration. Set real
values for each supported PostgreSQL major individually. Compile with matching
PostgreSQL headers, inspect third-party license notices and dependencies, then
validate both architectures, startup, supported upgrade paths and actual
hypertable backup/restore. Do not replace these validated 2026 pins with a new upstream release until
its compatibility and both architectures have been tested.

## Runtime configuration

The optional image's default CMD preloads TimescaleDB. Docker Compose `command`
REPLACES that CMD, it does not append. Applications supplying their own command
must explicitly retain TimescaleDB alongside other requested libraries:

```yaml
command:
  - postgres
  - -c
  - shared_preload_libraries=timescaledb,pg_stat_statements,auto_explain
```

Then enable the extension deliberately in the database that needs it:

```sql
CREATE EXTENSION timescaledb;
```

Installation is not the same as extension creation, and replacing an image is not
the same as `ALTER EXTENSION ... UPDATE`. Never change an existing database's
extension catalog at container startup. Application/deployment migration owns that.

## Backup and restore

A full dump includes Timescale internal catalogs/chunks; no schemas are excluded.
Metadata captures the installed version. Restore requires the same extension
version to be available, installs that version in the recreated database and runs
`timescaledb_pre_restore()` before replay and `timescaledb_post_restore()` only
after successful replay. PostgreSQL `pg_restore --jobs` is not used.

A failed restore can leave the database incomplete and in restoring mode. Keep
clients stopped and rerun a complete recovery; do not re-enable jobs as a substitute
for fixing the failure. FIFOA's existing image suite verifies a real hypertable round trip. Preserve
that evidence boundary: custom background jobs and cross-image restores of
legacy hypertable data remain unverified.

## Portable migration

When the source image contains TimescaleDB but the database does not use the
extension, see the [TimescaleDB-to-plain migration runbook](PORTABLE_MIGRATION.md).
It explains same-major restore, `backup --portable` on PostgreSQL 17/18, the
PostgreSQL 15/16 limitation, and why removing TimescaleDB from a plain image's
`shared_preload_libraries` is mandatory.

## Sources

- [TimescaleDB 2.32.1 release](https://github.com/timescale/timescaledb/releases/tag/2.32.1)
- Release warning: https://github.com/timescale/timescaledb/releases/tag/2.32.0
- Supported versions: https://www.tigerdata.com/docs/get-started/timescaledb-supported-platforms
- Logical backup requirements: https://www.tigerdata.com/docs/deploy/self-hosted/backup-and-restore/logical-backup
