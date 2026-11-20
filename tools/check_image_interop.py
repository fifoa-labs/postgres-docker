#!/usr/bin/env python3
"""Cross-image backup compatibility drill: exclusively disposable Docker resources."""
from __future__ import annotations

import argparse
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import uuid


class CompatibilityError(Exception):
    """A compatibility step failed; no application resources were involved."""


def docker(*args: str, check: bool = True) -> str:
    command = ["docker", *args]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if check and result.returncode:
        raise CompatibilityError(
            f"{' '.join(command[:3])} failed (exit {result.returncode}): "
            f"{result.stderr[-1200:]}"
        )
    return result.stdout.strip()


def psql(container: str, database: str, sql: str) -> str:
    return docker("exec", container, "psql", "-X", "-qAt", "--no-password",
                  "-v", "ON_ERROR_STOP=1", "-U", "compat_admin", "-d", database,
                  "-c", sql)


def ready(container: str) -> None:
    for _ in range(90):
        if docker("exec", container, "psql", "-X", "-qAt", "-U", "compat_admin",
                  "-d", "compatdb", "-c", "SELECT 1", check=False) == "1":
            return
        time.sleep(1)
    raise CompatibilityError(f"Disposable container {container} did not initialize.")


def unique_file(folder: Path, prefix: str, suffix: str) -> str:
    matches = sorted(folder.glob(prefix + "*" + suffix))
    if len(matches) != 1 or not matches[0].is_file():
        raise CompatibilityError(f"Expected exactly one {prefix}*{suffix} backup.")
    return matches[0].name


def verify(container: str) -> None:
    actual = psql(container, "compatdb",
                  "SELECT count(*) FROM public.compat_items "
                  "WHERE id=42 AND payload='cross-image';")
    if actual != "1":
        raise CompatibilityError(f"Missing expected data in {container}.")
    value = psql(container, "compatdb", "SELECT last_value FROM public.compat_seq;")
    if value != "73":
        raise CompatibilityError(f"Sequence state differs in {container}.")
    grant = psql(container, "compatdb",
                 "SELECT has_table_privilege('compat_reader', "
                 "'public.compat_items', 'SELECT');")
    if grant != "t":
        raise CompatibilityError(f"Expected restored SELECT grant in {container}.")


