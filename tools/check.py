#!/usr/bin/env python3
"""Dependency-free repository validation; no Docker daemon or registry writes."""
import ast
from pathlib import Path
import sys
import images


def main() -> int:
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 or newer is required.")
    root = Path(__file__).resolve().parents[1]
    images.matrix()
    count = 0
    for directory in ("postgres", "tools", "tests"):
        for path in (root / directory).glob("*.py"):
            ast.parse(path.read_text(), filename=str(path))
            count += 1
    for path in ("AGENTS.md", "README.md", "Makefile", "compose.yaml", ".dockerignore",
                 "docs/ARCHITECTURE.md", "docs/OPERATIONS.md", "docs/DEVELOPMENT.md",
                 "docs/RELEASING.md", "docs/TIMESCALEDB.md", "postgres/Dockerfile",
                 "tools/pre_push.py", "tests/test_pre_push.py"):
        if not (root / path).is_file() or not (root / path).stat().st_size:
            raise SystemExit(f"Missing required file: {path}")
    print(f"Repository structure, version matrix and {count} Python source files validated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
