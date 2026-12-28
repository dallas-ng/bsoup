#!/usr/bin/env -S uv run
# /// script
# requires-python = "==3.12.5"
# dependencies = ["beautifulsoup4==4.15.0", "soupsieve==4.1.6"]
# ///
"""Uses this package from a new project, as the docs say to, and runs every sample in them.

usage: uv run tools/check_docs.py [--network]

--network also runs the program that downloads a page.
It takes the package from the last commit, so commit first. Needs `blood`, `git` and `node`. uv installs
the Python and the packages named above, for the programs that the playground writes in Python.
"""
import argparse
import contextlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FETCHING = "docs/fetching.md"
SITE = "site/www/index.html"
# Every page with samples. Fetching has a program of its own, which is checked separately.
DOCS = [
    page for page in sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "docs").glob("*.md"))
    if page != FETCHING and "```blood\n" in (ROOT / page).read_text()
] + ["pkg/bsoup/skills/bsoup/SKILL.md"]


# A new project takes the default Blood of the machine. These should have the one bsoup is made with.
TOOLCHAIN = re.search(r'toolchain: "(.*?)"', (ROOT / "workspace.blood").read_text())[1]
os.environ.setdefault("BLOOD_TOOLCHAIN", TOOLCHAIN)
# Pure doc-sample tests run faster on the VM than compiling and linking a native binary for each package.
os.environ.setdefault("BLOOD_TEST_VM", "1")


def blood(*args, cwd):
    run = subprocess.run(["blood", *args], cwd=cwd, capture_output=True, text=True)
    if run.returncode:
        sys.exit(f"blood {' '.join(args)} failed:\n{run.stdout}{run.stderr}")
    return run.stdout


def samples(path):
    """The samples of a page. One with a title, such as part of a file, doesn't run."""
    return re.findall(r"```blood\n(.*?)```", (ROOT / path).read_text(), re.S)


def project_files(path):
    """The files that a page builds. A title on a block names the file it adds to."""
    files = {}
    for name, block in re.findall(r'^```\w+ title="([\w./-]+)"\n(.*?)^```', (ROOT / path).read_text(), re.S | re.M):
        files[name] = f"{files[name]}\n{block}" if name in files else block
    assert {"main.blood", "main_tests.blood"} <= files.keys(), f"{path} names {sorted(files)}"
    return files


def site_samples():
    found = re.findall(r'<code class="blood">(.*?)</code>', (ROOT / SITE).read_text(), re.S)
    out = [html.unescape(re.sub(r"</?b>", "", code)) for code in found]
    # The first program is the README's, which runs on its own.
    program, = samples("README.md")
    out.remove(program.rstrip())
    # What the page says broken markup turns into.
    for pair in re.findall(r'<code class="before">(.*?)</code><code class="after">(.*?)</code>', (ROOT / SITE).read_text()):
        before, after = (json.dumps(html.unescape(x)) for x in pair)
        out.append(f"let s = bsoup.Soup.parse({before})?\nassert s.to_html(s.root()) == {after}\n")
    return out


def purge_cached_bsoup():
    """Drop cached local `file://` git mirrors so `blood pkg add file://...` always reads `HEAD`."""
    git_dir = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "blood" / "v1" / "pkgs" / "git"
    if not git_dir.is_dir():
        return
    for repo in git_dir.iterdir():
        cfg = repo / "config"
        if repo.is_dir() and cfg.is_file() and "file://" in cfg.read_text():
            shutil.rmtree(repo, ignore_errors=True)


def new_project(folder, commit):
    """An empty project that uses this commit of the package."""
    purge_cached_bsoup()
    blood("new", "app", cwd=folder)
    app = folder / "app"
    blood("pkg", "add", ROOT.as_uri(), "--rev", commit, "--path", "pkg/bsoup", "--name", "bsoup", cwd=app)
    for old in app.rglob("*.blood"):
        if old.name != "package.blood" and ".blood" not in old.relative_to(app).parts:
            old.unlink()
    return app


def patch_text(text, pattern, new):
    out, n = re.subn(pattern, new, text, flags=re.S)
    assert n == 1, text
    return out


