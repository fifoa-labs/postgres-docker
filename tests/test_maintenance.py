"""Fast regression tests with fake PostgreSQL processes and real temporary files."""
import contextlib
import dataclasses
import gzip
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "postgres"))
import maintenance as m

SOURCE = {"database": "app", "server_version_num": 180007,
          "extensions": {"plpgsql": "1.0"}, "roles": ["app_admin"],
          "tablespaces": ["pg_default"]}
TARGET = {"server_version_num": 180007, "can_create": True,
          "extensions": {"plpgsql": "1.0"}, "extension_versions": ["plpgsql=1.0"],
          "roles": ["app_admin"], "tablespaces": ["pg_default"]}
TOC = """; Archive header
1; 1262 16384 DATABASE - app app_admin
2; 0 0 DATABASE PROPERTIES - app app_admin
3; 0 0 COMMENT - DATABASE app app_admin
4; 0 0 ACL - DATABASE app app_admin
5; 3079 16385 EXTENSION - plpgsql
6; 1259 16386 TABLE public products app_admin
7; 0 16386 TABLE DATA public products app_admin
"""


# Synthetic create-aware listing for a fresh database: the three internal
# ENCODING/STDSTRINGS/SEARCHPATH items are not printed by ordinary --list.
EMPTY_TOC = """;
;     dbname: app
;     TOC Entries: 4
;     Format: CUSTOM
; Selected TOC Entries:
1; 1262 16384 DATABASE - app app_admin
"""
DATABASE_PROPERTIES_TOC = """2; 0 0 DATABASE PROPERTIES - app app_admin
3; 0 0 COMMENT - DATABASE app app_admin
4; 0 0 ACL - DATABASE app app_admin
"""


