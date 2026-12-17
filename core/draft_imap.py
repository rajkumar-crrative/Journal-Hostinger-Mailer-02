"""IMAP: Drafts में ड्राफ़्ट बनाना, Sent में कॉपी रखना, भेजने के बाद ड्राफ़्ट हटाना।
प्राप्तकर्ता BCC में, TO में भेजने वाला अकाउंट ख़ुद।"""
import imaplib
import re
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import config
from core import textutil


def build_message(sender: str, recipients: list[str], subject: str, html: str,
                  recipients_in_to: bool = False) -> EmailMessage:
    """सामान्य मेल: पहली TO_COUNT (10) ईमेल To में, बाकी (40) BCC में। हमारी अपनी ईमेल To/BCC में नहीं (सिर्फ़ From)।
    टेस्ट मेल (recipients_in_to=True): आपकी निजी ईमेल सीधे To में (BCC नहीं)।"""
    sender_l = sender.strip().lower()
    recipients = [r for r in recipients if r.strip().lower() != sender_l and not config.is_own(r)]   # अपनी ईमेल कहीं नहीं
    msg = EmailMessage()
    msg["From"] = sender
    if recipients_in_to:
        msg["To"] = ", ".join(recipients)
    else:
        n = max(0, config.TO_COUNT)
        to_part, bcc_part = recipients[:n], recipients[n:]
        if to_part:
            msg["To"] = ", ".join(to_part)
        if bcc_part:
            msg["Bcc"] = ", ".join(bcc_part)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    if config.LIST_UNSUB:                       # बल्क-मेल का मानक हेडर: स्पैम-शिकायत की जगह "unsubscribe" बटन
        msg["List-Unsubscribe"] = f"<mailto:{sender}?subject=unsubscribe>"
    msg.set_content(textutil.html_to_text(html))
    msg.add_alternative(html, subtype="html")
    return msg


def _q(name: str) -> str:
    return f'"{name}"' if " " in name else name


def _find_folder(imap, special_flag: str, fallback: str) -> str:
    """IMAP LIST से Drafts/Sent का असली नाम (\\Drafts / \\Sent फ़्लैग से)।"""
    try:
        _, data = imap.list()
        for line in data or []:
            s = line.decode("utf-8", "ignore") if isinstance(line, bytes) else str(line)
            if special_flag.lower() in s.lower():
                m = re.search(r'"([^"]+)"\s*$', s) or re.search(r"(\S+)\s*$", s)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return fallback


def _append(imap, folder: str, flags: str, msg: EmailMessage) -> bool:
    date = imaplib.Time2Internaldate(time.time())
    typ, _ = imap.append(_q(folder), flags, date, msg.as_bytes())
    if typ == "OK":
        return True
    imap.create(_q(folder))                      # फ़ोल्डर न हो तो बनाकर दोबारा
    typ, _ = imap.append(_q(folder), flags, date, msg.as_bytes())
    return typ == "OK"


def _login(account):
    imap = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT)
    imap.login(account.email, account.password)
    return imap


def save_draft(account, msg: EmailMessage) -> bool:
    """Drafts में सेव (विफल हो तो False — भेजना नहीं रुकना चाहिए)।"""
    if config.DRY_RUN:
        return True
    try:
        imap = _login(account)
        try:
            folder = _find_folder(imap, r"\Drafts", config.DRAFTS_FOLDER)
            return _append(imap, folder, r"(\Draft)", msg)
        finally:
            imap.logout()
    except Exception:
        return False


def create_draft(account, recipients: list[str], subject: str, html: str, from_addr: str = "") -> EmailMessage:
    """सिर्फ़-ड्राफ़्ट मोड: सेव न हो तो एरर।"""
    msg = build_message(from_addr or account.email, recipients, subject, html)
    if config.DRY_RUN:
        return msg
    imap = _login(account)
    try:
        folder = _find_folder(imap, r"\Drafts", config.DRAFTS_FOLDER)
        if not _append(imap, folder, r"(\Draft)", msg):
            raise RuntimeError(f"IMAP ड्राफ़्ट सेव विफल: {folder}")
    finally:
        imap.logout()
    return msg


def finalize_sent(account, msg: EmailMessage, remove_draft: bool = True, save_sent: bool = True) -> dict:
    """भेजने के बाद: Sent में कॉपी रखो और (चाहें तो) Drafts वाली कॉपी हटाओ। सब best-effort।"""
    res = {"sent_saved": False, "draft_removed": False}
    if config.DRY_RUN:
        return {"sent_saved": True, "draft_removed": True}
    try:
        imap = _login(account)
    except Exception:
        return res
    try:
        if save_sent:
            try:
                folder = _find_folder(imap, r"\Sent", config.SENT_FOLDER)
                res["sent_saved"] = _append(imap, folder, r"(\Seen)", msg)
            except Exception:
                pass
        if remove_draft:
            try:
                dfolder = _find_folder(imap, r"\Drafts", config.DRAFTS_FOLDER)
                imap.select(_q(dfolder))
                typ, data = imap.uid("SEARCH", None, "HEADER", "Message-ID", f'"{msg["Message-ID"]}"')
                for uid in (data[0].split() if typ == "OK" and data and data[0] else []):
                    imap.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
                imap.expunge()
                res["draft_removed"] = True
            except Exception:
                pass
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return res
