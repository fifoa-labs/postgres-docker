#!/usr/bin/env python3
"""Destructive tests ONLY inside fresh, uniquely named containers and Docker volumes."""
from __future__ import annotations
import argparse
import json
import os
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
        query(FIXTURE)
        if args.variant == "timescaledb":
            query("CREATE EXTENSION timescaledb; CREATE TABLE metrics(time timestamptz NOT NULL,value double precision);"
                  "SELECT create_hypertable('metrics','time'); INSERT INTO metrics VALUES ('2026-01-01',1),('2026-01-02',2);")
        else:
            require(query("SELECT count(*) FROM pg_available_extensions WHERE name='timescaledb'") == "0",
                    "Plain image unexpectedly contains TimescaleDB")
        print("PASS initialization, exact version, observability libraries and application startup arguments")

        query("SELECT slot_name FROM pg_create_logical_replication_slot('image_test', 'wal2json');")
        query("INSERT INTO products(name) VALUES ('CDC verification');")
        output = query("SELECT data FROM pg_logical_slot_get_changes('image_test',NULL,NULL);")
        require("CDC verification" in output, "wal2json did not decode the inserted row")
        query("SELECT pg_drop_replication_slot('image_test');")
        print("PASS actual wal2json logical decoding")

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
        print("PASS complete backup/restore including values, sequences, large objects, ACLs and database settings")

        corrupt = save()
        inside(["python3", "-c", "import pathlib,sys; p=pathlib.Path('/backups')/sys.argv[1]; b=bytearray(p.read_bytes()); b[-1]^=1; p.write_bytes(b)", corrupt])
        rejected = inside(["restore", corrupt, "--yes", "--confirm-db", "smoke_test"], check=False)
        require(rejected.returncode != 0 and snapshot() == before, "Corrupt archive was not rejected before database replacement")
        rejected = inside(["remove-old-backups", "--keep", "1", "--yes"], check=False)
        require(rejected.returncode != 0 and len(listed()) == 2, "Cleanup deleted history despite a corrupt newest backup")
        inside(["python3", "-c", "import pathlib,sys; p=pathlib.Path('/backups')/sys.argv[1]; p.unlink(); pathlib.Path(str(p)+'.json').unlink()", corrupt])
        print("PASS checksum rejection and protection against retaining only damaged backups")

        save()
        newest = save()
        inside(["python3", "-c", "from pathlib import Path; Path('/backups/unrelated.txt').write_text('keep'); Path('/backups/.interrupted.partial').write_text('partial')"])
        inside(["remove-old-backups", "--keep", "1"])
        require(len(listed()) == 3, "Cleanup dry run changed backups")
        inside(["remove-old-backups", "--keep", "1", "--yes"])
        require([x["archive"] for x in listed()] == [newest], "Cleanup did not keep the newest backup")
        inside(["python3", "-c", "from pathlib import Path; assert Path('/backups/unrelated.txt').read_text()=='keep'; assert Path('/backups/.interrupted.partial').exists()"])
        print("PASS retention dry run, scoped deletion and preservation of unrelated/incomplete files")

        # Recreate, do not merely restart: this catches incorrect PGDATA volume mounts.
        docker(["rm", "-f", name])
        container_created = False
        docker(command)
        container_created = True
        ready()
        require(snapshot() == before and len(listed()) == 1, "Database or backups did not survive container recreation")
        print("PASS data and backup persistence across container recreation")
        print(f"ALL INTEGRATION CHECKS PASSED: {args.image} ({args.platform or 'native'})")
        return 0
    except (OSError, ValueError, IntegrationError, subprocess.CalledProcessError) as exc:
        print(f"INTEGRATION FAILED: {exc}", file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stdout or "", file=sys.stderr)
            print(exc.stderr or "", file=sys.stderr)
        if container_created:
            output = docker(["logs", "--tail=120", name], check=False)
            print(output.stdout + output.stderr, file=sys.stderr)
        return 1
    finally:
        if container_created:
            docker(["rm", "-f", name], check=False)
        for volume in reversed(volumes):
            docker(["volume", "rm", volume], check=False)


if __name__ == "__main__":
    raise SystemExit(main())
