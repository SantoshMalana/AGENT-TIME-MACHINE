"""Build the Strands Agents Lambda layer (arm64, Python 3.13) on any OS, including Windows.

Why not `sam build`'s pip builder: it evaluates dependency markers for the machine it runs on,
so on Windows it pulls in Windows-only packages (pywin32) that have no Linux wheel and the build
fails. Here every package is pinned in layer/requirements-lock.txt (resolved on Linux) and
installed with --no-deps as Linux arm64 wheels, so the result is the same on every OS.

    python infra/build_layer.py          # then: sam build -t infra/template.yaml
    python infra/build_layer.py --lock   # re-resolve the lock (run on Linux or in Codespaces)
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCK = HERE / "layer" / "requirements-lock.txt"
TOP = HERE / "layer" / "requirements.txt"
OUT = HERE / ".layer-build"
PLATFORM = ["--platform", "manylinux2014_aarch64", "--implementation", "cp", "--python-version", "3.13", "--only-binary=:all:"]


def pip(*args: str) -> None:
    cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *args]
    print(" ".join(cmd))
    subprocess.run(cmd, check=True)


def build() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    target = OUT / "python"
    pip("--no-deps", *PLATFORM, "--target", str(target), "-r", str(LOCK))
    for junk in target.rglob("__pycache__"):
        shutil.rmtree(junk, ignore_errors=True)
    size = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
    print(f"Layer ready in {OUT} ({size / 1e6:.0f} MB unzipped; Lambda's limit is 250 MB).")


def lock() -> None:
    if sys.platform == "win32":
        sys.exit("Re-resolve the lock on Linux (or in Codespaces): Windows markers would add pywin32.")
    tmp = HERE / ".layer-lock"
    if tmp.exists():
        shutil.rmtree(tmp)
    pip(*PLATFORM, "--target", str(tmp), "-r", str(TOP))
    pins = sorted(
        "{}=={}".format(*d.name[: -len(".dist-info")].rsplit("-", 1)).replace("_", "-")
        for d in tmp.glob("*.dist-info")
    )
    header = LOCK.read_text(encoding="utf-8").splitlines()[:3]
    LOCK.write_text("\n".join(header + pins) + "\n", encoding="utf-8")
    shutil.rmtree(tmp)
    print(f"Wrote {len(pins)} pins to {LOCK}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lock", action="store_true", help="re-resolve layer/requirements-lock.txt")
    (lock if parser.parse_args().lock else build)()
