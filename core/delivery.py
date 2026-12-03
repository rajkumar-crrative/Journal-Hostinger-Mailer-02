"""एक ड्राफ़्ट (50 BCC) की डिलीवरी: ड्राफ़्ट बनाओ → भेजो → Sent में कॉपी → ड्राफ़्ट हटाओ।
नतीजा 4 में से एक, ताकि शीट का Status सुरक्षित तरीक़े से तय हो:
  done    → गया (ठुकराए गए ईमेल अलग)        revert  → गया नहीं, Pending में लौटाओ
  failed  → स्थायी विफल                        unknown → पता नहीं, दोबारा मत भेजो (Status=Check)"""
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


def deliver(acc, recipients: list[str], subject: str, html: str, mode: str,
            to_recipients: bool = False) -> Result:
    if config.DRY_RUN:
        return Result("done", note="dry-run: कुछ नहीं बनाया/भेजा")
    msg = draft_imap.build_message(acc.email, recipients, subject, html, to_recipients)

    if mode == "draft":                                   # सिर्फ़ ड्राफ़्ट, भेजना नहीं
        try:
            draft_imap.create_draft(acc, recipients, subject, html, to_recipients)
            return Result("done", msg=msg)
        except Exception as e:
            return Result("revert", note=f"ड्राफ़्ट सेव विफल: {e}")

    drafted = config.SAVE_DRAFT_BEFORE_SEND and draft_imap.save_draft(acc, msg)
    try:
        refused = send_smtp.send(acc, msg, recipients)
    except send_smtp.SendError as e:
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
    note = "" if fin["sent_saved"] else "Sent-कॉपी नहीं बनी"
    return Result("done", refused=refused, msg=msg, note=note)
