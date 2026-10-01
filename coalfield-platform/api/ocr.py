"""
Making a scanned page searchable, and refusing to pretend when it cannot.

WHAT THE SCHEMA ALREADY SAYS. `documents.document.ocr_status` has three
values, and the comment above them has been right all along:

    text_layer    born-digital, text extracted directly
    ocr_complete  scanned, put through OCR
    ocr_required  scanned, NOT yet processed -- no searchable text

`document_page.text` is NULL until a page has been through OCR, and the schema
argues -- correctly -- that this is not an untidy state to be cleaned up: a
repository mid-ingestion genuinely has pages it cannot search, and an empty
string would make the search silently incomplete instead of visibly so.

WHAT WAS MISSING. Everything that moves a page from `ocr_required` to
`ocr_complete`. There is no engine anywhere in this project and there never
has been.

WHY THIS FILE DOES NOT SHIP ONE. Tesseract, PaddleOCR and the cloud APIs are
different answers to different questions -- Devanagari and Telugu support,
licensing, whether page images may leave the Department's network at all --
and none of that is settled. So this is the seam: a small interface, a
registry, and a runner that carries the confidence and the engine name into
the database so a reviewer can see what read a page and how sure it was.

**It will not invent text.** With no engine installed, `available()` is empty
and running the queue reports what it could not do and changes nothing. That
matters more here than it looks: `api/extraction.py` pulls royalty figures and
lease areas out of page text, and a plausible-looking hallucinated number
flowing into a royalty demand is the worst failure this platform could have.
A page that cannot be read stays NULL, stays `ocr_required`, and stays visibly
missing.

CONFIDENCE IS NOT A DECORATION. Every engine returns one, it is stored per
page, and `MIN_CONFIDENCE` is the floor below which text is discarded rather
than written. A 40% confidence reading of a tonnage is not a weak fact, it is
a wrong one waiting to be quoted in a notice.
"""

import os
import shutil

# Below this, the text is not worth having: extraction.py would happily pull a
# number out of it and nothing downstream would know how it was read.
MIN_CONFIDENCE = 70.0

_ENGINES = {}


class OcrUnavailable(Exception):
    """No engine can run here. The message says what to install."""


def engine(name):
    """Register an engine. Each is a callable(image_path) -> (text, confidence)."""
    def wrap(fn):
        _ENGINES[name] = fn
        return fn
    return wrap


# --------------------------------------------------------------------------
# Engines
#
# Each declares how to detect itself. Detection is deliberately a real check
# for the binary or the import rather than a try/except around the first page:
# discovering at page 400 of a 900-page scan that nothing was installed is a
# waste of an hour and of somebody's afternoon.
# --------------------------------------------------------------------------

def _have_tesseract():
    return shutil.which("tesseract") is not None


@engine("tesseract")
def _tesseract(image_path, lang=None):
    """
    Tesseract via pytesseract. `lang` matters: a Telugu or Devanagari page read
    with the English model returns confident nonsense rather than nothing,
    which is the failure mode this module exists to avoid.
    """
    if not _have_tesseract():
        raise OcrUnavailable(
            "tesseract is not on PATH. macOS: brew install tesseract "
            "tesseract-lang · Debian: apt install tesseract-ocr "
            "tesseract-ocr-tel tesseract-ocr-hin")
    try:
        import pytesseract
        from PIL import Image
    except ImportError as e:
        raise OcrUnavailable(
            "the tesseract engine needs its Python bindings:  "
            "pip install pytesseract pillow") from e

    lang = lang or os.environ.get("MINEWATCH_OCR_LANG", "eng")
    img = Image.open(image_path)
    text = pytesseract.image_to_string(img, lang=lang)
    data = pytesseract.image_to_data(img, lang=lang,
                                     output_type=pytesseract.Output.DICT)
    # Tesseract reports -1 for blocks it did not attempt; averaging those in
    # would drag a good page's confidence down and a blank page's up.
    scores = [float(c) for c in data.get("conf", []) if str(c) not in ("-1", "")]
    confidence = sum(scores) / len(scores) if scores else 0.0
    return text.strip(), round(confidence, 2)


def available():
    """Which engines could actually run on this machine, in preference order."""
    out = []
    if _have_tesseract():
        try:
            import pytesseract  # noqa: F401
            import PIL          # noqa: F401
            out.append("tesseract")
        except ImportError:
            pass
    return out


def status():
    """
    What an operator needs in order to know whether the queue will move.
    Surfaced by the API so "search finds nothing" has a visible cause.
    """
    have = available()
    return {
        "engines_available": have,
        "engine_registry": sorted(_ENGINES),
        "min_confidence": MIN_CONFIDENCE,
        "language": os.environ.get("MINEWATCH_OCR_LANG", "eng"),
        "usable": bool(have),
        "why_not": (None if have else
                    "no OCR engine is installed, so pages marked "
                    "ocr_required cannot be made searchable. Install one "
                    "(see api/ocr.py) or leave them visibly unsearchable; "
                    "this platform will not guess at their text."),
    }


def read_page(image_path, engine_name=None, lang=None):
    """
    One page. Returns {text, confidence, engine, accepted}.

    Text below MIN_CONFIDENCE comes back with accepted=False and text=None.
    The caller stores the confidence and the engine either way, because "this
    page was attempted and the reading was too poor to keep" is a different
    and more useful state than "this page was never attempted".
    """
    have = available()
    if engine_name and engine_name not in _ENGINES:
        raise OcrUnavailable(f"unknown OCR engine {engine_name!r}; "
                             f"registered: {sorted(_ENGINES)}")
    chosen = engine_name or (have[0] if have else None)
    if chosen is None:
        raise OcrUnavailable(status()["why_not"])

    text, confidence = _ENGINES[chosen](image_path, lang=lang)
    accepted = confidence >= MIN_CONFIDENCE and bool(text)
    return {
        "engine": chosen,
        "confidence": confidence,
        "accepted": accepted,
        "text": text if accepted else None,
        "why_not": (None if accepted else
                    (f"confidence {confidence} is below the {MIN_CONFIDENCE} "
                     f"floor" if text else "the engine returned no text")),
    }
