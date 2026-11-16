"""Organization registry routing; external processes are mocked, never published."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import images


REPOSITORY = "ghcr.io/fifoa-labs/postgres"
REVISION = "a" * 40
DIGEST = "sha256:" + "b" * 64
RELEASE = "20261115.1"


class RegistryTests(unittest.TestCase):
    def setUp(self):
        environment = mock.patch.dict(os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def test_default_repository_is_organization_ghcr(self):
        self.assertEqual(images.matrix()["image_repository"], REPOSITORY)

    def test_all_plain_local_images_use_ghcr_without_publishing(self):
        for major in (15, 16, 17, 18):
            with self.subTest(major=major), mock.patch.object(images, "git_revision", return_value=REVISION):
                _, config, repository = images.settings(major, "postgres")
                self.assertEqual(repository, REPOSITORY)
                tag = f"{REPOSITORY}:{config['version']}-dev"
                self.assertEqual(images.local_image(major, "postgres"), tag)
                command = images.build_command(major, "postgres", tag, False)
                self.assertEqual(command[command.index("--tag") + 1], tag)
                self.assertIn("--load", command)
                self.assertNotIn("--push", command)

    def test_approved_timescale_fixture_uses_same_registry_and_suffix(self):
        # A synthetic approval tests naming only; the real matrix stays gated.
        data = images.matrix()
        data["postgres"]["18"]["timescaledb"] = {
            "version": "2.test", "commit": "c" * 40,
            "compatibility_source": "test fixture only",
        }
        with mock.patch.object(images, "matrix", return_value=data):
            self.assertEqual(images.local_image(18, "timescaledb"),
                             REPOSITORY + ":18.7-timescaledb-dev")

    def test_explicit_repository_override_is_preserved(self):
        with mock.patch.dict(os.environ, {"IMAGE_REPOSITORY": "registry.example.invalid:5000/test/postgres"}):
            self.assertEqual(images.local_image(18, "postgres"),
                             "registry.example.invalid:5000/test/postgres:18.7-dev")

    def test_candidate_records_ghcr_destination_without_moving_release_aliases(self):
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory)
            commands = []

            def execute(arguments, capture=False):
                commands.append(arguments)
                if arguments[:3] == ["docker", "buildx", "build"]:
                    metadata = Path(arguments[arguments.index("--metadata-file") + 1])
                    metadata.write_text(json.dumps({"containerimage.digest": DIGEST}))
                return ""

            with mock.patch.object(images, "ARTIFACTS", artifacts), \
                    mock.patch.object(images, "release_context", return_value=(RELEASE, REVISION)), \
                    mock.patch.object(images, "git_revision", return_value=REVISION), \
                    mock.patch.object(images, "require_new_tag") as new_tag, \
                    mock.patch.object(images, "execute", side_effect=execute), \
                    contextlib.redirect_stdout(io.StringIO()):
                images.candidate(18, "postgres")
                receipt = json.loads(images.receipt_path(18, "postgres", RELEASE).read_text())
            expected = f"{REPOSITORY}:18.7-rc-{RELEASE}-{REVISION[:12]}"
            new_tag.assert_called_once_with(expected)
            self.assertEqual(receipt["repository"], REPOSITORY)
            self.assertEqual(receipt["tag"], expected)
            self.assertEqual(receipt["digest"], DIGEST)
            self.assertEqual(receipt["verified"], [])
            builds = [c for c in commands if c[:3] == ["docker", "buildx", "build"]]
            self.assertEqual(len(builds), 1)
            self.assertEqual(builds[0].count("--tag"), 1)
            self.assertEqual(builds[0][builds[0].index("--tag") + 1], expected)
            self.assertIn("--push", builds[0])
            self.assertIn("linux/amd64,linux/arm64", builds[0])
            self.assertFalse(any("imagetools" in c for c in commands))

    def test_verification_uses_ghcr_digest_for_both_platforms(self):
        receipt = {"repository": REPOSITORY, "digest": DIGEST,
                   "version": "18.7", "verified": []}
        with mock.patch.object(images, "load_receipt", return_value=(Path("unused"), receipt)), \
                mock.patch.object(images, "save_receipt"), \
                mock.patch.object(images, "test_image") as test_image, \
                contextlib.redirect_stdout(io.StringIO()):
            images.verify(18, "postgres")
        self.assertEqual(test_image.call_args_list, [
            mock.call(REPOSITORY + "@" + DIGEST, "18.7", "postgres", "linux/amd64"),
            mock.call(REPOSITORY + "@" + DIGEST, "18.7", "postgres", "linux/arm64"),
        ])
        self.assertEqual(receipt["verified"], ["linux/amd64", "linux/arm64"])

    def test_receipt_from_another_registry_cannot_be_reused(self):
        receipt = dict(schema=1, major=18, variant="postgres", release=RELEASE,
                       commit=REVISION, version="18.7", digest=DIGEST, verified=[],
                       repository="registry.example.invalid/previous/postgres",
                       matrix_sha256=hashlib.sha256((images.ROOT / "versions.json").read_bytes()).hexdigest())
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(images, "ARTIFACTS", Path(directory)), \
                mock.patch.object(images, "release_context", return_value=(RELEASE, REVISION)):
            path = images.receipt_path(18, "postgres", RELEASE)
            path.write_text(json.dumps(receipt))
            original = path.read_bytes()
            with self.assertRaisesRegex(images.BuildError, "does not match"):
                images.load_receipt(18, "postgres", "verify")
            self.assertEqual(path.read_bytes(), original)

    def test_source_label_links_to_the_organization_repository(self):
        dockerfile = (images.ROOT / "postgres" / "Dockerfile").read_text()
        self.assertIn('org.opencontainers.image.source="https://github.com/fifoa-labs/postgres-docker"',
                      dockerfile)


if __name__ == "__main__":
    unittest.main()
