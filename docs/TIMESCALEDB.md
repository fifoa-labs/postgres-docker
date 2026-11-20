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
These are enabled for **local candidate builds**, not yet approved for release.
Use `make build-timescaledb-18` and `make test-timescaledb-18` (or
15/16/17) to build and exercise disposable images. No image is published
by these commands. Test both ARM64 and AMD64.

A legacy `huydbui/postgres` database may have the extension installed
automatically, but this image deliberately does **not** auto-create it.
Existing data volumes preserve their extension catalog. New database
initialization must explicitly create the extension if needed.

Release blockers: verify installed version and preload, a real hypertable
and background job, complete managed archive restore in both directions
against `huydbui/postgres`, role/sequence/extension integrity, and safe
same-major volume startup. The current generic cross-image drill exercises
plain targets, not TimescaleDB-to-TimescaleDB restoration. Do not interpret
its success as proof of full extension-bearing compatibility.

## Enabling a combination

After upstream compatibility is verified, a reviewed matrix entry has this shape:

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
hypertable backup/restore. The source-build target and hook regression tests are
implemented, but do not establish that an unavailable upstream combination works.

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
for fixing the failure. This path needs real Timescale integration tests once a
compatible release exists; mocked hook tests alone are not sufficient.

## Sources

- Release warning: https://github.com/timescale/timescaledb/releases/tag/2.32.0
- Supported versions: https://www.tigerdata.com/docs/get-started/timescaledb-supported-platforms
- Logical backup requirements: https://www.tigerdata.com/docs/deploy/self-hosted/backup-and-restore/logical-backup
