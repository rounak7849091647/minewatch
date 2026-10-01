#!/usr/bin/env python3
"""
Does the API image contain what the API needs?

    python data/check_dockerfile.py

WHY THIS EXISTS. api/Dockerfile copied main.py and prospectivity.py and
nothing else, while main.py imports seven sibling modules and reads files
from data/. The image could not have started. Every other check missed it,
because every other check runs the API from a checkout, where the whole tree
is present -- check_api_runtime.py's "imports as deployed" included, since it
puts api/ on the path but still sits beside data/.

WHAT IT DOES, WITHOUT DOCKER. Reads the Dockerfile, replays each COPY into a
temporary directory -- globs, directory copies and WORKDIR resolved the way
Docker resolves them -- and then:

  1. imports main from the final WORKDIR inside that copy, in a fresh
     interpreter whose working directory is the copy, so a module that was
     not copied is a ModuleNotFoundError here exactly as it would be in the
     container;
  2. checks that every data file the API opens through <api>/../data exists
     in the copy, because those opens fail soft -- a missing real_sites.json
     does not crash anything, it just quietly serves an empty layer.

What it cannot prove: that pip install succeeds, that the base image is
sound, or anything about the running database. CI's docker job builds the
real image for those.

Exits non-zero on any failure.
"""

import fnmatch
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # coalfield-platform/
DOCKERFILE = ROOT / "api" / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"

failures = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        failures.append(name)


def instructions(text):
    """Dockerfile instructions with line continuations joined and comments dropped."""
    joined, buf = [], ""
    for raw in text.splitlines():
        line = raw.strip()
        if not buf and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        joined.append(buf.strip())
        buf = ""
    if buf:
        joined.append(buf.strip())
    return joined


def ignored(rel, patterns):
    """Enough of .dockerignore semantics for the patterns used in this repo."""
    rel = rel.replace(os.sep, "/")
    for pat in patterns:
        p = pat.rstrip("/")
        if p.startswith("**/"):
            tail = p[3:]
            parts = rel.split("/")
            if any(fnmatch.fnmatch("/".join(parts[i:]), tail) or
                   fnmatch.fnmatch(parts[i], tail) for i in range(len(parts))):
                return True
        elif fnmatch.fnmatch(rel, p) or rel.startswith(p + "/"):
            return True
    return False


def replay(image_root, ignore):
    """Apply every COPY; return the final WORKDIR inside image_root."""
    workdir = "/"
    for ins in instructions(DOCKERFILE.read_text(encoding="utf-8")):
        word, _, rest = ins.partition(" ")
        word = word.upper()
        if word == "WORKDIR":
            workdir = rest if rest.startswith("/") else os.path.join(workdir, rest)
            (image_root / workdir.lstrip("/")).mkdir(parents=True, exist_ok=True)
        elif word == "COPY":
            args = [a for a in rest.split() if not a.startswith("--")]
            *sources, dest = args
            dest_abs = dest if dest.startswith("/") else os.path.join(workdir, dest)
            target = image_root / dest_abs.lstrip("/")
            to_dir = dest.endswith("/") or len(sources) > 1 or any("*" in s for s in sources)
            for src in sources:
                matches = sorted(glob.glob(str(ROOT / src)))
                if not matches:
                    raise FileNotFoundError(f"COPY source matches nothing: {src}")
                for m in matches:
                    mp = Path(m)
                    rel = mp.relative_to(ROOT).as_posix()
                    if ignored(rel, ignore):
                        continue
                    if mp.is_dir():
                        # COPY dir/ dest/ copies the directory's contents.
                        for f in mp.rglob("*"):
                            frel = f.relative_to(ROOT).as_posix()
                            if f.is_file() and not ignored(frel, ignore):
                                out = target / f.relative_to(mp)
                                out.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(f, out)
                    else:
                        out = target / mp.name if to_dir else target
                        out.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(mp, out)
    return workdir


