"""Builds the Blood half of a script in this folder."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build(package, lto="full"):
    """Compiles `package`, with optimisation, and returns the path of the program.

    Without `lto` it takes a third of the time, and only a benchmark can tell the difference.
    """
    out = ROOT / "build" / package
    if os.environ.get("BSOUP_PREBUILT") == "1" and out.exists():
        return out
    out.parent.mkdir(exist_ok=True)
    subprocess.run(["blood", "build", "--release", "--lto", lto, "--opt", "3", f"{package}.main", "-o", out], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    return out
