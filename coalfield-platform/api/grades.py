"""
Which notified grade band a measured quality falls in. One rule, one place.

THE RULE. A value belongs to the band it does not exceed. Where two bands
share an edge -- Barytes SG-4.0 runs 4.00-4.20 and SG-4.2+ runs 4.20-4.50 --
a value exactly on the edge is in the LOWER band. That is the reading of the
coal notifications this schema is modelled on, which state each grade as
"exceeding X but not exceeding Y": the upper bound is inside the band and the
lower bound belongs to the band below.

WHY IT HAS TO BE WRITTEN DOWN. Until this module there were four band lookups
and three answers at an edge:

  * revenue.v_grade_slippage joined with BETWEEN, so an edge value matched
    BOTH bands and the higher-priced one produced a slippage row. Real PostGIS
    flagged mine MGP/OC/0047 -- not a planted case -- twice, for assays of
    exactly 4.2 against a correctly declared SG-4.0: a royalty short-levy of
    about Rs 126/t on a mine that declared honestly. CI's contract check
    caught it as 42 rows across 9 mines where the demonstration has 8.
  * the preview's slippage took the first band after sorting low to high, so
    it answered "lower" -- right, by accident of sort order.
  * the preview's prospectivity lookups walked bands in insertion order,
    highest first, so they answered "upper".

Nothing in the data makes edge values rare: assays are reported to one or two
decimals and band edges are round numbers.

Coal bands in the seed are stored as whole numbers with no shared edge
(G9 4601-4900, G10 4301-4600), so for coal this rule changes nothing; a GCV
falling in the gap between them (4600.5) is in no band under either rule.
That gap is a property of how the bands are stored, flagged rather than
silently resolved here.

The SQL side must say the same thing: among bands whose closed range holds
the value, take the one with the lowest quality_max. api/main.py and
db/01_schema.sql do; data/check_api_parity.py checks they keep doing so.
"""


def band_for(value, bands):
    """
    The band `value` falls in, or None.

    `bands` is any iterable of mappings with quality_min and quality_max. Order
    does not matter -- that was the defect.
    """
    if value is None:
        return None
    v = float(value)
    holding = [b for b in bands
               if float(b["quality_min"]) <= v <= float(b["quality_max"])]
    if not holding:
        return None
    return min(holding, key=lambda b: float(b["quality_max"]))
