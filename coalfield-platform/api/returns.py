"""
What a production return and a payment have to say before they are filed.

ONE DEFINITION, TWO BACKENDS, the same arrangement as api/cases.py: the
FastAPI service and data/preview_server.py both call this, so a return the
preview accepts is one PostgreSQL accepts and the refusals read identically.
data/check_returns.py holds this file to the CHECK constraints in
db/01_schema.sql, so a rule loosened in one place fails there rather than
arriving as a constraint violation in front of an officer.

WHY THE MONTH IS ENFORCED. operations.production_period is UNIQUE on
(mine_id, period_start) and revenue.v_demand_basis aggregates it by calendar
quarter. A return filed for 15 Jan - 14 Feb breaks neither constraint and
quietly lands in the January quarter carrying half of February: the demand is
then wrong and nothing says so. A return covers a calendar month or it is
refused.
"""

import calendar
import datetime as dt
import re

ENTRY_MODES = ("form", "bulk_upload", "api")

# The columns a bulk file may carry, and the field each maps to. Spreadsheets
# arrive with whatever heading the clerk typed, so matching is case- and
# separator-insensitive; anything unrecognised is reported rather than
# ignored, because a misspelt "rom_tonnes" silently filing zeros is the
# failure this is written against.
COLUMNS = {
    "mine_code": "mine_code", "mine": "mine_code",
    "period_start": "period_start", "from": "period_start",
    "period_end": "period_end", "to": "period_end",
    "rom_tonne": "rom_tonne", "rom": "rom_tonne", "production_t": "rom_tonne",
    "ob_removed_cum": "ob_removed_cum", "ob": "ob_removed_cum",
    "overburden_cum": "ob_removed_cum",
    "beneficiated_tonne": "beneficiated_tonne", "washed_t": "beneficiated_tonne",
    "closing_stock_t": "closing_stock_t", "closing_stock": "closing_stock_t",
    "working_days": "working_days",
}


class ReturnError(Exception):
    """A filing this platform will not record, with the reason to show."""


