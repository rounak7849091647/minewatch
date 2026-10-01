"""
Object keys are untrusted input, and OCR must never invent text.

    python data/check_objectstore.py

An `object_key` arrives from the database, a URL or a form. Joining one onto a
root without checking is how "documents/../../etc/passwd" becomes a real file
read, and this is the only place in the platform where a caller-supplied
string becomes a filesystem path. So the traversal cases below are not
hypothetical hygiene; they are the reason `validate_key` exists.

The OCR checks guard the other direction: with no engine installed the runner
must refuse, loudly, rather than write an empty string into
`document_page.text` -- which would make the full-text search silently
complete instead of visibly incomplete, and would feed api/extraction.py
figures nobody read off a page.
"""

import ast
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

import objectstore as OS                                        # noqa: E402
import ocr as OCR                                               # noqa: E402

FAILURES = []


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def refuses(name, key):
    try:
        OS.validate_key(key)
        check(name, False, f"{key!r} was accepted")
    except OS.KeyError_:
        check(name, True)


def run():
    tmp = pathlib.Path(tempfile.mkdtemp())
    root = tmp / "objects"
    store = OS.FileStore(root)

    # ------------------------------------------------------- key validation
    refuses("a key climbing out of the root is refused", "a/../../etc/passwd")
    refuses("a bare parent segment is refused", "../secrets")
    refuses("an absolute key is refused", "/etc/passwd")
    refuses("a backslash key is refused", r"a\..\..\windows\system32")
    refuses("an embedded null is refused", "a\x00b")
    refuses("an empty segment is refused", "documents//1")
    refuses("a trailing separator is refused", "documents/1/")
    refuses("a current-directory segment is refused", "documents/./1")
    refuses("an empty key is refused", "")
    refuses("a non-string key is refused", None)
    refuses("an over-long key is refused", "a/" * 300 + "b")
    refuses("a segment starting with a dot is refused", ".hidden/x")
    refuses("a segment with a space is refused", "documents/my file.pdf")

    check("an ordinary key is accepted",
          OS.validate_key("documents/PCP-OC-0112/7/v1.pdf")
          == "documents/PCP-OC-0112/7/v1.pdf")

    # ------------------------------------------------------ key generation
    k = OS.key_for(mine_code="PCP/OC/0112", document_id=7, version=2,
                   filename="Mine Plan 2026.PDF")
    check("a generated key is safe even from a slashed mine code",
          k == "documents/PCP-OC-0112/7/v2.pdf", k)
    weird = OS.key_for(mine_code="../../etc", document_id=1, version=1,
                       filename="x.pdf")
    check("a generated key cannot be escaped through the mine code",
          ".." not in weird, weird)
    noext = OS.key_for(mine_code="A", document_id=1, version=1,
                       filename="report.tar.gz.exe.")
    check("a suspicious extension is dropped rather than carried",
          noext.endswith("/v1"), noext)

    # -------------------------------------------------------- put and get
    src = tmp / "plan.pdf"
    src.write_bytes(b"%PDF-1.7\nnot really a pdf\n" * 100)
    meta = store.put(k, src)
    check("put reports the size and digest it stored",
          meta["bytes"] == src.stat().st_size
          and meta["sha256"] == OS.sha256_of(src), str(meta))
    check("the object is where the key says", store.exists(k))
    check("stat agrees with put", store.stat(k)["bytes"] == meta["bytes"])

    out = tmp / "fetched.pdf"
    store.get(k, out)
    check("what comes back is byte-identical",
          out.read_bytes() == src.read_bytes())
    with store.open(k) as fh:
        check("open streams the same bytes", fh.read() == src.read_bytes())

    # A rewrite must not leave a half-written object behind.
    src2 = tmp / "plan2.pdf"
    src2.write_bytes(b"%PDF-1.7\nversion two\n")
    store.put(k, src2)
    check("a rewrite replaces the object atomically",
          store.open(k).read() == src2.read_bytes())
    leftovers = list(root.rglob("*.part"))
    check("no partial files are left behind", not leftovers, str(leftovers))

    # ------------------------------------------------------------ missing
    try:
        store.get("documents/nope/1/v1.pdf", tmp / "x")
        check("a missing object raises rather than returning empty", False)
    except OS.ObjectStoreError:
        check("a missing object raises rather than returning empty", True)
    check("exists() is false for a missing object",
          not store.exists("documents/nope/1/v1.pdf"))
    check("exists() is false, not an exception, for a malformed key",
          not store.exists("../../etc/passwd"))

    # A symlink inside the root pointing out of it must not be readable: the
    # key text alone is innocent, so only resolution catches this.
    outside = tmp / "outside.txt"
    outside.write_text("secret")
    link_dir = root / "documents" / "evil"
    link_dir.mkdir(parents=True, exist_ok=True)
    try:
        (link_dir / "1").symlink_to(tmp)
        try:
            store.open("documents/evil/1/outside.txt")
            check("a symlink escaping the root is refused", False,
                  "it was read")
        except (OS.KeyError_, OS.ObjectStoreError):
            check("a symlink escaping the root is refused", True)
    except OSError:
        check("a symlink escaping the root is refused", True, "symlink n/a")

    # ---------------------------------------------------------- config URL
    check("a file URL builds a filesystem store",
          isinstance(OS.from_url("file:///tmp/x"), OS.FileStore))
    s3 = OS.from_url("s3://bucket?endpoint=https://minio.local&region=in-1")
    check("an s3 URL carries the endpoint and region",
          s3.bucket == "bucket" and s3.endpoint == "https://minio.local"
          and s3.region == "in-1")
    for bad, why in (("", "unset"), ("ftp://x", "unsupported scheme"),
                     ("s3://", "no bucket"), ("file://", "no path")):
        try:
            OS.from_url(bad)
            check(f"a {why} store URL is refused at startup", False)
        except OS.ObjectStoreError:
            check(f"a {why} store URL is refused at startup", True)

    # The vendor decision is still open (DECISIONS.md), and this module must
    # not have quietly settled it.
    # Read the imports from the AST, not the text: the module's own docstring
    # names `import minio` as the thing it is avoiding, and a substring search
    # cannot tell an explanation from an import.
    tree = ast.parse((ROOT / "api" / "objectstore.py").read_text(encoding="utf-8"))
    imported = set()
    module_level = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names = {(node.module or "").split(".")[0]}
        else:
            continue
        imported |= names
        if node.col_offset == 0:
            module_level |= names

    check("no object-store vendor is hard-wired",
          not (imported & {"minio", "google", "azure"}),
          f"imports: {sorted(imported)}")
    check("boto3 is imported lazily, not at module scope",
          "boto3" not in module_level, f"module level: {sorted(module_level)}")

    # ---------------------------------------------------------------- OCR
    st = OCR.status()
    check("OCR reports whether it can actually run",
          isinstance(st["usable"], bool) and "tesseract" in st["engine_registry"])
    if not st["usable"]:
        check("with no engine, OCR says so instead of being silent",
              st["why_not"] and "will not guess" in st["why_not"])
        try:
            OCR.read_page("/nonexistent.png")
            check("with no engine, reading a page refuses", False,
                  "it returned something")
        except OCR.OcrUnavailable:
            check("with no engine, reading a page refuses", True)
    else:
        check("with an engine present, it is named", bool(st["engines_available"]))

    try:
        OCR.read_page("/nonexistent.png", engine_name="not-an-engine")
        check("an unknown engine name is refused", False)
    except OCR.OcrUnavailable as e:
        check("an unknown engine name is refused", "unknown OCR engine" in str(e))

    check("the confidence floor is high enough to be worth having",
          OCR.MIN_CONFIDENCE >= 60.0, str(OCR.MIN_CONFIDENCE))

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("object store and OCR: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
