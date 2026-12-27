#!/usr/bin/env python3
"""Weighs bsoup and the libraries that tools/bench.py times, each with the packages it needs.

usage: python3 tools/bench_size.py

Installs each library in a temporary folder, in the version that was timed, and adds up its files. Writes
tools/bench/size.json, which publish_bench.py reads. Needs pip, npm, go, cargo and curl, and the network.
What it counts and why: docs/benchmarks.md
"""
import hashlib
import io
import json
import platform
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from bench import JSOUP
from build import ROOT

OTHERS = ROOT / "tools" / "bench" / "others"
PYTHON = {"html.parser": ["beautifulsoup4", "soupsieve"], "bs4-lxml": ["beautifulsoup4", "soupsieve", "lxml"],
          "lxml": ["lxml", "cssselect"], "selectolax": ["selectolax"]}


def ask(*command, cwd=ROOT):
    return subprocess.run(command, cwd=cwd, check=True, stdout=subprocess.PIPE, text=True).stdout


def weigh(*folders):
    """The bytes in every file, not the blocks they take on a disk, which differ between disks."""
    return sum(f.stat().st_size for folder in folders for f in Path(folder).rglob("*") if f.is_file() and not f.is_symlink())


def bsoup():
    """What `blood pkg add` installs: the package's folder in the last commit."""
    return sum(int(line.split()[3]) for line in ask("git", "ls-tree", "-r", "-l", "HEAD", "pkg/bsoup").splitlines())


def python(names, versions, folder):
    pinned = [f"{name}=={versions[name]}" for name in names]
    ask(sys.executable, "-m", "pip", "install", "--quiet", "--no-compile", "--target", folder, *pinned)
    return weigh(folder)


def rust():
    host = next(line.split()[1] for line in ask("rustc", "-vV").splitlines() if line.startswith("host:"))
    found = json.loads(ask("cargo", "metadata", "--locked", "--format-version", "1", "--filter-platform", host, cwd=OTHERS / "rust"))
    # A package without a source is the benchmark itself.
    return weigh(*(Path(p["manifest_path"]).parent for p in found["packages"] if p["source"]))


def go():
    found = ask("go", "list", "-deps", "-f", "{{with .Module}}{{if not .Main}}{{.Dir}}{{end}}{{end}}", ".", cwd=OTHERS / "go")
    return weigh(*set(found.split()))


def java():
    """What is in the jar, unpacked as the others are, and the jar itself."""
    jar = subprocess.run(["curl", "-fsSL", JSOUP[0]], capture_output=True, check=True).stdout
    assert hashlib.sha256(jar).hexdigest() == JSOUP[1], "not the jsoup that was expected"
    return sum(f.file_size for f in zipfile.ZipFile(io.BytesIO(jar)).infolist()), len(jar)


def node(folder):
    folder.mkdir()
    for name in ["package.json", "package-lock.json"]:
        (folder / name).write_bytes((OTHERS / "node" / name).read_bytes())
    ask("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--silent", cwd=folder)
    # npm's own list of what it installed isn't part of a library.
    return weigh(folder / "node_modules") - (folder / "node_modules/.package-lock.json").stat().st_size


def main():
    versions = json.loads((ROOT / "tools/bench/results.json").read_text())["machine"]
    unpacked, jar = java()
    with tempfile.TemporaryDirectory() as d:
        sizes = {"bsoup": bsoup(), **{e: python(names, versions, Path(d) / e) for e, names in PYTHON.items()},
                 "scraper": rust(), "goquery": go(), "jsoup": unpacked, "cheerio": node(Path(d) / "node")}
    out = {"bsoup": ask("git", "describe", "--always").strip(), "system": f"{platform.system()} {platform.machine()}", "bytes": sizes, "jar": jar}
    (ROOT / "tools/bench/size.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
