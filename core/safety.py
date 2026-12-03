"""सुरक्षा नियम: सब्जेक्ट जाँच, pharma-रूल, 50-के समूह, दैनिक सीमा, देरी।"""
import random
import re
import time

import config

BANNED_SUBJECT = re.compile(
    r"\b(free|urgent|no\s*apc|unsubscribe|guaranteed|act\s*now|winner|click\s*here)\b", re.I)
RAW_LINK = re.compile(r"(https?://|www\.|\b[\w-]+\.(com|org|net|in|edu)\b)", re.I)
PHARMA_WORDS = re.compile(
    r"\b(pharma\w*|medic\w*|clinical|drug\w*|therap\w*|patient\w*|dosage|pharmacol\w*)\b", re.I)


def subject_problems(subject: str, journal: str) -> list[str]:
    """सब्जेक्ट के नियम (free/urgent/no APC/unsubscribe/कच्चे लिंक वर्जित)।"""
    bad = []
    if BANNED_SUBJECT.search(subject):
        bad.append("प्रतिबंधित शब्द")
    if RAW_LINK.search(subject):
        bad.append("कच्चा लिंक/डोमेन")
    if "!" in subject or "$" in subject:
        bad.append("स्पैमी चिह्न")
    if len(subject) > 90 or len(subject) < 10:
        bad.append("लंबाई")
    if subject.isupper():
        bad.append("ALL CAPS")
    if journal != config.PHARMA_ONLY_JOURNAL and PHARMA_WORDS.search(subject):
        bad.append("pharmacy/medical सिर्फ़ PCR के लिए")
    return bad


SPAM_PHRASES = re.compile(
    r"(click\s*here|act\s*now|guaranteed|you\s*are\s*a\s*winner|100%\s*free|make\s*money|earn\s*money|"
    r"buy\s*now|limited\s*time\s*offer|risk[\s-]*free|cash\s*prize|lottery)", re.I)
SHORTENERS = re.compile(r"(bit\.ly|tinyurl|goo\.gl|t\.co/|cutt\.ly|rb\.gy|is\.gd)", re.I)


def matter_warnings(html: str) -> list[str]:
    """matter की स्पैम-संभावना की चेतावनियाँ (भेजना नहीं रोकतीं, सिर्फ़ लॉग में दिखती हैं)।"""
    text = re.sub(r"<[^>]+>", " ", html)
    words = re.findall(r"[A-Za-z]{3,}", text)
    warn = []
    if words and sum(w.isupper() for w in words) / len(words) > 0.30:
        warn.append("बहुत ज़्यादा बड़े अक्षर (ALL CAPS)")
    if text.count("!") > 2:
        warn.append("2 से ज़्यादा '!'")
    links = re.findall(r"https?://", html, re.I)
    if len(links) > 3:
        warn.append(f"{len(links)} लिंक (3 से कम रखो)")
    if "<img" in html.lower():
        warn.append("matter में तस्वीर (img) है — स्पैम-फ़िल्टर पर असर")
    if re.search(r"\bfree\b", text, re.I):
        warn.append("matter में 'free' शब्द")
    if (m := SPAM_PHRASES.search(text)):
        warn.append(f"स्पैमी वाक्य: '{m.group(0)}'")
    if SHORTENERS.search(html):
        warn.append("लिंक-शॉर्टनर (bit.ly आदि)")
    return warn


def matter_problems(html: str, journal: str) -> list[str]:
    """matter रोकने वाली बातें: pharma-रूल (सिर्फ़ PCR में), खुले स्पैम वाक्य, लिंक-शॉर्टनर।
    ('Unsubscribe' जैसे शब्द की पाबंदी सिर्फ़ सब्जेक्ट पर है।)"""
    bad = []
    text = re.sub(r"<[^>]+>", " ", html)
    if journal != config.PHARMA_ONLY_JOURNAL and PHARMA_WORDS.search(text):
        bad.append("matter में pharmacy/medical शब्द (सिर्फ़ PCR)")
    if config.STRICT_MATTER:                    # डिफ़ॉल्ट बंद: जर्नल का काम कभी न रुके
        if (m := SPAM_PHRASES.search(text)):
            bad.append(f"स्पैमी वाक्य: '{m.group(0)}'")
        if SHORTENERS.search(html):
            bad.append("लिंक-शॉर्टनर (bit.ly आदि) — असली लिंक रखो")
    return bad


def body_problems(html: str, subjects: list[str]) -> list[str]:
    """मेल की बॉडी में सही matter जाए, subject नहीं — इसकी पक्की जाँच।"""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()
    bad = []
    if len(text) < 150:
        bad.append(f"matter बहुत छोटा ({len(text)} अक्षर) — बॉडी में matter नहीं लगता")
    low = text.lower()
    for s in subjects:
        s2 = re.sub(r"\s+", " ", s).strip().lower()
        if s2 and (low == s2 or low.startswith(s2)):
            bad.append("बॉडी की शुरुआत subject जैसी है — matter की जगह subject आ गया")
            break
    return bad


def chunk(emails: list, size: int | None = None, full_only: bool = True) -> list[list]:
    """50-50 के समूह। full_only=True में अधूरा आख़िरी समूह छोड़ दिया जाता है (सख़्ती से 50)।"""
    size = size or config.EMAILS_PER_DRAFT
    groups = [emails[i:i + size] for i in range(0, len(emails), size)]
    if full_only and not config.ALLOW_PARTIAL_DRAFT:
        groups = [g for g in groups if len(g) == size]
    return groups


def within_daily_cap(sent_today: int, adding: int) -> bool:
    return sent_today + adding <= config.DAILY_PER_ACCOUNT_MAX


def pause(kind: str = "send") -> float:
    """देरी: send/draft = 60 सेकंड, batch = 2-4 मिनट (दो ड्राफ़्ट के बीच)। DRY_RUN में नहीं सोता।"""
    lo, hi = {"send": config.DELAY_SEND, "draft": config.DELAY_DRAFT,
              "batch": config.DELAY_BATCH}[kind]
    secs = random.uniform(lo, hi)
    if not config.DRY_RUN:
        time.sleep(secs)
    return secs
