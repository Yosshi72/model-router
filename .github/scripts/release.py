"""Check release metadata, then smoke-test the exact distributions to publish."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile


def check_versions(root, ref, cli_version):
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version):
        raise ValueError("Expected a stable major.minor.patch version")
    lock = tomllib.loads((root / "uv.lock").read_text())
    locked = [p["version"] for p in lock["package"] if p["name"] == "model-router"]
    if locked != [version] or cli_version != version:
        raise ValueError("uv.lock or mr --version differs from pyproject.toml")
    if ref.startswith("refs/tags/") and ref != f"refs/tags/v{version}":
        raise ValueError(f"Expected tag v{version}")
    if (root / "README.md").read_text().splitlines()[0] != f"# Model Router v{version}":
        raise ValueError("README.md version mismatch")
    handover = (root / "docs/HANDOVER.md").read_text()
    roadmap = (root / "docs/ROADMAP.md").read_text()
    if not re.match(r"^# [^\n]+\n## v" + re.escape(version) + r"(?![.0-9])", handover):
        raise ValueError("Latest HANDOVER.md version mismatch")
    if f"| v{version} |" not in roadmap:
        raise ValueError("Version missing from ROADMAP.md")
    sections = re.split(r"^## +", (root / "CHANGELOG.md").read_text(), flags=re.M)
    if len(sections) < 2:
        raise ValueError("Missing CHANGELOG.md release section")
    heading, _, notes = sections[1].partition("\n")
    if heading.strip() != version or not notes.strip():
        raise ValueError("Latest CHANGELOG.md section must match the version and contain release notes")
    return version, notes.strip() + "\n"


def check_contents(names):
    for name in names:
        path = Path(name)
        if (path.is_absolute() or ".." in path.parts or path.name.startswith(
                (".env", "config.toml", "history.sqlite3", "auth.json"))):
            raise ValueError("Unexpected private file or unsafe path in distribution")
    for required in ("model_router/config.example.toml", "model_router/completions/_mr"):
        if not any(name == required or name.endswith("/" + required) for name in names):
            raise ValueError(f"Missing {required}")


def verify_dist(dist, version):
    wheel = dist / f"model_router-{version}-py3-none-any.whl"
    source = dist / f"model_router-{version}.tar.gz"
    if set(dist.glob("*.whl")) != {wheel} or set(dist.glob("*.tar.gz")) != {source}:
        raise ValueError("Expected exactly one matching wheel and source distribution")
    with zipfile.ZipFile(wheel) as archive:
        check_contents(archive.namelist())
    with tarfile.open(source) as archive:
        check_contents(archive.getnames())
    checksums = []
    for artifact in (wheel, source):
        with tempfile.TemporaryDirectory(dir=dist) as tmp:
            env = dict(os.environ, UV_TOOL_DIR=f"{tmp}/tools", UV_TOOL_BIN_DIR=f"{tmp}/bin",
                       UV_OFFLINE="1", HOME=tmp)
            subprocess.run(["uv", "tool", "install", str(artifact)], env=env, cwd=tmp, check=True)
            mr = f"{tmp}/bin/mr"
            actual = subprocess.check_output([mr, "--version"], cwd=tmp, env=env, text=True)
            if actual.strip() != version:
                raise ValueError("Installed distribution version mismatch")
            subprocess.run([mr, "plan", "テストを追加して"], cwd=tmp, env=env, check=True)
        checksums.append(f"{hashlib.sha256(artifact.read_bytes()).hexdigest()}  {artifact.name}\n")
    (dist / "SHA256SUMS").write_text("".join(checksums))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-dist", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    dist = root / "dist"
    cli = subprocess.check_output(["mr", "--version"], text=True).strip()
    version, notes = check_versions(root, os.environ.get("GITHUB_REF", ""), cli)
    print(f"Verified v{version}")
    if args.verify_dist:
        verify_dist(dist, version)
        (dist / "RELEASE.md").write_text(notes)
