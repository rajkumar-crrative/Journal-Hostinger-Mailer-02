"""Hostinger अकाउंट: शीट से Active सूची + env से पासवर्ड + सुरक्षित round-robin।"""
import itertools
from dataclasses import dataclass, field

import config
from core import sheets


@dataclass
class Account:
    journal: str
    email: str
    password: str
    sent: int = 0                 # इस रन में भेजे गए ईमेल
    disabled: bool = False        # एरर/थ्रॉटल पर इस रन के लिए बंद
    note: str = ""


def load(book, journal: str) -> list[Account]:
    rows = [r for r in sheets.active_rows(book, config.TAB_ACCOUNTS)
            if str(r.get("Journal_Category", "")).strip().upper() == journal]
    accs = []
    for r in rows:
        email = str(r["Hostinger_Email_ID"]).strip()
        accs.append(Account(journal, email, config.account_password(journal, email)))
    if not accs:
        raise RuntimeError(f"{journal}: कोई Active अकाउंट नहीं")
    return accs


def _local(acc: Account) -> str:
    return acc.email.split("@")[0].strip().lower()


def for_slot(book, journal: str, slot: str) -> list[Account]:
    """इस स्लॉट पर इस जर्नल का एक तय अकाउंट (config.SLOT_ACCOUNTS से)।"""
    want = config.SLOT_ACCOUNTS[slot][journal].lower()
    for acc in load(book, journal):
        if _local(acc) == want:
            return [acc]
    raise RuntimeError(f"{journal}: स्लॉट {slot} का अकाउंट '{want}@...' Hostinger_Accounts में Active नहीं मिला")


def load_all(book) -> list[Account]:
    """टेस्ट के लिए: हर जर्नल के वे अकाउंट जो किसी स्लॉट में आते हैं (IJRPA, IJARP, PCR क्रम में)।"""
    out = []
    for j in config.JOURNALS:
        names = {config.SLOT_ACCOUNTS[s][j].lower() for s in config.SLOTS}
        out.extend(acc for acc in load(book, j) if _local(acc) in names)
    return out


class Rotator:
    """अकाउंट बारी-बारी से; बंद (disabled) अकाउंट छोड़ देता है। start = स्लॉट के हिसाब से शुरुआत।"""

    def __init__(self, accs: list[Account], start: int = 0):
        self.accs, self.i = accs, start % len(accs)

    def next(self):
        for _ in range(len(self.accs)):
            acc = self.accs[self.i % len(self.accs)]
            self.i += 1
            if not acc.disabled:
                return acc
        return None
