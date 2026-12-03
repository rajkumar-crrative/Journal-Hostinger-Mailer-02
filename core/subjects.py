"""Safe_Subject_Bank से सब्जेक्ट: {MONTH} भरना, जाँच, रोटेशन।"""
import itertools

import config
from core import safety, sheets

_cycles: dict[str, itertools.cycle] = {}


def load(book, journal: str, month: str | None = None) -> list[str]:
    """Active + सुरक्षित सब्जेक्ट, {MONTH} भरे हुए। न मिलें तो गलती में साफ़ कारण।"""
    from collections import Counter
    month = month or config.month_label()
    recs = sheets.records(book, config.TAB_SUBJECTS)
    tcol, acol = f"{journal}_Subject_Template", f"{journal}_Active"      # चौड़ा ढाँचा: हर जर्नल के अपने कॉलम
    cols = {k for r in recs for k in r if k != "_row"}
    if tcol in cols:
        layout = "wide"
    elif {"Journal_Category", "Safe_Subject_Template"} <= cols:           # पुराना लंबा ढाँचा
        layout = "long"
    else:
        raise RuntimeError(f"{journal}: टैब '{config.TAB_SUBJECTS}' में कॉलम '{tcol}' (या Journal_Category + "
                           f"Safe_Subject_Template) नहीं मिला। मिले कॉलम: {sorted(cols) or 'टैब खाली है'}")
    out, total, off, reasons, example = [], 0, 0, Counter(), ""
    for r in recs:
        if layout == "wide":
            raw, act = r.get(tcol, ""), str(r.get(acol, "")).strip().lower()
        else:
            if str(r.get("Journal_Category", "")).strip().upper() != journal:
                continue
            raw, act = r.get("Safe_Subject_Template", ""), str(r.get("Active", "")).strip().lower()
        subj = str(raw).replace("{MONTH_UPPER}", month.upper()).replace("{MONTH}", month).strip()
        if not subj:
            continue
        total += 1
        if act not in ("", "yes"):                                        # खाली Active = चालू; No/बंद = छोड़ो
            off += 1
            continue
        probs = safety.subject_problems(subj, journal)
        if probs:
            reasons.update(probs)
            example = example or f"{subj[:50]!r} → {probs}"
            continue
        if subj not in out:
            out.append(subj)
    if not out:
        raise RuntimeError(f"{journal}: कोई सुरक्षित subject नहीं — कुल {total}, बंद(Active≠Yes) {off}, "
                           f"नकारे गए {sum(reasons.values())} {dict(reasons)}"
                           + (f"; उदाहरण: {example}" if example else ""))
    return out


def next_subject(book, journal: str, month: str | None = None) -> str:
    """हर ड्राफ़्ट पर अगला सब्जेक्ट (round-robin)।"""
    if journal not in _cycles:
        _cycles[journal] = itertools.cycle(load(book, journal, month))
    return next(_cycles[journal])
