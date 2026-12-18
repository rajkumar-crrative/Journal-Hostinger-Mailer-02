# केंद्रीय सेटिंग्स — कोई secret यहाँ हार्डकोड नहीं, सब GitHub Secrets / Variables से।
import os
from datetime import datetime
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

SHEET_ID = os.getenv("SHEET_ID", "")
SHEET_NAME = os.getenv("SHEET_NAME", "Hostinger_Email_Automation_System")
CREDENTIALS_FILE = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")
CREDENTIALS_JSON = os.getenv("GOOGLE_CREDENTIALS_JSON", "")

TAB_ARP_RPA = "ARP_RPA_Emails"
TAB_PCR = "PCR_Emails"
TAB_ACCOUNTS = "Hostinger_Accounts"
TAB_MATTER = "Matter_Setup"
TAB_SUBJECTS = "Safe_Subject_Bank"
TAB_RULES = "Hostinger_Safety_Rules"
TAB_SLOTS = "Time_Slots_Schedule"
TAB_TEST = "Test_Check"
COL_EMAIL_CHECK = "Email_Check"

JOURNALS = ("IJRPA", "IJARP", "PCR")
EMAIL_TAB_FOR = {"IJRPA": TAB_ARP_RPA, "IJARP": TAB_ARP_RPA, "PCR": TAB_PCR}
ACCOUNT_COUNT = {"IJRPA": 3, "IJARP": 3, "PCR": 2}
JOURNAL_DOMAIN = {"IJRPA": "ijrpa.com", "IJARP": "ijarp.com", "PCR": "pcrjournal.com"}   # जर्नल की ID इसी डोमेन की होनी चाहिए
PHARMA_ONLY_JOURNAL = "PCR"          # pharmacy/medical सिर्फ़ PCR के लिए

ST_PENDING, ST_DRAFT, ST_SENT = "Pending", "Draft_Created", "Sent"
ST_FAILED, ST_SKIPPED = "Failed", "Skipped"
ST_SENDING, ST_CHECK = "Sending", "Check"   # Sending = भेजने से पहले दावा (दोबारा न जाए); Check = नतीजा अनिश्चित

def _slots_from_env():
    raw = os.getenv("SLOT_TIMES", "").strip()          # जैसे "14:00,16:00,18:00,20:00" (GitHub Variable SLOT_TIMES)
    out = []
    for p in raw.replace(";", ",").split(","):
        p = p.strip()
        if ":" in p:
            h, m = p.split(":", 1)
            out.append(f"{int(h):02d}:{int(m):02d}")
    return tuple(out) or ("14:00", "16:00", "18:00", "20:00")


SLOTS = _slots_from_env()
DEFAULT_SLOTS = SLOTS                       # शीट न पढ़ पाए तो यही; शीट के स्लॉट इन्हें बदल देते हैं
TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Kolkata"))

# 5-ID "From" रोटेशन: मुख्य लॉगिन ID → उससे जुड़ी From IDs (पहली = मुख्य ID)। लॉगिन/पासवर्ड सिर्फ़ मुख्य ID का रहता है।
# स्रोत: आपके Hostinger "From" ड्रॉपडाउन स्क्रीनशॉट। (IJRPA editor@ में स्क्रीनशॉट पर पहली ID का नाम "editorial@" दिखता है,
# पर असली पता editor@ijrpa.com है और editorial@ अलग ग्रुप-3 का लॉगिन है — इसलिए ग्रुप-1 में 4 ID रखी हैं।)
FROM_GROUPS = {
    "editor@ijrpa.com": ["editor@ijrpa.com", "editors@ijrpa.com", "information@ijrpa.com", "informing@ijrpa.com"],
    "publisher@ijrpa.com": ["publisher@ijrpa.com", "info@ijrpa.com", "invitation@ijrpa.com", "journal@ijrpa.com"],
    "editorial@ijrpa.com": ["editorial@ijrpa.com", "article@ijrpa.com", "editorials@ijrpa.com", "publication@ijrpa.com", "submition@ijrpa.com"],
    "admin@ijarp.com": ["admin@ijarp.com", "admins@ijarp.com", "article@ijarp.com", "publishing@ijarp.com"],
    "editorial@ijarp.com": ["editorial@ijarp.com", "editorials@ijarp.com", "journal@ijarp.com", "manuscript@ijarp.com", "submition@ijarp.com"],
    "editor@ijarp.com": ["editor@ijarp.com", "information@ijarp.com", "informing@ijarp.com", "publisher@ijarp.com"],
    "editor@pcrjournal.com": ["editor@pcrjournal.com", "admin@pcrjournal.com", "editors@pcrjournal.com", "publication@pcrjournal.com", "publisher@pcrjournal.com"],
    "editorial@pcrjournal.com": ["editorial@pcrjournal.com", "information@pcrjournal.com", "informing@pcrjournal.com", "submit@pcrjournal.com", "submition@pcrjournal.com"],
}
ALIAS_FROM = os.getenv("ALIAS_FROM", "1") == "1"                    # 0 = रोटेशन बंद, पहले की तरह सिर्फ़ लॉगिन ID From में
ALIAS_FALLBACK_TO_MAIN = os.getenv("ALIAS_FALLBACK_TO_MAIN", "1") == "1"   # सर्वर alias-From ठुकराए तो उसी ड्राफ़्ट को मुख्य ID से भेजो


