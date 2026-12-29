#!/usr/bin/env python3
"""Make tests/old_files: plan and undo files as each older toolkit version wrote them.

    uv run python scripts/make_old_files.py

Takes every commit that changed how plans are made or saved, unpacks its source from git into a temp folder, and lets that
code make and save the same made-up plans. Files that are the same byte for byte are kept once; index.json says which
version wrote which file. Run it after a commit that changes plan files, and save what it adds. Offline: the stand-in
provider that came with each version, no AWS. A checksum that happens to hold twelve digits in a row reads as an
account ID to scripts/check.sh: change something small in that made-up plan.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "old_files"
PATHS = ["src/tidewater_kit/plan.py", "src/tidewater_toolkit/plan.py", "src/tidewater_toolkit/files.py",
         "src/tidewater_toolkit/s3compat", "pyproject.toml"]
NAME = "made-up-bucket"


def write_all(folder: Path, source: Path) -> None:
    """Runs inside an older version: make each plan with its code and save it with its write_file."""
    from importlib import import_module, util
    top = "tidewater_toolkit" if (source / "tidewater_toolkit").is_dir() else "tidewater_kit"
    kit = import_module(f"{top}.plan")
    assert Path(kit.__file__).is_relative_to(source), "this is not the older version's code"

    def calls(*purposes: str) -> list[dict]:
        policy = json.dumps({"Version": "2012-10-17", "Statement": [{"Sid": "Café", "Effect": "Deny", "Principal": "*",
                             "Action": "s3:*", "Resource": f"arn:aws:s3:::{NAME}"}]})
        made = [kit.Call("PutBucketPolicy", {"Bucket": NAME, "Policy": policy}, purposes[0], "s3"),
                kit.Call("PutMetricAlarm", {"AlarmName": "made-up", "Threshold": 0.5, "Period": 300, "ActionsEnabled": True,
                                            "Dimensions": [], "Account": kit.ACCOUNT_PLACEHOLDER}, purposes[1], "cloudwatch")]
        return [c.to_dict() for c in made]

    def save(name: str, body: dict) -> dict:
        sealed = kit.seal(body)
        kit.write_file(folder / f"{name}.json", sealed)
        return sealed

    # A tool's own plan and undo file, made with the helpers as the tools do.
    plan = save("tool-plan", {"kind": "demo/plan", "version": 1, "account_id": kit.ACCOUNT_PLACEHOLDER, "before": {},
                              "calls": calls("refuse plain http – café", "warn early")})
    save("tool-undo", {"kind": "demo/undo", "version": 1, "account_id": "111122223333", "undoes": plan["checksum"],
                       "before": {"policy": None, "threshold": 1.25, "tags": {"Owner": "日本"}},
                       "calls": calls("put the policy back", "put the alarm back")})
    if not hasattr(kit, "check_plain"):     # before the stricter checks, these could be saved and read back
        save("tool-two-lines", {"kind": "demo/plan", "version": 1, "account_id": kit.ACCOUNT_PLACEHOLDER, "before": {},
                                "calls": calls("one line\nand another", "warn early")})
        save("tool-not-finite", {"kind": "demo/undo", "version": 1, "account_id": "111122223333", "undoes": "",
                                 "before": {"threshold": float("nan")}, "calls": calls("a", "b")})
    if not util.find_spec(f"{top}.s3compat"):
        return
    s3c, standin = import_module(f"{top}.s3compat"), import_module(f"{top}.s3compat.standin")

    def engine(profile):
        s3 = standin.StandInS3(profile)
        return s3c.Engine(profile, standin.StandInAccess(profile, s3), sleep=lambda _s: None), s3

    def keep(name: str, plan) -> None:
        kit.write_file(folder / f"{name}.json", plan.to_dict())

    recipe = s3c.Recipe(tags={"Owner": "pat"})
    e, s3 = engine(s3c.LOCALSTACK)
    keep("s3-create", e.plan_create(NAME, recipe))
    keep("s3-create-kms", e.plan_create(NAME, s3c.Recipe(encryption="SSE-KMS", kms_key="alias/made-up", old_version_days=1),
                                        "eu-west-2"))
    assert e.apply(e.plan_create(NAME, recipe))["ok"]
    s3.put_bucket_versioning(Bucket=NAME, VersioningConfiguration={"Status": "Suspended"})
    s3.put_bucket_policy(Bucket=NAME, Policy=json.dumps({"Version": "2012-10-17", "Statement": [
        {"Sid": "Theirs", "Effect": "Deny", "Principal": "*", "Action": "s3:PutObject", "Resource": f"arn:aws:s3:::{NAME}/*"}]}))
    s3.put_bucket_lifecycle_configuration(Bucket=NAME, LifecycleConfiguration={"Rules": [
        {"ID": "theirs", "Status": "Enabled", "Filter": {"Prefix": "logs/"}, "Expiration": {"Days": 90}}]})
    keep("s3-change", e.plan_change(NAME, recipe))
    keep("s3-delete", e.plan_delete(NAME, NAME))
    keep("s3-refused", e.plan_delete(NAME, "another-name"))
    few = s3c.profile_from_dict({"key": "made-up", "label": "Made-up Cloud", "endpoint": "https://s3.{region}.example.com",
                                 "regions": ["eu-1"], "features": ["tagging"]})
    keep("s3-create-few-features", engine(few)[0].plan_create(NAME, recipe))


def git(*args: str) -> bytes:
    """What one git command in this repository gives, as bytes: an archive is not text."""
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def main() -> None:
    """Write the plan files and settings each older version of the toolkit makes, by running that version from the history.
    The tests then read them, so a file somebody saved long ago stays readable."""
    OUT.mkdir(exist_ok=True)
    index = []
    for line in git("log", "--reverse", "--format=%h %as", "--abbrev=7", "--", *PATHS).decode().splitlines():
        commit, date = line.split()
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(fileobj=io.BytesIO(git("archive", commit, "src", "pyproject.toml"))) as tar:
                tar.extractall(tmp, filter="data")
            source, made = Path(tmp).resolve() / "src", Path(tmp) / "made"
            made.mkdir()
            subprocess.run([sys.executable, __file__, str(made), str(source)], check=True,
                           env={**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"})
            version = tomllib.loads((Path(tmp) / "pyproject.toml").read_text())["project"]["version"]
            files = {}
            for p in sorted(made.iterdir()):
                data = p.read_bytes()
                files[p.stem] = f"{p.stem}-{hashlib.sha256(data).hexdigest()[:8]}.json"
                (OUT / files[p.stem]).write_bytes(data)
        index.append({"version": version, "commit": commit, "date": date, "files": files})
    (OUT / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    print(f"{len(index)} versions, {len({f for v in index for f in v['files'].values()})} different files in {OUT}")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        write_all(Path(sys.argv[1]), Path(sys.argv[2]))
    else:
        main()
