"""
Field extraction from document text.

Pure functions over strings. No database, no OCR, no I/O — the same shape as
prospectivity.py, and for the same reason: this is logic that has to be
readable and identical wherever it runs.

WHERE OCR SITS. This module starts from TEXT. Getting text out of a scanned
page is a separate step and it is NOT implemented here — there is no OCR
engine on this machine and no scanned pages to feed it. In production that
step is PaddleOCR (Apache 2.0, handles Telugu) writing into
documents.document_page.text, and `ocr_status` records whether a document has
been through it. Documents marked `ocr_required` have no text and therefore no
extracted fields, which is the honest representation of a repository
mid-ingestion rather than one pretending to be complete.

WHY EXTRACT AT ALL. A mining lease file says things that the master record
also says: the sanctioned capacity, the leased area, the validity of a
clearance. When the two disagree, one of them is wrong, and until somebody
compares them nobody knows which. That comparison is the point of this module
— searchable text is a convenience, but a document that contradicts the
database is a finding.
"""

import re
from datetime import date

# Numbers in these documents are written the way Indian official documents
# write them: 1,23,456.78. A plain float() chokes on the separators, and
# stripping them without noticing the grouping is how 1,23,456 becomes 123456
# in one place and 1.23 in another.
_NUM = r"([\d][\d,]*(?:\.\d+)?)"


def _num(s):
    try:
        return float(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def _date(d, m, y):
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


# Context the extractor must NOT read as the document's own statement.
# A survey report that says "the computed extent is X against a recorded area
# of Y" contains both the document's figure and the master record's, and a
# first-match-wins rule grabs Y — so the document appears to agree with the
# database no matter what X says. This is the whole failure mode of extraction
# without context, and it is silent.
REJECT_BEFORE = re.compile(r"(recorded|registered|as per record|master)\s*$", re.I)


# Each rule: key, compiled pattern, how to turn a match into a value.
# Patterns are deliberately several per field. Real files are not consistent —
# "valid up to", "valid until", "shall remain valid till" all appear, and a
# single pattern silently extracts nothing from two thirds of the corpus.
RULES = [
    ("capacity_mtpa", [
        re.compile(_NUM + r"\s*(?:MTPA|million tonnes? per annum)", re.I),
        re.compile(r"capacity\s+of\s+" + _NUM + r"\s*million tonnes", re.I),
    ], "numeric", "MTPA"),

    ("lease_area_ha", [
        # Most specific first. A survey report states its OWN computed figure
        # and then quotes the recorded one for comparison; the generic pattern
        # below would take whichever came first in the sentence.
        re.compile(r"computed extent of the lease is\s+" + _NUM + r"\s*hectares?", re.I),
        re.compile(r"over an area of\s+" + _NUM + r"\s*(?:hectares?|ha)\b", re.I),
        re.compile(r"(?:area|extent)\s+of\s+" + _NUM + r"\s*hectares?", re.I),
    ], "numeric", "ha"),

    ("diverted_area_ha", [
        re.compile(r"diversion of\s+" + _NUM + r"\s*hectares?", re.I),
        re.compile(r"forest land measuring\s+" + _NUM + r"\s*hectares?", re.I),
    ], "numeric", "ha"),

    ("valid_until", [
        re.compile(r"valid\s+(?:until|up\s?to|till)\s+(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})", re.I),
        re.compile(r"shall remain valid till\s+(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})", re.I),
        re.compile(r"expires? on\s+(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})", re.I),
    ], "date", None),

    ("proposal_no", [
        re.compile(r"\b(FP/[A-Z]{2}/[A-Z]+/\d+/\d{4})\b"),
    ], "text", None),

    ("mine_code", [
        re.compile(r"\b([A-Z]{3}/(?:OC|UG)/\d{4})\b"),
    ], "text", None),

    ("seam_count", [
        re.compile(r"(\d+)\s*(?:workable\s+)?seams?\b", re.I),
    ], "numeric", "seams"),
]


def extract(text, page_no=1):
    """
    Pull structured fields out of one page of document text.

    Returns a list of dicts. The FIRST match wins per field per page — later
    mentions in these documents are cross-references, not fresh statements.
    """
    if not text:
        return []
    out = []
    for key, patterns, kind, unit in RULES:
        for pat in patterns:
            m = _search_ok(pat, text)
            if not m:
                continue
            if kind == "numeric":
                v = _num(m.group(1))
                if v is None:
                    continue
                out.append({"field_key": key, "field_value": m.group(1),
                            "value_numeric": v, "value_date": None,
                            "unit": unit, "page_no": page_no,
                            "method": "regex", "snippet": _snippet(text, m)})
            elif kind == "date":
                v = _date(*m.groups())
                if v is None:
                    continue
                out.append({"field_key": key, "field_value": m.group(0),
                            "value_numeric": None, "value_date": v,
                            "unit": unit, "page_no": page_no,
                            "method": "regex", "snippet": _snippet(text, m)})
            else:
                out.append({"field_key": key, "field_value": m.group(1),
                            "value_numeric": None, "value_date": None,
                            "unit": unit, "page_no": page_no,
                            "method": "regex", "snippet": _snippet(text, m)})
            break
    return out


def _search_ok(pat, text):
    """First match whose preceding words do not disown it."""
    for m in pat.finditer(text):
        before = text[max(0, m.start() - 24):m.start()]
        if REJECT_BEFORE.search(before.strip()):
            continue
        return m
    return None


def _snippet(text, m, pad=60):
    """The surrounding sentence, so a reviewer can see what was read."""
    a = max(0, m.start() - pad)
    b = min(len(text), m.end() + pad)
    return ("… " if a else "") + " ".join(text[a:b].split()) + (" …" if b < len(text) else "")


# ---------------------------------------------------------------------------
# Comparing the document against the master record
# ---------------------------------------------------------------------------

# Tolerances. A document and a database will never agree to the last decimal —
# rounding, revisions, different survey vintages. These are the points beyond
# which the difference stops being noise and starts being a discrepancy.
TOLERANCE = {
    "capacity_mtpa": 0.01,      # 1% - a sanctioned capacity is a specific number
    "lease_area_ha": 0.02,      # 2% - survey vintages legitimately differ
    "diverted_area_ha": 0.02,
}

FIELD_LABEL = {
    "capacity_mtpa": "Sanctioned capacity",
    "lease_area_ha": "Lease area",
    "diverted_area_ha": "Forest area diverted",
    "valid_until": "Validity",
}


def compare(field_key, doc_value, master_value):
    """
    Is the document's figure consistent with the master record?

    Returns None when they agree or cannot be compared, otherwise a dict
    describing the disagreement. Nothing here decides which side is right —
    that is a question for whoever holds the file.
    """
    if doc_value is None or master_value is None:
        return None
    tol = TOLERANCE.get(field_key)
    if tol is None:
        return None
    if master_value == 0:
        return None
    delta = abs(doc_value - master_value) / abs(master_value)
    if delta <= tol:
        return None
    return {
        "field_key": field_key,
        "label": FIELD_LABEL.get(field_key, field_key),
        "document_value": round(doc_value, 3),
        "master_value": round(master_value, 3),
        "difference_pct": round(delta * 100, 1),
        "tolerance_pct": round(tol * 100, 1),
        "note": (f"the document states {doc_value:g} and the master record holds "
                 f"{master_value:g}, a difference of {delta * 100:.1f}% against a "
                 f"{tol * 100:.0f}% tolerance"),
    }