def _key(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")


def map_columns(headings):
    """
    Heading row -> field names. Raises on a heading it does not know, naming
    it: a bulk upload that silently drops a column is worse than one refused.
    """
    out, unknown = [], []
    for h in headings:
        k = _key(h)
        if not k:
            out.append(None)
            continue
        if k not in COLUMNS:
            unknown.append(str(h))
            out.append(None)
            continue
        out.append(COLUMNS[k])
    if unknown:
        raise ReturnError(
            f"unrecognised column(s): {', '.join(unknown)}. Accepted: "
            f"{', '.join(sorted(set(COLUMNS.values())))}")
    if "mine_code" not in out or "period_start" not in out:
        raise ReturnError("the file must carry at least mine_code and "
                          "period_start columns")
    return out


def _date(value, field):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = str(value or "").strip()
    if not text:
        raise ReturnError(f"{field} is required")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ReturnError(f"{field} {text!r} is not a date this platform reads; "
                      f"use YYYY-MM-DD")


def _number(value, field, *, required=False, minimum=0.0):
    if value is None or str(value).strip() == "":
        if required:
            raise ReturnError(f"{field} is required")
        return None
    try:
        n = float(str(value).replace(",", "").strip())
    except ValueError:
        raise ReturnError(f"{field} {value!r} is not a number")
    if n != n or n in (float("inf"), float("-inf")):
        raise ReturnError(f"{field} is not a finite number")
    if minimum is not None and n < minimum:
        raise ReturnError(f"{field} cannot be negative")
    return n


def validate_return(row):
    """A single monthly return, normalised. Raises ReturnError with the why."""
    mine_code = str(row.get("mine_code") or "").strip()
    if not mine_code:
        raise ReturnError("mine_code is required")

    start = _date(row.get("period_start"), "period_start")
    if start.day != 1:
        raise ReturnError(
            f"period_start {start} is not the first of a month. A return "
            f"covers one calendar month; a window that straddles two lands in "
            f"the wrong quarter and makes its royalty demand wrong.")
    last = calendar.monthrange(start.year, start.month)[1]
    expected_end = start.replace(day=last)
    end = _date(row["period_end"], "period_end") if row.get("period_end") \
        else expected_end
    if end != expected_end:
        raise ReturnError(
            f"period_end {end} does not close the month beginning {start}; "
            f"it should be {expected_end}")

    rom = _number(row.get("rom_tonne"), "rom_tonne", required=True)
    ob = _number(row.get("ob_removed_cum"), "ob_removed_cum") or 0.0
    ben = _number(row.get("beneficiated_tonne"), "beneficiated_tonne")
    if ben is not None and ben > rom:
        raise ReturnError(
            f"beneficiated_tonne {ben} exceeds rom_tonne {rom}: the saleable "
            f"fraction cannot be larger than what came out of the ground")
    stock = _number(row.get("closing_stock_t"), "closing_stock_t") or 0.0

    days = row.get("working_days")
    if days is not None and str(days).strip() != "":
        days = int(_number(days, "working_days"))
        if not 0 <= days <= last:
            raise ReturnError(f"working_days {days} is not possible in a month "
                              f"of {last} days")
    else:
        days = None

    return {"mine_code": mine_code, "period_start": start, "period_end": end,
            "rom_tonne": rom, "ob_removed_cum": ob,
            "beneficiated_tonne": ben, "closing_stock_t": stock,
            "working_days": days}


def validate_payment(body, today=None):
    """A payment against a raised demand."""
    today = today or dt.date.today()
    try:
        demand_id = int(body.get("demand_id"))
    except (TypeError, ValueError):
        raise ReturnError("demand_id is required and must be a number")
    amount = _number(body.get("paid_amount"), "paid_amount", required=True)
    if amount <= 0:
        raise ReturnError("paid_amount must be more than zero; a reversal is "
                          "a credit note, not a payment of nothing")
    paid_on = _date(body.get("paid_on"), "paid_on") if body.get("paid_on") \
        else today
    if paid_on > today:
        raise ReturnError(f"paid_on {paid_on} is in the future")
    ref = (body.get("txn_ref") or "").strip() or None
    if ref and len(ref) > 64:
        raise ReturnError("txn_ref is implausibly long")
    # Deliberately NOT refused when it exceeds the demand. Interest, a
    # consolidated transfer covering several demands, and a rounding
    # difference at the treasury all produce a payment larger than the figure
    # demanded, and a platform that refuses them forces the clerk to record
    # something untrue instead.
    return {"demand_id": demand_id, "paid_amount": amount,
            "paid_on": paid_on, "txn_ref": ref}


def quarter_of(day):
    """The quarter a date falls in, as (start, end)."""
    q = (day.month - 1) // 3
    start = dt.date(day.year, q * 3 + 1, 1)
    end_month = q * 3 + 3
    return start, dt.date(day.year, end_month,
                          calendar.monthrange(day.year, end_month)[1])


# ---------------------------------------------------------------- bulk files
MAX_ROWS = 5000


def rows_from_csv(data):
    """Rows of a CSV, as dicts keyed by field name."""
    import csv
    import io
    text = data.decode("utf-8-sig") if isinstance(data, bytes) else data
    reader = csv.reader(io.StringIO(text))
    try:
        headings = next(reader)
    except StopIteration:
        raise ReturnError("the file is empty")
    fields = map_columns(headings)
    return _rows(fields, reader)


def rows_from_xlsx(data):
    """
    Rows of the first worksheet. Returns, not raises, when openpyxl is absent:
    a department that files in Excel is the normal case, not an edge one, so
    the API says plainly that this build cannot read it rather than failing
    with an ImportError the officer cannot act on.
    """
    try:
        import openpyxl
    except ImportError:
        raise ReturnError(
            "this build cannot read .xlsx files; openpyxl is not installed. "
            "Save the sheet as CSV and upload that.")
    import io
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    it = ws.iter_rows(values_only=True)
    try:
        headings = list(next(it))
    except StopIteration:
        raise ReturnError("the sheet is empty")
    fields = map_columns(headings)
    return _rows(fields, it)


def _rows(fields, source):
    out = []
    for n, raw in enumerate(source, start=2):          # row 1 is the heading
        values = list(raw)
        if not any(str(v or "").strip() for v in values):
            continue                                   # a blank spacer row
        if len(out) >= MAX_ROWS:
            raise ReturnError(f"more than {MAX_ROWS} rows; split the file")
        row = {}
        for field, value in zip(fields, values):
            if field:
                row[field] = value
        row["_row"] = n
        out.append(row)
    if not out:
        raise ReturnError("the file has a heading row and no returns")
    return out


# ---------------------------------------------------------------- despatch
# The CHECK constraints in db/01_schema.sql, restated here so a consignment is
# refused with a sentence rather than with "new row for relation violates
# check constraint operations_despatch_mode_check".
DESPATCH_MODES = ("Rail", "Road", "MGR", "Conveyor", "Ropeway")
CONSUMER_TYPES = ("Power", "Cement", "Sponge Iron", "Washery", "Trader",
                  "Captive")


def validate_despatch(body, today=None):
    """One consignment leaving a mine."""
    today = today or dt.date.today()
    mine_code = str((body or {}).get("mine_code") or "").strip()
    if not mine_code:
        raise ReturnError("mine_code is required")

    when = _date(body.get("despatch_date"), "despatch_date") \
        if body.get("despatch_date") else today
    if when > today:
        raise ReturnError(f"despatch_date {when} is in the future")

    qty = _number(body.get("quantity_t"), "quantity_t", required=True)
    if qty <= 0:
        raise ReturnError("quantity_t must be more than zero; a consignment "
                          "of nothing did not leave the mine")

    mode = str(body.get("mode") or "").strip()
    if mode not in DESPATCH_MODES:
        raise ReturnError(f"mode {mode or '(missing)'!r} is not one this "
                          f"platform records; use one of "
                          f"{', '.join(DESPATCH_MODES)}")

    consumer = (body.get("consumer_type") or "").strip() or None
    if consumer is not None and consumer not in CONSUMER_TYPES:
        raise ReturnError(f"consumer_type {consumer!r} is not one this "
                          f"platform records; use one of "
                          f"{', '.join(CONSUMER_TYPES)}")

    grade_id = body.get("grade_id")
    if grade_id is not None and str(grade_id).strip() != "":
        try:
            grade_id = int(grade_id)
        except (TypeError, ValueError):
            raise ReturnError("grade_id must be a number")
    else:
        grade_id = None

    def _text(key, limit):
        v = (body.get(key) or "").strip() or None
        if v and len(v) > limit:
            raise ReturnError(f"{key} is implausibly long")
        return v

    return {"mine_code": mine_code, "despatch_date": when, "quantity_t": qty,
            "mode": mode, "consumer_type": consumer, "grade_id": grade_id,
            "destination": _text("destination", 200),
            "permit_no": _text("permit_no", 64)}
