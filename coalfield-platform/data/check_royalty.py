#!/usr/bin/env python3
"""
Do the two royalty implementations agree, to the paisa, on every demand?

    python data/check_royalty.py --dsn postgresql://coal:coal@localhost:5432/minewatch

revenue.v_demand_basis in db/01_schema.sql is the definition the deployed
platform uses; api/royalty.py is the Python one data/preview_server.py needs
because it has no database to ask. Two implementations are tolerable only with
something that compares them on real data, which is this.

EVERY SEEDED DEMAND, not a sample and not a worked example: the failure this
catches is a rule that is right for one mineral and wrong for the rest. The
preview charged all ten minerals at coal's 14% ad valorem plus coal's flat
400/tonne cess, when four of them are charged a flat rate per tonne and none
of the other nine owes the cess. Coal matched exactly, which is why nobody
saw it -- a spot check on the obvious mineral passes.
"""

import argparse
import pathlib
import sys
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "api"))

try:
    import psycopg
except ImportError:                                         # noqa: BLE001
    sys.exit("psycopg is needed: pip install 'psycopg[binary]'")

import royalty                                              # noqa: E402

FIELDS = ("royalty_amount", "dmf_amount", "nmet_amount", "cess_amount",
          "total_due")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True)
    args = ap.parse_args()

    print("MineWatch - royalty: does Python agree with SQL?\n")
    conn = psycopg.connect(args.dsn)
    cur = conn.cursor()

    cur.execute("""
        SELECT d.id, m.mine_code, mn.name AS mineral, mn.royalty_basis,
               d.quantity_t, d.basic_price, mn.royalty_pct, mn.royalty_rate,
               mn.dmf_pct, mn.nmet_pct, mn.cess_per_unit,
               d.royalty_amount, d.dmf_amount, d.nmet_amount, d.cess_amount,
               d.total_due, d.period_start, d.period_end, d.due_date
        FROM revenue.royalty_demand d
        JOIN mine_master.mine m     ON m.id = d.mine_id
        JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        ORDER BY d.id
    """)
    cols = [c.name for c in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]

    if len(rows) < 100:
        print(f"FAILED - only {len(rows)} demands; this check needs the seeded "
              f"register to prove anything")
        return 1

    minerals, mismatches, worst = {}, [], Decimal(0)
    for r in rows:
        got = royalty.demand(
            quantity_t=r["quantity_t"], basic_price=r["basic_price"],
            royalty_basis=r["royalty_basis"], royalty_pct=r["royalty_pct"],
            royalty_rate=r["royalty_rate"], dmf_pct=r["dmf_pct"],
            nmet_pct=r["nmet_pct"], cess_per_unit=r["cess_per_unit"])
        bad = [f for f in FIELDS if got[f] != r[f]]
        minerals.setdefault(r["mineral"], [0, 0])
        minerals[r["mineral"]][0] += 1
        if bad:
            minerals[r["mineral"]][1] += 1
            for f in bad:
                worst = max(worst, abs(got[f] - r[f]))
            if len(mismatches) < 10:
                mismatches.append(
                    f"demand {r['id']} ({r['mine_code']}, {r['mineral']}, "
                    f"{r['royalty_basis']}): "
                    + "; ".join(f"{f} python={got[f]} sql={r[f]}" for f in bad))

        # The quarter the demand is keyed on, and when it falls due, are also
        # two implementations: one in the view, one in api/royalty.py.
        qs, qe, due = royalty.quarter_bounds(r["period_start"])
        if (qs, qe, due) != (r["period_start"], r["period_end"], r["due_date"]):
            minerals[r["mineral"]][1] += 1
            if len(mismatches) < 10:
                mismatches.append(
                    f"demand {r['id']}: quarter python={qs}..{qe} due {due}, "
                    f"sql={r['period_start']}..{r['period_end']} due "
                    f"{r['due_date']}")

    for name in sorted(minerals):
        total, bad = minerals[name]
        print(f"  {'FAIL' if bad else 'ok  '} {name:<14} {total:>5} demands"
              + (f"  -- {bad} disagree" if bad else ""))

    print()
    if len(minerals) < 5:
        print(f"FAILED - only {len(minerals)} minerals in the register; this "
              f"check exists to catch a rule that is right for one of them")
        return 1
    if mismatches:
        for m in mismatches:
            print(f"  {m}")
        print(f"\nFAILED - the two royalty implementations disagree "
              f"(worst gap {worst}).")
        return 1
    print(f"PASSED - {len(rows)} demands across {len(minerals)} minerals, "
          f"api/royalty.py and revenue.v_demand_basis agree exactly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
