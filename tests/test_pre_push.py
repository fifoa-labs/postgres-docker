"""Safeguards use real disposable Git repos; Compose calls never start a daemon."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pre_push as p

SOURCE_ROOT = Path(__file__).resolve().parents[1]


class GitChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "checkout with spaces"
        self.root.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                   GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(p, "ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)
        self.git("init", "-b", "main")
        self.git("config", "core.autocrlf", "false")
        (self.root / "tracked file.txt").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-m", "initial")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("update-ref", p.BASE_REF, self.base)
        self.git("switch", "-c", "feature/checks")
        self.output = io.StringIO()
        for redirect in (contextlib.redirect_stdout(self.output), contextlib.redirect_stderr(io.StringIO())):
            redirect.__enter__()
            self.addCleanup(redirect.__exit__, None, None, None)

    def git(self, *arguments, check=True):
        return subprocess.run(["git", *arguments], cwd=self.root, text=True, check=check,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_feature_branch_passes(self):
        p.check_branch()
        self.assertIn("feature/checks", self.output.getvalue())

    def test_main_is_rejected(self):
        self.git("switch", "main")
        with self.assertRaisesRegex(p.ValidationError, "directly from main"):
            p.check_branch()

    def test_detached_head_is_rejected(self):
        self.git("switch", "--detach")
        with self.assertRaisesRegex(p.ValidationError, "Detached HEAD"):
            p.check_branch()

    def test_git_check_is_allowed_on_main_and_detached_head(self):
        self.git("switch", "main")
        p.check_git_diff()
        self.git("switch", "--detach")
        p.check_git_diff()

    def test_valid_staged_and_unstaged_changes_are_allowed(self):
        path = self.root / "tracked file.txt"
        path.write_text("base\nstaged\n")
        self.git("add", ".")
        path.write_text("base\nstaged\nunstaged\n")
        p.check_git_diff()

    def test_unstaged_whitespace_fails(self):
        (self.root / "tracked file.txt").write_text("base\nbad \n")
        with self.assertRaisesRegex(p.ValidationError, "unstaged"):
            p.check_git_diff()

    def test_staged_whitespace_fails_even_when_worktree_is_fixed(self):
        path = self.root / "tracked file.txt"
        path.write_text("base\nbad \n")
        self.git("add", ".")
        path.write_text("base\ngood\n")
        with self.assertRaisesRegex(p.ValidationError, "staged"):
            p.check_git_diff()

    def test_committed_whitespace_fails_with_clean_worktree(self):
        (self.root / "tracked file.txt").write_text("base\nbad \n")
        self.git("add", ".")
        self.git("commit", "-m", "bad whitespace")
        self.assertEqual(self.git("status", "--porcelain").stdout, "")
        with self.assertRaisesRegex(p.ValidationError, "committed branch"):
            p.check_git_diff()

    def test_upstream_only_changes_are_not_attributed_to_feature(self):
        self.git("switch", "main")
        (self.root / "upstream.txt").write_text("upstream whitespace \n")
        self.git("add", ".")
        self.git("commit", "-m", "upstream")
        self.git("update-ref", p.BASE_REF, self.git("rev-parse", "HEAD").stdout.strip())
        self.git("switch", "feature/checks")
        (self.root / "feature.txt").write_text("good\n")
        self.git("add", ".")
        self.git("commit", "-m", "feature")
        p.check_git_diff()

    def test_missing_origin_main_fails_without_fetching(self):
        self.git("update-ref", "-d", p.BASE_REF)
        with self.assertRaisesRegex(p.ValidationError, "git fetch origin main"):
            p.check_git_diff()
        self.assertNotEqual(self.git("rev-parse", "--verify", p.BASE_REF, check=False).returncode, 0)

    def test_unrelated_histories_fail(self):
        self.git("switch", "--orphan", "unrelated")
        (self.root / "other.txt").write_text("other\n")
        self.git("add", ".")
        self.git("commit", "-m", "other root")
        with self.assertRaisesRegex(p.ValidationError, "No common ancestor"):
            p.check_git_diff()

    def test_unmerged_index_is_rejected(self):
        self.git("switch", "-c", "other", "main")
        (self.root / "tracked file.txt").write_text("other\n")
        self.git("add", ".")
        self.git("commit", "-m", "other")
        self.git("switch", "feature/checks")
        (self.root / "tracked file.txt").write_text("feature\n")
        self.git("add", ".")
        self.git("commit", "-m", "feature")
        self.assertNotEqual(self.git("merge", "other", check=False).returncode, 0)
        with self.assertRaisesRegex(p.ValidationError, "unmerged"):
            p.check_git_diff()

    def test_untracked_files_are_reported_and_not_staged(self):
        (self.root / "new file.txt").write_text("review me \n")
        before = self.git("status", "--porcelain").stdout
        p.check_git_diff()
        self.assertIn("1 untracked", self.output.getvalue())
        self.assertEqual(before, self.git("status", "--porcelain").stdout)

    def test_checks_do_not_change_git_or_worktree(self):
        (self.root / "tracked file.txt").write_text("base\nnew\n")
        self.git("add", ".")
        before = {str(f.relative_to(self.root)): f.read_bytes()
                  for f in self.root.rglob("*") if f.is_file()}
        p.check_branch()
        p.check_git_diff()
        after = {str(f.relative_to(self.root)): f.read_bytes()
                 for f in self.root.rglob("*") if f.is_file()}
        self.assertEqual(before, after)


class ComposeChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "checkout with spaces"
        self.root.mkdir()
        for name in ("versions.json", "compose.yaml", ".env.example"):
            shutil.copyfile(SOURCE_ROOT / name, self.root / name)
        for target in (p, p.images):
            patch = mock.patch.object(target, "ROOT", self.root)
            patch.start()
            self.addCleanup(patch.stop)
        redirect = contextlib.redirect_stdout(io.StringIO())
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def test_all_plain_majors_use_only_quiet_config(self):
        with mock.patch.object(p, "run", return_value="") as run:
            p.check_compose()
        self.assertEqual(run.call_count, 4)
        data = p.images.matrix()
        for major, call in zip((15, 16, 17, 18), run.call_args_list):
            command = call.args[0]
            env = call.kwargs["env"]
            self.assertEqual(command[:2], ["docker", "compose"])
            self.assertEqual(command[-2:], ["config", "--quiet"])
            self.assertEqual(command[command.index("--env-file") + 1], str(self.root / ".env.example"))
            self.assertEqual(command[command.index("--file") + 1], str(self.root / "compose.yaml"))
            self.assertEqual(env["ENV_FILE"], str(self.root / ".env.example"))
            self.assertEqual(env["POSTGRES_IMAGE"], f"ghcr.io/fifoa-labs/postgres:{data['postgres'][str(major)]['version']}-dev")
            expected = "/var/lib/postgresql" if major == 18 else "/var/lib/postgresql/data"
            self.assertEqual(env["POSTGRES_DATA_TARGET"], expected)
            self.assertEqual(env["BACKUP_BIND_DIR"], f"./data/backups/{major}-postgres")
            self.assertEqual(env["POSTGRES_PRELOAD_LIBRARIES"], "pg_stat_statements,auto_explain")

    def test_private_environment_and_compose_overrides_are_not_inherited(self):
        secrets = {"POSTGRES_PASSWORD": "private", "PGPASSWORD": "private", "POSTGRES_HOST_PORT": "1",
                   "ENV_FILE": "/private/production.env", "COMPOSE_FILE": "/private/override.yml",
                   "COMPOSE_ENV_FILES": "/private/production.env", "COMPOSE_PROFILES": "production",
                   "COMPOSE_PROJECT_NAME": "real-app", "IMAGE_REPOSITORY": "private/image",
                   "POSTGRES_IMAGE": "production:latest", "POSTGRES_DATA_TARGET": "/private/data",
                   "BACKUP_BIND_DIR": "/private/backups", "UNKNOWN_SECRET": "private"}
        (self.root / ".env").write_text("DO_NOT_READ=private\n")
        (self.root / "compose.override.yaml").write_text("deliberately invalid override\n")
        with mock.patch.dict(os.environ, secrets), mock.patch.object(p, "run", return_value="") as run:
            p.check_compose()
        for call in run.call_args_list:
            env = call.kwargs["env"]
            self.assertEqual(env["COMPOSE_DISABLE_ENV_FILE"], "1")
            for key, value in secrets.items():
                self.assertNotEqual(env.get(key), value)
            self.assertNotIn("COMPOSE_FILE", env)
            self.assertNotIn("POSTGRES_HOST_PORT", env)
            self.assertNotIn("COMPOSE_PROFILES", env)
        self.assertEqual((self.root / ".env").read_text(), "DO_NOT_READ=private\n")

    def test_configuration_failures_are_not_skipped(self):
        with mock.patch.object(p, "run", side_effect=p.ValidationError("invalid compose")) as run:
            with self.assertRaisesRegex(p.ValidationError, "invalid compose"):
                p.check_compose()
        self.assertEqual(run.call_count, 1)

    def test_missing_example_fails_before_docker(self):
        (self.root / ".env.example").unlink()
        with mock.patch.object(p, "run") as run:
            with self.assertRaisesRegex(p.ValidationError, "regular repository file"):
                p.check_compose()
        run.assert_not_called()

    def test_symlinked_example_is_not_followed(self):
        (self.root / ".env").write_text("secret\n")
        (self.root / ".env.example").unlink()
        (self.root / ".env.example").symlink_to(self.root / ".env")
        with mock.patch.object(p, "run") as run:
            with self.assertRaises(p.ValidationError):
                p.check_compose()
        run.assert_not_called()

    def test_invalid_matrix_fails_before_docker(self):
        (self.root / "versions.json").write_text("invalid json")
        with mock.patch.object(p, "run") as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(p.main(["compose"]), 1)
        run.assert_not_called()

    def test_no_backup_directories_are_created(self):
        with mock.patch.object(p, "run", return_value=""):
            p.check_compose()
        self.assertFalse((self.root / "data").exists())


class ProcessChecks(unittest.TestCase):
    def test_missing_dependency_is_an_error(self):
        with mock.patch.object(p.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(p.ValidationError, "Missing dependency: docker"):
                p.run(["docker", "compose"], env={}, message="Compose is required")

    def test_subprocess_failure_keeps_exit_status(self):
        with mock.patch.object(p.subprocess, "run", side_effect=subprocess.CalledProcessError(7, ["docker"])):
            with self.assertRaisesRegex(p.ValidationError, "exit 7"):
                p.run(["docker"], env={}, message="Compose failed")

    def test_git_disables_optional_writes_and_uses_argv(self):
        with mock.patch.object(p, "run", return_value="feature/example") as run:
            p.git(["branch", "--show-current"], "branch", capture=True)
        self.assertEqual(run.call_args.args[0], ["git", "--no-pager", "branch", "--show-current"])
        self.assertEqual(run.call_args.kwargs["env"]["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(run.call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")

    def test_run_never_uses_shell(self):
        with mock.patch.object(p.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "ok")) as run:
            self.assertEqual(p.run(["git", "version"], env={}, message="git", capture=True), "ok")
        self.assertFalse(run.call_args.kwargs.get("shell", False))
        self.assertTrue(run.call_args.kwargs["check"])

    def test_cli_failure_returns_nonzero_without_success(self):
        with mock.patch.object(p, "check_branch", side_effect=p.ValidationError("blocked")), \
                contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(p.main(["branch"]), 1)
        self.assertIn("ERROR: blocked", error.getvalue())


class MakefileChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        shutil.copyfile(SOURCE_ROOT / "Makefile", self.root / "Makefile")
        self.log = self.root / "calls.jsonl"
        # A command probe tests Make's real sequencing, not real Python checks.
        self.probe = self.root / "python-probe"
        self.probe.write_text("#!/usr/bin/env python3\n"
                              "import json,os,sys\n"
                              "args=sys.argv[1:]\n"
                              "with open(os.environ['PROBE_LOG'],'a') as f: f.write(json.dumps(args)+'\\n')\n"
                              "raise SystemExit(9 if os.environ.get('PROBE_FAIL') in args else 0)\n")
        self.probe.chmod(0o755)

    def make(self, target, fail="", parallel=False):
        env = {k: v for k, v in os.environ.items() if k not in
               {"MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "GNUMAKEFLAGS"}}
        env.update(PROBE_LOG=str(self.log), PROBE_FAIL=fail)
        command = ["make", "--no-print-directory"]
        if parallel:
            command += ["-j8"]
        command += [target, "PYTHON=" + str(self.probe)]
        result = subprocess.run(command, cwd=self.root, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return result, calls

    def test_pre_push_runs_in_order_even_with_parallel_make(self):
        result, calls = self.make("pre-push", parallel=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(calls, [["-B", "tools/pre_push.py", "branch"],
                                 ["-B", "tools/pre_push.py", "git"],
                                 ["-B", "tools/check.py"],
                                 ["-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
                                 ["-B", "tools/pre_push.py", "compose"]])
        self.assertIn("POSTGRES PRE-PUSH CHECK PASSED", result.stdout)
        self.assertIn("integration tests were NOT run", result.stdout)

    def test_each_failed_stage_blocks_later_stages_and_success_banner(self):
        for fail, count in (("branch", 1), ("git", 2), ("tools/check.py", 3),
                            ("unittest", 4), ("compose", 5)):
            with self.subTest(fail=fail):
                self.log.unlink(missing_ok=True)
                result, calls = self.make("pre-push", fail=fail, parallel=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(calls), count)
                self.assertNotIn("PRE-PUSH CHECK PASSED", result.stdout)

    def test_check_stays_independent_of_branch_git_and_compose(self):
        result, calls = self.make("check")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(calls, [["-B", "tools/check.py"],
                                 ["-B", "-m", "unittest", "discover", "-s", "tests", "-v"]])

    def test_help_documents_pre_push_and_individual_checks(self):
        result, calls = self.make("help")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("make pre-push", result.stdout)
        self.assertIn("check-git-diff", result.stdout)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()