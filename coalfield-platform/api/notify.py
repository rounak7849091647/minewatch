"""
Telling somebody. The part a monitoring platform is useless without.

WHAT THIS MODULE IS CAREFUL ABOUT is the difference between "we could not
send it" and "there is nothing here that sends". db/08_notifications.sql
keeps them as separate states for that reason:

  unsendable  no backend is configured. The message is recorded, nothing was
              attempted, and /api/v1/notifications/status says so in a
              sentence. This is the NORMAL state of a prototype and of any
              deployment whose department has not yet issued SMTP credentials.
  failed      a backend was configured, was tried, and refused. `detail`
              carries what it said.

Collapsing those two would hide a misconfigured mail host behind a state that
looks expected, which is how a department discovers in an enquiry that six
months of notices were never delivered.

THE BACKEND IS AN ENVIRONMENT VARIABLE, NOT A CODE CHANGE:

    MINEWATCH_NOTIFY=none                 (default) record only
    MINEWATCH_NOTIFY=smtp://user:pw@host:587?from=mines@example.gov.in&tls=1
    MINEWATCH_NOTIFY=webhook://sms-gateway.example.in/send?token=...
    MINEWATCH_NOTIFY=webhook+http://gateway.internal/send   (plaintext, by name)

The webhook backend is how an SMS or WhatsApp gateway is reached. It posts
JSON and reads the status code, which every Indian gateway this would plug
into supports; what it deliberately does NOT do is carry a vendor SDK. The
object-store decision (DECISIONS.md, the MinIO question) went the same way and
for the same reason: a vendor chosen in code is a vendor you cannot change
without a release.

NOTHING IS SENT FROM A REQUEST. Queuing writes a row and returns; delivery
happens when POST /api/v1/notifications/dispatch runs it, so an officer
advancing a case never waits on somebody else's mail server and a gateway
outage cannot make the platform look broken.
"""

import datetime as dt
import json
import os
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage


class NotifyError(Exception):
    """A backend refused. The message stays recorded and is marked failed."""


def _url():
    return (os.environ.get("MINEWATCH_NOTIFY") or "none").strip()


def backend_name():
    url = _url()
    if url in ("", "none"):
        return "none"
    return urllib.parse.urlsplit(url).scheme or "none"


def status():
    """What an operator needs in order to know whether anything will go out."""
    name = backend_name()
    return {
        "backend": name,
        "can_send": name != "none",
        "configured_by": "MINEWATCH_NOTIFY",
        "why_not": (None if name != "none" else
                    "no notification backend is configured, so messages are "
                    "recorded and marked unsendable rather than delivered. "
                    "Set MINEWATCH_NOTIFY to an smtp:// or webhook:// URL. "
                    "This is the expected state for a prototype; it is not "
                    "the same as a backend that is failing."),
        "channels": ["email", "sms"],
        # Surfaced rather than buried: an operator who configured plaintext by
        # accident should be able to see it on a status page.
        "plaintext": name == "webhook+http",
    }


# ------------------------------------------------------------------ composing
def case_assigned(case_id, to_state, mine_code, note=None, actor=None):
    """The message an officer gets when a case lands on them."""
    subject = f"MineWatch case {case_id}: {to_state.replace('_', ' ')}"
    body = (f"Case {case_id} concerning {mine_code} is now "
            f"'{to_state.replace('_', ' ')}'.\n")
    if actor:
        body += f"Moved by {actor}.\n"
    if note:
        body += f"\nNote: {note}\n"
    body += ("\nOpen the case in MineWatch to see the evidence it was raised "
             "on. The figures in a case are frozen at opening and will not "
             "have changed.\n")
    return subject, body


