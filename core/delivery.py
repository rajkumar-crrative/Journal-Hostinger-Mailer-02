"""एक ड्राफ़्ट (50 BCC) की डिलीवरी: ड्राफ़्ट बनाओ → भेजो → Sent में कॉपी → ड्राफ़्ट हटाओ।
नतीजा 4 में से एक, ताकि शीट का Status सुरक्षित तरीक़े से तय हो:
  done    → गया (ठुकराए गए ईमेल अलग)        revert  → गया नहीं, Pending में लौटाओ
  failed  → स्थायी विफल                        unknown → पता नहीं, दोबारा मत भेजो (Status=Check)"""
import re
from dataclasses import dataclass, field

import config
from core import draft_imap, send_smtp


@dataclass
class Result:
    outcome: str
    refused: dict = field(default_factory=dict)
    disable_account: bool = False
    note: str = ""
    msg: object = None
    from_used: str = ""                      # असल में From में कौन सी ID गई


def body_problem(subject: str, html: str) -> str:
    """बॉडी सही matter है या नहीं: खाली / बहुत छोटी / सब्जेक्ट जैसी हो तो कारण लौटाता है।"""
    plain = " ".join(re.sub(r"<[^>]+>", " ", html or "").split())
    if not plain:
        return "बॉडी खाली है"
    if plain.strip().lower() == (subject or "").strip().lower():
        return "बॉडी में matter की जगह subject है"
    if len(plain) < 150:
        return f"बॉडी बहुत छोटी ({len(plain)} अक्षर) — matter नहीं लगता"
    return ""


_BAD_ALIAS: set = set()                       # इस रन में सर्वर ने जिन From IDs को ठुकराया — दोबारा कोशिश नहीं


def deliver(acc, recipients: list[str], subject: str, html: str, mode: str,
            recipients_in_to: bool = False, from_addr: str = "") -> Result:
    """from_addr = इस ड्राफ़्ट की From ID (रोटेशन से); खाली = लॉगिन ID। लॉगिन/SMTP/IMAP हमेशा acc की ही।
    सर्वर ने From ID (alias) ठुकराई तो वही ड्राफ़्ट उसी अकाउंट की मुख्य ID से, और रिपोर्ट में साफ़ लिखा।"""
    sender = (from_addr or acc.email).strip()
    pre = ""
    if sender.lower() != acc.email.lower() and sender.lower() in _BAD_ALIAS:
        pre, sender = f"[{sender} पहले ठुकराई गई थी → मुख्य ID से] ", acc.email
    recipients = [r for r in recipients if not config.is_own(r)]     # दूसरी सुरक्षा: अपने अकाउंट पर कभी नहीं
    if not recipients:
        return Result("revert", note="भेजा नहीं — कोई वैध प्राप्तकर्ता नहीं बचा")
    bad = body_problem(subject, html)
    if bad:                                               # बॉडी में matter न हो तो कभी मत भेजो
        return Result("revert", note=f"भेजा नहीं — {bad}")
    if config.DRY_RUN:
        return Result("done", note="dry-run: कुछ नहीं बनाया/भेजा", from_used=sender)
    msg = draft_imap.build_message(sender, recipients, subject, html, recipients_in_to)

    if mode == "draft":                                   # सिर्फ़ ड्राफ़्ट, भेजना नहीं
        try:
            draft_imap.create_draft(acc, recipients, subject, html, sender)
            return Result("done", msg=msg, from_used=sender, note=pre.strip())
        except Exception as e:
            return Result("revert", note=f"ड्राफ़्ट सेव विफल: {e}")

    drafted = config.SAVE_DRAFT_BEFORE_SEND and draft_imap.save_draft(acc, msg)
    try:
        refused = send_smtp.send(acc, msg, recipients)
    except send_smtp.SendError as e:
        if e.kind == "alias" and sender.lower() != acc.email.lower():
            if drafted:
                draft_imap.finalize_sent(acc, msg, remove_draft=True, save_sent=False)
            _BAD_ALIAS.add(sender.lower())
            r = deliver(acc, recipients, subject, html, mode, recipients_in_to, "")
            r.note = f"alias {sender} सर्वर ने ठुकराई → मुख्य ID {acc.email} से गया; " + (r.note or "")
            return r
        if drafted and e.kind in ("account", "retry", "batch_failed"):
            draft_imap.finalize_sent(acc, msg, remove_draft=True, save_sent=False)   # बेकार ड्राफ़्ट हटाओ
        if e.kind == "account":
            return Result("revert", disable_account=True, note=e.detail)
        if e.kind == "retry":
            return Result("revert", note=e.detail)
        if e.kind == "batch_failed":
            return Result("failed", note=e.detail)
        return Result("unknown", note=e.detail)

    fin = draft_imap.finalize_sent(acc, msg, remove_draft=drafted)
    note = pre + ("" if fin["sent_saved"] else "Sent-कॉपी नहीं बनी")
    return Result("done", refused=refused, msg=msg, note=note.strip(), from_used=sender)
