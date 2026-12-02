"""बाउंस-सफ़ाई: हर स्लॉट वाले अकाउंट के Inbox में आए 'Undelivered' (mailer-daemon) संदेश पढ़ता है, फिर
  1) Bounce_Tracker टैब में दर्ज करता है (RPA_ARP / PCR वाले कॉलम, तारीख, कौन सा अकाउंट),
  2) स्थायी रूप से खराब पते की पंक्तियों में Status=Bounced लिखता है (दोबारा नहीं चुनी जाएँगी)।
5.7.x (ब्लॉक/पॉलिसी) और 5.2.2 (मेलबॉक्स भरा) सिर्फ़ Tracker में दर्ज होते हैं — पता खराब नहीं माना जाता।
पढ़े गए बाउंस-संदेश तभी 'Seen' होते हैं जब शीट में लिखना सफल रहे। DRY_RUN में कुछ नहीं लिखता/बदलता।"""
import email
import imaplib
import re
from datetime import timedelta
from email import policy

import config
from core import accounts, sheets

_ADDR = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_CODE = re.compile(r"\b5\.\d{1,3}\.\d{1,3}\b")
_PERM_HINT = re.compile(r"\b5\.\d\.\d\b|\b55[0-4]\b|user unknown|does not exist|no such user|mailbox unavailable|"
                        r"address rejected|unknown user|invalid recipient", re.I)
MAX_MSGS = 300          # एक रन में अधिकतम बाउंस-संदेश प्रति अकाउंट
_SKIP_LOCAL = ("mailer-daemon", "postmaster")


def issue_of(code: str, diag: str) -> tuple[str, bool]:
    """(समस्या का प्रकार, क्या पता खराब माना जाए)।"""
    d = (diag or "").lower()
    if code.startswith("5.7") or "spam" in d or "blocked" in d or "policy" in d:
        return "Blocked / Policy", False
    if code == "5.2.2" or "over quota" in d or "mailbox full" in d:
        return "Mailbox full", False
    if code == "5.1.2" or "domain" in d and ("not found" in d or "does not exist" in d):
        return "Domain not found", True
    if code.startswith("5.4"):
        return "Domain / routing failure", True
    if code == "5.2.1" or "disabled" in d:
        return "Mailbox disabled", True
    if code.startswith("5.1") or "user unknown" in d or "no such user" in d or "does not exist" in d:
        return "Mailbox not found", True
    return "Permanent failure", True


def failed_recipients(msg, own: set) -> dict:
    """एक बाउंस-संदेश से {विफल_पता: (status_code, diagnostic)}।"""
    found = {}
    for part in msg.walk():
        if part.get_content_type() == "message/delivery-status":
            for block in part.get_payload() or []:
                try:
                    final = str(block.get("Final-Recipient") or block.get("Original-Recipient") or "")
                    status = str(block.get("Status") or "").strip()
                    action = str(block.get("Action") or "").lower()
                    diag = " ".join(str(block.get("Diagnostic-Code") or "").split())
                except AttributeError:
                    continue
                if final and (status.startswith("5") or action == "failed"):
                    for a in _ADDR.findall(final.split(";")[-1]):
                        found[a.lower()] = (status or "5.0.0", diag)
    for a in _ADDR.findall(str(msg.get("X-Failed-Recipients") or "")):
        found.setdefault(a.lower(), ("5.0.0", ""))
    if not found:                                 # ढाँचा न मिले तो पाठ से अनुमान (सिर्फ़ स्थायी-संकेत वाली पंक्तियाँ)
        try:
            body = msg.get_body(preferencelist=("plain", "html"))
            text = body.get_content() if body else ""
        except Exception:
            text = ""
        lines = text.splitlines()
        for i, ln in enumerate(lines):
            if _PERM_HINT.search(ln):
                code = (_CODE.search(ln) or _CODE.search(" ".join(lines[max(0, i - 1):i + 1])))
                for cand in lines[max(0, i - 1):i + 1]:
                    for a in _ADDR.findall(cand):
                        found.setdefault(a.lower(), (code.group(0) if code else "5.0.0", " ".join(ln.split())[:160]))
    return {a: v for a, v in found.items() if a not in own and a.split("@")[0] not in _SKIP_LOCAL}


def collect(acc, own: set) -> tuple[dict, list]:
    """एक अकाउंट के Inbox से ({पता: (code, diag)}, पढ़े गए संदेशों के UID)। यहाँ 'Seen' नहीं करता।"""
    bad, uids_done = {}, []
    imap = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT)
    try:
        imap.login(acc.email, acc.password)
        imap.select("INBOX", readonly=True)
        since = (config.now_ist_dt() - timedelta(days=getattr(config, "BOUNCE_DAYS", 3))).strftime("%d-%b-%Y")
        typ, data = imap.uid("SEARCH", None, "UNSEEN", "SINCE", since,
                             "OR", "FROM", '"mailer-daemon"', "FROM", '"postmaster"')
        uids = data[0].split() if typ == "OK" and data and data[0] else []
        for uid in uids[:MAX_MSGS]:
            typ, parts = imap.uid("FETCH", uid, "(BODY.PEEK[])")
            if typ != "OK" or not parts or not isinstance(parts[0], tuple):
                continue
            msg = email.message_from_bytes(parts[0][1], policy=policy.default)
            bad.update(failed_recipients(msg, own))
            uids_done.append(uid)
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return bad, uids_done


