"""Fail closed on the channel, exact release contents and signed updater identities."""

from base64 import b64decode, b64encode
import hashlib
import json
from pathlib import Path
import re

import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

DOMAIN = b"GANK-UPDATE-ARTIFACT-V1\0"
CHANNELS = (
    ("GankInterview", "regular", "auto_updater"),
    ("Desktophelper", "stealth", "no_one_auto_updater"),
)


def identity(tag):
    if not re.fullmatch(r"v(0|[1-9][0-9]*)\.[0-9]\.[0-9]", tag):
        raise ValueError("版本号应为 v主版本.一位次版本.一位补丁版本")
    return CHANNELS[int(tag[-1]) % 2]


def validate_channel(tag, folder):
    product, channel, expected = identity(tag)
    if folder != expected:
        raise ValueError(f"{tag} 对应 {product}，只能同步到 {expected}")
    return product, channel


def targets(tag):
    product, _, _ = identity(tag)
    base = f"{product}-{tag[1:]}"
    return {
        "latest.yml": {base + ".exe": ("win32", "x64")},
        "latest-mac.yml": {
            f"{base}-{arch}.{ext}": ("darwin", arch)
            for arch in ("arm64", "x64")
            for ext in ("zip", "dmg")
        },
    }


def validate_names(tag, names):
    feeds = targets(tag)
    expected = set(feeds) | set(feeds["latest.yml"]) | set(feeds["latest-mac.yml"])
    expected.update(name + ".update.yml" for name in feeds["latest-mac.yml"])
    if sorted(names) != sorted(expected):
        raise ValueError("需要同一版本的 11 个文件，包含 Windows、两种 Mac 架构、签名和更新清单")


def load_key():
    trust = json.loads(Path(__file__).with_name("update-trust.json").read_text(encoding="utf-8"))
    if trust["schema"] != 1:
        raise ValueError("不支持的更新公钥格式")
    return Ed25519PublicKey.from_public_bytes(b64decode(trust["publicKey"], validate=True))


def verify_feeds(tag, folder, directory, key):
    product, channel = validate_channel(tag, folder)
    version = tag[1:]
    result = {}
    for name, expected in targets(tag).items():
        feed = yaml.safe_load((directory / name).read_text(encoding="utf-8"))
        files = feed["files"]
        if feed["version"] != version or sorted(item["url"] for item in files) != sorted(expected):
            raise ValueError(f"{name} 的版本或文件不匹配")
        for item in files:
            file = item["url"]
            platform, arch = expected[file]
            proof = item["gankSignature"]
            if platform == "darwin":
                detached = json.loads((directory / (file + ".update.yml")).read_text(encoding="utf-8"))
                if proof != detached:
                    raise ValueError(f"{file} 的独立签名和清单不一致")
            payload = b64decode(proof["payload"], validate=True)
            key.verify(b64decode(proof["signature"], validate=True), DOMAIN + payload)
            if json.loads(payload) != dict(
                schema=1,
                product=product,
                channel=channel,
                version=version,
                platform=platform,
                arch=arch,
                name=file,
                size=item["size"],
                sha512=item["sha512"],
            ):
                raise ValueError(f"{file} 签名和清单不一致")
            result[file] = (item["size"], item["sha512"])
        if feed["path"] not in expected or feed["sha512"] != result[feed["path"]][1]:
            raise ValueError(f"{name} 的默认文件不匹配")
    return result


def verify_files(tag, folder, files):
    validate_names(tag, [p.name for p in files])
    directory = files[0].parent
    if any(p.parent != directory or p.is_symlink() or not p.is_file() for p in files):
        raise ValueError("只接受同一下载目录中的普通文件")
    for name, (size, sha512) in verify_feeds(tag, folder, directory, load_key()).items():
        file = directory / name
        digest = hashlib.sha512()
        with file.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if size <= 0 or file.stat().st_size != size or b64encode(digest.digest()).decode() != sha512:
            raise ValueError(f"{name} 实际内容与签名不符")