class FakePostgres:
    def __init__(self):
        self.calls = []
        self.source = json.loads(json.dumps(SOURCE))
        self.target = json.loads(json.dumps(TARGET))
        self.fail = None
        self.source_reads = 0
        self.toc = TOC
        self.change_source = False
        self.timescale_usage = {"hypertables": 0, "custom_jobs": 0, "external_dependencies": 0}

    def __call__(self, args, env, sql=None):
        self.calls.append((args, env, sql))
        if self.fail and self.fail(args, sql):
            raise m.MaintenanceError("injected PostgreSQL failure")
        if args[0] in {"pg_dump", "pg_restore"} and "--version" in args:
            return f"{args[0]} (PostgreSQL) 18.7\n"
        if args[0] == "pg_dump":
            path = next(v.removeprefix("--file=") for v in args if v.startswith("--file="))
            Path(path).write_bytes(b"PGDMP\x01test-data-with-rows-and-schema")
        if args[0] == "pg_restore" and "--list" in args:
            # Match pg_restore: without --create, DATABASE and its properties
            # are not selected. Do not use the production parser in this fake.
            if "--create" in args:
                return self.toc
            hidden = (" DATABASE - ", " DATABASE PROPERTIES - ",
                      " COMMENT - DATABASE ", " ACL - DATABASE ",
                      " SECURITY LABEL - DATABASE ")
            return "\n".join(line for line in self.toc.splitlines()
                             if not any(value in line for value in hidden)) + "\n"
        if sql == m.SOURCE_SQL:
            self.source_reads += 1
            result = dict(self.source)
            if self.change_source and self.source_reads > 1:
                result["roles"] = ["changed"]
            return json.dumps(result)
        if sql == m.TARGET_SQL:
            return json.dumps(self.target)
        if sql == m.PORTABLE_TIMESCALE_SQL:
            return json.dumps(self.timescale_usage)
        return ""


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = m.Config("app", self.root, "backup", {"POSTGRES_USER": "app_admin"})
        self.fake = FakePostgres()
        self.patch = mock.patch.object(m, "run", self.fake)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        self.out = contextlib.redirect_stdout(self.stdout)
        self.err = contextlib.redirect_stderr(self.stderr)
        self.out.__enter__()
        self.err.__enter__()
        self.addCleanup(self.out.__exit__, None, None, None)
        self.addCleanup(self.err.__exit__, None, None, None)

    def save(self):
        m.backup(self.config)
        return m.records(self.config)[0][0]

    def replace_manifest(self, path, **changes):
        manifest = self.root / (path.name + ".json")
        data = json.loads(manifest.read_text())
        data.update(changes)
        manifest.write_text(json.dumps(data))

    def dropped(self):
        return any(args[0] == "dropdb" for args, _, _ in self.fake.calls)

    def test_backup_preserves_complete_dump_and_metadata(self):
        archive = self.save()
        _, data = m.load_backup(self.root, archive.name)
        self.assertEqual(data["extensions"], SOURCE["extensions"])
        self.assertEqual(data["roles"], ["app_admin"])
        self.assertEqual(m.digest(archive), data["sha256"])
        self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / (archive.name + ".json")).stat().st_mode & 0o777, 0o600)
        arguments = next(args for args, _, _ in self.fake.calls if args[0] == "pg_dump" and "--version" not in args)
        self.assertIn("--format=custom", arguments)
        self.assertIn("--compress=6", arguments)
        self.assertNotIn("--no-owner", arguments)
        self.assertNotIn("--no-privileges", arguments)
        self.assertFalse(any("--jobs" in a for a in arguments))

    def test_backup_validates_create_aware_toc_before_publication(self):
        self.save()
        commands = [args for args, _, _ in self.fake.calls
                    if args[0] == "pg_restore" and "--list" in args]
        self.assertEqual(len(commands), 1)
        self.assertIn("--create", commands[0])

    def test_backup_rejects_invalid_database_entries_before_publication(self):
        for toc in (TOC.replace("DATABASE - app", "TABLE public app"),
                    TOC + "8; 1262 999 DATABASE - other app_admin\n",
                    TOC + "not a valid archive entry\n"):
            with self.subTest(toc=toc):
                self.fake.toc = toc
                with self.assertRaises(m.MaintenanceError):
                    self.save()
                self.assertEqual(m.records(self.config), [])
                self.assertEqual(list(self.root.glob(".backup-*")), [])
                self.assertNotIn("Backup completed", self.stderr.getvalue())

    def test_backup_accepts_database_only_archive(self):
        self.fake.toc = EMPTY_TOC
        self.assertTrue(self.save().exists())

    def test_restore_accepts_database_without_user_objects(self):
        for toc in (EMPTY_TOC, EMPTY_TOC + DATABASE_PROPERTIES_TOC):
            with self.subTest(toc=toc):
                self.fake.toc = toc
                archive = self.save()
                self.fake.calls.clear()
                m.restore(self.config, archive.name, True, "app")
                commands = [args for args, _, _ in self.fake.calls]
                self.assertTrue(self.dropped())
                restores = [args for args in commands if args[0] == "pg_restore"
                            and "--exit-on-error" in args]
                self.assertEqual(len(restores), 1)
                self.assertIn("--create", restores[0])
                self.assertFalse(any("objects.list" in a for args in commands for a in args))
                self.assertTrue(archive.exists())

    def test_restore_preflight_lists_and_decodes_with_create(self):
        archive = self.save()
        self.fake.calls.clear()
        m.restore(self.config, archive.name, True, "app")
        commands = [args for args, _, _ in self.fake.calls]
        drop = next(i for i, args in enumerate(commands) if args[0] == "dropdb")
        preflight = [args for args in commands[:drop] if args[0] == "pg_restore"
                     and ("--list" in args or "--file=" + os.devnull in args)]
        self.assertEqual(len(preflight), 2)
        for args in preflight:
            self.assertIn("--create", args)
            self.assertFalse(any(a.startswith("--dbname") for a in args))

    def test_restore_invalid_database_entries_never_drop(self):
        archive = self.save()
        for toc in (TOC.replace("DATABASE - app", "TABLE public app"),
                    TOC + "8; 1262 999 DATABASE - other app_admin\n",
                    TOC + "not a valid archive entry\n"):
            with self.subTest(toc=toc):
                self.fake.toc = toc
                with self.assertRaises(m.MaintenanceError):
                    m.restore(self.config, archive.name, True, "app")
                self.assertFalse(self.dropped())

    def test_backup_failure_does_not_publish(self):
        self.fake.fail = lambda args, _: args[0] == "pg_dump" and "--version" not in args
        with self.assertRaises(m.MaintenanceError):
            self.save()
        self.assertEqual(m.records(self.config), [])
        self.assertEqual(list(self.root.glob(".backup-*")), [])

    def test_schema_identity_change_rejects_backup(self):
        self.fake.change_source = True
        with self.assertRaisesRegex(m.MaintenanceError, "changed during backup"):
            self.save()
        self.assertEqual(m.records(self.config), [])

    def test_backup_different_client_major_fails(self):
        self.fake.source["server_version_num"] = 170012
        with self.assertRaisesRegex(m.MaintenanceError, "same PostgreSQL major"):
            self.save()

    def test_backup_names_do_not_collide(self):
        first, second = self.save(), self.save()
        self.assertNotEqual(first, second)
        self.assertEqual(len(m.records(self.config)), 2)

    def test_configurable_compression(self):
        config = dataclasses.replace(self.config, env={"POSTGRES_USER": "app_admin", "BACKUP_COMPRESSION": "3"})
        m.backup(config)
        self.assertTrue(any("--compress=3" in args for args, _, _ in self.fake.calls))

    def test_invalid_compression_has_no_dump(self):
        for value in ("-1", "10", "1;rm", "bad"):
            config = dataclasses.replace(self.config, env={"POSTGRES_USER": "admin", "BACKUP_COMPRESSION": value})
            with self.subTest(value=value), self.assertRaises(m.MaintenanceError):
                m.backup(config)

    def test_existing_lock_blocks_mutations(self):
        with m.lock(self.root):
            with self.assertRaisesRegex(m.MaintenanceError, "Another maintenance"):
                m.backup(self.config)

    def test_symlink_lock_rejected(self):
        real = self.root / "unrelated"
        real.write_text("keep me")
        (self.root / ".postgres-tools.lock").symlink_to(real)
        with self.assertRaises(OSError):
            self.save()
        self.assertEqual(real.read_text(), "keep me")

    def test_list_missing_directory_is_empty(self):
        m.backups(dataclasses.replace(self.config, directory=self.root / "missing"))
        self.assertIn("No completed", self.stdout.getvalue())

    def test_list_json_newest_first(self):
        first, second = self.save(), self.save()
        self.stdout.seek(0)
        self.stdout.truncate()
        m.backups(self.config, True)
        found = json.loads(self.stdout.getvalue())
        self.assertEqual([x["archive"] for x in found], [second.name, first.name])

    def test_unmanaged_and_incomplete_files_are_not_listed(self):
        (self.root / "notes.txt").write_text("notes")
        (self.root / (self.config.stem + "unfinished.dump")).write_bytes(b"partial")
        self.assertEqual(m.records(self.config), [])

    def test_retention_defaults_to_preview(self):
        archives = [self.save() for _ in range(3)]
        m.cleanup(self.config, 1, False)
        self.assertTrue(all(p.exists() for p in archives))
        self.assertIn("Dry run", self.stdout.getvalue())

    def test_retention_removes_only_exact_pairs(self):
        archives = [self.save() for _ in range(3)]
        keep = self.root / "notes.txt"
        keep.write_text("keep")
        directory = self.root / "other"
        directory.mkdir()
        m.cleanup(self.config, 1, True)
        self.assertFalse(archives[0].exists())
        self.assertFalse(archives[1].exists())
        self.assertTrue(archives[2].exists())
        self.assertTrue(keep.exists())
        self.assertTrue(directory.is_dir())
        self.assertEqual(len(m.records(self.config)), 1)

    def test_retention_keeps_other_database(self):
        other = dataclasses.replace(self.config, database="other")
        self.fake.source["database"] = "other"
        m.backup(other)
        other_archive = m.records(other)[0][0]
        self.fake.source["database"] = "app"
        self.save()
        self.save()
        m.cleanup(self.config, 1, True)
        self.assertTrue(other_archive.exists())

    def test_retention_refuses_zero(self):
        with self.assertRaises(m.MaintenanceError):
            m.cleanup(self.config, 0, True)

    def test_retention_refuses_when_newest_checksum_is_bad(self):
        first, second = self.save(), self.save()
        second.write_bytes(b"X" * second.stat().st_size)
        with self.assertRaisesRegex(m.MaintenanceError, "Checksum mismatch"):
            m.cleanup(self.config, 1, True)
        self.assertTrue(first.exists())

    def test_restore_roundtrip_command_sequence(self):
        archive = self.save()
        m.restore(self.config, archive.name, True, "app")
        commands = [args for args, _, _ in self.fake.calls]
        drop = next(i for i, args in enumerate(commands) if args[0] == "dropdb")
        validation = next(i for i, args in enumerate(commands) if args[0] == "pg_restore" and "--file=" + os.devnull in args)
        self.assertLess(validation, drop)
        self.assertTrue(any("--create" in args and "--exit-on-error" in args for args in commands))
        self.assertFalse(any("--force" in args for args in commands))
        self.assertTrue(archive.exists())
        self.assertIn("Restore completed successfully", self.stderr.getvalue())

    def test_restore_needs_explicit_database_confirmation(self):
        archive = self.save()
        for confirm in (None, "other"):
            with self.subTest(confirm=confirm), self.assertRaises(m.MaintenanceError):
                m.restore(self.config, archive.name, True, confirm)
        self.assertFalse(self.dropped())

    def test_restore_refuses_noninteractive_input(self):
        archive = self.save()
        with mock.patch("sys.stdin.isatty", return_value=False), self.assertRaises(m.MaintenanceError):
            m.restore(self.config, archive.name, False, None)
        self.assertFalse(self.dropped())

    def test_interactive_cancel_does_not_drop(self):
        archive = self.save()
        with mock.patch("sys.stdin.isatty", return_value=True), mock.patch("builtins.input", return_value="yes"):
            with self.assertRaisesRegex(m.MaintenanceError, "cancelled"):
                m.restore(self.config, archive.name, False, None)
        self.assertFalse(self.dropped())

    def test_interactive_exact_database_allows_restore(self):
        archive = self.save()
        with mock.patch("sys.stdin.isatty", return_value=True), mock.patch("builtins.input", return_value="app"):
            m.restore(self.config, archive.name, False, None)
        self.assertTrue(self.dropped())

    def test_restore_refuses_system_databases(self):
        for name in ("postgres", "template0", "template1"):
            with self.subTest(name=name), self.assertRaises(m.MaintenanceError):
                m.restore(dataclasses.replace(self.config, database=name), "anything.dump", True, name)

    def test_restore_refuses_another_database(self):
        archive = self.save()
        other = dataclasses.replace(self.config, database="other")
        with self.assertRaisesRegex(m.MaintenanceError, "does not match POSTGRES_DB"):
            m.restore(other, archive.name, True, "other")
        self.assertFalse(self.dropped())

    def test_restore_checksum_failure_never_drops(self):
        archive = self.save()
        archive.write_bytes(b"X" * archive.stat().st_size)
        with self.assertRaisesRegex(m.MaintenanceError, "Checksum mismatch"):
            m.restore(self.config, archive.name, True, "app")
        self.assertFalse(self.dropped())

    def test_restore_full_decode_failure_never_drops(self):
        archive = self.save()
        self.fake.fail = lambda args, _: args[0] == "pg_restore" and any(a.startswith("--file=") for a in args)
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, archive.name, True, "app")
        self.assertFalse(self.dropped())

    def test_drop_failure_stops_before_creation(self):
        archive = self.save()
        self.fake.fail = lambda args, _: args[0] == "dropdb"
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, archive.name, True, "app")
        # --create is also needed for read-only archive inspection. Only a
        # --dbname argument would connect pg_restore and execute its SQL.
        self.assertFalse(any(any(arg.startswith("--dbname=") for arg in args)
                             for args, _, _ in self.fake.calls if args[0] == "pg_restore"))

    def test_restore_sql_failure_is_not_success(self):
        archive = self.save()
        self.fake.fail = lambda args, _: args[0] == "pg_restore" and "--exit-on-error" in args
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, archive.name, True, "app")
        self.assertIn("RESTORE FAILED", self.stderr.getvalue())
        self.assertNotIn("Restore completed successfully", self.stderr.getvalue())
        self.assertTrue(archive.exists())

    def test_timescale_restore_uses_hooks_no_parallel_jobs(self):
        self.fake.source["extensions"]["timescaledb"] = "2.test"
        self.fake.target["extension_versions"].append("timescaledb=2.test")
        self.fake.target["preload"] = "timescaledb,pg_stat_statements"
        archive = self.save()
        m.restore(self.config, archive.name, True, "app")
        sql = [sql for _, _, sql in self.fake.calls if sql]
        self.assertTrue(any("timescaledb_pre_restore" in s for s in sql))
        self.assertIn("SELECT timescaledb_post_restore();", sql)
        self.assertFalse(any(any("--jobs" in a for a in args) for args, _, _ in self.fake.calls))

    def test_portable_backup_omits_only_unused_timescale(self):
        self.fake.source["extensions"]["timescaledb"] = "2.29.2"
        m.backup(self.config, portable=True)
        archive, manifest = m.records(self.config)[0]
        self.assertEqual(manifest["extensions"], {"plpgsql": "1.0"})
        self.assertEqual(manifest["excluded_extensions"], {"timescaledb": "2.29.2"})
        commands = [a for a, _, _ in self.fake.calls if a[0] == "pg_dump" and "--version" not in a]
        self.assertIn("--exclude-extension=timescaledb", commands[0])
        self.assertEqual(self.fake.source["extensions"]["timescaledb"], "2.29.2")
        # A portable restore installs only the extensions recorded for restore.
        self.fake.source["extensions"].pop("timescaledb")
        m.restore(self.config, archive.name, True, "app")
        self.assertTrue(self.dropped())

    def test_portable_refuses_hypertables_or_dependencies(self):
        self.fake.source["extensions"]["timescaledb"] = "2.29.2"
        for usage in ({"hypertables": 1, "custom_jobs": 0, "external_dependencies": 0},
                      {"hypertables": 0, "custom_jobs": 0, "external_dependencies": 1},
                      {"hypertables": 0, "custom_jobs": 1, "external_dependencies": 0}):
            with self.subTest(usage=usage):
                self.fake.timescale_usage = usage
                with self.assertRaisesRegex(m.MaintenanceError, "in use"):
                    m.backup(self.config, portable=True)
        self.assertEqual(m.records(self.config), [])

    def test_portable_rejects_extension_on_old_pg_dump(self):
        self.fake.source["extensions"]["timescaledb"] = "2.29.2"
        self.fake.source["server_version_num"] = 160016
        with self.assertRaisesRegex(m.MaintenanceError, "PostgreSQL 17"):
            m.backup(self.config, portable=True)
        self.assertEqual(m.records(self.config), [])

    def test_legacy_sql_timescale_in_data_is_not_an_extension(self):
        name = "legacy-comments.sql.gz"
        sql = ("-- PostgreSQL database dump\n"
               "-- Dumped from database version 18.6\n"
               "-- TimescaleDB is mentioned in a harmless comment.\n"
               "CREATE TABLE notes (message text);\n"
               "INSERT INTO notes VALUES ('timescaledb');\n")
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(sql.encode())
        m.restore(self.config, name, True, "app")
        self.assertTrue(self.dropped())
        self.assertFalse(any("timescaledb_pre_restore" in (sql or "")
                             for _, _, sql in self.fake.calls))

    def test_legacy_timescale_requires_known_source_version_before_drop(self):
        name = "old-timescale.sql.gz"
        sql = ("-- PostgreSQL database dump\n"
               "-- Dumped from database version 18.6\n"
               "-- Name: timescaledb; Type: EXTENSION; Schema: -; Owner: -\n"
               "CREATE EXTENSION IF NOT EXISTS timescaledb WITH SCHEMA public;\n")
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(sql.encode())
        with self.assertRaisesRegex(m.MaintenanceError, "legacy-timescaledb-version"):
            m.restore(self.config, name, True, "app")
        self.assertFalse(self.dropped())

    def test_legacy_timescale_requires_matching_target_extension_and_preload(self):
        name = "old-timescale.sql.gz"
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(b"-- PostgreSQL database dump\n-- Dumped from database version 18.6\n"
                         b"CREATE EXTENSION IF NOT EXISTS timescaledb WITH SCHEMA public;\n")
        cases = [
            ("timescaledb", ["plpgsql=1.0"], "exact source"),
            ("", ["timescaledb=2.32.1"], "exact source"),
        ]
        for preload, versions, _ in cases:
            with self.subTest(preload=preload, versions=versions):
                self.fake.target["preload"] = preload
                self.fake.target["extension_versions"] = versions
                with self.assertRaisesRegex(m.MaintenanceError, "exact source"):
                    m.restore(self.config, name, True, "app", "2.32.1")
                self.assertFalse(self.dropped())

    def test_legacy_timescale_restores_with_version_bound_hooks(self):
        name = "legacy-timescale.sql.gz"
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(b"-- PostgreSQL database dump\n-- Dumped from database version 18.6\n"
                         b"-- Name: timescaledb; Type: EXTENSION; Schema: -; Owner: -\n"
                         b"CREATE EXTENSION IF NOT EXISTS timescaledb WITH SCHEMA public;\n")
        self.fake.target["preload"] = "timescaledb"
        self.fake.target["extension_versions"].append("timescaledb=2.32.1")
        self.fake.source["extensions"]["timescaledb"] = "2.32.1"
        m.restore(self.config, name, True, "app", "2.32.1")
        calls = self.fake.calls
        create = next(i for i, (a, _, q) in enumerate(calls)
                      if q and "CREATE EXTENSION IF NOT EXISTS timescaledb VERSION " in q)
        pre = next(i for i, (a, _, q) in enumerate(calls) if q == "SELECT timescaledb_pre_restore();")
        replay = next(i for i, (a, _, _) in enumerate(calls)
                      if a[0] == "psql" and any(x.startswith("--file=") for x in a))
        post = next(i for i, (a, _, q) in enumerate(calls) if q == "SELECT timescaledb_post_restore();")
        self.assertLess(create, pre)
        self.assertLess(pre, replay)
        self.assertLess(replay, post)
        self.assertTrue(self.dropped())
        self.assertIn("VERSION E'2.32.1'", calls[create][2])

    def test_legacy_timescale_failure_does_not_reenable_jobs(self):
        name = "legacy-timescale.sql.gz"
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(b"-- PostgreSQL database dump\n-- Dumped from database version 18.6\n"
                         b"CREATE EXTENSION timescaledb;\n")
        self.fake.target["preload"] = "timescaledb"
        self.fake.target["extension_versions"].append("timescaledb=2.32.1")
        self.fake.fail = lambda a, _: a[0] == "psql" and any(x.startswith("--file=") for x in a)
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, name, True, "app", "2.32.1")
        self.assertTrue(self.dropped())
        self.assertFalse(any(q == "SELECT timescaledb_post_restore();" for _, _, q in self.fake.calls))

    def test_legacy_timescale_version_rejected_for_managed_archive(self):
        archive = self.save()
        with self.assertRaisesRegex(m.MaintenanceError, "only to .sql.gz"):
            m.restore(self.config, archive.name, True, "app", "2.32.1")
        self.assertFalse(self.dropped())

    def test_legacy_sql_restores_after_preflight(self):
        name = "backup_2026_11_15T01_00_00.sql.gz"
        sql = "--\n-- PostgreSQL database dump\n--\n-- Dumped from database version 18.6\nCREATE TABLE products (id integer);\n"
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(sql.encode())
        m.restore(self.config, name, True, "app")
        commands = [args for args, _, _ in self.fake.calls]
        self.assertTrue(any(args[0] == "psql" and any(a.startswith("--file=") for a in args)
                            for args in commands))
        self.assertTrue(self.dropped())
        self.assertTrue((self.root / name).exists())

    def test_legacy_sql_rejects_timescale_on_plain_image_without_drop(self):
        name = "old.sql.gz"
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(b"-- PostgreSQL database dump\n-- Dumped from database version 18.6\nCREATE EXTENSION timescaledb;\n")
        with self.assertRaisesRegex(m.MaintenanceError, "legacy-timescaledb-version"):
            m.restore(self.config, name, True, "app")
        self.assertFalse(self.dropped())

    def test_legacy_sql_rejects_truncated_gzip_and_wrong_major(self):
        name = "old.sql.gz"
        (self.root / name).write_bytes(b"broken")
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, name, True, "app")
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(b"-- PostgreSQL database dump\n-- Dumped from database version 17.12\n")
        with self.assertRaisesRegex(m.MaintenanceError, "major versions"):
            m.restore(self.config, name, True, "app")
        self.assertFalse(self.dropped())

    def test_legacy_sql_failure_reports_partial_target(self):
        name = "old.sql.gz"
        with gzip.open(self.root / name, "wb") as handle:
            handle.write(b"-- PostgreSQL database dump\n-- Dumped from database version 18.6\n")
        self.fake.fail = lambda args, _: args[0] == "psql" and any(a.startswith("--file=") for a in args)
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, name, True, "app")
        self.assertIn("RESTORE FAILED", self.stderr.getvalue())
        self.assertTrue((self.root / name).exists())

    def test_legacy_sql_rejects_path_traversal(self):
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, "../old.sql.gz", True, "app")
        self.assertFalse(self.dropped())

    def test_timescale_missing_preload_fails_before_drop(self):
        self.fake.source["extensions"]["timescaledb"] = "2.test"
        self.fake.target["extension_versions"].append("timescaledb=2.test")
        archive = self.save()
        with self.assertRaisesRegex(m.MaintenanceError, "preloaded"):
            m.restore(self.config, archive.name, True, "app")
        self.assertFalse(self.dropped())

    def test_timescale_failure_does_not_start_background_workers(self):
        self.fake.source["extensions"]["timescaledb"] = "2.test"
        self.fake.target["extension_versions"].append("timescaledb=2.test")
        self.fake.target["preload"] = "timescaledb,pg_stat_statements"
        archive = self.save()
        self.fake.fail = lambda args, _: args[0] == "pg_restore" and any("objects.list" in a for a in args)
        with self.assertRaises(m.MaintenanceError):
            m.restore(self.config, archive.name, True, "app")
        self.assertFalse(any(sql == "SELECT timescaledb_post_restore();" for _, _, sql in self.fake.calls))

    def test_paths_and_unmanaged_formats_rejected(self):
        for name in ("../secret.dump", "/tmp/app.dump", "app.sql.gz", "x.dump;echo", "x\ndump.dump"):
            with self.subTest(name=name), self.assertRaises(m.MaintenanceError):
                m.load_backup(self.root, name)

    def test_symlink_archive_rejected(self):
        archive = self.save()
        target = self.root / "real"
        archive.rename(target)
        archive.symlink_to(target)
        with self.assertRaises(m.MaintenanceError):
            m.load_backup(self.root, archive.name)

    def test_symlink_manifest_rejected(self):
        archive = self.save()
        manifest = self.root / (archive.name + ".json")
        target = self.root / "real.json"
        manifest.rename(target)
        manifest.symlink_to(target)
        with self.assertRaises(m.MaintenanceError):
            m.load_backup(self.root, archive.name)

    def test_invalid_manifest_rejected(self):
        cases = [{"schema": 99}, {"sha256": "bad"}, {"archive": "other.dump"},
                 {"bytes": True}, {"bytes": 999}, {"roles": "admin"},
                 {"server_version_num": "18.7"}, {"created_at": "2026-01-01"},
                 {"extensions": []}, {"prefix": "different"}]
        for changes in cases:
            with self.subTest(changes=changes):
                archive = self.save()
                original = (self.root / (archive.name + ".json")).read_text()
                self.replace_manifest(archive, **changes)
                with self.assertRaises(m.MaintenanceError):
                    m.load_backup(self.root, archive.name)
                (self.root / (archive.name + ".json")).write_text(original)