def document_decided(document_id, title, from_status, to_status, actor,
                     note=None):
    """What the officer who filed a document is told about its fate."""
    verb = {"approved": "approved", "rejected": "rejected",
            "pending_approval": "sent for approval",
            "draft": "returned to draft"}.get(to_status, to_status)
    subject = f"MineWatch document {document_id}: {verb}"
    body = (f"'{title}' (document {document_id}) has been {verb} by {actor}.\n"
            f"It was {from_status.replace('_', ' ')}.\n")
    if note:
        body += f"\nNote: {note}\n"
    if to_status == "rejected":
        body += ("\nA rejected document is not edited. File a corrected "
                 "version; both stay on the record.\n")
    return subject, body


def demand_due(mine_code, period_start, total_due, due_date, outstanding):
    subject = (f"MineWatch: royalty demand for {mine_code}, quarter beginning "
               f"{period_start}")
    body = (f"A royalty demand for {mine_code} covering the quarter beginning "
            f"{period_start} is due on {due_date}.\n\n"
            f"Demanded: {total_due}\nOutstanding: {outstanding}\n\n"
            f"Recorded in MineWatch. This message is a notification, not a "
            f"demand notice; the statutory notice is issued separately.\n")
    return subject, body


# ------------------------------------------------------------------- sending
def _send_smtp(url, recipient, subject, body):
    p = urllib.parse.urlsplit(url)
    q = urllib.parse.parse_qs(p.query)
    sender = (q.get("from") or [None])[0]
    if not sender:
        raise NotifyError("the smtp:// URL has no ?from= address, and a mail "
                          "server will refuse a message with no envelope sender")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = subject
    msg.set_content(body)
    host, port = p.hostname, p.port or 587
    try:
        with smtplib.SMTP(host, port, timeout=20) as s:
            if (q.get("tls") or ["1"])[0] not in ("0", "false", "no"):
                s.starttls(context=ssl.create_default_context())
            if p.username:
                s.login(urllib.parse.unquote(p.username),
                        urllib.parse.unquote(p.password or ""))
            s.send_message(msg)
    except Exception as e:                                  # noqa: BLE001
        raise NotifyError(f"{type(e).__name__}: {e}")
    return f"smtp:{host}:{port}"


def _send_webhook(url, recipient, subject, body, channel):
    # HTTPS BY DEFAULT, AND PLAINTEXT ONLY IF ASKED FOR BY NAME. `webhook://`
    # posts over TLS. `webhook+http://` posts in the clear, which a gateway
    # reachable only inside a departmental network legitimately needs -- but
    # it has to be spelled out in the configuration rather than inferred,
    # because the thing being posted is an officer's phone number and the
    # text of a finding. /api/v1/notifications/status reports which was used.
    scheme, rest = url.split("://", 1)
    target = ("http://" if scheme == "webhook+http" else "https://") + rest
    payload = json.dumps({"to": recipient, "channel": channel,
                          "subject": subject, "text": body}).encode()
    req = urllib.request.Request(
        target, data=payload, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            if r.status >= 300:
                raise NotifyError(f"gateway returned HTTP {r.status}")
    except urllib.error.HTTPError as e:
        raise NotifyError(f"gateway returned HTTP {e.code}: "
                          f"{e.read()[:200].decode(errors='replace')}")
    except Exception as e:                                  # noqa: BLE001
        raise NotifyError(f"{type(e).__name__}: {e}")
    return "webhook" if scheme == "webhook" else "webhook+http (plaintext)"


def deliver(recipient, subject, body, channel="email"):
    """
    Attempt one message.

    Returns (state, backend, detail). Never raises: a message that could not
    be delivered is a row to mark, not an exception to lose.
    """
    url = _url()
    name = backend_name()
    if name == "none":
        return "unsendable", "none", status()["why_not"]
    if not recipient:
        return "failed", name, "no recipient address on record for this officer"
    try:
        if name == "smtp":
            return "sent", _send_smtp(url, recipient, subject, body), None
        if name in ("webhook", "webhook+http"):
            return "sent", _send_webhook(url, recipient, subject, body, channel), None
        return "failed", name, (
            f"MINEWATCH_NOTIFY names a {name!r} backend, which this build does "
            f"not have. Supported: smtp, webhook, webhook+http.")
    except NotifyError as e:
        return "failed", name, str(e)