def setup_pages(app):
    """The README's program, and the samples in the documentation pages, the skill and the landing page."""
    program, = samples("README.md")
    assert program in (ROOT / "docs/getting-started.md").read_text(), "Getting started has another program than the README"
    (app / "main.blood").write_text(program)
    # Each page is one test, since its samples follow on from each other.
    for page in DOCS:
        body = "\n".join(samples(page))
        (app / f"{Path(page).stem.replace('-', '_')}_tests.blood").write_text(f'namespace app\n\ntest "{page}" {{\n{body}}}\n')
    # The landing page's samples stand alone.
    tests = [f'test "{SITE} {i}" {{\n{body}}}\n' for i, body in enumerate(site_samples())]
    assert tests, f"no samples in {SITE}"
    (app / "site_tests.blood").write_text("namespace app\n\n" + "\n".join(tests))


def fetching_extra():
    extra = re.search(r"```blood title=\"package.blood\"\n    deps: \[\n(.*?)    \]\n(.*?)```", (ROOT / FETCHING).read_text(), re.S)
    assert extra, f"no package.blood snippet in {FETCHING}"
    return extra[1], extra[2]


def setup_program(folder, base_manifest, name, files, extra_deps):
    """A program that downloads pages, with the manifest that Fetching gives. Its tests don't use the network."""
    pkg = folder / name
    pkg.mkdir()
    manifest = base_manifest.replace('name: "app"', f'name: "{name}"').replace('entry: "app.main"', f'entry: "{name}.main"')
    manifest = patch_text(manifest, r"deps: \[\s*(.*?),?\s*\]\s*\}\s*$", lambda m: f"deps: [\n        {m[1]},\n{extra_deps}    ]\n}}\n")
    (pkg / "package.blood").write_text(manifest)
    for rel, text in files.items():
        path = pkg / rel
        path.parent.mkdir(exist_ok=True)
        path.write_text(re.sub(r"^namespace app\b", f"namespace {name}", text, count=1, flags=re.M))


def setup_scrape(folder, commit, grants):
    """The example that is a project of its own, with this commit in place of the release."""
    pkg = folder / "scrape"
    shutil.copytree(ROOT / "examples/scrape", pkg)
    manifest = pkg / "package.blood"
    text = patch_text(manifest.read_text(), r'url: "[^"]*/bsoup.git", tag: "[^"]*"', f'url: "{ROOT.as_uri()}", rev: "{commit}"')
    # In a workspace, grants live in workspace.blood; verify scrape's match docs/fetching.md first.
    assert grants in text, f"examples/scrape/package.blood grants differ from {FETCHING}"
    manifest.write_text(text.replace(grants, "", 1))


# What the playground can be set to: see `program` in site/www/program.js. Each is run in both languages.
PLAYGROUND = [
    {"css": "li > a[href]", "give": "text"},
    {"css": "h2, li", "give": "text"},
    {"css": "a[href*='$1\"']", "give": "text"},
    {"css": "ul", "give": "html"},
    {"css": "a[href*='$1\"'], h2", "give": "html"},
]
PLAYGROUND_PAGE = """<h1>Menu</h1><script>let x = "<b>"</script><h2 class="big new">Caf&eacute; $1</h2><p class=ad>Buy!
<ul><li class=new data-n=2><a href='/a?b=$1"&amp;c'>Leek <b>&amp; pea</b></a><br><li data-n=3><a href=/x>5 &lt; 6 \u20ac</a></ul><a>none</a>"""


def setup_playground(folder, base_manifest):
    """Write all playground programs into one package so they compile and link once."""
    pkg = folder / "playground"
    pkg.mkdir()
    manifest = base_manifest.replace('name: "app"', 'name: "playground"').replace('entry: "app.main"', 'entry: "playground.main"')
    (pkg / "package.blood").write_text(manifest)
    shutil.copy(ROOT / "site/www/program.js", pkg / "program.mjs")
    (pkg / "write.mjs").write_text(
        f"import {{ program }} from './program.mjs'\nconsole.log(JSON.stringify({json.dumps(PLAYGROUND)}.map(program)))\n")
    written = subprocess.run(["node", "write.mjs"], cwd=pkg, capture_output=True, text=True)
    if written.returncode:
        sys.exit(f"site/www/program.js failed:\n{written.stderr}")
    programs_list = json.loads(written.stdout)
    arms = []
    for i, programs in enumerate(programs_list):
        (pkg / f"p{i}.blood").write_text(re.sub(r"^namespace app\b", f"namespace p{i}", programs["blood"], count=1, flags=re.M))
        arms.append(f'        "{i}" => p{i}.main()?')
    (pkg / "main.blood").write_text(
        "namespace playground\n\n"
        "pub fn main() needs { std.sys.Env, std.sys.Stdio } fails {\n"
        "    std.sys.IoError, bsoup.ParseError, bsoup.SelectorError, bsoup.UnsupportedEncoding,\n"
        "} {\n"
        "    match std.os.args()[0] {\n"
        + "\n".join(arms) + "\n"
        "        _ => {}\n"
        "    }\n"
        "}\n"
    )
    return programs_list