def from_ids(main_email: str) -> list:
    """इस मुख्य लॉगिन ID की From IDs (रोटेशन की सूची)। ग्रुप न मिले तो सिर्फ़ मुख्य ID।"""
    if not ALIAS_FROM:
        return [str(main_email).strip()]
    return list(FROM_GROUPS.get(str(main_email).strip().lower(), [str(main_email).strip()]))

# हमारे अपने 8 अकाउंट — इन पर कभी कोई मेल नहीं जाएगा (To/Bcc/लिफ़ाफ़ा, कहीं नहीं)। और जोड़ने हों तो Variable OWN_EXTRA = a@x.com,b@y.com
OWN_EMAILS = frozenset(e.lower() for e in (
    "editor@ijrpa.com", "Publisher@ijrpa.com", "editorial@ijrpa.com",
    "editor@ijarp.com", "admin@ijarp.com", "editorial@ijarp.com",
    "editor@pcrjournal.com", "editorial@pcrjournal.com")) | frozenset(
    x.strip().lower() for x in os.getenv("OWN_EXTRA", "").split(",") if x.strip()) | frozenset(
    a.lower() for ids in FROM_GROUPS.values() for a in ids)          # सारी alias From IDs भी अपनी — इन पर कभी मेल नहीं


# कौन-सा जर्नल किस स्लॉट में किस ID (@ से पहले का नाम) से भेजेगा — शीट के क्रम पर निर्भर नहीं, सीधे यहीं तय।
SLOT_ACCOUNTS = {
    "14:00": {"IJRPA": "publisher", "IJARP": "admin", "PCR": "editor"},
    "16:00": {"IJRPA": "editorial", "IJARP": "editorial", "PCR": "editorial"},
    "18:00": {"IJRPA": "editor", "IJARP": "editor", "PCR": "editor"},
    "20:00": {"IJRPA": "publisher", "IJARP": "admin", "PCR": "editorial"},
}


def primary_account(journal: str, slot: str, slot_idx: int, accs: list):
    """इस स्लॉट में इस जर्नल की ID का स्थान accs में। तय ID सूची में न हो तो None (दूसरी ID नहीं लगाते)।
    स्लॉट तालिका में न हो (SLOT_TIMES बदला हो) तभी पुराना क्रम-आधारित नियम।"""
    want = SLOT_ACCOUNTS.get(slot, {}).get(journal)
    if want is None:
        return slot_idx % len(accs)
    for i, a in enumerate(accs):
        if a.email.split("@")[0].strip().lower() == want:
            return i
    return None


ALLOW_ACCOUNT_FALLBACK = os.getenv("ALLOW_ACCOUNT_FALLBACK", "0") == "1"   # 0 = तय ID बंद/थ्रॉटल हो तो जर्नल रुके, दूसरी ID नहीं लगेगी; 1 = पुराना बैकअप-नियम


def is_own(email: str) -> bool:
    return str(email).strip().lower() in OWN_EMAILS


TO_COUNT = int(os.getenv("TO_COUNT", "45"))   # हर ड्राफ़्ट की 50 में से इतनी ईमेल To में (45), बाकी BCC में (5)
EMAILS_PER_DRAFT = 50                 # लॉक: हमेशा 50 (To + BCC मिलाकर)
DRAFTS_PER_SLOT = int(os.getenv("DRAFTS_PER_SLOT", 5))   # Time_Slots_Schedule से बदल सकता है
ALLOW_PARTIAL_DRAFT = os.getenv("ALLOW_PARTIAL_DRAFT", "0") == "1"
DAILY_PER_ACCOUNT_MAX = int(os.getenv("DAILY_PER_ACCOUNT_MAX", 500))

