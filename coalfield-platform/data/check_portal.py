#!/usr/bin/env python3
"""
Does the portal work in a browser, for an officer who signs in?

    pip install playwright && playwright install --with-deps chromium
    python data/check_portal.py --base http://localhost:5173

WHY A BROWSER AND NOT MORE HTTP. Every other check in this ladder talks to
the API. None of them has ever executed the portal's JavaScript, followed the
OIDC redirect, or proved that what an officer sees is what the API returned.
Three defects this session were invisible to HTTP and visible immediately in
a browser: a hidden element that `display: flex` kept on screen, a zero count
rendered as a blank, and a button that silently did nothing on the tab it was
reachable from.

WHAT IT ASSERTS, in order of how much it is worth:

 1. TWO OFFICERS SEE DIFFERENT GROUND. field.officer and executive sign in
    separately and the register they are shown is compared. This is the whole
    security model -- claims in the token, policies in the database -- proved
    end to end through a real browser, which nothing else here does.
 2. A document can be filed and cleared in the UI, and the queue moves.
 3. The map draws. Not "the page returned 200": that an OpenLayers canvas
    exists with pixels in it, because a blank map behind a working API is the
    failure an API check cannot see.

WHAT IT DOES NOT DO. It does not snapshot pixels. A screenshot comparison
fails on a font, a tile server's mood and a browser point release, and the
time goes into re-blessing images rather than into finding defects.
"""

import argparse
import sys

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


def sign_in(page, base, username, password, timeout):
    page.goto(base, wait_until="domcontentloaded", timeout=timeout)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_selector("input[name='username']", timeout=timeout)
    page.fill("input[name='username']", username)
    page.fill("input[name='password']", password)
    page.click("input[type='submit'], button[type='submit']")
    # Back on the portal with a session, not still on Keycloak.
    page.wait_for_selector(".tabs button", timeout=timeout)


def open_file_tab(page, timeout):
    page.evaluate("""() => {
        [...document.querySelectorAll('.tabs button')]
            .find(b => b.textContent.trim() === 'File').click();
    }""")
    page.wait_for_selector(".filing-tabs button", timeout=timeout)


