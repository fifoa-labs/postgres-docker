#!/usr/bin/env python3
"""Build locally, validate disposable images, and deliberately promote exact digests."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / ".artifacts"


class BuildError(Exception):
    pass


def execute(args: list[str], capture: bool = False) -> str:
    result = subprocess.run(args, cwd=ROOT, text=True, check=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout.strip() if capture else ""


def matrix() -> dict:
    data = json.loads((ROOT / "versions.json").read_text())
    if data.get("schema") != 1 or set(data["postgres"]) != {"15", "16", "17", "18"}:
        raise BuildError("Invalid supported-version matrix.")
    if not re.fullmatch(r"[0-9a-f]{40}", data["wal2json"]["commit"]):
        raise BuildError("wal2json must be pinned to a full commit SHA.")
    if data["platforms"] != ["linux/amd64", "linux/arm64"]:
        raise BuildError("The release contract requires AMD64 and ARM64.")
    gosu = data.get("gosu")
    if not isinstance(gosu, dict):
        raise BuildError("gosu requires an exact version, source commit and both binary checksums.")
    version = gosu.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[1-9]\d*\.\d+(?:\.\d+)?", version):
        raise BuildError("gosu version must be an exact release.")
    if tuple(map(int, version.split("."))) < (1, 20):
        raise BuildError("gosu must be 1.20 or newer; older binaries contain the unpatched user parser.")
    commit = gosu.get("commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise BuildError("gosu license source must be pinned to a full commit SHA.")
    checksums = gosu.get("sha256")
    if (not isinstance(checksums, dict) or set(checksums) != {"amd64", "arm64"}
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                   for value in checksums.values())
            or checksums["amd64"] == checksums["arm64"]):
        raise BuildError("gosu requires distinct SHA-256 pins for AMD64 and ARM64.")
    for major, config in data["postgres"].items():
        if not re.fullmatch(re.escape(major) + r"\.\d+", config["version"]):
            raise BuildError("PostgreSQL versions must be exact minor releases.")
        expected = f"docker.io/postgres:{config['version']}-bookworm"
        if config["base_image"] != expected and not re.fullmatch(re.escape(expected) + r"@sha256:[0-9a-f]{64}", config["base_image"]):
            raise BuildError("Base image must match the selected Bookworm PostgreSQL version.")
        ts = config["timescaledb"]
        if ts is not None and (not re.fullmatch(r"[0-9a-f]{40}", ts.get("commit", ""))
                               or not ts.get("version") or not ts.get("compatibility_source")):
            raise BuildError("TimescaleDB requires a commit, version and compatibility source.")
    return data


def settings(major: int, variant: str) -> tuple[dict, dict, str]:
    data = matrix()
    config = data["postgres"][str(major)]
    if variant == "timescaledb" and config["timescaledb"] is None:
        raise BuildError(data["timescaledb_status"])
    repository = os.environ.get("IMAGE_REPOSITORY", data["image_repository"])
    if not re.fullmatch(r"[a-z0-9][a-z0-9._:/-]*", repository) or "@" in repository or ":" in repository.rsplit("/", 1)[-1]:
        raise BuildError("IMAGE_REPOSITORY must be a registry/repository, without a tag or digest.")
    return data, config, repository


def suffix(variant: str) -> str:
    return "-timescaledb" if variant == "timescaledb" else ""


def local_image(major: int, variant: str) -> str:
    _, config, repository = settings(major, variant)
    return f"{repository}:{config['version']}{suffix(variant)}-dev"


def git_revision() -> str:
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return result.stdout.strip() if result.returncode == 0 else "uncommitted"


def build_command(major: int, variant: str, tag: str, push: bool, platform: str | None = None) -> list[str]:
    data, config, _ = settings(major, variant)
    command = ["docker", "buildx", "build", "--pull", "--target", variant,
               "--file", "postgres/Dockerfile", "--tag", tag,
               "--build-arg", "POSTGRES_IMAGE=" + config["base_image"],
               "--build-arg", "POSTGRES_EXPECTED=" + config["version"],
               "--build-arg", "WAL2JSON_COMMIT=" + data["wal2json"]["commit"],
               "--build-arg", "REVISION=" + git_revision(),
               "--build-arg", "GOSU_RELEASE=" + data["gosu"]["version"],
               "--build-arg", "GOSU_COMMIT=" + data["gosu"]["commit"],
               "--build-arg", "GOSU_AMD64_SHA256=" + data["gosu"]["sha256"]["amd64"],
               "--build-arg", "GOSU_ARM64_SHA256=" + data["gosu"]["sha256"]["arm64"]]
    if variant == "timescaledb":
        command += ["--build-arg", "TIMESCALEDB_COMMIT=" + config["timescaledb"]["commit"]]
    if push:
        command += ["--push", "--platform", ",".join(data["platforms"]),
                    "--provenance=mode=max", "--sbom=true"]
    else:
        command += ["--load"]
        if platform:
            command += ["--platform", platform]
    return command + ["."]


# Runs only in a new disposable container, with no application mounts or secrets.
GOSU_PROBE = """
import hashlib, json, os, pathlib, pwd, subprocess

