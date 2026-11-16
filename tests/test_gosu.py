"""Guard helper pins, real-image probe failures and stable-tag replacement."""
from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import images


class GosuPinsTests(unittest.TestCase):
    def setUp(self):
        self.data = images.matrix()

    def check_matrix(self, data):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "versions.json").write_text(json.dumps(data))
            with mock.patch.object(images, "ROOT", root):
                return images.matrix()

    def test_reviewed_release_and_architecture_checksums(self):
        self.assertEqual(self.data["gosu"], {
            "version": "1.20",
            "commit": "29b939aa5bd4dc588af765b8248f6e39150d2565",
            "sha256": {
                "amd64": "b1892636c281590f34bc63c1118f058cd9de66c4ea463772e3909672d8b302ac",
                "arm64": "c216cb762520edb5ab0acb21cb9bc4bcc5f1544d365e8952a21514f04ea233ee",
            },
        })

    def test_missing_or_invalid_helper_record_fails_closed(self):
        for invalid in (None, [], "1.20", {}, 20):
            with self.subTest(invalid=invalid):
                data = copy.deepcopy(self.data)
                data["gosu"] = invalid
                with self.assertRaises(images.BuildError):
                    self.check_matrix(data)
        data = copy.deepcopy(self.data)
        del data["gosu"]
        with self.assertRaises(images.BuildError):
            self.check_matrix(data)

    def test_floating_old_or_invalid_versions_are_rejected(self):
        for version in ("latest", "1.19", "1", "1.20-rc1", "1.20;echo bad", 1.20, None):
            with self.subTest(version=version):
                data = copy.deepcopy(self.data)
                data["gosu"]["version"] = version
                with self.assertRaises(images.BuildError):
                    self.check_matrix(data)

    def test_license_source_requires_full_commit(self):
        for commit in ("main", "1.20", "abc", "g" * 40, None, 42):
            with self.subTest(commit=commit):
                data = copy.deepcopy(self.data)
                data["gosu"]["commit"] = commit
                with self.assertRaises(images.BuildError):
                    self.check_matrix(data)

    def test_missing_extra_duplicate_and_malformed_checksum_pins_fail(self):
        valid = self.data["gosu"]["sha256"]
        cases = (None, [], {}, {"amd64": valid["amd64"]},
                 dict(valid, riscv64="c" * 64),
                 dict(valid, arm64=valid["amd64"]),
                 dict(valid, arm64="abc"), dict(valid, arm64="G" * 64),
                 dict(valid, arm64=None), dict(valid, arm64=7))
        for checksums in cases:
            with self.subTest(checksums=checksums):
                data = copy.deepcopy(self.data)
                data["gosu"]["sha256"] = checksums
                with self.assertRaises(images.BuildError):
                    self.check_matrix(data)

    def test_all_builds_pass_reviewed_pins(self):
        for major in (15, 16, 17, 18):
            for push in (False, True):
                with self.subTest(major=major, push=push):
                    command = images.build_command(major, "postgres", "local:test", push)
                    arguments = [command[i + 1] for i, value in enumerate(command)
                                 if value == "--build-arg"]
                    self.assertIn("GOSU_RELEASE=1.20", arguments)
                    self.assertIn("GOSU_COMMIT=" + self.data["gosu"]["commit"], arguments)
                    for arch in ("amd64", "arm64"):
                        self.assertIn("GOSU_" + arch.upper() + "_SHA256="
                                      + self.data["gosu"]["sha256"][arch], arguments)

    def test_dockerfile_checks_before_execution_and_overrides_old_environment(self):
        dockerfile = (images.ROOT / "postgres" / "Dockerfile").read_text()
        self.assertIn("FROM scratch AS gosu-assets", dockerfile)
        for arch in ("AMD64", "ARM64"):
            self.assertIn("ADD --checksum=sha256:${GOSU_" + arch + "_SHA256}", dockerfile)
        self.assertIn("ARG TARGETARCH", dockerfile)
        self.assertIn("ENV GOSU_VERSION=${GOSU_RELEASE}", dockerfile)
        self.assertNotIn("ARG GOSU_VERSION", dockerfile)
        self.assertIn("/gosu-${TARGETARCH} /usr/local/bin/gosu", dockerfile)
        self.assertLess(dockerfile.index("COPY --from=gosu-assets"),
                        dockerfile.index('test "$(gosu --version'))
        self.assertIn("https://raw.githubusercontent.com/tianon/gosu/${GOSU_COMMIT}/LICENSE", dockerfile)


