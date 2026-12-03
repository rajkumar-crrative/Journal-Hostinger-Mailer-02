"""केंद्रीय सेटिंग्स। कोई secret यहाँ हार्डकोड नहीं — सब .env / GitHub Secrets से।"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

VERSION = "2026-12-03-v5"            # लॉग में दिखता है: पता चलता है GitHub में कौन सा संस्करण है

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
TAB_BOUNCE = "Bounce_Tracker"
COL_EMAIL_CHECK = "Email_Check"

JOURNALS = ("IJRPA", "IJARP", "PCR")
EMAIL_TAB_FOR = {"IJRPA": TAB_ARP_RPA, "IJARP": TAB_ARP_RPA, "PCR": TAB_PCR}
ACCOUNT_COUNT = {"IJRPA": 3, "IJARP": 3, "PCR": 2}
PHARMA_ONLY_JOURNAL = "PCR"          # pharmacy/medical सिर्फ़ PCR के लिए

ST_PENDING, ST_DRAFT, ST_SENT = "Pending", "Draft_Created", "Sent"
ST_FAILED, ST_SKIPPED = "Failed", "Skipped"
ST_BOUNCED = "Bounced"                       # भेजने के बाद बाउंस हुई ईमेल
ST_SENDING, ST_CHECK = "Sending", "Check"   # Sending = भेजने से पहले दावा (दोबारा न जाए); Check = नतीजा अनिश्चित

SLOTS = ("14:00", "16:00", "18:00", "20:00")
# हर स्लॉट पर हर जर्नल का एक तय अकाउंट (ईमेल का @ से पहले वाला नाम); उसी से 5 ड्राफ़्ट × 50 ईमेल
SLOT_ACCOUNTS = {
    "14:00": {"IJRPA": "publisher", "IJARP": "admin", "PCR": "editor"},
    "16:00": {"IJRPA": "editorial", "IJARP": "editorial", "PCR": "editorial"},
    "18:00": {"IJRPA": "editor", "IJARP": "editor", "PCR": "editor"},
    "20:00": {"IJRPA": "publisher", "IJARP": "admin", "PCR": "editorial"},
}
TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Kolkata"))
EMAILS_PER_DRAFT = 50                 # लॉक: हमेशा 50 ईमेल प्रति ड्राफ़्ट
TO_PER_DRAFT = int(os.getenv("TO_PER_DRAFT", 10))   # इनमें से पहली 10 To में, बाक़ी (40) Bcc में। 0 = सब Bcc और To में भेजने वाला
DRAFTS_PER_SLOT = int(os.getenv("DRAFTS_PER_SLOT", 5))   # Time_Slots_Schedule से बदल सकता है
ALLOW_PARTIAL_DRAFT = os.getenv("ALLOW_PARTIAL_DRAFT", "0") == "1"
DAILY_PER_ACCOUNT_MAX = int(os.getenv("DAILY_PER_ACCOUNT_MAX", 500))

# देरी (सेकंड)
DELAY_SEND = (int(os.getenv("DELAY_SEND_MIN", 60)), int(os.getenv("DELAY_SEND_MAX", 60)))
DELAY_DRAFT = (int(os.getenv("DELAY_DRAFT_MIN", 60)), int(os.getenv("DELAY_DRAFT_MAX", 60)))
DELAY_BATCH = (int(os.getenv("DELAY_BATCH_MIN", 120)), int(os.getenv("DELAY_BATCH_MAX", 240)))  # दो ड्राफ़्ट के बीच 2-4 मिनट
TEST_GAP = int(os.getenv("TEST_GAP_SECONDS", 60))                # टेस्ट मेल के बीच 1 मिनट
MAX_RUN_MINUTES = int(os.getenv("MAX_RUN_MINUTES", 45))          # एक स्लॉट रन की अधिकतम अवधि
SMTP_RETRIES = int(os.getenv("SMTP_RETRIES", 2))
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


def current_slot(now: datetime | None = None) -> str:
    env = os.getenv("SLOT")
    if env:
        if env not in SLOTS:
            raise ValueError(f"अमान्य SLOT: {env}")
        return env
    now = now or datetime.now(TZ)
    mins = now.hour * 60 + now.minute
    return min(SLOTS, key=lambda s: abs(int(s[:2]) * 60 - mins))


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
