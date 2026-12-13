import hashlib
from io import BytesIO
from pathlib import Path
import sys
import tarfile
import tempfile
from unittest import mock, TestCase
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import snapshot

SHA = "5" * 40
DIGEST = "sha256:" + "f" * 64


def make_export(root, name="scripts/edition.cjs", link=False, checksum=None):
    data = BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as package:
        info = tarfile.TarInfo(name)
        if link:
            info.type = tarfile.SYMTYPE
            info.linkname = "../another"
        package.addfile(info)
    blob = root / "export.zip"
    archive = data.getvalue()
    with zipfile.ZipFile(blob, "w") as z:
        z.writestr("SOURCE_SHA", SHA + "\n")
        checksum = checksum or hashlib.sha256(archive).hexdigest()
        z.writestr("SHA256SUMS", checksum + "  source.tar.gz\n")
        z.writestr("source.tar.gz", archive)
    return blob, dict(source_sha=SHA, digest="sha256:" + hashlib.sha256(blob.read_bytes()).hexdigest())


class ExportTests(TestCase):
    def test_reject_non_main_before_network(self):
        with mock.patch.object(snapshot, "api") as request:
            with self.assertRaises(ValueError):
                snapshot.resolve("feature", SHA)
            request.assert_not_called()

    def test_pinned_source(self):
        run = dict(
            path=snapshot.WORKFLOW,
            id=15,
            head_branch="main",
            head_sha=SHA,
            event="push",
            head_repository={"full_name": snapshot.REPO},
            conclusion="success",
        )
        item = dict(id=35, digest=DIGEST, name="desktop-" + SHA, expired=False)
        with mock.patch.object(
            snapshot, "api", side_effect=[{"workflow_runs": [run]}, {"artifacts": [item]}]
        ) as api:
            self.assertEqual(
                snapshot.resolve("main", SHA), dict(source_sha=SHA, digest=DIGEST, artifact_id="35")
            )
            self.assertIn("head_sha=" + SHA, api.call_args_list[0].args[0])
        for bad in [
            dict(head_branch="untrusted"),
            dict(head_repository=None),
            dict(event="pull_request"),
            dict(head_sha="0" * 40),
            dict(path="other.yml"),
        ]:
            with mock.patch.object(snapshot, "api", return_value={"workflow_runs": [{**run, **bad}]}):
                with self.assertRaises(ValueError):
                    snapshot.resolve("main", SHA)
        with mock.patch.object(
            snapshot, "api", return_value={"workflow_runs": [{**run, "conclusion": "failure"}, run]}
        ):
            with self.assertRaises(ValueError):
                snapshot.resolve("main", "")
        for items in [[item, item], [], [{**item, "expired": True}], [{**item, "digest": "bad"}]]:
            with mock.patch.object(
                snapshot, "api", side_effect=[{"workflow_runs": [run]}, {"artifacts": items}]
            ):
                with self.assertRaises(ValueError):
                    snapshot.resolve("main", SHA)
        with self.assertRaises(ValueError):
            snapshot.resolve("main", "main")

    def test_private_archive_integrity(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            blob, meta = make_export(root)
            with self.assertRaises(ValueError):
                snapshot.unpack(blob, {**meta, "digest": DIGEST}, root)
            with self.assertRaises(ValueError):
                snapshot.unpack(blob, {**meta, "source_sha": "b" * 40}, root)
            snapshot.unpack(blob, meta, root)
            self.assertEqual((root / "SOURCE_SHA").read_text().strip(), SHA)
            self.assertTrue((root / "source/scripts/edition.cjs").is_file())

    def test_reject_extra_secrets_and_links(self):
        for options in [
            dict(name="../escape"),
            dict(name="a/../../other"),
            dict(name=".env.local"),
            dict(name="abc/test.p12"),
            dict(link=True),
            dict(checksum="abc"),
        ]:
            with tempfile.TemporaryDirectory() as root:
                blob, meta = make_export(Path(root), **options)
                with self.assertRaises(ValueError):
                    snapshot.unpack(blob, meta, Path(root))