class GosuRuntimeTests(unittest.TestCase):
    def evidence(self, arch="amd64"):
        pins = images.matrix()["gosu"]
        return dict(arch=arch, version=pins["version"], env_version=pins["version"],
                    sha256=pins["sha256"][arch], expected_uid=999, expected_gid=999,
                    uid=999, gid=999, numeric_uid=65534, numeric_gid=65534,
                    child_exit=23, missing_user_exit=1, license=True)

    def check(self, evidence, platform=None):
        with mock.patch.object(images, "execute", return_value=json.dumps(evidence)) as execute, \
                contextlib.redirect_stdout(io.StringIO()):
            images.check_gosu("ghcr.io/fifoa-labs/postgres@sha256:" + "a" * 64, platform)
        return execute.call_args.args[0]

    def test_both_architectures_and_native_pass(self):
        for arch in ("amd64", "arm64"):
            for platform in (None, "linux/" + arch):
                with self.subTest(arch=arch, platform=platform):
                    command = self.check(self.evidence(arch), platform)
                    self.assertEqual(command[:3], ["docker", "run", "--rm"])
                    self.assertEqual(command[command.index("--network") + 1], "none")
                    self.assertIn("--read-only", command)
                    self.assertNotIn("--volume", command)
                    self.assertNotIn("--mount", command)
                    self.assertNotIn("--env", command)
                    if platform:
                        self.assertEqual(command[command.index("--platform") + 1], platform)
                    else:
                        self.assertNotIn("--platform", command)

    def test_unknown_wrong_or_malformed_architecture_fails(self):
        for arch, platform in (("riscv64", None), (None, None), ([], None),
                               ("amd64", "linux/arm64")):
            with self.subTest(arch=arch, platform=platform):
                evidence = self.evidence()
                evidence["arch"] = arch
                with self.assertRaises(images.BuildError):
                    self.check(evidence, platform)

    def test_wrong_version_environment_or_bytes_fail(self):
        for field in ("version", "env_version", "sha256"):
            with self.subTest(field=field):
                evidence = self.evidence()
                evidence[field] = "old-or-tampered"
                with self.assertRaisesRegex(images.BuildError, "binary/version"):
                    self.check(evidence)

    def test_privilege_exit_and_license_failures_are_not_ignored(self):
        failures = {"expected_uid": 0, "expected_gid": 0, "uid": 0, "gid": 0,
                    "numeric_uid": 0, "numeric_gid": 0, "child_exit": 0,
                    "missing_user_exit": 0, "license": False}
        for field, bad in failures.items():
            with self.subTest(field=field):
                evidence = self.evidence()
                evidence[field] = bad
                with self.assertRaisesRegex(images.BuildError, "user switching"):
                    self.check(evidence)

    def test_missing_identity_evidence_fails(self):
        for field in ("expected_uid", "expected_gid", "uid", "gid", "license"):
            with self.subTest(field=field):
                evidence = self.evidence()
                del evidence[field]
                with self.assertRaises(images.BuildError):
                    self.check(evidence)

    def test_non_mapping_and_invalid_json_fail(self):
        with self.assertRaises(images.BuildError):
            self.check([])
        with mock.patch.object(images, "execute", return_value="not json"):
            with self.assertRaises(ValueError):
                images.check_gosu("test:image")

    def test_failed_docker_command_propagates(self):
        with mock.patch.object(images, "execute", side_effect=subprocess.CalledProcessError(1, ["docker"])):
            with self.assertRaises(subprocess.CalledProcessError):
                images.check_gosu("test:image")

    def test_probe_has_valid_python_syntax(self):
        compile(images.GOSU_PROBE, "gosu-probe", "exec")

    def test_database_suite_runs_only_after_runtime_helper_check(self):
        calls = []
        with mock.patch.object(images, "check_gosu", side_effect=lambda *args: calls.append("gosu")), \
                mock.patch.object(images, "execute", side_effect=lambda *args: calls.append("database")) as execute:
            images.test_image("test:image", "18.7", "postgres", "linux/arm64")
        self.assertEqual(calls, ["gosu", "database"])
        self.assertIn("tests/integration.py", execute.call_args.args[0])
        with mock.patch.object(images, "check_gosu", side_effect=images.BuildError("bad helper")), \
                mock.patch.object(images, "execute") as execute:
            with self.assertRaises(images.BuildError):
                images.test_image("test:image", "18.7", "postgres")
        execute.assert_not_called()

    def test_verification_does_not_record_a_failed_architecture(self):
        receipt = dict(repository="ghcr.io/fifoa-labs/postgres", digest="sha256:" + "a" * 64,
                       version="18.7", verified=["linux/amd64", "linux/arm64"])
        saved = []
        with mock.patch.object(images, "load_receipt", return_value=(Path("unused"), receipt)), \
                mock.patch.object(images, "save_receipt", side_effect=lambda p, r: saved.append(copy.deepcopy(r))), \
                mock.patch.object(images, "test_image", side_effect=[None, images.BuildError("bad helper")]):
            with self.assertRaises(images.BuildError):
                images.verify(18, "postgres")
        self.assertEqual([r["verified"] for r in saved], [[], ["linux/amd64"]])

    def test_promotion_reuses_stable_tags_but_protects_revision_tag(self):
        receipt = dict(repository="ghcr.io/fifoa-labs/postgres", digest="sha256:" + "b" * 64,
                       version="18.7", release="20261115.6", verified=["linux/amd64", "linux/arm64"])
        with mock.patch.object(images, "load_receipt", return_value=(Path("unused"), receipt)), \
                mock.patch.object(images, "require_new_tag") as require_new, \
                mock.patch.object(images, "execute") as execute, contextlib.redirect_stdout(io.StringIO()):
            images.promote(18, "postgres")
        require_new.assert_called_once_with("ghcr.io/fifoa-labs/postgres:18.7-r20261115.6")
        command = execute.call_args.args[0]
        for tag in ("18.7", "18", "latest"):
            self.assertIn("ghcr.io/fifoa-labs/postgres:" + tag, command)
        self.assertEqual(command[-1], receipt["repository"] + "@" + receipt["digest"])
        self.assertNotIn("build", command)


if __name__ == "__main__":
    unittest.main()
