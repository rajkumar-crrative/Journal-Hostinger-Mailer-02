"""बाउंस-सफ़ाई: Hostinger इनबॉक्स में आए 'Undelivered' (mailer-daemon) संदेश पढ़कर
स्थायी (5.x.x) रूप से विफल ईमेल को शीट में Status=Bounced मार्क करता है, ताकि वे दोबारा न चुनी जाएँ।
पढ़े गए बाउंस-संदेश 'Seen' हो जाते हैं (अगली बार दोबारा नहीं गिने जाते)। DRY_RUN में कुछ नहीं बदलता।"""
import email
import imaplib
import re
from datetime import timedelta
from email import policy

import config
from core import accounts, sheets

_ADDR = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PERM_HINT = re.compile(r"\b5\.\d\.\d\b|\b55[0-4]\b|user unknown|does not exist|no such user|mailbox unavailable|"
                        r"address rejected|unknown user|invalid recipient", re.I)
MAX_MSGS = 300          # एक रन में अधिकतम बाउंस-संदेश प्रति अकाउंट


def failed_recipients(msg, own: set) -> set:
    """एक बाउंस-संदेश से स्थायी रूप से विफल पते।"""
    bad = set()
    for part in msg.walk():
        if part.get_content_type() == "message/delivery-status":
            for block in part.get_payload() or []:
                try:
                    final = str(block.get("Final-Recipient") or block.get("Original-Recipient") or "")
                    status = str(block.get("Status") or "")
                    action = str(block.get("Action") or "").lower()
                except AttributeError:
                    continue
                if final and (status.startswith("5") or action == "failed"):
                    bad.update(a.lower() for a in _ADDR.findall(final.split(";")[-1]))
    xf = str(msg.get("X-Failed-Recipients") or "")
    bad.update(a.lower() for a in _ADDR.findall(xf))
    if not bad:                                   # ढाँचा न मिले तो पाठ से अनुमान (सिर्फ़ स्थायी-संकेत वाली पंक्तियाँ)
        try:
            body = msg.get_body(preferencelist=("plain", "html"))
            text = body.get_content() if body else ""
        except Exception:
            text = ""
        lines = text.splitlines()
        for i, ln in enumerate(lines):
            if _PERM_HINT.search(ln):
                for cand in lines[max(0, i - 1):i + 1]:
                    bad.update(a.lower() for a in _ADDR.findall(cand))
    skip_local = ("mailer-daemon", "postmaster")
    return {a for a in bad if a not in own and a.split("@")[0] not in skip_local}


def collect(acc, own: set) -> tuple[set, int]:
    """एक अकाउंट के इनबॉक्स से (विफल पते, पढ़े संदेश)।"""
    bad, n = set(), 0
    imap = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT)
    try:
        imap.login(acc.email, acc.password)
        imap.select("INBOX", readonly=config.DRY_RUN)
        since = (config.now_ist_dt() - timedelta(days=getattr(config, "BOUNCE_DAYS", 3))).strftime("%d-%b-%Y")
        typ, data = imap.uid("SEARCH", None, "UNSEEN", "SINCE", since,
                             "OR", "FROM", '"mailer-daemon"', "FROM", '"postmaster"')
        uids = data[0].split() if typ == "OK" and data and data[0] else []
        for uid in uids[:MAX_MSGS]:
            typ, parts = imap.uid("FETCH", uid, "(BODY.PEEK[])")
            if typ != "OK" or not parts or not isinstance(parts[0], tuple):
                continue
            msg = email.message_from_bytes(parts[0][1], policy=policy.default)
            bad |= failed_recipients(msg, own)
            n += 1
            if not config.DRY_RUN:
                imap.uid("STORE", uid, "+FLAGS", r"(\Seen)")
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return bad, n


def mark_in_sheet(book, bad: set) -> int:
    """दोनों ईमेल-टैब में इन पतों की पंक्तियों का Status=Bounced (पहले से Failed/Bounced को छोड़कर)।"""
    total = 0
    for tab in (config.TAB_ARP_RPA, config.TAB_PCR):
        rows = [r["_row"] for r in sheets.records(book, tab)
                if str(r.get("Email", "")).strip().lower() in bad
                and str(r.get("Status", "")).strip().lower() not in (config.ST_FAILED.lower(), config.ST_BOUNCED.lower())]
        if rows and not config.DRY_RUN:
            L = sheets.col_letter(sheets.header_index(book, tab, "Status") + 1)
            book.worksheet(tab).batch_update(
                [{"range": f"{L}{r}", "values": [[config.ST_BOUNCED]]} for r in rows], value_input_option="RAW")
        total += len(rows)
    return total


def run(book, log) -> set:
    accs = []
    for j in config.JOURNALS:
        try:
            accs += accounts.load(book, j)
        except Exception as e:
            log(f"[बाउंस] {j}: अकाउंट नहीं मिले — {e}")
    own = {a.email.lower() for a in accs}
    bad, msgs = set(), 0
    for acc in accs:
        try:
            b, n = collect(acc, own)
            bad |= b
            msgs += n
            log(f"[बाउंस] {acc.email}: {n} बाउंस-संदेश, {len(b)} विफल पते")
        except Exception as e:
            log(f"[बाउंस] {acc.email}: पढ़ नहीं पाया — {str(e)[:100]}")
    marked = mark_in_sheet(book, bad) if bad else 0
    log(f"[बाउंस] कुल {msgs} संदेश → {len(bad)} विफल पते → शीट में {marked} पंक्तियाँ Bounced"
        + (" (dry-run: लिखा नहीं)" if config.DRY_RUN else ""))
    return bad
