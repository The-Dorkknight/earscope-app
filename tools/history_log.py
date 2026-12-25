# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""Adds an entry per build to docs/HISTORY.md: version, date, size of the change, most-changed code files.
Entries already there are kept. The build being prepared is logged from the staged files: git add first."""
import os
import re
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "HISTORY.md")
CODE = (".py", ".yml", ".toml", ".sh", ".bat", ".command", ".html")


def git(*a):
    return subprocess.run(["git", "-C", ROOT, *a], capture_output=True, text=True).stdout


def entry(title, numstat):
    rows = [r.split("\t") for r in numstat.splitlines() if r.count("\t") == 2 and "HISTORY.md" not in r]
    num = [(int(a), int(d), f) for a, d, f in rows if a != "-"]
    code = sorted((r for r in num if r[2].endswith(CODE)), key=lambda r: -(r[0] + r[1]))[:10]
    s = f"## {title}\n\n{len(rows)} files, +{sum(r[0] for r in num)} / -{sum(r[1] for r in num)} lines\n\n"
    return s + "".join(f"- `{f}` +{a} / -{d}\n" for a, d, f in code) + "\n"


def main():
    old = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
    kept = dict(re.findall(r"^(## .+?)\n(.*?)(?=^## |\Z)", old, re.M | re.S))
    out = {}
    ver = re.search(r'^version = "(.+)"', open(os.path.join(ROOT, "pyproject.toml")).read(), re.M)[1]
    src = open(os.path.join(ROOT, "src", "earscope", "ne3web.py"), encoding="utf-8").read()
    day = re.search(r'^BUILD_DATE = "(\S+)', src, re.M)[1]
    t = f"{ver} ({day})"
    out["## " + t] = entry(t, git("diff", "--cached", "--numstat")).split("\n", 1)[1]
    for line in git("log", "--format=%H|%as|%s").splitlines():
        h, d, s = line.split("|", 2)
        v = re.search(r'^version = "(.+)"', git("show", h + ":pyproject.toml"), re.M)
        t = f"{v[1] if v else '?'} ({d}): {s}"
        if v and v[1] == ver:
            continue
        out["## " + t] = kept.get("## " + t) or entry(t, git("show", "--numstat", "--format=", h)).split("\n", 1)[1]
    for k, v in kept.items():
        out.setdefault(k, v)
    open(OUT, "w", encoding="utf-8").write("# Every build\n\nWhat changed in the files, build by build. The reasons are in the [changelog](../CHANGELOG.md).\n\n"
                                           + "".join(f"{k}\n{v.rstrip()}\n\n" for k, v in out.items()).rstrip() + "\n")


if __name__ == "__main__":
    main()
