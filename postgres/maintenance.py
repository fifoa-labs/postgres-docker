#!/usr/bin/env python3
"""Small, dependency-free PostgreSQL maintenance commands. No shell evaluation."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from typing import Iterator


class MaintenanceError(Exception):
    """An expected failure which must never be reported as success."""


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def integer(value: str, name: str, minimum: int, maximum: int) -> int:
    if not re.fullmatch(r"[0-9]+", value):
        raise MaintenanceError(f"{name} must be an integer between {minimum} and {maximum}.")
    result = int(value)
    if not minimum <= result <= maximum:
        raise MaintenanceError(f"{name} must be between {minimum} and {maximum}.")
    return result


def sql_literal(value: str) -> str:
    return "E'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def db_connection(value: str) -> str:
    # Always construct a libpq key/value string: '=' in a DB name is not a DSN.
    return "dbname='" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def run(arguments: list[str], env: dict[str, str], sql: str | None = None) -> str:
    try:
        result = subprocess.run(arguments, input=sql, text=True, stdout=subprocess.PIPE,
                                env=env, check=True)
    except FileNotFoundError as exc:
        raise MaintenanceError(f"Required PostgreSQL command not found: {arguments[0]}") from exc
    except subprocess.CalledProcessError as exc:
        raise MaintenanceError(f"{arguments[0]} failed (exit {exc.returncode}); operation NOT completed.") from exc
    return result.stdout


@dataclass(frozen=True)
class Config:
    database: str
    directory: Path
    prefix: str
    env: dict[str, str]

    @classmethod
    def load(cls) -> Config:
        env = dict(os.environ)
        database = env.get("POSTGRES_DB", "")
        if not database or len(database.encode()) > 63 or any(ord(c) < 32 for c in database):
            raise MaintenanceError("POSTGRES_DB must be a nonempty database name (at most 63 UTF-8 bytes; no control characters).")
        prefix = env.get("BACKUP_FILE_PREFIX", "backup")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}", prefix):
            raise MaintenanceError("BACKUP_FILE_PREFIX must be 1-48 letters, digits, dots, underscores or hyphens; start with a letter/digit.")
        path = Path(env.get("BACKUP_DIR", "/backups"))
        if not path.is_absolute() or path.is_symlink():
            raise MaintenanceError("BACKUP_DIR must be an absolute, non-symlink directory.")
        path = path.resolve()
        if path == Path("/"):
            raise MaintenanceError("BACKUP_DIR must not be the filesystem root.")
        if env.get("PGDATA"):
            data = Path(env["PGDATA"]).resolve()
            if path == data or data in path.parents:
                raise MaintenanceError("BACKUP_DIR must be outside PGDATA.")
        return cls(database, path, prefix, env)

    def connection_env(self) -> dict[str, str]:
        env = dict(self.env)
        user = env.get("POSTGRES_USER") or env.get("PGUSER")
        if not user:
            raise MaintenanceError("Set POSTGRES_USER (or PGUSER) for database access.")
        env["PGUSER"] = user
        env["PGHOST"] = env.get("POSTGRES_HOST") or env.get("PGHOST") or "127.0.0.1"
        env["PGPORT"] = env.get("POSTGRES_PORT") or env.get("PGPORT") or "5432"
        integer(env["PGPORT"], "PostgreSQL port", 1, 65535)
        env.setdefault("PGCONNECT_TIMEOUT", "10")
        password, password_file = env.get("POSTGRES_PASSWORD"), env.get("POSTGRES_PASSWORD_FILE")
        if password and password_file:
            raise MaintenanceError("Use POSTGRES_PASSWORD or POSTGRES_PASSWORD_FILE, not both.")
        if password_file:
            password = Path(password_file).read_text().rstrip("\n")
        if password is not None:
            env["PGPASSWORD"] = password
        # Otherwise libpq's PGPASSFILE/.pgpass/PGPASSWORD or socket auth is supported.
        return env

    @property
    def stem(self) -> str:
        return scope_stem(self.database, self.prefix)


def scope_stem(database: str, prefix: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", database)[:24] or "database"
    identity = hashlib.sha256(database.encode()).hexdigest()[:12]
    return f"{prefix}_{slug}-{identity}_"


def regular(path: Path) -> os.stat_result:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise MaintenanceError(f"Not a regular, non-linked file: {path.name}")
    return info


@contextlib.contextmanager
def lock(directory: Path, create: bool = False) -> Iterator[None]:
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not directory.is_dir():
        raise MaintenanceError(f"Backup directory does not exist: {directory}")
    # Do not unlink this file: all processes must lock the same inode.
    descriptor = os.open(directory / ".postgres-tools.lock",
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode) or os.fstat(handle.fileno()).st_nlink != 1:
            raise MaintenanceError("Unsafe maintenance lock file.")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise MaintenanceError("Another maintenance operation is using this backup directory.") from exc
        yield


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def sync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


SOURCE_SQL = """
SELECT json_build_object(
 'database', current_database(),
 'server_version_num', current_setting('server_version_num')::int,
 'extensions', (SELECT COALESCE(json_object_agg(extname, extversion), '{}'::json) FROM pg_extension),
 'roles', (SELECT COALESCE(json_agg(rolname ORDER BY rolname), '[]'::json) FROM pg_roles WHERE oid IN (
   SELECT refobjid FROM pg_shdepend WHERE dbid = (SELECT oid FROM pg_database WHERE datname=current_database())
     AND refclassid = 'pg_authid'::regclass
   UNION SELECT datdba FROM pg_database WHERE datname=current_database())),
 'tablespaces', (SELECT COALESCE(json_agg(spcname ORDER BY spcname), '[]'::json) FROM pg_tablespace WHERE oid IN (
   SELECT reltablespace FROM pg_class WHERE reltablespace <> 0
   UNION SELECT dattablespace FROM pg_database WHERE datname=current_database()))
);
"""
TARGET_SQL = """
SELECT json_build_object(
 'server_version_num', current_setting('server_version_num')::int,
 'can_create', (SELECT rolsuper OR rolcreatedb FROM pg_roles WHERE rolname=current_user),
 'preload', current_setting('shared_preload_libraries'),
 'roles', (SELECT json_agg(rolname) FROM pg_roles),
 'tablespaces', (SELECT json_agg(spcname) FROM pg_tablespace),
 'extensions', (SELECT COALESCE(json_object_agg(name, default_version), '{}'::json) FROM pg_available_extensions),
 'extension_versions', (SELECT COALESCE(json_agg(name || '=' || version), '[]'::json) FROM pg_available_extension_versions)
);
"""


# Portable backup is opt-in. It never modifies the source database.
PORTABLE_TIMESCALE_SQL = """
WITH extension AS (SELECT oid FROM pg_extension WHERE extname='timescaledb'),
 members AS (
   SELECT d.classid, d.objid FROM pg_depend d, extension e
   WHERE d.refclassid='pg_extension'::regclass AND d.refobjid=e.oid AND d.deptype='e'
 ),
 external_deps AS (
   SELECT 1 FROM pg_depend d JOIN members m
     ON d.refclassid=m.classid AND d.refobjid=m.objid
   WHERE d.deptype='n' AND NOT EXISTS (
     SELECT 1 FROM pg_depend owned, extension e
     WHERE owned.classid=d.classid AND owned.objid=d.objid
       AND owned.refclassid='pg_extension'::regclass AND owned.refobjid=e.oid
       AND owned.deptype='e'
   )
 )