# देरी (सेकंड)
DELAY_SEND = (int(os.getenv("DELAY_SEND_MIN", 60)), int(os.getenv("DELAY_SEND_MAX", 60)))
DELAY_DRAFT = (int(os.getenv("DELAY_DRAFT_MIN", 60)), int(os.getenv("DELAY_DRAFT_MAX", 60)))
DELAY_BATCH = (int(os.getenv("DELAY_BATCH_MIN", 120)), int(os.getenv("DELAY_BATCH_MAX", 240)))  # दो ड्राफ़्ट के बीच 2-4 मिनट
TEST_GAP = int(os.getenv("TEST_GAP_SECONDS", 60))                # टेस्ट मेल के बीच 1 मिनट
MAX_RUN_MINUTES = int(os.getenv("MAX_RUN_MINUTES", 45))          # एक स्लॉट रन की अधिकतम अवधि
SMTP_RETRIES = int(os.getenv("SMTP_RETRIES", 3))
SAVE_DRAFT_BEFORE_SEND = os.getenv("SAVE_DRAFT_BEFORE_SEND", "1") == "1"
MATTER_FONT_SCALE = float(os.getenv("MATTER_FONT_SCALE", 1.0))

IMAP_HOST, IMAP_PORT = "imap.hostinger.com", 993
SMTP_HOST, SMTP_PORT = "smtp.hostinger.com", 465
DRAFTS_FOLDER = os.getenv("DRAFTS_FOLDER", "INBOX.Drafts")   # fallback; असली नाम IMAP से अपने-आप खोजा जाता है
SENT_FOLDER = os.getenv("SENT_FOLDER", "INBOX.Sent")

MODE = os.getenv("MODE", "send").lower()   # send = ड्राफ़्ट बनाकर भेजो; draft = सिर्फ़ ड्राफ़्ट
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"


def month_label(now: datetime | None = None) -> str:
    override = os.getenv("MONTH_OVERRIDE")
    if override:
        return override
    now = now or datetime.now(TZ)
    return now.strftime("%B %Y")


def now_ist() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


SLOT_WINDOW_MIN = int(os.getenv("SLOT_WINDOW_MINUTES", "120"))   # हर स्लॉट की विंडो: शुरू से इतने मिनट (2 घंटे)


def _mins(hhmm: str) -> int:
    h, m = str(hhmm).split(":")[:2]
    return int(h) * 60 + int(m[:2])


def slot_for_time(slots, ref: str | None = None):
    """(क्रम, बीते_मिनट, विंडो_के_अंदर)। ref=None तो अभी का IST समय।
    सक्रिय स्लॉट = वह जो सबसे ताज़ा शुरू हुआ (शुरू ≤ अभी)। अभी − शुरू < 120 मिनट हो तो विंडो के अंदर।
    कोई सख़्त मिनट-मैच नहीं: 14:00 वाला स्लॉट 14:00 से 15:59 तक कभी भी चलाओ, वही स्लॉट चुना जाएगा।
    विंडो के बाहर (जैसे रात 23:00) हो तो भी सबसे ताज़ा शुरू हुआ स्लॉट मिलता है (आधी रात पार करके भी)।"""
    now = _mins(ref) if ref else (lambda d: d.hour * 60 + d.minute)(datetime.now(TZ))
    best = min(range(len(slots)), key=lambda i: (now - _mins(slots[i])) % 1440)
    elapsed = (now - _mins(slots[best])) % 1440
    return best, elapsed, elapsed < SLOT_WINDOW_MIN


def current_slot(now: datetime | None = None) -> str:
    env = os.getenv("SLOT")
    if env:
        return env
    ref = now.strftime("%H:%M") if now else None
    return SLOTS[slot_for_time(SLOTS, ref)[0]]


def account_password(journal: str, email: str) -> str:
    """editor@ijrpa.com → env PASS_IJRPA_EDITOR"""
    key = f"PASS_{journal.upper()}_{email.split('@')[0].upper()}"
    val = os.getenv(key)
    if not val:
        raise RuntimeError(f"Secret नहीं मिला: {key}")
    return val


def now_ist_dt() -> datetime:
    return datetime.now(TZ)

LIST_UNSUB = os.getenv("LIST_UNSUB", "1") == "1"      # List-Unsubscribe हेडर (स्पैम-शिकायत घटाता है)
MAX_REFUSED_RATIO = float(os.getenv("MAX_REFUSED_RATIO", "0.3"))   # एक ड्राफ़्ट में इससे ज़्यादा ईमेल ठुकराई गईं तो जर्नल रुके
STRICT_MATTER = os.getenv("STRICT_MATTER", "0") == "1"   # 1 = स्पैमी matter पर जर्नल रोको (डिफ़ॉल्ट 0 = सिर्फ़ चेतावनी)
BOUNCE_CLEAN = os.getenv("BOUNCE_CLEAN", "1") == "1"   # हर स्लॉट से पहले बाउंस-सफ़ाई
BOUNCE_DAYS = int(os.getenv("BOUNCE_DAYS", "3"))        # पिछले कितने दिन का Inbox देखना
TEST_IGNORE_SENT = os.getenv("TEST_IGNORE_SENT", "1") == "1"   # हाथ के टेस्ट में Status=Sent वाली पंक्तियाँ भी फिर भेजो (0 = Sent छोड़ो)

VERSION = "2026-12-18-H9"
