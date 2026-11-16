#!/usr/bin/env python3
"""Destructive tests ONLY inside fresh, uniquely named containers and Docker volumes."""
from __future__ import annotations
import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import uuid


class IntegrationError(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise IntegrationError(message)


def report_failure(exc: BaseException, logs: str = "") -> None:
    """Keep the actionable error after diagnostic logs, even when redirected."""
    if logs:
        print("--- Disposable container logs ---", file=sys.stderr, flush=True)
        print(logs.rstrip(), file=sys.stderr, flush=True)
    print(f"INTEGRATION FAILED: {exc}", file=sys.stderr, flush=True)
    if isinstance(exc, subprocess.CalledProcessError):
        for output in (exc.stdout, exc.stderr):
            if output:
                print(output.rstrip(), file=sys.stderr, flush=True)


def database_entries(toc: str) -> list[str]:
    """Read only DATABASE rows, not DATABASE PROPERTIES or comments."""
    return [line for line in toc.splitlines()
            if re.match(r"^\d+;\s+\d+\s+\d+\s+DATABASE - ", line)]


EMPTY_SNAPSHOT = """
SELECT json_build_object(
 'database_owner', pg_get_userbyid(d.datdba),
 'encoding', pg_encoding_to_char(d.encoding),
 'collation', d.datcollate,
 'ctype', d.datctype,
 'tablespace', (SELECT spcname FROM pg_tablespace WHERE oid=d.dattablespace),
 'database_comment', shobj_description(d.oid, 'pg_database'),
 'database_settings', (SELECT setconfig FROM pg_db_role_setting WHERE setdatabase=d.oid AND setrole=0),
 'database_acl', (SELECT json_agg(a ORDER BY grantor,grantee,privilege_type,is_grantable) FROM (
    SELECT pg_get_userbyid(grantor) AS grantor,
           CASE WHEN grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(grantee) END AS grantee,
           privilege_type,is_grantable
    FROM aclexplode(COALESCE(d.datacl,acldefault('d',d.datdba)))
 ) a),
 'extensions', (SELECT json_object_agg(extname,extversion) FROM pg_extension),
 'user_relations', (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema')
) FROM pg_database d WHERE datname=current_database();
"""


SNAPSHOT = """
SELECT json_build_object(
 'products', (SELECT json_agg(t ORDER BY id) FROM products t),
 'events', (SELECT json_agg(t ORDER BY id) FROM audit.events t),
 'sequence', (SELECT last_value FROM products_id_seq),
 'large_object', (SELECT encode(lo_get(content), 'hex') FROM files WHERE id=1),
 'view_count', (SELECT count(*) FROM product_names),
 'reader_select', has_table_privilege('report_reader', 'products', 'SELECT'),
 'reader_insert', has_table_privilege('report_reader', 'products', 'INSERT'),
 'schema_usage', has_schema_privilege('report_reader', 'audit', 'USAGE'),
 'sequence_select', has_sequence_privilege('report_reader', 'products_id_seq', 'SELECT'),
 'database_comment', (SELECT shobj_description(oid,'pg_database') FROM pg_database WHERE datname=current_database()),
 'database_settings', (SELECT setconfig FROM pg_db_role_setting WHERE setdatabase=(SELECT oid FROM pg_database WHERE datname=current_database()) AND setrole=0),
 'default_acl', (SELECT count(*) FROM pg_default_acl),
 'extensions', (SELECT json_object_agg(extname,extversion) FROM pg_extension)
);
"""
FIXTURE = """
CREATE ROLE report_reader NOLOGIN;
CREATE EXTENSION pg_stat_statements;
CREATE TABLE products (id serial PRIMARY KEY, name text NOT NULL, payload jsonb);
INSERT INTO products(name,payload) VALUES ('Peonies', '{"count":3}'), ('Unicode: Đà Nẵng', NULL), ('A quote: ''', '{"nested":[1,2]}');
CREATE SCHEMA audit;
CREATE TABLE audit.events (id integer PRIMARY KEY, product_id integer REFERENCES products(id));
INSERT INTO audit.events VALUES (1,1),(2,2);
CREATE VIEW product_names AS SELECT id,name FROM products;
CREATE TABLE files (id integer PRIMARY KEY, content oid NOT NULL);
INSERT INTO files VALUES (1,lo_from_bytea(0,decode('000102ff','hex')));
GRANT SELECT ON products TO report_reader;
GRANT USAGE ON SCHEMA audit TO report_reader;
GRANT SELECT ON products_id_seq TO report_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA audit GRANT SELECT ON TABLES TO report_reader;
ALTER DATABASE smoke_test SET statement_timeout='12345ms';
COMMENT ON DATABASE smoke_test IS 'round-trip database properties';
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--variant", choices=["postgres", "timescaledb"], default="postgres")
    parser.add_argument("--platform", choices=["linux/amd64", "linux/arm64"])
    args = parser.parse_args()
    token = uuid.uuid4().hex[:16]
    name = "postgres-docker-test-" + token
    volumes: list[str] = []
    container_created = False
    password = secrets.token_urlsafe(32)
    env = dict(os.environ, POSTGRES_USER="test_admin", POSTGRES_DB="smoke_test",
               POSTGRES_PASSWORD=password, PGPASSWORD=password)

    def docker(arguments: list[str], *, sql: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["docker", *arguments], input=sql, text=True, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check)

    def inside(arguments: list[str], *, sql: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
        return docker(["exec", "-i", "--env", "PGPASSWORD", name, *arguments], sql=sql, check=check)

    def query(sql: str) -> str:
        return inside(["psql", "-X", "--no-password", "-qAt", "-v", "ON_ERROR_STOP=1",
                       "-h", "127.0.0.1", "-U", "test_admin", "-d", "smoke_test"], sql=sql).stdout.strip()

    def ready() -> None:
        for _ in range(90):
            result = inside(["psql", "-X", "--no-password", "-qAt", "-h", "127.0.0.1",
                             "-U", "test_admin", "-d", "smoke_test", "-c", "SELECT 1"], check=False)
            if result.returncode == 0 and result.stdout.strip() == "1":
                return
            time.sleep(1)
        raise IntegrationError("PostgreSQL did not become ready in the disposable container.")

    def snapshot() -> dict:
        result = json.loads(query(SNAPSHOT))
        if args.variant == "timescaledb":
            result["metrics"] = query("SELECT count(*) FROM metrics")
        return result

    def save() -> str:
        output = inside(["backup"]).stdout.strip()
        require(output.endswith(".dump") and "/" not in output, "backup did not return a single filename")
        return output

    def listed() -> list[dict]:
        return json.loads(inside(["backups", "--json"]).stdout)

    def remove_test_backup(filename: str) -> None:
        # Only files created by this run, inside this run's disposable volume.
        require(filename.endswith(".dump") and "/" not in filename, "Invalid test backup filename")
        inside(["python3", "-c",
                "import pathlib,sys; p=pathlib.Path('/backups')/sys.argv[1]; "
                "p.unlink(); pathlib.Path(str(p)+'.json').unlink()", filename])

    def test_empty_databases() -> None:
        before_empty = json.loads(query(EMPTY_SNAPSHOT))
        require(before_empty["user_relations"] == 0, "Empty fixture already contains user relations")
        empty_archive = save()
        archive_path = "/backups/" + empty_archive
        ordinary = inside(["pg_restore", "--list", archive_path]).stdout
        create_aware = inside(["pg_restore", "--create", "--list", archive_path]).stdout
        require(not database_entries(ordinary), "Ordinary TOC listing unexpectedly selects DATABASE")
        require(len(database_entries(create_aware)) == 1,
                "Create-aware TOC listing must select exactly one DATABASE")
        query("CREATE TABLE should_disappear(id integer); INSERT INTO should_disappear VALUES (1);")
        inside(["restore", empty_archive, "--yes", "--confirm-db", "smoke_test"])
        require(json.loads(query(EMPTY_SNAPSHOT)) == before_empty,
                "Empty database restore did not remove added objects or preserve database identity")
        print("PASS empty database backup/restore and create-aware archive listing", flush=True)

        query("ALTER DATABASE smoke_test SET statement_timeout='12345ms'; "
              "COMMENT ON DATABASE smoke_test IS 'empty database with properties'; "
              "REVOKE CONNECT ON DATABASE smoke_test FROM PUBLIC;")
        properties = json.loads(query(EMPTY_SNAPSHOT))
        properties_archive = save()
        query("ALTER DATABASE smoke_test RESET statement_timeout; "
              "COMMENT ON DATABASE smoke_test IS NULL; "
              "GRANT CONNECT ON DATABASE smoke_test TO PUBLIC; "
              "CREATE TABLE should_disappear(id integer);")
        inside(["restore", properties_archive, "--yes", "--confirm-db", "smoke_test"])
        require(json.loads(query(EMPTY_SNAPSHOT)) == properties,
                "Properties-only database lost settings, comment, owner, locale or database ACLs")
        # Return to the exact pristine database before the populated fixture.
        inside(["restore", empty_archive, "--yes", "--confirm-db", "smoke_test"])
        require(json.loads(query(EMPTY_SNAPSHOT)) == before_empty, "Pristine database was not recovered")
        remove_test_backup(empty_archive)
        remove_test_backup(properties_archive)
        require(not listed(), "Empty-fixture backups were not removed from the disposable test volume")
        print("PASS properties-only database restore including comment, settings and database ACLs", flush=True)

    try:
        docker(["info"])
        if "@sha256:" not in args.image:
            docker(["image", "inspect", args.image])
        for kind in ("data", "backups"):
            volume = name + "-" + kind
            docker(["volume", "create", "--label", "io.fifoa.test=" + token, volume])
            volumes.append(volume)
        major = int(args.version.split(".")[0])
        mount = "/var/lib/postgresql" if major >= 18 else "/var/lib/postgresql/data"
        preload = "pg_stat_statements,auto_explain"
        if args.variant == "timescaledb":
            preload = "timescaledb," + preload
        command = ["run", "-d", "--name", name, "--label", "io.fifoa.test=" + token,
                   "--env", "POSTGRES_USER", "--env", "POSTGRES_DB", "--env", "POSTGRES_PASSWORD",
                   "--mount", f"type=volume,source={volumes[0]},target={mount}",
                   "--mount", f"type=volume,source={volumes[1]},target=/backups"]
        if args.platform:
            command += ["--platform", args.platform]
        command += [args.image, "postgres", "-c", "wal_level=logical", "-c",
                    "shared_preload_libraries=" + preload, "-c", "compute_query_id=on", "-c",
                    "output_plugin_libraries=pgoutput,test_decoding,wal2json",
                    "-c", "max_replication_slots=9", "-c", "max_wal_senders=9"]
        docker(command)
        container_created = True
        ready()
        number = major * 10000 + int(args.version.split(".")[1])
        require(query("SHOW server_version_num") == str(number), "Server version differs from matrix")
        require(query("SHOW wal_level") == "logical", "Compose-style command override was lost")
        test_empty_databases()
        query(FIXTURE)
        if args.variant == "timescaledb":
            query("CREATE EXTENSION timescaledb; CREATE TABLE metrics(time timestamptz NOT NULL,value double precision);"
                  "SELECT create_hypertable('metrics','time'); INSERT INTO metrics VALUES ('2026-01-01',1),('2026-01-02',2);")
        else:
            require(query("SELECT count(*) FROM pg_available_extensions WHERE name='timescaledb'") == "0",
                    "Plain image unexpectedly contains TimescaleDB")
        print("PASS initialization, exact version, observability libraries and application startup arguments", flush=True)

        query("SELECT slot_name FROM pg_create_logical_replication_slot('image_test', 'wal2json');")
        query("INSERT INTO products(name) VALUES ('CDC verification');")
        output = query("SELECT data FROM pg_logical_slot_get_changes('image_test',NULL,NULL);")
        require("CDC verification" in output, "wal2json did not decode the inserted row")
        query("SELECT pg_drop_replication_slot('image_test');")
        print("PASS actual wal2json logical decoding", flush=True)

        before = snapshot()
        filename = save()
        require(len(listed()) == 1, "Backup listing should contain one completed archive")
        rejected = inside(["restore", filename, "--yes"], check=False)
        require(rejected.returncode != 0 and snapshot() == before, "Restore without database confirmation was not safely rejected")
        query("UPDATE products SET name='changed'; DROP VIEW product_names; ALTER DATABASE smoke_test RESET statement_timeout;")
        inside(["restore", filename, "--yes", "--confirm-db", "smoke_test"])
        require(snapshot() == before, "Restored values, sequence, large object, ACLs, extensions or DB properties differ")
        require(query("INSERT INTO products(name) VALUES ('sequence test') RETURNING id") == "5", "Sequence value was not restored")
        query("DELETE FROM products WHERE id=5; SELECT setval('products_id_seq',4,true);")
        print("PASS complete backup/restore including values, sequences, large objects, ACLs and database settings", flush=True)

        corrupt = save()
        inside(["python3", "-c", "import pathlib,sys; p=pathlib.Path('/backups')/sys.argv[1]; b=bytearray(p.read_bytes()); b[-1]^=1; p.write_bytes(b)", corrupt])
        rejected = inside(["restore", corrupt, "--yes", "--confirm-db", "smoke_test"], check=False)
        require(rejected.returncode != 0 and snapshot() == before, "Corrupt archive was not rejected before database replacement")
        rejected = inside(["remove-old-backups", "--keep", "1", "--yes"], check=False)
        require(rejected.returncode != 0 and len(listed()) == 2, "Cleanup deleted history despite a corrupt newest backup")
        remove_test_backup(corrupt)
        print("PASS checksum rejection and protection against retaining only damaged backups", flush=True)

        save()
        newest = save()
        inside(["python3", "-c", "from pathlib import Path; Path('/backups/unrelated.txt').write_text('keep'); Path('/backups/.interrupted.partial').write_text('partial')"])
        inside(["remove-old-backups", "--keep", "1"])
        require(len(listed()) == 3, "Cleanup dry run changed backups")
        inside(["remove-old-backups", "--keep", "1", "--yes"])
        require([x["archive"] for x in listed()] == [newest], "Cleanup did not keep the newest backup")
        inside(["python3", "-c", "from pathlib import Path; assert Path('/backups/unrelated.txt').read_text()=='keep'; assert Path('/backups/.interrupted.partial').exists()"])
        print("PASS retention dry run, scoped deletion and preservation of unrelated/incomplete files", flush=True)

        # Recreate, do not merely restart: this catches incorrect PGDATA volume mounts.
        docker(["rm", "-f", name])
        container_created = False
        docker(command)
        container_created = True
        ready()
        require(snapshot() == before and len(listed()) == 1, "Database or backups did not survive container recreation")
        print("PASS data and backup persistence across container recreation", flush=True)
        print(f"ALL INTEGRATION CHECKS PASSED: {args.image} ({args.platform or 'native'})", flush=True)
        return 0
    except (OSError, ValueError, IntegrationError, subprocess.CalledProcessError) as exc:
        logs = ""
        if container_created:
            try:
                output = docker(["logs", "--tail=120", name], check=False)
                logs = output.stdout + output.stderr
            except OSError as log_error:
                logs = f"Could not collect container logs: {log_error}"
        report_failure(exc, logs)
        return 1
    finally:
        if container_created:
            docker(["rm", "-f", name], check=False)
        for volume in reversed(volumes):
            docker(["volume", "rm", volume], check=False)


if __name__ == "__main__":
    raise SystemExit(main())