def version(container: str) -> int:
    return int(psql(container, "compatdb", "SHOW server_version_num;"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--major", type=int, choices=(15, 16, 17, 18), required=True,
                        help="PostgreSQL major version shared by both images.")
    parser.add_argument("--legacy-image", required=True,
                        help="Locally available updated huydbui/postgres image.")
    parser.add_argument("--fifoa-image", required=True,
                        help="Locally available compatible FIFOA PostgreSQL image.")
    parser.add_argument("--require-reverse", action="store_true",
                        help="Fail if the legacy target is too old for a FIFOA backup.")
    args = parser.parse_args()

    for label, image in (("legacy", args.legacy_image), ("FIFOA", args.fifoa_image)):
        if not image or any(ch.isspace() for ch in image) or image.startswith("-"):
            parser.error(f"Invalid {label} image reference.")
        # Never fetch or build images implicitly, and never select application images.
        docker("image", "inspect", image)

    identifier = uuid.uuid4().hex[:12]
    volumes = [f"pg-compat-source-{identifier}", f"pg-compat-target-{identifier}"]
    containers = [f"pg-compat-source-{identifier}", f"pg-compat-target-{identifier}"]
    with tempfile.TemporaryDirectory(prefix="pg-image-compat-") as temporary:
        root = Path(temporary)
        # Disposable bind mounts must be traversable by the PostgreSQL UID
        # inside Docker Desktop/Linux containers, not just the host user.
        root.chmod(0o711)
        backups = root / "backups"
        backups.mkdir(mode=0o777)
        backups.chmod(0o777)
        credentials = root / "postgres.env"
        credentials.write_text(
            "POSTGRES_USER=compat_admin\n"
            "POSTGRES_DB=compatdb\n"
            f"POSTGRES_PASSWORD={secrets.token_urlsafe(24)}\n"
            "POSTGRES_HOST=127.0.0.1\n"
            "BACKUP_DIR=/backups\n",
            encoding="utf-8",
        )
        credentials.chmod(0o600)
        created_volumes: list[str] = []
        started_containers: list[str] = []
        try:
            for name in volumes:
                docker("volume", "create", name)
                created_volumes.append(name)
            for index, image in enumerate((args.legacy_image, args.fifoa_image)):
                mount = ("/var/lib/postgresql" if args.major == 18
                         else "/var/lib/postgresql/data")
                # Each major gets its official data-directory mount contract.
                docker("run", "-d", "--rm", "--pull=never", "--network=none",
                       "--name", containers[index], "--env-file", str(credentials),
                       "--mount", f"type=volume,src={volumes[index]},dst={mount}",
                       "--mount", f"type=bind,src={backups},dst=/backups",
                       image)
                started_containers.append(containers[index])
            for name in containers:
                ready(name)
            legacy, fifoa = containers
            old_version, new_version = version(legacy), version(fifoa)
            if old_version // 10000 != args.major or new_version // 10000 != args.major:
                raise CompatibilityError("Image PostgreSQL majors do not match --major.")
            if new_version < old_version:
                raise CompatibilityError("FIFOA image is older than the legacy source.")
            has_timescale = psql(legacy, "compatdb",
                "SELECT count(*) FROM pg_extension WHERE extname='timescaledb';") == "1"
            if has_timescale and args.major < 17:
                raise CompatibilityError(
                    "PG15/16 source contains TimescaleDB; native portable export "
                    "is unavailable. A compatible TimescaleDB-enabled target and "
                    "real extension-restore drill are required."
                )

            for name in containers:
                psql(name, "postgres", "CREATE ROLE compat_reader NOLOGIN;")
            psql(legacy, "compatdb", """
                CREATE TABLE public.compat_items (id integer PRIMARY KEY, payload text);
                INSERT INTO public.compat_items VALUES (42, 'cross-image');
                CREATE SEQUENCE public.compat_seq START 73;
                SELECT nextval('public.compat_seq');
                GRANT SELECT ON public.compat_items TO compat_reader;
            """)
            verify(legacy)

            # A full TimescaleDB SQL backup must fail before touching a plain
            # destination. For source databases without the extension, a full
            # legacy restore is expected to succeed instead.
            docker("exec", "-e", "BACKUP_FILE_PREFIX=compat_full",
                   legacy, "backup")
            full_name = unique_file(backups, "compat_full_", ".sql.gz")
            if has_timescale:
                psql(fifoa, "compatdb",
                     "CREATE TABLE public.restore_guard (token integer); "
                     "INSERT INTO public.restore_guard VALUES (99);")
                rejected = subprocess.run(
                    ["docker", "exec", fifoa, "restore", full_name,
                     "--yes", "--confirm-db", "compatdb"],
                    capture_output=True, text=True, check=False,
                )
                if rejected.returncode == 0:
                    raise CompatibilityError("Full TimescaleDB SQL was accepted by a plain target.")
                guard = psql(fifoa, "compatdb", "SELECT token FROM public.restore_guard;")
                if guard != "99":
                    raise CompatibilityError("Legacy full-backup preflight modified the target.")
                print("PASS legacy full Timescale SQL safely rejected by plain target")
            else:
                docker("exec", fifoa, "restore", full_name, "--yes",
                       "--confirm-db", "compatdb")
                verify(fifoa)
                print("PASS legacy full SQL -> FIFOA")

            # Legacy portable SQL -> FIFOA.
            docker("exec", "-e", "BACKUP_FILE_PREFIX=compat_portable",
                   legacy, "backup", "--portable")
            portable_name = unique_file(backups, "compat_portable_", ".sql.gz")
            docker("exec", fifoa, "restore", portable_name, "--yes",
                   "--confirm-db", "compatdb")
            verify(fifoa)
            print("PASS legacy portable .sql.gz -> FIFOA")

            # Legacy managed archive -> FIFOA, including manifest and checksum.
            docker("exec", "-e", "BACKUP_FILE_PREFIX=compat_managed",
                   legacy, "backup", "--modern", "--portable")
            managed_name = unique_file(backups, "compat_managed_", ".dump")
            if not (backups / (managed_name + ".json")).is_file():
                raise CompatibilityError("Missing managed backup manifest.")
            docker("exec", fifoa, "restore", managed_name, "--yes",
                   "--confirm-db", "compatdb")
            verify(fifoa)
            print("PASS legacy managed .dump + .json -> FIFOA")

            # Reverse is blocked by PostgreSQL itself for older target patches.
            # The newer legacy image can participate once TimescaleDB is approved.
            if old_version < new_version:
                if args.require_reverse:
                    raise CompatibilityError("Reverse restore needs legacy PostgreSQL "
                                             "at or above FIFOA's minor version.")
                print("PENDING FIFOA -> legacy: older legacy minor cannot accept a newer dump")
            else:
                docker("exec", "-e", "BACKUP_FILE_PREFIX=compat_fifoa",
                       fifoa, "backup")
                modern_name = unique_file(backups, "compat_fifoa_", ".dump")
                docker("exec", legacy, "restore", "-y", modern_name)
                verify(legacy)
                print("PASS FIFOA managed .dump + .json -> updated legacy")

            print("Cross-image disposable compatibility checks completed.")
            return 0
        finally:
            for name in reversed(started_containers):
                docker("stop", name, check=False)
            for name in reversed(created_volumes):
                docker("volume", "rm", name, check=False)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (CompatibilityError, OSError, ValueError) as exc:
        raise SystemExit(f"COMPATIBILITY CHECK FAILED: {exc}") from exc
