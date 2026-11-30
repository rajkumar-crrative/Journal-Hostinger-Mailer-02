"""SMTP से भेजना (Hostinger)। गलती को 4 वर्गों में बाँटता है ताकि सिस्टम सुरक्षित फ़ैसला ले सके:
  account      → अकाउंट में दिक्कत (लॉगिन/थ्रॉटल/spam-block): मेल गया नहीं, अकाउंट रोको
  retry        → अस्थायी दिक्कत, मेल गया नहीं: बाद में दोबारा
  batch_failed → सर्वर ने मेल ठुकराया (स्थायी)
  unknown      → भेजने के बीच कनेक्शन टूटा: पता नहीं गया या नहीं (दोबारा मत भेजो)"""
import smtplib
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import config
from core import textutil

THROTTLE_WORDS = ("rate", "limit", "quota", "too many", "spam", "blocked", "block", "suspend",
                  "policy", "reputation", "abuse", "5.7.", "4.7.", "temporar")


class SendError(Exception):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind, self.detail = kind, detail


def build_message(sender: str, to: str, subject: str, html: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to, subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    msg.set_content(textutil.html_to_text(html))
    msg.add_alternative(html, subtype="html")
    return msg


def _is_throttle(code: int, text: str) -> bool:
    t = (text or "").lower()
    return code in (421, 450, 451, 452, 454) or any(w in t for w in THROTTLE_WORDS)


def _once(acc, msg: EmailMessage, recipients: list[str]) -> dict:
    try:
        conn = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=90)
        conn.login(acc.email, acc.password)
    except smtplib.SMTPAuthenticationError as e:
        raise SendError("account", f"लॉगिन विफल: {e}")
    except Exception as e:
        raise SendError("retry", f"कनेक्ट विफल: {e}")
    try:
        refused = conn.send_message(msg, to_addrs=recipients)   # Bcc हेडर अपने-आप हटकर जाता है
        return {k: str(v) for k, v in (refused or {}).items()}
    except smtplib.SMTPRecipientsRefused as e:
        raise SendError("batch_failed", f"सब प्राप्तकर्ता ठुकराए: {e}")
    except smtplib.SMTPSenderRefused as e:
        raise SendError("account", f"भेजने वाला ठुकराया: {e}")
    except smtplib.SMTPDataError as e:
        code, text = e.smtp_code, (e.smtp_error or b"").decode("utf-8", "ignore")
        if _is_throttle(code, text):
            raise SendError("account", f"थ्रॉटल/ब्लॉक {code}: {text}")
        raise SendError("retry" if 400 <= code < 500 else "batch_failed", f"DATA {code}: {text}")
    except smtplib.SMTPResponseException as e:
        text = (e.smtp_error or b"").decode("utf-8", "ignore")
        raise SendError("account" if _is_throttle(e.smtp_code, text) else "retry", f"{e.smtp_code}: {text}")
    except Exception as e:                       # टाइमआउट/कनेक्शन टूटा — नतीजा अनिश्चित
        raise SendError("unknown", f"भेजते समय टूटा: {e}")
    finally:
        try:
            conn.quit()
        except Exception:
            pass


def send(acc, msg: EmailMessage, recipients: list[str]) -> dict:
    """भेजो। लौटाता है {ठुकराया_गया_ईमेल: कारण}। अस्थायी कनेक्ट-दिक्कत पर थोड़ी देर रुककर दोबारा।"""
    if config.DRY_RUN:
        return {}
    last = None
    for attempt in range(config.SMTP_RETRIES + 1):
        try:
            return _once(acc, msg, recipients)
        except SendError as e:
            last = e
            if e.kind != "retry" or "कनेक्ट" not in e.detail or attempt == config.SMTP_RETRIES:
                raise
            time.sleep(20 * (attempt + 1))
    raise last
