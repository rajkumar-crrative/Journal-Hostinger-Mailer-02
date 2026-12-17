"""SMTP से भेजना (Hostinger)। गलती को 4 वर्गों में बाँटता है ताकि सिस्टम सुरक्षित फ़ैसला ले सके:
  account      → अकाउंट में दिक्कत (लॉगिन/थ्रॉटल/spam-block): मेल गया नहीं, अकाउंट रोको
  retry        → अस्थायी दिक्कत, मेल गया नहीं: बाद में दोबारा
  batch_failed → सर्वर ने मेल ठुकराया (स्थायी)
  alias        → From में लगी alias/ID सर्वर को मंज़ूर नहीं (5xx, मेल गया नहीं): मुख्य ID से दोबारा
  unknown      → भेजने के बीच कनेक्शन टूटा: पता नहीं गया या नहीं (दोबारा मत भेजो)"""
import copy
import io
import smtplib
import time
from email.generator import BytesGenerator
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import config
from core import textutil

THROTTLE_WORDS = ("rate", "limit", "quota", "too many", "spam", "blocked", "block", "suspend",
                  "policy", "reputation", "abuse", "5.7.", "4.7.", "temporar")


ALIAS_WORDS = ("sender", "alias", "identity", "not owned", "does not match", "mismatch")


class SendError(Exception):
    def __init__(self, kind: str, detail: str, safe: bool = False):
        super().__init__(detail)
        self.kind, self.detail, self.safe = kind, detail, safe      # safe=True: मेल गया नहीं, दोबारा कोशिश सुरक्षित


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


def _flatten(msg: EmailMessage) -> bytes:
    """Bcc हेडर हटाकर भेजने लायक बाइट्स (वही जो send_message करता है)।"""
    m2 = copy.deepcopy(msg)
    del m2["Bcc"]
    buf = io.BytesIO()
    BytesGenerator(buf, policy=m2.policy.clone(linesep="\r\n")).flatten(m2)
    return buf.getvalue()


def _once(acc, msg: EmailMessage, recipients: list[str]) -> dict:
    """एक कोशिश। चरण: कनेक्ट → लॉगिन → MAIL → RCPT → DATA।
    DATA से पहले कनेक्शन टूटे तो मेल गया ही नहीं (सुरक्षित दोबारा कोशिश)।
    DATA के बीच/बाद टूटे तो ही 'unknown' (पता नहीं)।"""
    try:
        conn = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=90)
        conn.login(acc.email, acc.password)
    except smtplib.SMTPAuthenticationError as e:
        raise SendError("account", f"लॉगिन विफल: {e}")
    except Exception as e:
        raise SendError("retry", f"कनेक्ट विफल: {e}", safe=True)
    stage = "mail"
    alias = False
    try:
        data = _flatten(msg)
        alias = msg["From"].strip().lower() != acc.email.strip().lower()      # From में लॉगिन से अलग ID (alias)
        code, resp = conn.mail(msg["From"])
        if code != 250:
            if alias and 500 <= code < 600:                  # सर्वर को From ID (alias) मंज़ूर नहीं — मेल गया नहीं
                raise SendError("alias", f"From ID {msg['From']} ठुकराई {code}: {(resp or b'').decode('utf-8', 'ignore')}")
            raise smtplib.SMTPSenderRefused(code, resp, msg["From"])
        stage = "rcpt"
        refused, ok = {}, 0
        for r in recipients:
            code, resp = conn.rcpt(r)
            text = (resp or b"").decode("utf-8", "ignore")
            if code in (250, 251):
                ok += 1
            elif _is_throttle(code, text) and ok == 0:
                raise SendError("account", f"थ्रॉटल/ब्लॉक {code}: {text}")
            else:
                refused[r] = f"{code} {text}"
        if ok == 0:
            raise SendError("batch_failed", f"सब प्राप्तकर्ता ठुकराए: {list(refused.values())[:1]}")
        stage = "data"
        conn.data(data)
        return refused
    except SendError:
        raise
    except smtplib.SMTPSenderRefused as e:
        raise SendError("account", f"भेजने वाला ठुकराया: {e}")
    except smtplib.SMTPDataError as e:
        code, text = e.smtp_code, (e.smtp_error or b"").decode("utf-8", "ignore")
        if code >= 500 and alias and any(w in text.lower() for w in ALIAS_WORDS):
            raise SendError("alias", f"From ID {msg['From']} DATA पर ठुकराई {code}: {text}")     # 5xx = मेल गया नहीं
        if _is_throttle(code, text):
            raise SendError("account", f"थ्रॉटल/ब्लॉक {code}: {text}")
        raise SendError("retry" if 400 <= code < 500 else "batch_failed", f"DATA {code}: {text}")
    except smtplib.SMTPResponseException as e:
        text = (e.smtp_error or b"").decode("utf-8", "ignore")
        raise SendError("account" if _is_throttle(e.smtp_code, text) else "retry", f"{e.smtp_code}: {text}")
    except Exception as e:                       # कनेक्शन टूटा / टाइमआउट
        if stage in ("mail", "rcpt"):            # DATA शुरू ही नहीं हुआ → मेल गया नहीं, सुरक्षित दोबारा
            raise SendError("retry", f"कनेक्शन टूटा ({stage} चरण, मेल गया नहीं): {e}", safe=True)
        raise SendError("unknown", f"भेजते समय (DATA) टूटा: {e}")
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
            if not e.safe or attempt == config.SMTP_RETRIES:
                raise
            time.sleep(20 * (attempt + 1))
    raise last
