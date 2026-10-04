"""
What a quarter owes. One implementation, held to the SQL one by a check.

THERE ARE TWO BECAUSE THERE MUST BE. revenue.v_demand_basis in
db/01_schema.sql is the definition: the seed generator and
POST /api/v1/revenue/demands/generate both insert straight from it, so the
deployed platform has exactly one. data/preview_server.py has no database to
ask, so it needs the arithmetic in Python -- and data/check_royalty.py
recomputes every seeded demand with this module and fails unless it matches
the view to the paisa. Two implementations with a check that compares them on
real data is the arrangement api/cases.py already uses for the case rules.

WHAT WAS HERE BEFORE. The preview charged every mineral at coal's rates: 14%
ad valorem plus a flat 400/tonne cess, applied to all ten minerals. Four of
them -- Dolomite, Laterite, Limestone, Quartz -- are not ad valorem at all but
a flat rate per tonne, and the cess is coal-only. Across the seeded register
that overstated total demanded revenue by about 80%, and limestone by 4.6
times. Every figure matched for coal, which is why it survived: the one
mineral anybody checks was the one the constants were taken from.

DECIMAL, NOT FLOAT, AND HALF-UP, NOT BANKER'S. PostgreSQL's ROUND(numeric, 2)
rounds half away from zero; Python's round() rounds half to even, so 0.125
becomes 0.13 in the database and 0.12 here. On money, in a check that demands
exact equality, that difference is the whole result.
"""

import calendar
import datetime as dt
from decimal import Decimal, ROUND_HALF_UP

AD_VALOREM = "ad_valorem"
PER_UNIT = "per_unit"


def _d(v):
    return Decimal(str(v if v is not None else 0))


def _round2(v):
    return _d(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def quarter_bounds(day):
    """The quarter a date falls in, and the day its demand falls due."""
    q = (day.month - 1) // 3
    start = dt.date(day.year, q * 3 + 1, 1)
    end_month = q * 3 + 3
    end = dt.date(day.year, end_month, calendar.monthrange(day.year, end_month)[1])
    due_month = start.month + 4
    due = dt.date(start.year + (due_month - 1) // 12, (due_month - 1) % 12 + 1, 1)
    return start, end, due


def demand(*, quantity_t, basic_price, royalty_basis, royalty_pct,
           royalty_rate, dmf_pct, nmet_pct, cess_per_unit):
    """
    The money, from the quantity and the mineral's own rules.

    Royalty is computed once and the three figures that ride on it are taken
    from that single unrounded value, exactly as the view does -- rounding
    first and then multiplying would put DMF a paisa out on large quarters.
    """
    qty = _d(quantity_t)
    if royalty_basis == AD_VALOREM:
        royalty_raw = qty * _d(basic_price) * _d(royalty_pct) / Decimal(100)
    elif royalty_basis == PER_UNIT:
        royalty_raw = qty * _d(royalty_rate)
    else:
        raise ValueError(f"unknown royalty_basis {royalty_basis!r}; "
                         f"db/01_schema.sql allows {AD_VALOREM!r} and "
                         f"{PER_UNIT!r}")

    dmf = _d(dmf_pct) / Decimal(100)
    nmet = _d(nmet_pct) / Decimal(100)
    cess_total = qty * _d(cess_per_unit)

    return {
        "quantity_t": _round2(qty),
        "royalty_pct": _d(royalty_pct or 0),
        "royalty_amount": _round2(royalty_raw),
        "dmf_amount": _round2(royalty_raw * dmf),
        "nmet_amount": _round2(royalty_raw * nmet),
        "cess_amount": _round2(cess_total),
        "total_due": _round2(royalty_raw * (Decimal(1) + dmf + nmet)
                             + cess_total),
    }
