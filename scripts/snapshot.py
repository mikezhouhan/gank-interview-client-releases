"""Resolve exactly one private desktop export. No access to Git contents required."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import zipfile

REPO = "mikezhouhan/gankinterview"
WORKFLOW = ".github/workflows/desktop-source.yml"
SHA = re.compile(r"[0-9a-f]{40}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def api(endpoint, stream=None):
    command = ["gh", "api", "repos/" + REPO + "/actions/" + endpoint]
    if stream is not None:
        subprocess.run(command, stdout=stream, check=True)
        return
    return json.loads(subprocess.check_output(command))


def resolve(branch, requested):
    require(not requested or SHA.fullmatch(requested), "Expected a full source SHA")
    params = {"branch": branch, "per_page": 100}
    if requested:
        params["head_sha"] = requested
    # Before the first merge the workflow only exists on the migration branch.
    endpoint = "runs?" if branch != "main" else "workflows/desktop-source.yml/runs?"
    runs = api(endpoint + urllib.parse.urlencode(params))["workflow_runs"]
    run = next(
        (
            r
            for r in runs
            if r["path"] == WORKFLOW
            and r["event"] in ["push", "workflow_dispatch"]
            and r["head_branch"] == branch
            and (r.get("head_repository") or {}).get("full_name") == REPO
        ),
        None,
    )
    require(
        run and run["conclusion"] == "success",
        "Missing or unfinished desktop export. Run Desktop source in the private repository.",
    )
    sha = run["head_sha"]
    require(SHA.fullmatch(sha) and (not requested or sha == requested), "Source SHA mismatch")
    items = api(f"runs/{run['id']}/artifacts")["artifacts"]
    found = [a for a in items if not a["expired"] and a["name"] == "desktop-" + sha]
    require(len(found) == 1, "Snapshot expired or ambiguous. Re-export it in the private repository.")
    artifact = found[0]
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["digest"]), "Missing snapshot digest")
    return {"source_sha": sha, "artifact_id": str(artifact["id"]), "digest": artifact["digest"]}


def unpack(blob, meta, dest):
    digest = hashlib.sha256(blob.read_bytes()).hexdigest()
    require("sha256:" + digest == meta["digest"], "Artifact digest mismatch")
    with zipfile.ZipFile(blob) as container:
        require(
            sorted(container.namelist()) == ["SHA256SUMS", "SOURCE_SHA", "source.tar.gz"],
            "Invalid export structure",
        )
        sha = container.read("SOURCE_SHA").decode().strip()
        require(SHA.fullmatch(sha) and sha == meta["source_sha"], "Wrong source revision")
        archive = container.read("source.tar.gz")
        require(
            container.read("SHA256SUMS").decode().strip()
            == hashlib.sha256(archive).hexdigest() + "  source.tar.gz",
            "Source archive digest mismatch",
        )
    source = dest / "source"
    source.mkdir()
    tar = blob.with_suffix(".tar.gz")
    tar.write_bytes(archive)
    with tarfile.open(tar) as package:
        for member in package:
            parts = PurePosixPath(member.name).parts
            require(
                (member.isfile() or member.isdir())
                and parts
                and parts[0] != "/"
                and ".." not in parts
                and "\\" not in member.name
                and ":" not in member.name,
                "Expected relative desktop files only",
            )
            require(
                not any(
                    p in (".git", ".npmrc", "login.sh", "node_modules", ".env")
                    or p.startswith(".env.")
                    or p.endswith((".key", ".pfx", ".p12"))
                    for p in parts
                ),
                "Unexpected private file in desktop export",
            )
        package.extractall(source, filter="data")
    require((source / "scripts/edition.cjs").is_file(), "Missing desktop configuration")
    (dest / "SOURCE_SHA").write_text(sha + "\n", encoding="ascii")


def main():
    env = os.environ
    require(len(sys.argv) == 2 and sys.argv[1] in ("resolve", "fetch"), "Expected resolve or fetch")
    if sys.argv[1] == "resolve":
        branch = "main"
        if env["GITHUB_REF"] == "refs/heads/codex/monorepo-migration" and env["MODE"] == "verify":
            branch = "codex/monorepo-migration"
        else:
            require(env["GITHUB_REF"] == "refs/heads/main", "Build workflow must run from main")
        meta = resolve(branch, env.get("REQUESTED_SHA", ""))
    else:
        meta = dict(
            source_sha=env["DESKTOP_SOURCE_SHA"],
            artifact_id=env["ARTIFACT_ID"],
            digest=env["ARTIFACT_DIGEST"],
        )
    require(meta["artifact_id"].isdigit(), "Invalid artifact ID")
    with tempfile.TemporaryDirectory() as directory:
        blob = Path(directory) / "export.zip"
        with blob.open("wb") as output:
            api("artifacts/" + meta["artifact_id"] + "/zip", output)
        unpack(blob, meta, Path.cwd())
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf8") as output:
        for k, v in meta.items():
            print(f"{k}={v}", file=output)
    print("Verified desktop source", meta["source_sha"])


if __name__ == "__main__":
    main()