SELECT json_build_object(
 'hypertables', (SELECT count(*) FROM _timescaledb_catalog.hypertable),
 'custom_jobs', (SELECT count(*) FROM timescaledb_information.jobs
                 WHERE proc_schema NOT IN ('_timescaledb_functions', '_timescaledb_internal')),
 'external_dependencies', (SELECT count(*) FROM external_deps)
);
"""


def portable_extensions(config: Config, env: dict[str, str], info: dict, portable: bool) -> tuple[dict, dict]:
    """Return exported and explicitly omitted extension versions."""
    installed = dict(info["extensions"])
    if not portable or "timescaledb" not in installed:
        return installed, {}
    if info["server_version_num"] // 10000 < 17:
        raise MaintenanceError("Portable TimescaleDB export requires PostgreSQL 17+ pg_dump --exclude-extension; "
                               "use an extension-aware target for PostgreSQL 15/16.")
    usage = json.loads(query(config.database, env, PORTABLE_TIMESCALE_SQL))
    if usage["hypertables"] or usage["external_dependencies"] or usage["custom_jobs"]:
        raise MaintenanceError("TimescaleDB is in use (hypertables, custom jobs, or dependent objects); "
                               "portable export refused. Keep an extension-aware backup.")
    log("PORTABLE EXPORT: omitting unused TimescaleDB from this backup only; source database is unchanged.")
    omitted = {"timescaledb": installed.pop("timescaledb")}
    return installed, omitted


def query(database: str, env: dict[str, str], sql: str) -> str:
    return run(["psql", "-X", "--no-password", "-qAt", "--set=ON_ERROR_STOP=1",
                "--dbname=" + db_connection(database)], env, sql).strip()


def source_info(config: Config, env: dict[str, str]) -> dict:
    result = json.loads(query(config.database, env, SOURCE_SQL))
    if result["database"] != config.database:
        raise MaintenanceError("Connected database does not match POSTGRES_DB.")
    return result


def backup(config: Config, portable: bool = False) -> None:
    env = config.connection_env()
    compression = integer(config.env.get("BACKUP_COMPRESSION", "6"), "BACKUP_COMPRESSION", 0, 9)
    with lock(config.directory, create=True):
        info = source_info(config, env)
        exported, omitted = portable_extensions(config, env, info, portable)
        dump_version = run(["pg_dump", "--version"], env).strip()
        match = re.search(r"\b(\d+)\.\d+", dump_version)
        if not match or int(match[1]) != info["server_version_num"] // 10000:
            raise MaintenanceError("pg_dump and the server must use the same PostgreSQL major version.")
        timestamp = dt.datetime.now(dt.timezone.utc)
        name = f"{config.stem}{timestamp:%Y%m%dT%H%M%S.%fZ}_{uuid.uuid4().hex[:12]}.dump"
        final = config.directory / name
        manifest = config.directory / (name + ".json")
        log(f"Backing up the complete database {config.database!r} to {name} ...")
        try:
            with tempfile.TemporaryDirectory(prefix=".backup-", dir=config.directory) as temporary:
                archive = Path(temporary) / "archive.dump"
                arguments = ["pg_dump", "--no-password", "--format=custom", "--create", f"--compress={compression}"]
                if omitted:
                    arguments.append("--exclude-extension=timescaledb")
                arguments += ["--dbname=" + db_connection(config.database), "--file=" + str(archive)]
                run(arguments, env)
                archive.chmod(0o600)
                if not archive.stat().st_size:
                    raise MaintenanceError("pg_dump produced an empty archive.")
                # --list is filtered by restore options. Include the DATABASE
                # entry/properties and validate them before publishing a manifest.
                split_toc(run(["pg_restore", "--create", "--list", str(archive)], env))
                if source_info(config, env) != info:
                    raise MaintenanceError("Database roles/extensions/version changed during backup; retry without concurrent DDL.")
                metadata = dict(info, extensions=exported, excluded_extensions=omitted,
                                schema=1, archive=name, prefix=config.prefix,
                                created_at=timestamp.isoformat(), pg_dump_version=dump_version,
                                bytes=archive.stat().st_size, sha256=digest(archive))
                pending = Path(temporary) / "manifest.json"
                pending.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
                pending.chmod(0o600)
                sync_file(archive)
                sync_file(pending)
                # Publishing the manifest LAST marks a backup as complete.
                archive.rename(final)
                pending.rename(manifest)
                sync_directory(config.directory)
        except BaseException:
            if not manifest.exists():
                final.unlink(missing_ok=True)
            raise
        log("Backup completed. Keep the .dump and its .dump.json manifest together.")
        print(name)


def load_backup(directory: Path, name: str) -> tuple[Path, dict]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.dump", name):
        raise MaintenanceError("Supply a backup filename, not a path; only managed .dump backups are accepted.")
    archive, manifest = directory / name, directory / (name + ".json")
    info = regular(archive)
    if regular(manifest).st_size > 1024 * 1024:
        raise MaintenanceError("Backup manifest exceeds the size limit.")
    try:
        metadata = json.loads(manifest.read_text())
        if not isinstance(metadata, dict) or metadata.get("schema") != 1 or metadata.get("archive") != name:
            raise ValueError("unrecognized manifest schema or filename")
        for key in ("database", "prefix", "created_at", "pg_dump_version", "sha256"):
            if not isinstance(metadata[key], str) or not metadata[key]:
                raise ValueError(f"invalid {key}")
        if not re.fullmatch(r"[0-9a-f]{64}", metadata["sha256"]):
            raise ValueError("invalid SHA-256")
        expected = re.escape(scope_stem(metadata["database"], metadata["prefix"]))
        if not re.fullmatch(expected + r"\d{8}T\d{6}\.\d{6}Z_[0-9a-f]{12}\.dump", name):
            raise ValueError("filename does not match backup identity")
        if type(metadata["bytes"]) is not int or metadata["bytes"] <= 0 or metadata["bytes"] != info.st_size:
            raise ValueError("archive size does not match manifest")
        if type(metadata["server_version_num"]) is not int or metadata["server_version_num"] < 150000:
            raise ValueError("invalid PostgreSQL version")
        for key in ("roles", "tablespaces"):
            if not isinstance(metadata[key], list) or not all(isinstance(v, str) and v for v in metadata[key]):
                raise ValueError(f"invalid {key}")
        if not isinstance(metadata["extensions"], dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in metadata["extensions"].items()):
            raise ValueError("invalid extensions")
        excluded = metadata.get("excluded_extensions", {})
        if not isinstance(excluded, dict) or any(
                k != "timescaledb" or not isinstance(v, str) or not v or k in metadata["extensions"]
                for k, v in excluded.items()):
            raise ValueError("invalid excluded extensions")
        if dt.datetime.fromisoformat(metadata["created_at"]).tzinfo is None:
            raise ValueError("missing timestamp timezone")
    except (ValueError, TypeError, KeyError) as exc:
        raise MaintenanceError(f"Invalid backup manifest {manifest.name}: {exc}") from exc
    return archive, metadata


def records(config: Config) -> list[tuple[Path, dict]]:
    results = []
    for manifest in sorted(config.directory.glob(config.stem + "*.dump.json")):
        archive, metadata = load_backup(config.directory, manifest.name[:-5])
        if metadata["database"] != config.database or metadata["prefix"] != config.prefix:
            raise MaintenanceError("Backup scope mismatch; refusing to continue.")
        results.append((archive, metadata))
    return sorted(results, key=lambda item: item[1]["created_at"], reverse=True)


def backups(config: Config, as_json: bool = False) -> None:
    if not config.directory.exists():
        print("[]" if as_json else "No completed backups.")
        return
    with lock(config.directory):
        found = records(config)
        if as_json:
            print(json.dumps([metadata for _, metadata in found], indent=2))
        elif not found:
            print("No completed backups.")
        else:
            print(f"{'CREATED (UTC)':<33} {'BYTES':>12}  FILENAME")
            for archive, metadata in found:
                print(f"{metadata['created_at']:<33} {metadata['bytes']:>12}  {archive.name}")


def verify_archive(archive: Path, metadata: dict) -> None:
    if digest(archive) != metadata["sha256"]:
        raise MaintenanceError(f"Checksum mismatch: {archive.name}; nothing was restored/deleted.")


def restore_preflight(metadata: dict, target: dict) -> None:
    if target["server_version_num"] < metadata["server_version_num"]:
        raise MaintenanceError("Restoring to an older PostgreSQL server is not supported.")
    if target["server_version_num"] // 10000 != metadata["server_version_num"] // 10000:
        raise MaintenanceError("This restore command is for the same major version; plan major upgrades separately.")
    if not target["can_create"]:
        raise MaintenanceError("The restore role needs CREATEDB (and ownership/privileges for the restored objects).")
    for key in ("roles", "tablespaces"):
        missing = sorted(set(metadata[key]) - set(target[key] or []))
        if missing:
            raise MaintenanceError(f"Missing target {key}: {', '.join(missing)}. Provision these before restoring.")
    if "timescaledb" in metadata["extensions"]:
        libraries = {value.strip().strip('"') for value in target.get("preload", "").split(",")}
        if "timescaledb" not in libraries:
            raise MaintenanceError("TimescaleDB must be preloaded before restoring its database.")
    for name, version in metadata["extensions"].items():
        if f"{name}={version}" not in target["extension_versions"]:
            raise MaintenanceError(f"Target lacks extension {name} version {version}.")
        if name != "timescaledb" and target["extensions"].get(name) != version:
            raise MaintenanceError(f"Default extension version differs for {name}; an explicit migration is required.")


def split_toc(toc: str) -> tuple[str, str]:
    """Split a `pg_restore --create --list` result; user objects are optional."""
    database, objects = [], []
    entry_ids: set[int] = set()
    creates = 0
    for line in toc.splitlines():
        if not line.strip() or line.lstrip().startswith(";"):
            continue
        match = re.fullmatch(r"([1-9]\d*);\s+\d+\s+\d+\s+(.+)", line)
        if not match:
            raise MaintenanceError("Malformed archive table-of-contents entry; refusing to continue.")
        entry_id = int(match[1])
        if entry_id in entry_ids:
            raise MaintenanceError("Duplicate archive table-of-contents entry; refusing to continue.")
        entry_ids.add(entry_id)
        description = match[2]
        database_entry = description.startswith(("DATABASE - ", "DATABASE PROPERTIES - ",
                                                 "ACL - DATABASE ", "COMMENT - DATABASE ",
                                                 "SECURITY LABEL - DATABASE "))
        creates += int(description.startswith("DATABASE - "))
        (database if database_entry else objects).append(line)
    if creates != 1:
        raise MaintenanceError("Archive must contain exactly one DATABASE entry in its create-aware listing.")
    # A freshly initialized database can have only its DATABASE entry. Do not
    # mistake absence of user objects for corruption or invent an object entry.
    return "\n".join(database) + "\n", "".join(line + "\n" for line in objects)


# Plain pg_dump places extension declarations on their own lines. A reference in
# application data, a comment, or an unrelated object name does not establish that
# the TimescaleDB extension is installed in the archive.
LEGACY_TIMESCALE_DECLARATION = re.compile(
    rb'(?im)^(?:-- Name: timescaledb; Type: EXTENSION;[^\r\n]*'
    rb'|CREATE EXTENSION(?: IF NOT EXISTS)?[ \t]+(?:"timescaledb"|timescaledb)(?=[ \t;\r\n]))'
)


def restore_legacy_sql(config: Config, name: str, env: dict[str, str], yes: bool,
                       timescale_version: str | None = None) -> None:
    """Restore a legacy pg_dump SQL archive; require source extension identity."""

    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.sql\.gz", name):
        raise MaintenanceError("Supply a plain backup filename ending in .sql.gz, not a path.")
    maintenance = config.env.get("POSTGRES_MAINTENANCE_DB", "postgres")
    with lock(config.directory):
        archive = config.directory / name
        if regular(archive).st_size == 0:
            raise MaintenanceError("Empty SQL backup; database unchanged.")
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=config.directory) as temporary:
            sql_path = Path(temporary) / "legacy.sql"
            header = bytearray()
            timescale = False
            try:
                with gzip.open(archive, "rb") as reader, sql_path.open("wb") as output:
                    carry = b""
                    for chunk in iter(lambda: reader.read(1024 * 1024), b""):
                        if len(header) < 8192:
                            header.extend(chunk[:8192 - len(header)])
                        if LEGACY_TIMESCALE_DECLARATION.search(carry + chunk):
                            timescale = True
                        # Keep enough preceding text for declarations spanning reads.
                        carry = (carry + chunk)[-512:]
                        output.write(chunk)
            except (OSError, EOFError) as exc:
                raise MaintenanceError(f"Invalid or truncated gzip SQL backup; database unchanged: {exc}") from exc
            if not sql_path.stat().st_size or b"PostgreSQL database dump" not in header:
                raise MaintenanceError("Not a recognized pg_dump SQL backup; database unchanged.")
            found = re.search(rb"-- Dumped from database version (\d+)\.(\d+)", header)
            if not found:
                raise MaintenanceError("SQL backup lacks a PostgreSQL version header; database unchanged.")
            target = json.loads(query(maintenance, env, TARGET_SQL))
            if int(found[1]) != target["server_version_num"] // 10000 or (
                    int(found[1]) * 10000 + int(found[2]) > target["server_version_num"]):
                raise MaintenanceError("SQL dump and target PostgreSQL major versions differ, or target minor version is older; database unchanged.")
            if not target["can_create"]:
                raise MaintenanceError("Restore role needs CREATEDB; database unchanged.")
            preloaded = {value.strip().strip('"') for value in target.get("preload", "").split(",")}
            if timescale:
                if not timescale_version:
                    raise MaintenanceError("Legacy SQL contains TimescaleDB, but pg_dump SQL does not record "
                                           "the installed extension version. Supply --legacy-timescaledb-version "
                                           "VERSION matching the source, on a compatible TimescaleDB image. "
                                           "Database unchanged.")
                if not re.fullmatch(r"[0-9][A-Za-z0-9.+_-]{0,63}", timescale_version):
                    raise MaintenanceError("Invalid --legacy-timescaledb-version; database unchanged.")
                if "timescaledb" not in preloaded or f"timescaledb={timescale_version}" not in target["extension_versions"]:
                    raise MaintenanceError("Target must preload TimescaleDB and provide the exact source "
                                           "extension version before restoring legacy SQL; database unchanged.")
            elif timescale_version:
                raise MaintenanceError("No TimescaleDB extension declaration in legacy backup; "
                                       "--legacy-timescaledb-version is not applicable. Database unchanged.")
            log(f"WARNING: replacing {config.database!r} from legacy SQL {name}; "
                "database-level properties and roles are not included in legacy pg_dump SQL.")
            if not yes:
                if not sys.stdin.isatty():
                    raise MaintenanceError("No interactive terminal. Use --yes --confirm-db DATABASE deliberately.")
                if input(f"Type the exact database name {config.database!r} to continue: ") != config.database:
                    raise MaintenanceError("Restore cancelled; database unchanged.")
            run(["dropdb", "--no-password", "--if-exists",
                 "--maintenance-db=" + db_connection(maintenance), "--", config.database], env)
            try:
                user = env["PGUSER"]
                run(["createdb", "--no-password", "--maintenance-db=" + db_connection(maintenance),
                     "--owner=" + user, "--template=template0", "--", config.database], env)
                if timescale:
                    # The dump itself uses CREATE EXTENSION IF NOT EXISTS. Precreate
                    # the source version and disable background work before replay.
                    query(config.database, env, "CREATE EXTENSION IF NOT EXISTS timescaledb VERSION "
                          + sql_literal(timescale_version) + ";")
                    query(config.database, env, "SELECT timescaledb_pre_restore();")
                run(["psql", "-X", "--no-password", "--set=ON_ERROR_STOP=1",
                     "--dbname=" + db_connection(config.database), "--file=" + str(sql_path)], env)
                if timescale:
                    query(config.database, env, "SELECT timescaledb_post_restore();")
                    restored = source_info(config, env)
                    if restored["extensions"].get("timescaledb") != timescale_version:
                        raise MaintenanceError("Restored TimescaleDB extension version differs from the source.")
                query(config.database, env, "ANALYZE;")
            except BaseException:
                log("RESTORE FAILED after database replacement began. Target may be partial; backup is untouched.")
                raise
    log("Legacy SQL restore completed successfully.")


def restore(config: Config, name: str, yes: bool, confirmed_database: str | None,
            legacy_timescaledb_version: str | None = None) -> None:
    maintenance = config.env.get("POSTGRES_MAINTENANCE_DB", "postgres")
    if config.database in {"postgres", "template0", "template1", maintenance}:
        raise MaintenanceError("Refusing to replace a system or maintenance database.")
    if yes and confirmed_database != config.database:
        raise MaintenanceError("Noninteractive restore requires --yes --confirm-db matching POSTGRES_DB exactly.")
    if confirmed_database is not None and not yes:
        raise MaintenanceError("--confirm-db is only used together with --yes.")
    env = config.connection_env()
    if name.endswith(".sql.gz"):
        restore_legacy_sql(config, name, env, yes, legacy_timescaledb_version)
        return
    if legacy_timescaledb_version is not None:
        raise MaintenanceError("--legacy-timescaledb-version applies only to .sql.gz backups.")
    with lock(config.directory):
        archive, metadata = load_backup(config.directory, name)
        if metadata["database"] != config.database:
            raise MaintenanceError("Backup database does not match POSTGRES_DB; refusing to restore into another database.")
        verify_archive(archive, metadata)
        # Fully read/decompress the archive before touching the destination. Listing alone is insufficient.
        # --create includes database creation/properties in both validation
        # passes. --file has no database connection and executes no SQL.
        run(["pg_restore", "--create", "--file=" + os.devnull, str(archive)], env)
        toc = run(["pg_restore", "--create", "--list", str(archive)], env)
        database_toc, objects_toc = split_toc(toc)
        target = json.loads(query(maintenance, env, TARGET_SQL))
        restore_preflight(metadata, target)
        client_version = run(["pg_restore", "--version"], env)
        client_major = re.search(r"\b(\d+)\.\d+", client_version)
        if not client_major or int(client_major[1]) != target["server_version_num"] // 10000:
            raise MaintenanceError("pg_restore and the target server must use the same PostgreSQL major version.")
        log(f"WARNING: replace database {config.database!r} on {env['PGHOST']}:{env['PGPORT']} from {name}.")
        log("Stop applications first. Existing connections are NOT forcibly terminated. Only restore trusted backups.")
        if not yes:
            if not sys.stdin.isatty():
                raise MaintenanceError("No interactive terminal. Use --yes --confirm-db DATABASE deliberately.")
            if input(f"Type the exact database name {config.database!r} to continue: ") != config.database:
                raise MaintenanceError("Restore cancelled; database unchanged.")
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=config.directory) as temporary:
            database_list = Path(temporary) / "database.list"
            object_list = Path(temporary) / "objects.list"
            database_list.write_text(database_toc)
            object_list.write_text(objects_toc)
            run(["dropdb", "--no-password", "--if-exists",
                 "--maintenance-db=" + db_connection(maintenance), "--", config.database], env)
            # Archive-driven creation preserves database owner, encoding, locale, ACLs and settings.
            try:
                run(["pg_restore", "--no-password", "--exit-on-error", "--create",
                     "--dbname=" + db_connection(maintenance), "--use-list=" + str(database_list), str(archive)], env)
                timescale = metadata["extensions"].get("timescaledb")
                if timescale:
                    query(config.database, env, "CREATE EXTENSION IF NOT EXISTS timescaledb VERSION "
                          + sql_literal(timescale) + ";")
                    query(config.database, env, "SELECT timescaledb_pre_restore();")
                if objects_toc:
                    run(["pg_restore", "--no-password", "--exit-on-error",
                         "--dbname=" + db_connection(config.database), "--use-list=" + str(object_list), str(archive)], env)
                if timescale:
                    query(config.database, env, "SELECT timescaledb_post_restore();")
                restored = source_info(config, env)
                if restored["extensions"] != metadata["extensions"]:
                    raise MaintenanceError("Restored extension versions do not match the backup.")
                query(config.database, env, "ANALYZE;")
            except BaseException:
                log("RESTORE FAILED after database replacement began. Keep applications stopped; target may be partial.")
                log("The backup is untouched. Correct the reported cause and rerun restore; do not assume rollback.")
                raise
        log("Restore completed successfully.")


def cleanup(config: Config, keep: int, yes: bool) -> None:
    if not 1 <= keep <= 100000:
        raise MaintenanceError("Retention must keep at least one backup (maximum 100000).")
    if not config.directory.exists():
        print("No completed backups.")
        return
    with lock(config.directory):
        found = records(config)
        remaining, expired = found[:keep], found[keep:]
        if not expired:
            print(f"Nothing to remove; {len(found)} completed backup(s).")
            return
        # Never delete recovery history while the backups we intend to keep are damaged.
        for archive, metadata in remaining:
            verify_archive(archive, metadata)
        for archive, _ in expired:
            print(("Removing " if yes else "Would remove ") + archive.name)
            if yes:
                (config.directory / (archive.name + ".json")).unlink()
                archive.unlink()
        if yes:
            sync_directory(config.directory)
        else:
            print("Dry run only. Add --yes to delete the listed backup/manifest pairs.")


def main(argv: list[str] | None = None) -> int:
    program = Path(sys.argv[0]).name
    arguments = list(sys.argv[1:] if argv is None else argv)
    commands = {"backup", "backups", "restore", "remove-old-backups"}
    if program not in commands:
        if not arguments or arguments[0] not in commands:
            print("Usage: maintenance.py {backup|backups|restore|remove-old-backups} [options]", file=sys.stderr)
            return 2
        program = arguments.pop(0)
    parser = argparse.ArgumentParser(prog=program, description=__doc__)
    if program == "backup":
        parser.add_argument("--portable", action="store_true",
                            help="Omit unused TimescaleDB from the archive; source database unchanged.")
    if program == "backups":
        parser.add_argument("--json", action="store_true", help="Machine-readable completed backup metadata.")
    if program == "restore":
        parser.add_argument("filename")
        parser.add_argument("-y", "--yes", action="store_true")
        parser.add_argument("--confirm-db")
        parser.add_argument("--legacy-timescaledb-version", metavar="VERSION",
                            help="Exact source TimescaleDB version required for legacy SQL restores.")
    if program == "remove-old-backups":
        parser.add_argument("--keep", type=int, help="Number of newest backups to retain (default BACKUP_KEEP_COUNT or 5).")
        parser.add_argument("-y", "--yes", action="store_true", help="Apply cleanup; otherwise preview only.")
    args = parser.parse_args(arguments)
    os.umask(0o077)
    try:
        config = Config.load()
        if program == "backup":
            backup(config, args.portable)
        elif program == "backups":
            backups(config, args.json)
        elif program == "restore":
            restore(config, args.filename, args.yes, args.confirm_db, args.legacy_timescaledb_version)
        else:
            keep = args.keep if args.keep is not None else integer(
                config.env.get("BACKUP_KEEP_COUNT", "5"), "BACKUP_KEEP_COUNT", 1, 100000)
            cleanup(config, keep, args.yes)
    except (MaintenanceError, OSError, ValueError) as exc:
        log(f"ERROR: {exc}")
        return 1
    except (KeyboardInterrupt, EOFError):
        log("ERROR: Operation interrupted; no success is being reported.")
        return 130
    return 0


if __name__ == "__main__":
    def terminate(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    raise SystemExit(main())
