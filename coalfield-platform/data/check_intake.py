#!/usr/bin/env python3
"""
Does document intake refuse the right files, and admit what it cannot read?

    python data/check_intake.py

No database and no network. This is about api/intake.py's two jobs: deciding
what may be filed at all, and deciding what the three ocr_status values mean
for a given file.

THE ASSERTION THIS FILE EXISTS FOR is that a page whose text could not be
obtained is stored with text NULL and never with an empty string. The
difference is invisible in a response body and decisive in a search: an empty
string is indexed, matches nothing, and reports no hits with no reason, so an
officer searching for a condition that is on page 4 of a scanned clearance
concludes it is not there. NULL plus ocr_status='ocr_required' says "this
platform has not read that page", which is true and actionable.
"""

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "api"))

import intake                                               # noqa: E402

failures = []
checks = 0


def check(name, ok, detail=""):
    global checks
    checks += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        failures.append(name)


def refuses(name, filename, size=1000):
    try:
        intake.validate(filename, size)
        check(name, False, "the file was accepted")
    except intake.IntakeError:
        check(name, True)
    except Exception as e:                                  # noqa: BLE001
        check(name, False, f"refused, but not as IntakeError: "
                           f"{type(e).__name__}: {e}")


def text_pdf(path, text):
    """A born-digital PDF, written by hand so this check needs no writer."""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objs = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length " + str(len(stream)).encode() + b">>stream\n" + stream
        + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj".encode() + body + b"endobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n"
            .encode()) + b"%%EOF\n"
    pathlib.Path(path).write_bytes(bytes(out))


def main():
    print("MineWatch - document intake\n")
    import tempfile
    tmp = pathlib.Path(tempfile.mkdtemp())

    # ---- 1. the gate ------------------------------------------------
    refuses("a file with no name is refused", "")
    refuses("an executable is refused", "payload.exe")
    refuses("a file with no extension is refused", "scan")
    refuses("an empty upload is refused", "deed.pdf", 0)
    refuses("an upload over the size limit is refused",
            "deed.pdf", intake.MAX_BYTES + 1)

    for name, want in (("deed.pdf", ".pdf"), ("SCAN.PDF", ".pdf"),
                       ("plate.JPEG", ".jpeg"), ("sheet.tif", ".tif")):
        try:
            ext, media = intake.validate(name, 1000)
            check(f"{name} is accepted as {want}", ext == want,
                  f"got {ext} ({media})")
        except intake.IntakeError as e:
            check(f"{name} is accepted as {want}", False, str(e))

    check("the size limit is configurable",
          intake.MAX_BYTES == int(os.environ.get(
              "MINEWATCH_MAX_UPLOAD_BYTES", 50 * 1024 * 1024)))

    # ---- 2. a PDF with a text layer ---------------------------------
    deed = tmp / "deed.pdf"
    text_pdf(deed, "Lease deed clause 7 area 311.1 ha")
    try:
        import pypdf                                        # noqa: F401
        have_pypdf = True
    except ImportError:
        have_pypdf = False
    # Not skipped when pypdf is missing: a check that quietly passes because a
    # dependency is absent is the failure mode this ladder is built against.
    check("pypdf is installed, so born-digital text can be extracted",
          have_pypdf,
          "pip install pypdf - without it every PDF is filed unsearchable")

    if have_pypdf:
        got = intake.read(deed, ".pdf")
        check("a text-layer PDF reads as text_layer",
              got["ocr_status"] == "text_layer", got["ocr_status"])
        check("its page carries the text", "clause 7" in (got["pages"][0]["text"] or ""),
              repr(got["pages"][0]["text"]))
        check("a readable document has no note to explain itself",
              got["note"] is None, got["note"])

        # ---- 3. a scan: the honest state --------------------------------
        from pypdf import PdfWriter
        scan = tmp / "scan.pdf"
        w = PdfWriter()
        w.add_blank_page(width=300, height=200)
        with open(scan, "wb") as fh:
            w.write(fh)
        got = intake.read(scan, ".pdf")
        check("a PDF with no text layer reads as ocr_required",
              got["ocr_status"] == "ocr_required", got["ocr_status"])
        check("its page text is NULL, not an empty string",
              got["pages"][0]["text"] is None,
              f"got {got['pages'][0]['text']!r}: an empty string would be "
              f"indexed and would match nothing, silently")
        check("and it says why it could not be read",
              bool(got["note"]), got["note"])

        # A PDF whose cross-reference table is damaged or missing. Scanners
        # truncate and mail gateways re-encode; the officer still has to be
        # able to file the one copy the department has. It is stored and
        # marked unread, not refused and not a 500.
        broken = tmp / "broken.pdf"
        broken.write_bytes(b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n%%EOF")
        got = intake.read(broken, ".pdf")
        check("an unreadable PDF is still filed, as ocr_required",
              got["ocr_status"] == "ocr_required", got["ocr_status"])
        check("and says it could not be read, rather than failing",
              bool(got["note"]) and got["pages"][0]["text"] is None,
              f"note={got['note']!r} text={got['pages'][0]['text']!r}")

    # ---- 4. an image, with or without an engine ----------------------
    plate = tmp / "plate.png"
    plate.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)   # not a real PNG
    got = intake.read(plate, ".png")
    check("an image is one page", got["page_count"] == 1, got["page_count"])
    import ocr
    if ocr.available():
        check("with an engine installed, an image is attempted",
              got["ocr_status"] in ("ocr_complete", "ocr_required"),
              got["ocr_status"])
    else:
        check("with no OCR engine, an image reads as ocr_required",
              got["ocr_status"] == "ocr_required", got["ocr_status"])
        check("its text is NULL, not an empty string",
              got["pages"][0]["text"] is None,
              repr(got["pages"][0]["text"]))
        check("and it says why", bool(got["note"]), got["note"])

    check("every status returned is one the schema allows",
          got["ocr_status"] in ("text_layer", "ocr_complete", "ocr_required"),
          got["ocr_status"])

    print()
    if checks < 22:
        print(f"FAILED - only {checks} checks ran; this file should assert more")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. Intake refuses what it must, and admits "
          f"what it could not read.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
