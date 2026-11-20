# Moving a TimescaleDB-capable database to plain PostgreSQL

This runbook covers **the same PostgreSQL major version** (for example,
18.7 to 18.7) when retiring the optional TimescaleDB image. It applies
whether the source image is \`huydbui/postgres\` or
\`ghcr.io/fifoa-labs/postgres:<version>-timescaledb\`. It does not upgrade
PostgreSQL majors, remove active TimescaleDB features, or edit a live database.

## Decide from the database catalog, not the Docker image tag

| Source database | Correct route |
| --- | --- |
| TimescaleDB library is in the image, but \`pg_extension\` has **no** \`timescaledb\` | A normal managed backup already has no TimescaleDB dependency. Restore it into a fresh plain image of the same PostgreSQL major and matching extension versions. |
| \`timescaledb\` is installed in \`pg_extension\`, but **unused**, on PostgreSQL 17/18 | Generate a **new** \`--portable\` backup; it can omit the extension after checks. Restore into a fresh plain target. |
| \`timescaledb\` is installed but unused, on PostgreSQL 15/16 | The current native portable exclusion is **unsupported**. Use a compatible TimescaleDB-enabled target or plan and test a separate controlled migration. |
| Hypertables, custom TimescaleDB jobs, or application dependencies exist | Portable export **refuses** to remove TimescaleDB. Keep a TimescaleDB-enabled destination and plan feature-specific conversion separately. |

\`--portable\` is a request to omit an **installed but unused** TimescaleDB
extension, not a request to remove libraries from the source image or delete
objects from the running database. If the extension is **not installed**, a
normal backup (or \`--portable\`) works on PostgreSQL 15–18; there is
nothing to exclude. The command's safety checks are necessary but not a
substitute for inspecting your schema and running a real restore drill.

Inspect the **selected source database** with an authorized connection:

\`\`\`sql
SELECT current_database(), current_setting('server_version'),
       extname, extversion
FROM pg_extension
ORDER BY extname;
\`\`\`

If you plan a direct container-image switch **reusing an existing data
volume**, inspect \`pg_extension\` in **every database in the cluster**, not
just the application's primary database. Check the actual startup command,
\`shared_preload_libraries\`, and any \`timescaledb\` settings. A plain image
**does not contain** the TimescaleDB shared library: leaving
\`timescaledb\` in its preload list can prevent PostgreSQL from starting.
Do not automatically execute \`DROP EXTENSION ... CASCADE\`, which can remove
user objects. Using a **fresh target volume** is the recommended way to
validate migration; merely changing an image tag is not an extension migration.

## 1. Make a separate recovery backup before the portable export

Keep the original production database, its existing backup history, and
off-host copies intact. Stop relevant DDL/extension upgrades while exporting.

- **FIFOA TimescaleDB source (15–18):**
  \`docker exec SOURCE_CONTAINER backup\` creates a full \`.dump\` and
  \`.dump.json\` pair.
- **Updated legacy \`huydbui/postgres\` source:**
  \`docker exec SOURCE_CONTAINER backup --modern\` creates a full managed
  \`.dump\` and \`.dump.json\` pair. Its default \`backup\` instead creates
  historical \`.sql.gz\`.

This full backup is the fallback if portable migration is unsupported or fails.

## 2. Create the portable export

Choose the command for the **source image**:

| Source image | Command | Output |
| --- | --- | --- |
| FIFOA, PostgreSQL 17/18 with unused installed extension | \`docker exec SOURCE_CONTAINER backup --portable\` | Managed \`.dump\` and \`.dump.json\` |
| Updated legacy, PostgreSQL 17/18 with unused installed extension | \`docker exec SOURCE_CONTAINER backup --modern --portable\` | Managed \`.dump\` and \`.dump.json\` |
| Updated legacy historical CLI | \`docker exec SOURCE_CONTAINER backup --portable\` | Legacy \`.sql.gz\`, **not** a managed archive |
| Either image, PostgreSQL 15/16 where the extension is absent | Normal backup works; \`--portable\` does not need to exclude an extension | Respective image's normal format |
| Either image, PostgreSQL 15/16 where the extension is installed | **Do not use the native portable route** | The command refuses |

For supported installed-but-unused sources, the engine checks the TimescaleDB
catalog for hypertables, application dependencies on extension objects, and
custom background jobs. A nonzero/failed check aborts the export. PostgreSQL
17/18 then use \`pg_dump --exclude-extension=timescaledb\`. No schema or
extension is modified on the source.

With a managed export, inspect **both files**. A portable exclusion is recorded
in the manifest, for example:

\`\`\`json
{
  "extensions": {"plpgsql": "1.0"},
  "excluded_extensions": {"timescaledb": "2.32.1"}
}
\`\`\`

This is an abbreviated example, not a complete manifest. If TimescaleDB was
never installed in that source database, \`excluded_extensions\` is empty.

**Do not** edit the manifest or run a manual exclusion against an existing
full backup. Produce a fresh archive from the live compatible source.

## 3. Test a restore on an isolated plain image

1. Create a **new disposable PostgreSQL data volume**, not an application or
   production volume. Use the same major version and a target patch at least
   as new as the source. Use, for example,
   \`ghcr.io/fifoa-labs/postgres:18.7\` for a PostgreSQL 18.7 source.
2. Configure the target's \`POSTGRES_DB\` to **exactly** match the source
   database name. Provision the required roles, ownership privileges,
   tablespaces and compatible non-Timescale extensions beforehand. A managed
   archive carries referenced role names, **not** global role definitions.
3. Configure the plain image's
   \`shared_preload_libraries=pg_stat_statements,auto_explain\` or whatever
   *available* libraries the application actually needs — **never**
   \`timescaledb\`. Check Compose \`command\` overrides; they replace CMD.
4. Place the archive **and its matching \`.dump.json\`** in a **writable**
   \`/backups\` mount visible inside the target container. The maintenance
   tool writes a lock file and temporary restore files there; a read-only
   mount is not sufficient. Restrict access to sensitive backups.
5. Keep target application clients stopped. Restore deliberately:

   \`\`\`bash
   docker exec PLAIN_TEST_CONTAINER restore \
     --yes --confirm-db YOUR_DATABASE \
     YOUR_BACKUP_FILENAME.dump
   \`\`\`

   For historical legacy \`.sql.gz\`, supply that filename instead. The
   operation **replaces** the named database after preflight; use it only on
   the disposable target.
6. Confirm \`Restore completed successfully.\`, then check table counts,
   representative rows, sequences, grants, large objects, installed
   extensions, and the application in the isolated environment. The restored
   database should not have \`timescaledb\` in \`pg_extension\`.
7. Record the archive checksum and restore outcome. Only after this drill
   succeeds should you plan a separate live cutover and rollback.

A managed restore preflights the archive checksum, database identity, role and
tablespace requirements, PostgreSQL major/minor ordering, and required
extension versions **before** dropping the target database. A failure **after**
replacement starts can leave it partial; keep clients stopped and retry a
complete restore.

## 4. What has and has not been validated

On November 20, 2026, a real ~6.4 GB Atlas production backup created by
\`huydbui/postgres:18.7\` with \`backup --modern\` was SHA-256-verified and
successfully restored on a Mac development database running
\`ghcr.io/fifoa-labs/postgres:18.7-timescaledb\`. The restored database
reported PostgreSQL 18.7 and the expected
\`pg_stat_statements\`/\`pg_trgm\`/\`plpgsql\` extensions. Atlas did **not**
have the TimescaleDB extension installed in the backed-up database.

That is strong evidence for the **legacy managed archive → FIFOA
TimescaleDB-enabled image** path. It is **not yet** a completed real-data test
of a portable export with TimescaleDB installed, nor of that archive restored
into a **plain** FIFOA image. Those cases still need a disposable test.

The FIFOA TimescaleDB container integration suite creates a real hypertable,
inserts rows and verifies a same-image managed backup/restore round trip; it
does not establish legacy-to-FIFOA migration of TimescaleDB hypertables or
every TimescaleDB background-job scenario.

## Related documentation

- [Operations](OPERATIONS.md) — archive and restore contracts
- [TimescaleDB](TIMESCALEDB.md) — extension installation, preload and restore hooks
- [Releasing](RELEASING.md) — tag publication is separate from deployment
- [Legacy image README](https://github.com/huydbui/postgres/blob/main/README.md) —
  legacy \`.sql.gz\` and \`--modern\` interfaces
