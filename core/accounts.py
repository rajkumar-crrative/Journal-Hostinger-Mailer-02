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
    for r in rows[: config.ACCOUNT_COUNT[journal]]:
        email = str(r["Hostinger_Email_ID"]).strip()
        accs.append(Account(journal, email, config.account_password(journal, email)))
    if not accs:
        raise RuntimeError(f"{journal}: कोई Active अकाउंट नहीं")
    return accs


def load_all(book) -> list[Account]:
    """सभी जर्नल के अकाउंट (IJRPA, IJARP, PCR क्रम में)।"""
    out = []
    for j in config.JOURNALS:
        out.extend(load(book, j))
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