def _mark_seen(acc, uids: list) -> None:
    if not uids or config.DRY_RUN:
        return
    imap = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT)
    try:
        imap.login(acc.email, acc.password)
        imap.select("INBOX")
        for uid in uids:
            imap.uid("STORE", uid, "+FLAGS", r"(\Seen)")
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def mark_in_sheet(book, bad_addrs: set) -> int:
    """दोनों ईमेल-टैब में इन पतों की पंक्तियों का Status=Bounced (पहले से Failed/Bounced को छोड़कर)।"""
    total = 0
    if not bad_addrs:
        return 0
    sheets.ensure_status_columns(book)
    for tab in (config.TAB_ARP_RPA, config.TAB_PCR):
        rows = [r["_row"] for r in sheets.records(book, tab)
                if str(r.get("Email", "")).strip().lower() in bad_addrs
                and str(r.get("Status", "")).strip().lower() not in (config.ST_FAILED.lower(), config.ST_BOUNCED.lower())]
        if rows and not config.DRY_RUN:
            L = sheets.col_letter(sheets.status_cols(book, tab)["Status"] + 1)
            book.worksheet(tab).batch_update(
                [{"range": f"{L}{r}", "values": [[config.ST_BOUNCED]]} for r in rows], value_input_option="RAW")
        total += len(rows)
    return total


def log_to_tracker(book, items: list) -> int:
    """items = [(पता, समस्या, विवरण, स्रोत-अकाउंट, जर्नल)] → Bounce_Tracker में नई पंक्तियाँ (पहले से दर्ज पते छोड़कर)।"""
    if not items:
        return 0
    try:
        ws = book.worksheet(config.TAB_BOUNCE)
    except Exception:
        return 0
    values = ws.get_all_values()
    head = [h.strip() for h in values[0]] if values else []
    need = ("RPA_ARP_Bounced_Email", "RPA_ARP_Issue_Type", "RPA_ARP_Detail_Status",
            "PCR_Bounced_Email", "PCR_Issue_Type", "PCR_Detail_Status", "Detected_Date", "Source_Account")
    if any(n not in head for n in need):
        return 0
    ix = {n: sheets.col_letter(head.index(n) + 1) for n in need}
    seen = {str(r[head.index(g)]).strip().lower() for r in values[1:] for g in ("RPA_ARP_Bounced_Email", "PCR_Bounced_Email")
            if len(r) > head.index(g) and str(r[head.index(g)]).strip()}
    nxt, data, n = len(values) + 1, [], 0
    for addr, issue, detail, source, journal in items:
        if addr in seen:
            continue
        seen.add(addr)
        g = "PCR" if journal == "PCR" else "RPA_ARP"
        cells = {f"{g}_Bounced_Email": addr, f"{g}_Issue_Type": issue, f"{g}_Detail_Status": detail[:200],
                 "Detected_Date": config.now_ist(), "Source_Account": source}
        for k, v in cells.items():
            data.append({"range": f"{ix[k]}{nxt}", "values": [[v]]})
        nxt += 1
        n += 1
    if data and not config.DRY_RUN:
        ws.batch_update(data, value_input_option="RAW")
    return n


def run(book, log) -> dict:
    accs = []
    for j in config.JOURNALS:
        try:
            accs += accounts.load(book, j)
        except Exception as e:
            log(f"[बाउंस] {j}: अकाउंट नहीं मिले — {e}")
    own = {a.email.lower() for a in accs}
    per_acc, items, bad_addrs, msgs = [], [], set(), 0
    for acc in accs:
        try:
            found, uids = collect(acc, own)
        except Exception as e:
            log(f"[बाउंस] {acc.email}: पढ़ नहीं पाया — {str(e)[:100]}")
            continue
        per_acc.append((acc, uids))
        msgs += len(uids)
        log(f"[बाउंस] {acc.email}: {len(uids)} बाउंस-संदेश, {len(found)} विफल पते")
        for addr, (code, diag) in found.items():
            issue, is_bad = issue_of(code, diag)
            detail = f"{code} {diag}".strip()
            items.append((addr, issue, detail, acc.email, acc.journal))
            if is_bad:
                bad_addrs.add(addr)
    ok = True
    marked = logged = 0
    try:
        logged = log_to_tracker(book, items)
        marked = mark_in_sheet(book, bad_addrs)
    except Exception as e:
        ok = False
        log(f"[बाउंस] शीट में लिखना विफल (संदेश 'Seen' नहीं किए): {str(e)[:120]}")
    if ok:
        for acc, uids in per_acc:
            try:
                _mark_seen(acc, uids)
            except Exception:
                pass
    log(f"[बाउंस] कुल {msgs} संदेश → Tracker में {logged} नए, शीट में {marked} पंक्तियाँ Bounced"
        + (" (dry-run: लिखा नहीं)" if config.DRY_RUN else ""))
    return {a: 1 for a in bad_addrs}
