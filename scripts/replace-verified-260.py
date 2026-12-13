"""One-off, fixed release IDs and asset fingerprints. No tag or release mutations."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

sys.path.insert(0, str(Path(__file__).resolve().parent / "release-sync"))
from release_assets import verify_files, identity, validate_names

REPO = "mikezhouhan/gank-interview-client-releases"
RUN = "49079776365"
SHA = "2a03ecc9b1c40d7a6ee86672f318e4771a380e18"
OLD = {
    "v2.6.0": (479327614, "b255b45d7954979acc7f798c8a4e8c189a56faf777ca9885681f0670e7069a97"),
    "v2.6.1": (479326692, "e43cb63ad3b961f89c8065651e0419574252061095713dbeece53035b0ab4cbb"),
}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def fingerprint(rows, size="size"):
    values = sorted([r["id"], r["name"], r[size], r["digest"]] for r in rows)
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def digest(path):
    with path.open("rb") as f:
        return "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()


class API:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"Authorization": "Bearer " + os.environ["GH_TOKEN"]})
        retry = Retry(total=3, backoff_factor=1, allowed_methods={"GET", "DELETE", "PATCH"},
                      status_forcelist=[429, 500, 502, 503, 504])
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def request(self, method, endpoint, **kwargs):
        host = "uploads.github.com" if method == "POST" else "api.github.com"
        response = self.session.request(method, f"https://{host}/repos/{REPO}/{endpoint}",
                                        timeout=(12, 300), allow_redirects=False, **kwargs)
        if method == "DELETE" and response.status_code in (204, 404):
            return
        require(response.status_code in (200, 201), f"{method} {endpoint} got HTTP {response.status_code}")
        return response.json()

    def release(self, tag):
        data = self.request("GET", f"releases/{OLD[tag][0]}")
        require(data["id"] == OLD[tag][0] and data["tag_name"] == tag and not data["draft"]
                and not data["prerelease"] and not data.get("immutable"), f"Release changed: {tag}")
        return {a["name"]: a for a in data["assets"]}

    def upload(self, tag, name, path):
        with path.open("rb") as stream:
            return self.request("POST", f"releases/{OLD[tag][0]}/assets", params={"name": name},
                                data=stream, headers={"Content-Type": "application/octet-stream"})

    def rename(self, asset, name):
        result = self.request("PATCH", f"releases/assets/{asset['id']}", json={"name": name})
        require(result["id"] == asset["id"] and result["name"] == name
                and result["digest"] == asset["digest"], f"Rename failed for {name}")

    def remove(self, asset):
        self.request("DELETE", f"releases/assets/{asset['id']}")


def check_source(api):
    root = f"actions/runs/{RUN}"
    run = api.request("GET", root)
    require(run["status"] == "completed" and run["conclusion"] == "success"
            and run["head_sha"] == "e4988772d3a19a020d80af6a2edbd12a57453181"
            and run["head_branch"] == "main" and run["event"] == "workflow_dispatch"
            and run["path"] == ".github/workflows/release.yml"
            and run["display_title"] == "Desktop · both · verify · " + SHA
            and run["run_attempt"] == 2, "Wrong build")
    artifacts = api.request("GET", root + "/artifacts")["artifacts"]
    require(all(not item["expired"] for item in artifacts) and fingerprint(artifacts, "size_in_bytes")
            == "1d4582647d18d7ef6ccc9cc6db206256587834b36795e721f98e62e46be699ed",
            "Unexpected build artifacts")


def before(api, tag):
    assets = api.release(tag)
    validate_names(tag, assets)
    require(fingerprint(assets.values()) == OLD[tag][1] and
            all(x["state"] == "uploaded" for x in assets.values()), f"Original files changed: {tag}")
    return assets


def matches(asset, expected):
    return (asset["state"] == "uploaded" and asset["size"] == expected["size"]
            and asset["digest"] == expected["digest"])


def inventory(directory, tag):
    files = list((directory / tag).iterdir())
    verify_files(tag, identity(tag)[2], files)
    return {p.name: {"size": p.stat().st_size, "digest": digest(p)} for p in files}


def backup(api):
    check_source(api)
    for tag in OLD:
        assets = before(api, tag)
        folder = Path("backup") / tag
        subprocess.run(["gh", "release", "download", tag, "--repo", REPO, "--dir", str(folder)], check=True)
        prior = inventory(Path("backup"), tag)
        require(all(matches(assets[n], v) for n, v in prior.items()), "Invalid backup")
        print(f"{tag}: verified all 11 original attachments", flush=True)


def validate_remote(api, desired, old=None, suffix=""):
    for tag in OLD:
        current = api.release(tag)
        names = set(desired[tag])
        if old:
            for n in names:
                path = n + suffix
                if path in current:
                    require(current[path]["id"] == old[tag][n]["id"], "Wrong backup id")
                    del current[path]
        require(set(current) == names and all(matches(current[n], desired[tag][n]) for n in names),
                f"{tag}: remote contents differ")
        print(f"{tag}: verified 11 published SHA-256 digests and lengths", flush=True)


def restore(api, old, pending, previous):
    # Look up actual names in case an API operation succeeded but the response was lost.
    for tag in OLD:
        current = api.release(tag)
        for n, saved in old[tag].items():
            if n + previous in current:
                require(current[n + previous]["id"] == saved["id"], "Original asset ID changed")
                if n in current:
                    require(n + pending not in current and current[n]["id"] != saved["id"],
                            "Unexpected attachment during rollback")
                    api.rename(current[n], n + pending)
                api.rename(saved, n)
        current = api.release(tag)
        for n, saved in old[tag].items():
            require(current[n]["id"] == saved["id"], "Original asset missing")
            if n + pending in current:
                api.remove(current[n + pending])
        before(api, tag)


def replace(api):
    desired = {tag: inventory(Path("ready"), tag) for tag in OLD}
    old = {tag: before(api, tag) for tag in OLD}
    stamp = os.environ["GITHUB_RUN_ID"]
    require(stamp.isdigit(), "Invalid workflow run")
    pending, previous = ".pending-" + stamp, ".previous-" + stamp
    staged = {}
    try:
        for tag in OLD:
            staged[tag] = {}
            for name, expected in desired[tag].items():
                item = api.upload(tag, name + pending, Path("ready") / tag / name)
                require(item["name"] == name + pending and matches(item, expected),
                        f"{name}: invalid staged data")
                staged[tag][name] = item
            print(f"{tag}: all replacement files staged", flush=True)
        for tag in OLD:
            current = api.release(tag)
            require(len(current) == 22 and all(current[n]["id"] == v["id"] and
                    current[n + pending]["id"] == staged[tag][n]["id"] for n, v in old[tag].items()),
                    "Concurrent change to release")
        # The two manifests are switched last. Keep old IDs until every file passes.
        for tag in OLD:
            for n in sorted(staged[tag], key=lambda name: (name.startswith("latest"), name)):
                api.rename(old[tag][n], n + previous)
                api.rename(staged[tag][n], n)
                time.sleep(1.6)
        validate_remote(api, desired, old, previous)
    except Exception:
        restore(api, old, pending, previous)
        raise
    for tag in OLD:
        current = api.release(tag)
        for name, saved in old[tag].items():
            require(current[name + previous]["id"] == saved["id"]
                    and matches(current[name], desired[tag][name]), "Refusing to remove changed attachment")
            api.remove(saved)
            time.sleep(0.8)
    validate_remote(api, desired)
    Path("verified-digests.json").write_text(json.dumps(desired, indent=2), encoding="utf8")


if __name__ == "__main__":
    require(os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_REF"] == "refs/heads/main",
            "Unexpected repository or branch")
    {"backup": backup, "replace": replace}[sys.argv[1]](API())
