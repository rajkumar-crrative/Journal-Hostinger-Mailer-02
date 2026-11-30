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


def matter_problems(html: str, journal: str) -> list[str]:
    """matter में सिर्फ़ pharma-रूल जाँचा जाता है। matter आपका है, उसमें 'Unsubscribe' जैसे शब्द रह सकते हैं
    (वह पाबंदी सिर्फ़ सब्जेक्ट पर है)।"""
    bad = []
    text = re.sub(r"<[^>]+>", " ", html)
    if journal != config.PHARMA_ONLY_JOURNAL and PHARMA_WORDS.search(text):
        bad.append("matter में pharmacy/medical शब्द (सिर्फ़ PCR)")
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
