"""Safe_Subject_Bank से सब्जेक्ट: {MONTH} भरना, जाँच, रोटेशन।"""
import itertools
import re

import config
from core import safety, sheets

_cycles: dict[str, itertools.cycle] = {}


def _fill(t: str, month: str) -> str:
    t = re.sub(r"[\r\n\t]+", " ", str(t or ""))                 # नई-लाइन/टैब से मेल-हेडर टूटता है
    return t.replace("{MONTH_UPPER}", month.upper()).replace("{MONTH}", month).strip()


def _templates(book, journal: str) -> list[str]:
    """शीट से इस जर्नल के सब्जेक्ट। दो लेआउट चलते हैं:
      लंबा: Journal_Category | Safe_Subject_Template | Active
      चौड़ा: IJRPA_Subject_Template | IJRPA_Active | IJARP_Subject_Template | ... (हर जर्नल के अलग कॉलम)
    Active खाली हो तो चालू माना जाता है; सिर्फ़ 'No' लिखा हो तो बंद।"""
    rows = sheets.records(book, config.TAB_SUBJECTS)
    out = []
    for r in rows:
        off = str(r.get("Active", r.get(f"{journal}_Active", "yes"))).strip().lower() == "no"
        if f"{journal}_Subject_Template" in r:                     # चौड़ा
            t = r.get(f"{journal}_Subject_Template", "")
            off = str(r.get(f"{journal}_Active", "")).strip().lower() == "no"
        elif str(r.get("Journal_Category", "")).strip().upper() == journal:   # लंबा
            t = r.get("Safe_Subject_Template", "")
            off = str(r.get("Active", "")).strip().lower() == "no"
        else:
            continue
        if str(t).strip() and not off:
            out.append(str(t))
    return out


def load(book, journal: str, month: str | None = None) -> list[str]:
    """Active + सुरक्षित सब्जेक्ट, महीना भरे हुए।"""
    month = month or config.month_label()
    out, rejected = [], {}
    tmpl = _templates(book, journal)
    for t in tmpl:
        subj = _fill(t, month)
        bad = safety.subject_problems(subj, journal) if subj else ["खाली"]
        if bad:
            for b in bad:
                rejected[b] = rejected.get(b, 0) + 1
            continue
        out.append(subj)
    if not out:
        if not tmpl:
            tabs = ", ".join(w.title for w in book.worksheets())
            raise RuntimeError(f"{journal}: {config.TAB_SUBJECTS} में इस जर्नल का कोई चालू सब्जेक्ट ही नहीं मिला "
                               f"(Journal_Category में '{journal}' या {journal}_Subject_Template कॉलम चाहिए; Active=No तो बंद)। टैब: {tabs}")
        raise RuntimeError(f"{journal}: {len(tmpl)} सब्जेक्ट मिले पर सब नियम से रद्द — कारण: {rejected}")
    if rejected:
        print(f"[सब्जेक्ट] {journal}: {len(out)} ठीक, रद्द {sum(rejected.values())} {rejected}")
    return out


def next_subject(book, journal: str, month: str | None = None) -> str:
    """हर ड्राफ़्ट पर अगला सब्जेक्ट (round-robin)।"""
    if journal not in _cycles:
        _cycles[journal] = itertools.cycle(load(book, journal, month))
    return next(_cycles[journal])
