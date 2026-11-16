#!/usr/bin/env python3
"""Read-only developer safeguards; no hooks, Git writes, or Docker daemon calls."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

import images

ROOT = Path(__file__).resolve().parents[1]
BASE_REF = "refs/remotes/origin/main"


class ValidationError(Exception):
    """A failed safeguard, never a reason to silently skip a check."""


def run(arguments: list[str], *, env: dict[str, str], message: str,
        capture: bool = False) -> str:
    try:
        result = subprocess.run(arguments, cwd=ROOT, env=env, text=True, check=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise ValidationError(f"Missing dependency: {arguments[0]}. {message}") from exc
    except subprocess.CalledProcessError as exc:
        for output in (exc.stdout, exc.stderr):
            if output:
                print(output.rstrip(), file=sys.stderr, flush=True)
        raise ValidationError(f"{message} (exit {exc.returncode}).") from exc
    if not capture and result.stdout:
        print(result.stdout.rstrip(), flush=True)
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr, flush=True)
    return result.stdout.strip() if capture else ""


def git(arguments: list[str], message: str, *, capture: bool = False) -> str:
    # Disable optional index refreshes and external diff/textconv helpers.
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    return run(["git", "--no-pager", *arguments], env=env, message=message, capture=capture)


def check_branch() -> None:
    branch = git(["branch", "--show-current"], "Run inside the repository checkout", capture=True)
    if not branch:
        raise ValidationError("Detached HEAD: switch to a feature branch before make pre-push.")
    if branch == "main":
        raise ValidationError("Do not push development directly from main; switch to a feature branch.")
    git(["rev-parse", "--verify", "HEAD^{commit}"], "Create the initial commit first", capture=True)
    print(f"PASS branch safety: {branch}", flush=True)


def check_git_diff() -> None:
    git(["rev-parse", "--verify", BASE_REF + "^{commit}"],
        "origin/main is unavailable. Run git fetch origin main, then retry", capture=True)
    base = git(["merge-base", BASE_REF, "HEAD"],
               "No common ancestor with origin/main. Fetch sufficient history and reconcile the branch",
               capture=True)
    if git(["ls-files", "--unmerged", "-z"], "Cannot inspect merge conflicts", capture=True):
        raise ValidationError("Resolve unmerged files before running pre-push.")
    for label, revisions in (("unstaged", []), ("staged", ["--cached"]),
                             ("committed branch", [base, "HEAD"])):
        git(["diff", "--no-ext-diff", "--no-textconv", "--check", *revisions, "--"],
            f"Fix whitespace/conflict-marker errors in {label} changes")
    untracked = git(["ls-files", "--others", "--exclude-standard", "-z"],
                    "Cannot inspect untracked files", capture=True)
    if untracked:
        count = len([name for name in untracked.split("\0") if name])
        print(f"NOTE: {count} untracked file(s) are outside Git patch checks. "
              "Review and stage intended files, then rerun pre-push.", flush=True)
    print("PASS Git patches: unstaged, staged and committed changes since origin/main's merge base", flush=True)


def compose_environment(major: int, data: dict) -> dict[str, str]:
    # Keep only CLI/plugin discovery and OS settings. Do not inherit application
    # secrets, COMPOSE_FILE/PROFILES/ENV_FILES, or image/deployment overrides.
    allowed = ("PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "TMP", "TEMP",
               "SYSTEMROOT", "WINDIR", "DOCKER_CONFIG", "XDG_CONFIG_HOME")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    version = data["postgres"][str(major)]["version"]
    env.update(COMPOSE_DISABLE_ENV_FILE="1", ENV_FILE=str(ROOT / ".env.example"),
               POSTGRES_IMAGE=f"{data['image_repository']}:{version}-dev",
               POSTGRES_DATA_TARGET="/var/lib/postgresql" if major >= 18 else "/var/lib/postgresql/data",
               BACKUP_BIND_DIR=f"./data/backups/{major}-postgres",
               POSTGRES_PRELOAD_LIBRARIES="pg_stat_statements,auto_explain")
    return env


def check_compose() -> None:
    data = images.matrix()
    for name in (".env.example", "compose.yaml"):
        path = ROOT / name
        if path.is_symlink() or not path.is_file():
            raise ValidationError(f"Expected a regular repository file: {name}")
    for major in sorted(map(int, data["postgres"])):
        command = ["docker", "compose", "--project-directory", str(ROOT),
                   "--project-name", f"postgres-docker-check-{major}",
                   "--env-file", str(ROOT / ".env.example"), "--file", str(ROOT / "compose.yaml"),
                   "config", "--quiet"]
        run(command, env=compose_environment(major, data),
            message=f"Compose validation failed for PostgreSQL {major}; Docker CLI with Compose v2 is required")
        print(f"PASS Compose configuration: PostgreSQL {major} (.env.example only)", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("branch", "git", "compose"))
    args = parser.parse_args(argv)
    try:
        {"branch": check_branch, "git": check_git_diff, "compose": check_compose}[args.check]()
    except (ValidationError, images.BuildError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
