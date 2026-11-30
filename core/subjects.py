"""Safe_Subject_Bank से सब्जेक्ट: {MONTH} भरना, जाँच, रोटेशन।"""
import itertools

import config
from core import safety, sheets

_cycles: dict[str, itertools.cycle] = {}


def load(book, journal: str, month: str | None = None) -> list[str]:
    """Active + सुरक्षित सब्जेक्ट, {MONTH} भरे हुए।"""
    month = month or config.month_label()
    out = []
    for r in sheets.active_rows(book, config.TAB_SUBJECTS):
        if str(r.get("Journal_Category", "")).strip().upper() != journal:
            continue
        subj = str(r.get("Safe_Subject_Template", "")).replace("{MONTH_UPPER}", month.upper()).replace("{MONTH}", month).strip()
        if subj and not safety.subject_problems(subj, journal):
            out.append(subj)
    if not out:
        raise RuntimeError(f"{journal}: कोई सुरक्षित सब्जेक्ट नहीं मिला")
    return out


def next_subject(book, journal: str, month: str | None = None) -> str:
    """हर ड्राफ़्ट पर अगला सब्जेक्ट (round-robin)।"""
    if journal not in _cycles:
        _cycles[journal] = itertools.cycle(load(book, journal, month))
    return next(_cycles[journal])