class PureTests(unittest.TestCase):
    def test_configuration_honors_backup_environment(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {
            "POSTGRES_DB": "app", "BACKUP_DIR": directory, "BACKUP_FILE_PREFIX": "nightly"}, clear=True):
            config = m.Config.load()
            # Temporary roots can have symlinked parents (e.g. /var on macOS).
            self.assertEqual(config.directory, Path(directory).resolve())
            self.assertTrue(config.stem.startswith("nightly_app-"))

    def test_configuration_resolves_symlinked_parent_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            parent = root / "real"
            parent.mkdir()
            alias = root / "alias"
            alias.symlink_to(parent, target_is_directory=True)
            # Exercise existing and not-yet-created backup directories.
            for exists in (False, True):
                backup = parent / ("existing" if exists else "new")
                if exists:
                    backup.mkdir()
                configured = alias / backup.name
                with self.subTest(exists=exists), mock.patch.dict(os.environ, {
                        "POSTGRES_DB": "app", "BACKUP_DIR": str(configured)}, clear=True):
                    config = m.Config.load()
                    self.assertEqual(config.directory, backup)
                    self.assertNotEqual(config.directory, configured)
                    self.assertEqual(config.directory.exists(), exists)

    def test_configuration_rejects_symlinked_backup_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target = root / "real"
            target.mkdir()
            link = root / "backups"
            link.symlink_to(target, target_is_directory=True)
            with mock.patch.dict(os.environ, {
                    "POSTGRES_DB": "app", "BACKUP_DIR": str(link)}, clear=True):
                with self.assertRaisesRegex(m.MaintenanceError, "non-symlink"):
                    m.Config.load()

    def test_backup_directory_cannot_bypass_pgdata_with_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            parent = root / "real"
            parent.mkdir()
            alias = root / "alias"
            alias.symlink_to(parent, target_is_directory=True)
            data = parent / "data"
            data.mkdir()
            (data / "backups").mkdir()
            # Normalize both settings: either one may use an aliased parent.
            for pgdata, backup_parent in ((data, alias / "data"), (alias / "data", data)):
                for backup in (backup_parent, backup_parent / "backups"):
                    with self.subTest(pgdata=pgdata, backup=backup), mock.patch.dict(os.environ, {
                            "POSTGRES_DB": "app", "PGDATA": str(pgdata),
                            "BACKUP_DIR": str(backup)}, clear=True):
                        with self.assertRaisesRegex(m.MaintenanceError, "outside PGDATA"):
                            m.Config.load()

    def test_bad_database_names(self):
        for name in ("", "a" * 64, "line\nbreak"):
            with self.subTest(name=name), mock.patch.dict(os.environ, {"POSTGRES_DB": name}, clear=True):
                with self.assertRaises(m.MaintenanceError):
                    m.Config.load()

    def test_bad_directories(self):
        for directory in ("relative", "/"):
            with self.subTest(directory=directory), mock.patch.dict(os.environ, {
                    "POSTGRES_DB": "app", "BACKUP_DIR": directory}, clear=True):
                with self.assertRaises(m.MaintenanceError):
                    m.Config.load()

    def test_backup_directory_cannot_be_pgdata(self):
        with mock.patch.dict(os.environ, {"POSTGRES_DB": "app", "PGDATA": "/data",
                                         "BACKUP_DIR": "/data/backups"}, clear=True):
            with self.assertRaises(m.MaintenanceError):
                m.Config.load()

    def test_bad_prefix_rejected(self):
        with mock.patch.dict(os.environ, {"POSTGRES_DB": "app", "BACKUP_FILE_PREFIX": "../x"}, clear=True):
            with self.assertRaises(m.MaintenanceError):
                m.Config.load()

    def test_prefix_slug_collisions_are_separated(self):
        self.assertNotEqual(m.scope_stem("a b", "backup"), m.scope_stem("a_b", "backup"))

    def test_password_file_and_pgpass(self):
        with tempfile.TemporaryDirectory() as directory:
            secret = Path(directory) / "password"
            secret.write_text("secret\n")
            config = m.Config("app", Path(directory), "backup", {
                "POSTGRES_USER": "app_admin", "POSTGRES_PASSWORD_FILE": str(secret)})
            self.assertEqual(config.connection_env()["PGPASSWORD"], "secret")
            config = dataclasses.replace(config, env={"PGUSER": "admin", "PGPASSFILE": "/run/secrets/pgpass"})
            self.assertNotIn("PGPASSWORD", config.connection_env())
            self.assertEqual(config.connection_env()["PGPASSFILE"], "/run/secrets/pgpass")

    def test_password_conflict(self):
        config = m.Config("app", Path("/backups"), "backup", {"POSTGRES_USER": "admin",
                          "POSTGRES_PASSWORD": "secret", "POSTGRES_PASSWORD_FILE": "/secret"})
        with self.assertRaises(m.MaintenanceError):
            config.connection_env()

    def test_connection_preserves_tls(self):
        config = m.Config("app", Path("/backups"), "backup", {
            "POSTGRES_USER": "admin", "POSTGRES_HOST": "db", "POSTGRES_PORT": "5433", "PGSSLMODE": "verify-full"})
        env = config.connection_env()
        self.assertEqual((env["PGHOST"], env["PGPORT"], env["PGSSLMODE"]), ("db", "5433", "verify-full"))

    def test_libpq_and_sql_quoting(self):
        self.assertEqual(m.db_connection("x' host=evil"), "dbname='x\\' host=evil'")
        self.assertEqual(m.sql_identifier('a"b'), '"a""b"')
        self.assertEqual(m.sql_literal("a'b\\c"), "E'a''b\\\\c'")

    def test_restore_preflight_rejects_missing_requirements(self):
        cases = [{"roles": []}, {"tablespaces": []}, {"can_create": False},
                 {"server_version_num": 180006}, {"server_version_num": 190001},
                 {"extension_versions": []}, {"extensions": {"plpgsql": "2.0"}}]
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(m.MaintenanceError):
                m.restore_preflight(SOURCE, dict(TARGET, **changes))

    def test_restore_preflight_accepts_same_or_newer_patch(self):
        m.restore_preflight(SOURCE, TARGET)
        m.restore_preflight(SOURCE, dict(TARGET, server_version_num=180008))

    def test_fake_pg_restore_applies_create_selection(self):
        fake = FakePostgres()
        hidden = fake(["pg_restore", "--list", "archive.dump"], {})
        self.assertNotIn("DATABASE -", hidden)
        self.assertNotIn("DATABASE PROPERTIES", hidden)
        self.assertNotIn("ACL - DATABASE", hidden)
        self.assertIn("TABLE DATA", hidden)
        shown = fake(["pg_restore", "--create", "--list", "archive.dump"], {})
        self.assertEqual(shown, TOC)

    def test_toc_accepts_database_without_user_objects(self):
        for toc in (EMPTY_TOC, EMPTY_TOC + DATABASE_PROPERTIES_TOC):
            with self.subTest(toc=toc):
                database, objects = m.split_toc(toc)
                self.assertIn("DATABASE - app", database)
                self.assertEqual(objects, "")
                self.assertNotIn(";     dbname", database)

    def test_toc_rejects_malformed_noncomment_lines(self):
        for line in ("unrecognized entry", "9; invalid catalog entry", "0; 1 1 TABLE public x admin"):
            with self.subTest(line=line), self.assertRaisesRegex(m.MaintenanceError, "Malformed"):
                m.split_toc(TOC + line + "\n")

    def test_toc_rejects_duplicate_entry_ids(self):
        with self.assertRaisesRegex(m.MaintenanceError, "Duplicate"):
            m.split_toc(TOC + "7; 0 0 TABLE DATA public another app_admin\n")

    def test_toc_preserves_database_security_labels(self):
        database, objects = m.split_toc(TOC + "8; 0 0 SECURITY LABEL - DATABASE app app_admin\n")
        self.assertIn("SECURITY LABEL - DATABASE", database)
        self.assertNotIn("SECURITY LABEL - DATABASE", objects)

    def test_toc_separates_database_properties_from_objects(self):
        database, objects = m.split_toc(TOC)
        self.assertIn("DATABASE PROPERTIES", database)
        self.assertIn("ACL - DATABASE", database)
        self.assertNotIn("TABLE DATA", database)
        self.assertIn("TABLE DATA", objects)

    def test_toc_requires_exactly_one_database(self):
        for toc in ("", TOC.replace("DATABASE - app", "IGNORED - app"), TOC + "8; 1 1 DATABASE - other admin\n"):
            with self.subTest(toc=toc), self.assertRaises(m.MaintenanceError):
                m.split_toc(toc)

    def test_subprocess_failure_is_nonzero_error(self):
        with mock.patch("subprocess.run", side_effect=subprocess.CalledProcessError(7, ["pg_restore"])):
            with self.assertRaisesRegex(m.MaintenanceError, "exit 7"):
                m.run(["pg_restore"], {})

    def test_subprocess_never_uses_shell(self):
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "ok")) as call:
            self.assertEqual(m.run(["psql", "literal;not-shell"], {}), "ok")
            self.assertNotIn("shell", call.call_args.kwargs)
            self.assertEqual(call.call_args.args[0], ["psql", "literal;not-shell"])

    def test_cli_returns_failure_for_invalid_environment(self):
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(["backup"]), 1)


if __name__ == "__main__":
    unittest.main()