def run_python_program(source, page):
    """Run a generated Python playground program in-process with `page` on stdin."""
    buf = io.StringIO()
    fake_stdin = io.TextIOWrapper(io.BytesIO(page), encoding="utf-8")
    old_stdin = sys.stdin
    try:
        sys.stdin = fake_stdin
        with contextlib.redirect_stdout(buf):
            exec(compile(source, "playground.py", "exec"), {"__name__": "__main__"})
    finally:
        sys.stdin = old_stdin
    return buf.getvalue()


def check_playground(folder, programs_list):
    """Run every playground program in Blood and in Python: both have to print the same."""
    binary = folder / "playground-bin"
    blood("build", "playground.main", "-o", str(binary), cwd=folder)
    page = PLAYGROUND_PAGE.encode()
    for i, (chosen, programs) in enumerate(zip(PLAYGROUND, programs_list)):
        run = subprocess.run([str(binary), str(i)], cwd=folder, input=page, capture_output=True)
        if run.returncode:
            sys.exit(f"the playground's program for {chosen} failed:\n{programs}\n{run.stdout.decode()}{run.stderr.decode()}")
        blood_out = run.stdout.decode()
        py_out = run_python_program(programs["python"], page)
        if blood_out != py_out or not blood_out.strip():
            sys.exit(f"the playground's programs for {chosen} differ:\n{programs}\n{[blood_out, py_out]}")
    return f"ok: {len(PLAYGROUND)} programs from the playground print what Python's do"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", action="store_true")
    ap.add_argument("--only", choices=["pages", "http"])
    a = ap.parse_args()
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    run_pages = a.only in (None, "pages")
    run_http = a.only in (None, "http")
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        # Keep `blood new` + `blood pkg add` outside the workspace, as a user runs them.
        app = new_project(root, commit)
        base_manifest = (app / "package.blood").read_text()
        members = []
        grants = ""
        if run_pages:
            setup_pages(app)
            programs_list = setup_playground(root, base_manifest)
            members += ["app", "playground"]
        if run_http:
            extra_deps, grants = fetching_extra()
            fetching_program, = samples(FETCHING)
            setup_program(root, base_manifest, "fetching", {"main.blood": fetching_program}, extra_deps)
            setup_program(root, base_manifest, "tutorial", project_files("docs/tutorial.md"), extra_deps)
            setup_program(root, base_manifest, "testing", project_files("docs/test-your-scraper.md"), extra_deps)
            setup_scrape(root, commit, grants)
            members += ["fetching", "tutorial", "testing", "scrape"]
        quoted = ", ".join(f'"{m}"' for m in members)
        (root / "workspace.blood").write_text(
            'Workspace {\n'
            f'    members: [{quoted}]\n'
            f'    toolchain: "{TOOLCHAIN}"\n'
            f'{grants}'
            '}\n'
        )
        blood("pkg", "lock", cwd=root)
        # Run tests from `testing/` when checking http examples so `testdata/menu.html` resolves.
        print(blood("test", cwd=root / "testing" if run_http else root).strip())
        if run_http:
            print(blood("check", "fetching", cwd=root).strip())
        if run_pages:
            out = blood("run", "app.main", cwd=root)
            assert out.endswith("the docs: /docs\n"), out
            print(check_playground(root, programs_list))
        if a.network and run_http:
            for entry in ("fetching.main", "tutorial.main", "scrape.main"):
                print(blood("run", entry, cwd=root)[:400].strip())
    print("ok: a new project can use the package, and every sample works")


if __name__ == "__main__":
    main()