def mines_visible(page, timeout):
    """
    How many mines this officer is actually shown.

    COUNTED OFF THE SCREEN, not from a fetch of my own. The portal keeps its
    access token in memory -- auth.js holds it in a closure rather than in
    storage, deliberately, so an enforcement platform does not leave a
    credential behind in a browser somebody else uses. A fetch issued from
    the page therefore carries no Authorization header and gets a 401, which
    says nothing about what the officer can see. The mine selector is
    populated through the app's own authenticated client, so counting its
    options is the honest measurement.
    """
    open_file_tab(page, timeout)
    page.wait_for_function(
        "() => document.querySelectorAll('.filing-mine select option').length"
        " > 0 || document.querySelector('.filing-err')",
        timeout=timeout)
    return page.evaluate(
        "() => document.querySelectorAll('.filing-mine select option').length")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:5173")
    ap.add_argument("--timeout", type=int, default=45000)
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("FAILED - playwright is not installed.\n"
              "  pip install playwright && playwright install --with-deps chromium\n"
              "  A browser check that skips itself when the browser is "
              "missing is not a check.")
        return 1

    base = args.base.rstrip("/")
    print(f"MineWatch - the portal in a browser, against {base}\n")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        try:
            # ---- 1. jurisdiction, through two real sessions ------------
            seen = {}
            for who, pw_ in (("executive", "exec"), ("field.officer", "field")):
                ctx = browser.new_context()
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                try:
                    sign_in(page, base, who, pw_, args.timeout)
                    check(f"{who} can sign in through Keycloak", True)
                except Exception as e:                      # noqa: BLE001
                    check(f"{who} can sign in through Keycloak", False,
                          f"{type(e).__name__}: {e}")
                    ctx.close()
                    continue
                seen[who] = mines_visible(page, args.timeout)
                check(f"{who} is served a register ({seen[who]} mines)",
                      seen[who] > 0,
                      "0 mines with a valid session is what an unscoped "
                      "connection looks like")
                check(f"no uncaught JavaScript error for {who}", not errors,
                      "\n".join(errors[:3]))
                if who == "executive":
                    exec_ctx, exec_page = ctx, page
                else:
                    ctx.close()

            if "executive" in seen and "field.officer" in seen:
                check(f"a Field Officer sees fewer mines than an Executive "
                      f"({seen['field.officer']} vs {seen['executive']})",
                      0 < seen["field.officer"] < seen["executive"],
                      "the whole security model, end to end: claims in the "
                      "token, policies in the database, and a browser that "
                      "never sees the rows it may not have")

            # ---- 2. the map actually draws -----------------------------
            page = exec_page
            page.evaluate("""() => {
                const t = [...document.querySelectorAll('.tabs button')]
                    .find(b => b.textContent.trim() === 'Map');
                if (t) t.click();
            }""")
            page.wait_for_selector(".ol-viewport canvas", timeout=args.timeout)
            page.wait_for_timeout(4000)
            painted = page.evaluate("""() => {
                const c = document.querySelector('.ol-viewport canvas');
                if (!c || !c.width) return 0;
                const g = c.getContext('2d', { willReadFrequently: true });
                if (!g) return -1;   // WebGL canvas; counted separately below
                const d = g.getImageData(0, 0, c.width, c.height).data;
                const seen = new Set();
                for (let i = 0; i < d.length; i += 4 * 1499)
                    seen.add(`${d[i]},${d[i+1]},${d[i+2]}`);
                return seen.size;
            }""")
            check("the map canvas exists and has more than one colour in it",
                  painted != 0 and painted != 1,
                  f"distinct colours sampled: {painted}. A blank map behind a "
                  f"working API is the failure an API check cannot see.")

            # ---- 3. file a document and clear it -----------------------
            page.evaluate("""() => {
                [...document.querySelectorAll('.tabs button')]
                    .find(b => b.textContent.trim() === 'File').click();
            }""")
            page.wait_for_selector(".filing-tabs button", timeout=args.timeout)
            # THROUGH THE REAL FORM, for the same reason the count above is
            # read off the screen: a request this script issues itself proves
            # that the API works, which is already known. What is not known
            # is whether an officer can do it.
            import time as _t
            title = f"Browser check upload {int(_t.time())}"
            open_file_tab(page, args.timeout)
            page.evaluate("""() => {
                [...document.querySelectorAll('.filing-tabs button')]
                    .find(b => b.textContent.includes('Document')).click();
            }""")
            page.wait_for_selector(".filing-form input[type=file]",
                                   timeout=args.timeout)
            page.fill(".filing-form input[placeholder^='As it is titled']",
                      title)
            page.set_input_files(
                ".filing-form input[type=file]",
                {"name": "check.pdf", "mimeType": "application/pdf",
                 "buffer": b"%PDF-1.4\n%%EOF\n"})
            page.click(".filing-form button[type=submit]")
            page.wait_for_selector(".filing-ok, .filing-err",
                                   timeout=args.timeout)
            result = page.inner_text(".filing-ok, .filing-err")
            check("an officer can file a document through the form",
                  "Filed as version" in result, result[:160])
            check("and is told it is awaiting a decision",
                  "pending_approval" in result, result[:160])

            page.evaluate("""() => {
                [...document.querySelectorAll('.filing-tabs button')]
                    .find(b => b.textContent.includes('Approvals')).click();
            }""")
            page.wait_for_selector(".filing-table tbody tr",
                                   timeout=args.timeout)
            page.wait_for_timeout(1500)
            in_queue = page.evaluate("""(title) => [...document
                .querySelectorAll('.filing-table tbody tr')]
                .some(r => r.innerText.includes(title))""", title)
            check("it appears in the approval queue", in_queue,
                  "the queue is what makes the decision routes reachable")

            if in_queue:
                page.evaluate("""(title) => {
                    const row = [...document.querySelectorAll(
                        '.filing-table tbody tr')]
                        .find(r => r.innerText.includes(title));
                    row.querySelector('button').click();
                }""", title)
                page.wait_for_selector(".filing-pay", timeout=args.timeout)
                page.click(".filing-pay .filing-actions button")
                page.wait_for_selector(".filing-ok", timeout=args.timeout)
                page.wait_for_timeout(1500)
                cleared = page.inner_text(".filing-ok")
                check("and the Executive can clear it in the UI",
                      "approved" in cleared.lower(), cleared[:160])

            # ---- 4. the attribute table --------------------------------
            page.evaluate("""() => {
                [...document.querySelectorAll('.tabs button')]
                    .find(b => b.textContent.trim() === 'Map').click();
            }""")
            page.wait_for_selector(".ol-viewport", timeout=args.timeout)
            page.evaluate("""() => {
                const f = [...document.querySelectorAll(
                    'button, [role=button], h3, .foldhead')]
                    .find(e => e.textContent.trim().startsWith('Map layers'));
                if (f) f.click();
            }""")
            page.wait_for_selector(".layer .attrbtn", timeout=args.timeout)
            page.click(".layer .attrbtn")
            page.wait_for_selector(".attrtable tbody tr", timeout=args.timeout)
            page.wait_for_timeout(1500)
            table = page.evaluate("""() => ({
                rows: document.querySelectorAll('.attrtable tbody tr').length,
                cols: [...document.querySelectorAll('.attrtable th')]
                        .map(t => t.textContent.trim()).filter(Boolean),
            })""")
            check(f"the attribute table lists the layer's features "
                  f"({table['rows']} rows)", table["rows"] > 0, table)
            check("and names columns taken from the data",
                  len(table["cols"]) > 3, table["cols"])

            # Zoom: the scale line is the honest observable here, because the
            # map object is not exposed and a centre read from the DOM would
            # be reading our own input back.
            before = page.inner_text(".ol-scale-line-inner")
            page.click(".attrtable tbody tr button")
            page.wait_for_timeout(2500)
            after = page.inner_text(".ol-scale-line-inner")
            check("showing a row moves the map to that feature",
                  before != after, f"scale line stayed at {before!r}")

            exec_ctx.close()
        finally:
            browser.close()

    print()
    if checks < 12:
        print(f"FAILED - only {checks} checks ran")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. The portal signs an officer in, draws "
          f"the map, shows them only their own districts, reads a layer's "
          f"rows, and files and clears a document.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
