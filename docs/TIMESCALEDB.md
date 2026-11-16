# Optional TimescaleDB images

TimescaleDB is not installed in the ordinary PostgreSQL image. It is an optional
image target, not another database service. Plain tags remain plain; the optional
tag suffix is `-timescaledb`. Neither variant creates the extension automatically.

## Current compatibility gate — checked November 15, 2026

The published TimescaleDB 2.32.0 release notes limit compatibility to PostgreSQL
18.6, 17.11 and 16.15 and instruct users to install TimescaleDB 2.32.1 before
advancing beyond those PostgreSQL patches. A published compatible 2.32.1 release
was not verified when this matrix was prepared. PostgreSQL 15 requires separate
support validation; do not assume the newest TimescaleDB series supports it.

For that reason every `timescaledb` entry in `versions.json` is null. Its build,
test and release commands fail with the reason before invoking Docker.
The simple `make publish` command publishes only plain PostgreSQL targets; it
never attempts to bypass this TimescaleDB compatibility gate. The plain
PostgreSQL builds remain independent. No source commit or package version has
been invented to make this gate look complete.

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
