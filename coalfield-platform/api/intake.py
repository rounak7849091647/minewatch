"""
Turning an uploaded file into rows.

WHAT THIS MODULE REFUSES TO DO is the point of it. A scanned lease deed that
this platform cannot read is stored, recorded, and marked `ocr_required` --
visibly unsearchable. It is never stored with empty text, because an empty
string in documents.document_page.text makes a full-text search silently
incomplete: the officer searching for a condition that is on page 4 of a
scanned clearance gets no hits and no reason, and concludes the condition is
not there. db/01_schema.sql says the same thing at the column:

    `text` is NULL until the page has been through OCR. That is not an
    oversight state to be tidied away.

So the three states mean exactly what they say:

  text_layer     every page carried extractable text; nothing was guessed
  ocr_complete   a page needed OCR, OCR ran, and the reading was good enough
  ocr_required   a page has no text this platform could obtain -- because no
                 engine is installed, or because the reading was too poor to
                 keep. The bytes are stored and the page is listed. It just
                 cannot be searched yet, and says so.

WHY NO RASTERISER IS BUNDLED. Reading a scanned PDF needs poppler or
equivalent plus an OCR engine: roughly 400 MB of system packages in an image
that is otherwise 200 MB, for a capability the department may not want on this
node at all. api/ocr.py already works with whatever engine is installed, so an
image built with tesseract gets `ocr_complete` from the same code path. The
default build gets `ocr_required` and `/api/v1/storage/status` says why.
"""

import os
import pathlib

try:
    import ocr                                              # noqa: F401
except ImportError:                                         # pragma: no cover
    from . import ocr                                       # type: ignore


class IntakeError(Exception):
    """The upload is not acceptable. Carries the reason shown to the officer."""


# 50 MB. A mine plan with survey sheets is a few megabytes; a hundred-megabyte
# upload is a scanner left on 1200 dpi, and accepting it silently fills a
# volume that holds evidence.
MAX_BYTES = int(os.environ.get("MINEWATCH_MAX_UPLOAD_BYTES", 50 * 1024 * 1024))

# Extension, not the browser's Content-Type: the client sets that header and
# it is routinely wrong (application/octet-stream for everything, from several
# government portals). The extension decides how the file is read, and reading
# it is what fails loudly if the extension lied.
ACCEPTED = {
    ".pdf":  "application/pdf",
    ".png":  "image/png",
    ".jpg":  "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif":  "image/tiff",
    ".tiff": "image/tiff",
}


def validate(filename, size):
    """The gate. Returns (extension, media type), or raises IntakeError."""
    if not filename or not str(filename).strip():
        raise IntakeError("the upload has no filename")
    ext = pathlib.Path(str(filename)).suffix.lower()
    if ext not in ACCEPTED:
        raise IntakeError(
            f"{ext or 'that file'} is not a document this repository accepts; "
            f"accepted: {', '.join(sorted(ACCEPTED))}")
    if size is not None and size <= 0:
        raise IntakeError("the upload is empty")
    if size is not None and size > MAX_BYTES:
        raise IntakeError(
            f"the upload is {size} bytes, over the {MAX_BYTES}-byte limit")
    return ext, ACCEPTED[ext]


def _pdf_pages(path):
    """
    Page text from a born-digital PDF, or None if pypdf is not installed.

    Returns a list with one entry per page, each either a string or None. None
    means the page carries no text layer -- a scan -- and is not the same as
    the empty string, which would mean a page that really is blank.
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    reader = PdfReader(str(path))
    out = []
    for page in reader.pages:
        try:
            text = (page.extract_text() or "").strip()
        except Exception:                                   # noqa: BLE001
            # A damaged page is a page with no text, not a failed upload. The
            # bytes are already worth keeping.
            text = ""
        out.append(text or None)
    return out


def _ocr_page(path):
    """One image through whatever engine is installed. Never raises."""
    try:
        return ocr.read_page(str(path))
    except ocr.OcrUnavailable as e:
        return {"engine": None, "confidence": None, "accepted": False,
                "text": None, "why_not": str(e)}
    except Exception as e:                                  # noqa: BLE001
        return {"engine": None, "confidence": None, "accepted": False,
                "text": None, "why_not": f"{type(e).__name__}: {e}"}


def read(path, ext):
    """
    What goes in the database for this file.

    Returns {page_count, ocr_status, ocr_engine, pages, note}, where each page
    is {page_no, text, ocr_confidence} and `text` may be None. `note` is the
    reason a page could not be read, and the API passes it back to the officer
    who uploaded it so "it is not searchable" arrives with a cause attached.
    """
    path = pathlib.Path(path)

    if ext == ".pdf":
        texts = _pdf_pages(path)
        if texts is None:
            # No PDF reader in this image. One page, recorded as unread; the
            # alternative is claiming a page count we did not obtain.
            return {"page_count": 1, "ocr_status": "ocr_required",
                    "ocr_engine": None,
                    "pages": [{"page_no": 1, "text": None,
                               "ocr_confidence": None}],
                    "note": "no PDF reader is installed, so this document was "
                            "stored without being read. Install pypdf to "
                            "extract born-digital text."}
        if not texts:
            raise IntakeError("that PDF has no pages")
        pages = [{"page_no": i, "text": t, "ocr_confidence": None}
                 for i, t in enumerate(texts, 1)]
        unread = [p["page_no"] for p in pages if p["text"] is None]
        if not unread:
            return {"page_count": len(pages), "ocr_status": "text_layer",
                    "ocr_engine": None, "pages": pages, "note": None}
        # Scanned, wholly or partly. Rasterising those pages needs a tool this
        # image does not carry; see the module header.
        return {"page_count": len(pages), "ocr_status": "ocr_required",
                "ocr_engine": None, "pages": pages,
                "note": f"page(s) {', '.join(map(str, unread))} carry no text "
                        f"layer and were not put through OCR: "
                        f"{ocr.status()['why_not'] or 'no rasteriser is installed'}"}

    result = _ocr_page(path)
    accepted = bool(result.get("accepted"))
    return {
        "page_count": 1,
        "ocr_status": "ocr_complete" if accepted else "ocr_required",
        "ocr_engine": result.get("engine"),
        "pages": [{"page_no": 1,
                   "text": result.get("text"),
                   "ocr_confidence": result.get("confidence")}],
        "note": None if accepted else result.get("why_not"),
    }
