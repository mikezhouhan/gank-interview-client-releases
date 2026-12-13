from base64 import b64encode
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "release-sync"))
import release_assets as assets
import update_from_github as sync


def b64(value):
    return b64encode(value).decode("ascii")


def fixture(directory, tag, key):
    product, channel, folder = assets.identity(tag)
    for feed_name, expected in assets.targets(tag).items():
        files = []
        for name, (platform, arch) in expected.items():
            data = name.encode()
            (directory / name).write_bytes(data)
            digest = b64(hashlib.sha512(data).digest())
            raw = json.dumps(
                dict(
                    schema=1,
                    product=product,
                    channel=channel,
                    version=tag[1:],
                    platform=platform,
                    arch=arch,
                    name=name,
                    size=len(data),
                    sha512=digest,
                )
            ).encode()
            proof = dict(payload=b64(raw), signature=b64(key.sign(assets.DOMAIN + raw)))
            files.append(dict(url=name, size=len(data), sha512=digest, gankSignature=proof))
            if platform == "darwin":
                (directory / (name + ".update.yml")).write_text(json.dumps(proof))
        values = dict(version=tag[1:], files=files, path=files[0]["url"], sha512=files[0]["sha512"])
        (directory / feed_name).write_text(json.dumps(values))
    return folder, list(directory.iterdir())


class ReleaseAssetTests(TestCase):
    def test_tag_and_channel_before_network(self):
        for tag, folder in [
            ("v2.6.1", "auto_updater"),
            ("v2.6.0", "no_one_auto_updater"),
            ("v2.6.10", "auto_updater"),
            ("v2.6.0", "../auto_updater"),
        ]:
            with (
                mock.patch.object(sync, "check_environment") as env,
                mock.patch.object(sys, "argv", ["sync", tag, "--folder", folder, "--no-clear"]),
            ):
                with self.assertRaises(SystemExit):
                    sync.main()
                env.assert_not_called()

    def test_full_signed_sets_and_tampered_bytes(self):
        key = Ed25519PrivateKey.generate()
        for tag in ["v2.6.2", "v2.6.3"]:
            with (
                TemporaryDirectory() as root,
                mock.patch.object(assets, "load_key", return_value=key.public_key()),
            ):
                folder, files = fixture(Path(root), tag, key)
                assets.verify_files(tag, folder, files)
                with self.assertRaises(ValueError):
                    assets.verify_files(tag, folder, files[:-1])
                with self.assertRaises(ValueError):
                    assets.validate_names(tag, [f.name for f in files] + ["../latest.yml"])
                exe = next(f for f in files if f.suffix == ".exe")
                exe.write_bytes(bytes(exe.stat().st_size))
                with self.assertRaises(ValueError):
                    assets.verify_files(tag, folder, files)

    def test_wrong_product_or_untrusted_signer(self):
        key = Ed25519PrivateKey.generate()
        with TemporaryDirectory() as root:
            folder, files = fixture(Path(root), "v2.6.2", key)
            with self.assertRaises(ValueError):
                assets.verify_files("v2.6.3", "no_one_auto_updater", files)
            from cryptography.exceptions import InvalidSignature

            with self.assertRaises(InvalidSignature):
                assets.verify_files("v2.6.2", folder, files)

    def test_promote_only_after_staging_and_keep_old_files(self):
        key = Ed25519PrivateKey.generate()
        with TemporaryDirectory() as root, redirect_stdout(io.StringIO()):
            folder, files = fixture(Path(root), "v2.6.2", key)
            sizes = {f.name: f.stat().st_size for f in files}
            cos = mock.Mock()
            cos.head_object.side_effect = lambda **kw: {"Content-Length": sizes[Path(kw["Key"]).name]}
            cos.list_objects.side_effect = lambda **kw: {
                "Contents": [{"Key": kw["Prefix"] + f.name} for f in files]
            }
            for flags in ([], ["--no-clear"]):
                cos.reset_mock()
                with (
                    mock.patch.object(sync, "check_environment", return_value=True),
                    mock.patch.object(sync, "init_cos_client", return_value=cos),
                    mock.patch.object(sync, "download_github_release", return_value=files),
                    mock.patch.object(assets, "load_key", return_value=key.public_key()),
                    mock.patch.object(sys, "argv", ["sync", "v2.6.2", "--folder", folder] + flags),
                ):
                    sync.main()
                final_keys = [call.kwargs["Key"] for call in cos.copy_object.call_args_list]
                self.assertEqual(len(final_keys), 11)
                self.assertEqual(
                    set(final_keys[-2:]), {folder + "/latest-mac.yml", folder + "/latest.yml"}
                )
                for call in cos.delete_objects.call_args_list:
                    for obj in call.kwargs["Delete"]["Object"]:
                        self.assertTrue(obj["Key"].startswith(folder + "/.staging-"))
            cos.reset_mock()
            cos.head_object.side_effect = lambda **kw: {"Content-Length": "1"}
            self.assertIsNone(sync.upload_files_to_cos(cos, files, folder))
            cos.copy_object.assert_not_called()