# Files the API reads that are WRITTEN AT RUNTIME and must not be baked in.
# A deployment's review queue is its own backlog, rebuilt by data/monitor.py;
# shipping one inside the image would hand every deployment somebody else's
# findings on first boot. The endpoints handle absence explicitly -- "nothing
# has looked yet" is a different answer from "nothing was found" -- so a
# missing file here is correct rather than a gap.
RUNTIME_WRITTEN = {"review_queue.json", "enforcement_cases.json",
                   "enforcement_cases_audit.json", "lease_register.json",
                   "lease_findings.json"}


def data_files_read_by_api():
    """Files the API opens under <api>/../data, found in the source itself."""
    wanted = set()
    for py in (ROOT / "api").glob("*.py"):
        src = py.read_text(encoding="utf-8")
        for m in re.finditer(r'"data",\s*"([\w.-]+)"', src):
            wanted.add(m.group(1))
    return sorted(wanted - RUNTIME_WRITTEN)


def main():
    print("MineWatch - does the API image contain what the API needs?\n")
    ignore = []
    if DOCKERIGNORE.exists():
        ignore = [l.strip() for l in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
                  if l.strip() and not l.strip().startswith("#")]

    with tempfile.TemporaryDirectory(prefix="mw-image-") as tmp:
        image = Path(tmp)
        try:
            workdir = replay(image, ignore)
        except FileNotFoundError as e:
            check("every COPY source exists in a checkout", False, e)
            return 1
        check("every COPY source exists in a checkout", True)

        run_dir = image / workdir.lstrip("/")
        shipped_py = sorted(p.name for p in (image / "app" / "api").glob("*.py"))
        repo_py = sorted(p.name for p in (ROOT / "api").glob("*.py"))
        check(f"image carries every module in api/ ({len(shipped_py)}/{len(repo_py)})",
              shipped_py == repo_py,
              "missing: " + ", ".join(sorted(set(repo_py) - set(shipped_py))))

        # A fresh interpreter, working directory inside the copy, and the
        # checkout nowhere on the path: import resolution is the container's.
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env.setdefault("DATABASE_URL", "postgresql://check:check@127.0.0.1:1/none")
        r = subprocess.run(
            [sys.executable, "-c",
             "import sys, os; sys.path[:] = [p for p in sys.path if p and "
             f"not os.path.abspath(p).startswith({str(ROOT)!r})]; "
             "sys.path.insert(0, os.getcwd()); import main; "
             "print(len(main.app.routes))"],
            cwd=run_dir, env=env, capture_output=True, text=True)
        last = [l for l in r.stderr.strip().splitlines() if l.strip()]
        check(f"main imports from {workdir} inside the image"
              + (f" ({r.stdout.strip()} routes)" if r.returncode == 0 else ""),
              r.returncode == 0, last[-1] if last else "no output")

        missing = []
        for name in data_files_read_by_api():
            in_repo = (ROOT / "data" / name).exists()
            in_image = (image / "app" / "data" / name).exists()
            mounted = name == "imagery"
            if in_repo and not in_image and not mounted:
                missing.append(name)
        check(f"data the API reads is shipped ({len(data_files_read_by_api())} paths)",
              not missing, "not in the image: " + ", ".join(missing))

        manifest = image / "app" / "data" / "panoramas" / "manifest.json"
        pics = list((image / "app" / "data" / "panoramas").glob("*.jpg"))
        check(f"panoramas shipped ({len(pics)} pictures + manifest)",
              manifest.exists() and len(pics) > 0,
              "the 360 viewer would list nothing")

        heavy = [p for p in image.rglob("*") if p.is_file() and p.stat().st_size > 20_000_000]
        check("no file over 20 MB baked into the image", not heavy,
              "\n".join(str(p.relative_to(image)) for p in heavy))

    print()
    if failures:
        print(f"FAILED - {len(failures)} check(s)")
        return 1
    print("PASSED - the image carries every module and data file the API uses.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