def output(*args):
    return subprocess.check_output(args, text=True).strip()

user = pwd.getpwnam("postgres")
print(json.dumps({
    "arch": output("dpkg", "--print-architecture"),
    "version": output("gosu", "--version").split()[0],
    "env_version": os.environ.get("GOSU_VERSION"),
    "sha256": hashlib.sha256(pathlib.Path("/usr/local/bin/gosu").read_bytes()).hexdigest(),
    "expected_uid": user.pw_uid,
    "expected_gid": user.pw_gid,
    "uid": int(output("gosu", "postgres", "id", "-u")),
    "gid": int(output("gosu", "postgres", "id", "-g")),
    "numeric_uid": int(output("gosu", "65534:65534", "id", "-u")),
    "numeric_gid": int(output("gosu", "65534:65534", "id", "-g")),
    "child_exit": subprocess.run(["gosu", "postgres", "python3", "-c", "raise SystemExit(23)"]).returncode,
    "missing_user_exit": subprocess.run(["gosu", "fifoa-missing-user", "id"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode,
    "license": pathlib.Path("/usr/local/share/licenses/gosu/LICENSE").is_file(),
}))
"""


def check_gosu(image: str, platform: str | None = None) -> None:
    """Check the actual binary and privilege switching before the database suite."""
    expected = matrix()["gosu"]
    command = ["docker", "run", "--rm", "--network", "none", "--read-only",
               "--user", "0:0", "--entrypoint", "python3"]
    if platform:
        command += ["--platform", platform]
    command += [image, "-B", "-c", GOSU_PROBE]
    result = json.loads(execute(command, True))
    if not isinstance(result, dict):
        raise BuildError("Invalid gosu runtime-check response.")
    arch = result.get("arch")
    if not isinstance(arch, str) or arch not in expected["sha256"]:
        raise BuildError("Unsupported gosu runtime architecture.")
    if platform and platform != "linux/" + arch:
        raise BuildError("gosu runtime architecture differs from the requested platform.")
    if (result.get("version") != expected["version"]
            or result.get("env_version") != expected["version"]
            or result.get("sha256") != expected["sha256"][arch]):
        raise BuildError("gosu runtime binary/version differs from the reviewed matrix pins.")
    if (type(result.get("expected_uid")) is not int or result["expected_uid"] <= 0
            or type(result.get("expected_gid")) is not int or result["expected_gid"] <= 0
            or result.get("uid") != result["expected_uid"]
            or result.get("gid") != result["expected_gid"]
            or result.get("numeric_uid") != 65534 or result.get("numeric_gid") != 65534
            or result.get("child_exit") != 23 or result.get("missing_user_exit") != 1
            or result.get("license") is not True):
        raise BuildError("gosu user switching, exit propagation or license check failed.")
    print(f"PASS pinned gosu {expected['version']} checksum, user switching and exit behavior (linux/{arch})", flush=True)


def test_image(image: str, version: str, variant: str, platform: str | None = None) -> None:
    check_gosu(image, platform)
    command = [sys.executable, "tests/integration.py", "--image", image,
               "--version", version, "--variant", variant]
    if platform:
        command += ["--platform", platform]
    execute(command)


def release_context(confirmation: str) -> tuple[str, str]:
    if os.environ.get("CONFIRM") != confirmation:
        raise BuildError(f"Explicit approval required: CONFIRM={confirmation}")
    release = os.environ.get("RELEASE", "")
    if not re.fullmatch(r"\d{8}\.\d+", release):
        raise BuildError("Set RELEASE=YYYYMMDD.N (for example 20261115.1).")
    if execute(["git", "branch", "--show-current"], True) != "main":
        raise BuildError("Registry releases must originate from reviewed main, not a feature branch.")
    if execute(["git", "status", "--porcelain"], True):
        raise BuildError("Release requires a clean working tree.")
    revision = git_revision()
    remote = execute(["git", "ls-remote", "--exit-code", "origin", "refs/heads/main"], True).split()[0]
    if revision != remote:
        raise BuildError("Local main does not match GitHub main. Fetch and reconcile first.")
    return release, revision


def require_new_tag(tag: str) -> None:
    result = subprocess.run(["docker", "buildx", "imagetools", "inspect", tag], cwd=ROOT,
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode == 0:
        raise BuildError(f"Refusing to overwrite an existing revision/candidate tag: {tag}")
    if re.search(r"unauthorized|denied|forbidden", result.stderr, re.I) or not re.search(r"not found|manifest unknown|NAME_UNKNOWN", result.stderr, re.I):
        raise BuildError("Cannot confirm the tag is absent; check registry access before publishing.\n" + result.stderr)


def receipt_path(major: int, variant: str, release: str) -> Path:
    return ARTIFACTS / f"release-{major}-{variant}-{release}.json"


def save_receipt(path: Path, receipt: dict) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2) + "\n")
    temporary.replace(path)


def candidate(major: int, variant: str) -> None:
    release, revision = release_context("publish")
    _, config, repository = settings(major, variant)
    tag = f"{repository}:{config['version']}{suffix(variant)}-rc-{release}-{revision[:12]}"
    require_new_tag(tag)
    execute([sys.executable, "tools/check.py"])
    execute([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"])
    ARTIFACTS.mkdir(exist_ok=True)
    metadata = ARTIFACTS / f"build-{major}-{variant}.json"
    command = build_command(major, variant, tag, True)
    command[-1:-1] = ["--metadata-file", str(metadata)]
    execute(command)
    digest = json.loads(metadata.read_text())["containerimage.digest"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise BuildError("Buildx did not return a valid image digest.")
    receipt = dict(schema=1, major=major, variant=variant, release=release, commit=revision,
                   version=config["version"], repository=repository, tag=tag, digest=digest,
                   matrix_sha256=hashlib.sha256((ROOT / "versions.json").read_bytes()).hexdigest(), verified=[])
    save_receipt(receipt_path(major, variant, release), receipt)
    print(f"Candidate only: {repository}@{digest}\nNo production aliases changed. Run verify next.")


def load_receipt(major: int, variant: str, confirmation: str) -> tuple[Path, dict]:
    release, revision = release_context(confirmation)
    _, config, repository = settings(major, variant)
    path = receipt_path(major, variant, release)
    receipt = json.loads(path.read_text())
    expected = {"schema": 1, "major": major, "variant": variant, "release": release,
                "commit": revision, "version": config["version"], "repository": repository,
                "matrix_sha256": hashlib.sha256((ROOT / "versions.json").read_bytes()).hexdigest()}
    if any(receipt.get(k) != v for k, v in expected.items()) or not re.fullmatch(r"sha256:[0-9a-f]{64}", receipt.get("digest", "")):
        raise BuildError("Release receipt does not match this checked-out source/configuration.")
    return path, receipt


def verify(major: int, variant: str) -> None:
    path, receipt = load_receipt(major, variant, "verify")
    receipt["verified"] = []
    save_receipt(path, receipt)
    for platform in matrix()["platforms"]:
        test_image(receipt["repository"] + "@" + receipt["digest"], receipt["version"], variant, platform)
        receipt["verified"].append(platform)
        save_receipt(path, receipt)
    print("Both architectures passed against the candidate digest. No production aliases changed.")


def promote(major: int, variant: str) -> None:
    _, receipt = load_receipt(major, variant, "release")
    if receipt["verified"] != matrix()["platforms"]:
        raise BuildError("Both candidate architectures must pass verify before promotion.")
    repository, version, release = receipt["repository"], receipt["version"], receipt["release"]
    ending = suffix(variant)
    revision_tag = f"{repository}:{version}{ending}-r{release}"
    require_new_tag(revision_tag)
    tags = [revision_tag, f"{repository}:{version}{ending}", f"{repository}:{major}{ending}"]
    if major == matrix()["default_major"]:
        tags.append(f"{repository}:latest{ending}")
    command = ["docker", "buildx", "imagetools", "create"]
    for tag in tags:
        command += ["--tag", tag]
    command += [repository + "@" + receipt["digest"]]
    execute(command)
    print("Promoted the tested digest (no rebuild):\n" + "\n".join(tags))



def push(majors: list[int], variants: list[str] | None = None) -> None:
    """Publish stable multiarch tags directly, without release candidates."""
    if variants is None:
        variants = ["postgres"]
    if execute(["git", "status", "--porcelain"], True):
        raise BuildError("Publishing requires a clean working tree.")
    execute([sys.executable, "tools/check.py"])
    execute([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"])
    for variant in variants:
        for major in majors:
            data, config, repository = settings(major, variant)
            version = config["version"]
            ending = suffix(variant)
            tags = [f"{repository}:{version}{ending}", f"{repository}:{major}{ending}"]
            if major == data["default_major"]:
                tags.append(f"{repository}:latest{ending}")
            command = build_command(major, variant, tags[0], True)
            for tag in tags[1:]:
                command[-1:-1] = ["--tag", tag]
            execute(command)
            execute(["docker", "buildx", "imagetools", "inspect", tags[0]])
            print("Published stable tags: " + ", ".join(tags), flush=True)


def development(action: str, major: int, variant: str) -> None:
    env = dict(os.environ)
    env_file = Path(env.get("ENV_FILE", ".env"))
    if not env_file.is_absolute():
        env_file = ROOT / env_file
    if not env_file.is_file():
        raise BuildError("Create .env from .env.example and set a local password before using the development stack.")
    env.update(ENV_FILE=str(env_file), POSTGRES_IMAGE=local_image(major, variant),
               POSTGRES_DATA_TARGET="/var/lib/postgresql" if major >= 18 else "/var/lib/postgresql/data",
               BACKUP_BIND_DIR=f"./data/backups/{major}-{variant}",
               POSTGRES_PRELOAD_LIBRARIES=("timescaledb," if variant == "timescaledb" else "") + "pg_stat_statements,auto_explain")
    command = ["docker", "compose", "--project-name", f"postgres-docker-dev-{major}-{variant}",
               "--env-file", str(env_file), "--file", "compose.yaml"]
    command += {"up": ["up", "-d", "--wait", "postgres"], "down": ["down"],
                "logs": ["logs", "--tail=150", "postgres"]}[action]
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["matrix", "build", "test", "candidate", "verify", "promote", "push", "up", "down", "logs"])
    parser.add_argument("--major", type=int, choices=[15, 16, 17, 18], default=18)
    parser.add_argument("--variant", choices=["postgres", "timescaledb"], default="postgres")
    parser.add_argument("--platform", choices=["linux/amd64", "linux/arm64"])
    parser.add_argument("--image", help="Optional exact image/digest for test.")
    parser.add_argument("--all", action="store_true", help="Publish all supported PostgreSQL majors.")
    args = parser.parse_args()
    try:
        if args.action == "matrix":
            print(json.dumps(matrix(), indent=2))
            return 0
        if args.action == "push":
            push([15, 16, 17, 18] if args.all else [args.major], [args.variant])
            return 0
        _, config, _ = settings(args.major, args.variant)
        if args.action in {"up", "down", "logs"}:
            development(args.action, args.major, args.variant)
        elif args.action == "build":
            execute(build_command(args.major, args.variant, local_image(args.major, args.variant), False, args.platform))
        elif args.action == "test":
            test_image(args.image or local_image(args.major, args.variant), config["version"], args.variant, args.platform)
        elif args.action == "candidate":
            candidate(args.major, args.variant)
        elif args.action == "verify":
            verify(args.major, args.variant)
        else:
            promote(args.major, args.variant)
    except (BuildError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
