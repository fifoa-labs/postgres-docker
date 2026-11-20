"""Guard the build/publication boundary independently of a Docker installation."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import images


class ImageTests(unittest.TestCase):
    def test_four_exact_postgres_versions(self):
        data = images.matrix()
        self.assertEqual([data["postgres"][m]["version"] for m in ("15", "16", "17", "18")],
                         ["15.20", "16.16", "17.12", "18.7"])

    def test_dockerfile_base_default_matches_version_matrix(self):
        data = images.matrix()
        expected = data["postgres"][str(data["default_major"])]["base_image"]
        # FROM arguments must have a valid global default, even with --build-arg.
        dockerfile = (images.ROOT / "postgres" / "Dockerfile").read_text()
        preamble = dockerfile.split("\nFROM ", 1)[0]
        defaults = [line.partition("=")[2] for line in preamble.splitlines()
                    if line.startswith("ARG POSTGRES_IMAGE=")]
        self.assertEqual(defaults, [expected])

    def test_build_always_overrides_base_default_from_selected_matrix_entry(self):
        data = images.matrix()
        for major in (15, 16, 17, 18):
            for push in (False, True):
                with self.subTest(major=major, push=push), mock.patch.object(
                        images, "git_revision", return_value="a" * 40):
                    command = images.build_command(major, "postgres", "local:test", push)
                    arguments = [command[i + 1] for i, value in enumerate(command)
                                 if value == "--build-arg"]
                    config = data["postgres"][str(major)]
                    self.assertEqual([a for a in arguments if a.startswith("POSTGRES_IMAGE=")],
                                     ["POSTGRES_IMAGE=" + config["base_image"]])
                    self.assertEqual([a for a in arguments if a.startswith("POSTGRES_EXPECTED=")],
                                     ["POSTGRES_EXPECTED=" + config["version"]])

    def test_plain_tag_has_no_standard_suffix(self):
        self.assertEqual(images.local_image(18, "postgres"), "ghcr.io/fifoa-labs/postgres:18.7-dev")

    def test_every_plain_build_is_local_only(self):
        for major in (15, 16, 17, 18):
            with self.subTest(major=major):
                command = images.build_command(major, "postgres", images.local_image(major, "postgres"), False)
                self.assertIn("--load", command)
                self.assertNotIn("--push", command)
                self.assertEqual(command[command.index("--target") + 1], "postgres")
                self.assertFalse(any(a.endswith(":latest") for a in command))

    def test_cross_arch_local_build_is_explicit(self):
        command = images.build_command(18, "postgres", "local:test", False, "linux/amd64")
        self.assertEqual(command[command.index("--platform") + 1], "linux/amd64")

    def test_timescale_build_uses_verified_pinned_source_and_local_tag(self):
        expected = {15: ("2.28.5", "cd9d53559e141b284a0cb2a6610a6e8429b2fe0b"),
                    16: ("2.32.1", "692795d0cf7126e816d1f30b323f24b1473d82e9"),
                    17: ("2.32.1", "692795d0cf7126e816d1f30b323f24b1473d82e9"),
                    18: ("2.32.1", "692795d0cf7126e816d1f30b323f24b1473d82e9")}
        for major, (version, commit) in expected.items():
            with self.subTest(major=major):
                config = images.matrix()["postgres"][str(major)]["timescaledb"]
                self.assertEqual(config["version"], version)
                self.assertEqual(config["commit"], commit)
                tag = images.local_image(major, "timescaledb")
                self.assertEqual(tag, f"ghcr.io/fifoa-labs/postgres:{major}.{images.matrix()['postgres'][str(major)]['version'].split('.')[1]}-timescaledb-dev")
                command = images.build_command(major, "timescaledb", tag, False)
                self.assertIn("--load", command)
                self.assertNotIn("--push", command)
                self.assertIn("TIMESCALEDB_COMMIT=" + commit, command)

    def test_candidate_build_contains_both_architectures_and_attestations(self):
        command = images.build_command(18, "postgres", "candidate:test", True)
        self.assertIn("--push", command)
        self.assertNotIn("--load", command)
        self.assertIn("linux/amd64,linux/arm64", command)
        self.assertIn("--sbom=true", command)

    def test_simple_push_uses_only_stable_tags(self):
        with mock.patch.object(images, "execute", return_value="") as execute, mock.patch.object(images, "build_command", return_value=["docker", "buildx", "build", "--tag", "repo:15.20", "--push", "."]):
            images.push([15])
        build = [c.args[0] for c in execute.call_args_list if c.args[0][:3] == ["docker", "buildx", "build"]]
        self.assertEqual(len(build), 1)
        self.assertIn("repo:15.20", build[0])
        self.assertIn("ghcr.io/fifoa-labs/postgres:15", build[0])
        self.assertNotIn("-rc-", " ".join(build[0]))

    def test_simple_push_timescaledb_uses_stable_suffixes(self):
        with mock.patch.object(images, "execute", return_value="") as execute, mock.patch.object(
                images, "build_command", return_value=["docker", "buildx", "build", "--tag", "repo:18.7-timescaledb", "--push", "."]):
            images.push([18], ["timescaledb"])
        build = [c.args[0] for c in execute.call_args_list
                 if c.args[0][:3] == ["docker", "buildx", "build"]][0]
        self.assertIn("ghcr.io/fifoa-labs/postgres:18-timescaledb", build)
        self.assertIn("ghcr.io/fifoa-labs/postgres:latest-timescaledb", build)
        self.assertNotIn("-rc-", " ".join(build))
        self.assertIn(["docker", "buildx", "imagetools", "inspect",
                       "ghcr.io/fifoa-labs/postgres:18.7-timescaledb"],
                      [c.args[0] for c in execute.call_args_list])

    def test_simple_push_timescaledb_nondefault_omits_latest(self):
        with mock.patch.object(images, "execute", return_value="") as execute, mock.patch.object(
                images, "build_command", return_value=["docker", "buildx", "build", "--tag", "repo:15.20-timescaledb", "--push", "."]):
            images.push([15], ["timescaledb"])
        build = [c.args[0] for c in execute.call_args_list
                 if c.args[0][:3] == ["docker", "buildx", "build"]][0]
        self.assertIn("ghcr.io/fifoa-labs/postgres:15-timescaledb", build)
        self.assertNotIn("latest-timescaledb", " ".join(build))

    def test_simple_push_latest_only_for_default_major(self):
        for major in (17, 18):
            with self.subTest(major=major), mock.patch.object(images, "execute", return_value="") as execute, mock.patch.object(images, "build_command", return_value=["docker", "buildx", "build", "--push", "."]):
                images.push([major])
            build = [c.args[0] for c in execute.call_args_list if c.args[0][:3] == ["docker", "buildx", "build"]][0]
            self.assertEqual("ghcr.io/fifoa-labs/postgres:latest" in build, major == 18)

    def test_release_requires_approval(self):
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(images.BuildError, "Explicit approval"):
            images.release_context("publish")

    def test_release_requires_identifiable_revision(self):
        with mock.patch.dict(os.environ, {"CONFIRM": "publish", "RELEASE": "latest"}, clear=True):
            with self.assertRaisesRegex(images.BuildError, "RELEASE="):
                images.release_context("publish")

    def test_release_refuses_feature_branch(self):
        with mock.patch.dict(os.environ, {"CONFIRM": "publish", "RELEASE": "20261115.1"}, clear=True):
            with mock.patch.object(images, "execute", return_value="feature/work"):
                with self.assertRaisesRegex(images.BuildError, "reviewed main"):
                    images.release_context("publish")

    def test_release_refuses_uncommitted_files(self):
        with mock.patch.dict(os.environ, {"CONFIRM": "publish", "RELEASE": "20261115.1"}, clear=True):
            with mock.patch.object(images, "execute", side_effect=["main", " M README.md"]):
                with self.assertRaisesRegex(images.BuildError, "clean working tree"):
                    images.release_context("publish")

    def test_release_refuses_divergence_from_github(self):
        with mock.patch.dict(os.environ, {"CONFIRM": "publish", "RELEASE": "20261115.1"}, clear=True):
            with mock.patch.object(images, "execute", side_effect=["main", "", "bbbb refs/heads/main"]), mock.patch.object(images, "git_revision", return_value="aaaa"):
                with self.assertRaisesRegex(images.BuildError, "does not match"):
                    images.release_context("publish")

    def test_existing_candidate_tag_is_never_overwritten(self):
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "exists", "")):
            with self.assertRaisesRegex(images.BuildError, "overwrite"):
                images.require_new_tag("repo:revision")

    def test_registry_auth_failure_is_not_treated_as_absence(self):
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "unauthorized")):
            with self.assertRaisesRegex(images.BuildError, "Cannot confirm"):
                images.require_new_tag("repo:revision")

    def test_missing_manifest_allows_new_tag(self):
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "manifest unknown")):
            images.require_new_tag("repo:revision")

    def test_promotion_requires_both_architecture_results(self):
        with mock.patch.object(images, "load_receipt", return_value=(Path("unused"), {"verified": ["linux/arm64"]})):
            with self.assertRaisesRegex(images.BuildError, "Both candidate architectures"):
                images.promote(18, "postgres")

    def test_promotion_uses_tested_digest_without_rebuilding(self):
        receipt = {"verified": ["linux/amd64", "linux/arm64"], "repository": "ghcr.io/fifoa-labs/postgres",
                   "version": "18.7", "release": "20261115.1", "digest": "sha256:" + "a" * 64}
        with mock.patch.object(images, "load_receipt", return_value=(Path("unused"), receipt)), mock.patch.object(images, "require_new_tag"), mock.patch.object(images, "execute") as execute, contextlib.redirect_stdout(io.StringIO()):
            images.promote(18, "postgres")
        command = execute.call_args.args[0]
        self.assertEqual(command[:4], ["docker", "buildx", "imagetools", "create"])
        self.assertEqual(command[-1], "ghcr.io/fifoa-labs/postgres@" + receipt["digest"])
        self.assertIn("ghcr.io/fifoa-labs/postgres:18.7-r20261115.1", command)
        self.assertIn("ghcr.io/fifoa-labs/postgres:latest", command)


if __name__ == "__main__":
    unittest.main()
