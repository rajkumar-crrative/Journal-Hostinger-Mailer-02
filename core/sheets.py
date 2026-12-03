"""Google Sheets (gspread) रैपर: पढ़ना, Pending उठाना, Status बैच-अपडेट, स्लॉट-प्लान।"""
import json
import os
import re

import gspread
from google.oauth2.service_account import Credentials

import config

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def get_client():
    if config.CREDENTIALS_JSON:
        info = json.loads(config.CREDENTIALS_JSON)
        creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    elif os.path.exists(config.CREDENTIALS_FILE):
        creds = Credentials.from_service_account_file(config.CREDENTIALS_FILE, scopes=SCOPES)
    else:
        raise FileNotFoundError("credentials.json या GOOGLE_CREDENTIALS_JSON चाहिए")
    return gspread.authorize(creds)


def open_book(client=None):
    client = client or get_client()
    if config.SHEET_ID:
        return client.open_by_key(config.SHEET_ID)
    return client.open(config.SHEET_NAME)


def col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def records(book, tab: str) -> list[dict]:
    """टैब की पंक्तियाँ dict में ('_row' = असली पंक्ति संख्या)। खाली हेडर वाले कॉलम अनदेखे।"""
    values = book.worksheet(tab).get_all_values()
    if not values:
        return []
    head = [h.strip() for h in values[0]]
    out = []
    for i, row in enumerate(values[1:], start=2):
        if not any(str(c).strip() for c in row):
            continue
        d = {h: (row[j] if j < len(row) else "") for j, h in enumerate(head) if h}
        d["_row"] = i
        out.append(d)
    return out


def header_index(book, tab: str, name: str) -> int:
    """हेडर पंक्ति में कॉलम का 0-आधारित स्थान।"""
    head = [h.strip() for h in book.worksheet(tab).row_values(1)]
    if name not in head:
        raise RuntimeError(f"{tab}: '{name}' कॉलम नहीं मिला")
    return head.index(name)


def journal_of_batch(batch_id: str):
    """BATCH_IJARP_0900_01 → IJARP"""
    parts = str(batch_id).split("_")
    return parts[1].upper() if len(parts) > 1 and parts[1].upper() in config.JOURNALS else None


def pending_emails(book, journal: str, limit: int, exclude: set | None = None) -> list[dict]:
    """उस जर्नल के Pending + Email_Check=Genuine ईमेल (अधिकतम limit)।
    exclude: इस रन में पहले ही उठाए ईमेल (एक ईमेल दो जर्नल में नहीं जाएगा)।"""
    exclude = exclude if exclude is not None else set()
    tab = config.EMAIL_TAB_FOR[journal]
    out = []
    for r in records(book, tab):
        email = str(r.get("Email", "")).strip()
        # खाली Status भी Pending माना जाता है (शीट में नई पंक्तियों का Status खाली होता है)
        if not email or str(r.get("Status", "")).strip().lower() not in ("", "pending"):
            continue
        if str(r.get(config.COL_EMAIL_CHECK, "")).strip().lower() != "genuine":
            continue
        if email.lower() in exclude:
            continue
        if tab == config.TAB_ARP_RPA and journal_of_batch(r.get("Batch_ID", "")) not in (None, journal):
            continue
        out.append(r)
        exclude.add(email.lower())
        if len(out) >= limit:
            break
    return out


STATUS_COLS = ("Status", "Batch_ID", "Sent_Time")
_hdr_cache: dict = {}


def ensure_status_columns(book) -> None:
    """दोनों ईमेल-टैब में Status / Batch_ID / Sent_Time कॉलम न हों तो हेडर के नाम से जोड़ दो
    (जैसे PCR_Emails में सिर्फ़ Email + Email_Check हैं)। dry-run में कुछ नहीं लिखता।"""
    if config.DRY_RUN:
        return
    for tab in (config.TAB_ARP_RPA, config.TAB_PCR):
        ws = book.worksheet(tab)
        head = [h.strip() for h in ws.row_values(1)]
        missing = [n for n in STATUS_COLS if n not in head]
        if not missing:
            continue
        start = len(head) + 1
        need = start + len(missing) - 1
        if need > getattr(ws, "col_count", need):
            ws.add_cols(need - ws.col_count)
        ws.batch_update([{"range": f"{col_letter(start + i)}1", "values": [[n]]} for i, n in enumerate(missing)])
        _hdr_cache.pop(tab, None)


def status_cols(book, tab: str) -> dict:
    """Status/Batch_ID/Sent_Time के 0-आधारित स्थान — हेडर के नाम से (कॉलम की जगह बदले तब भी सही)।"""
    if tab not in _hdr_cache:
        head = [h.strip() for h in book.worksheet(tab).row_values(1)]
        miss = [n for n in STATUS_COLS if n not in head]
        if miss:
            raise RuntimeError(f"{tab}: कॉलम नहीं मिले {miss}")
        _hdr_cache[tab] = {n: head.index(n) for n in STATUS_COLS}
    return _hdr_cache[tab]


def update_status(book, journal: str, rows: list[int], status: str,
                  batch_id: str = "", sent_time: str = "") -> None:
    """Status/Batch_ID/Sent_Time — हेडर के नाम से सही कॉलम में, एक ही API कॉल में।"""
    if not rows:
        return
    if config.DRY_RUN:                      # dry-run में शीट में कुछ नहीं लिखा जाता
        return
    tab = config.EMAIL_TAB_FOR[journal]
    ws = book.worksheet(tab)
    c = status_cols(book, tab)
    L = {n: col_letter(c[n] + 1) for n in STATUS_COLS}
    together = c["Batch_ID"] == c["Status"] + 1 and c["Sent_Time"] == c["Batch_ID"] + 1
    data = []
    for r in rows:
        if together:
            data.append({"range": f"{L['Status']}{r}:{L['Sent_Time']}{r}", "values": [[status, batch_id, sent_time]]})
        else:
            for n, v in zip(STATUS_COLS, (status, batch_id, sent_time)):
                data.append({"range": f"{L[n]}{r}", "values": [[v]]})
    ws.batch_update(data, value_input_option="RAW")      # RAW: Sent_Time जैसा लिखा वैसा ही रहे (तारीख़ अपने-आप न बदले)


def release_stuck(book) -> int:
    """पिछला रन बीच में टूटा हो तो 'Sending' में अटकी पंक्तियाँ 'Check' कर दो (Pending नहीं — दोबारा मेल न जाए)।
    एक समय में एक ही रन चलता है (workflow concurrency), इसलिए रन की शुरुआत में हर 'Sending' पुरानी ही है।"""
    if config.DRY_RUN:
        return 0
    total = 0
    for tab in (config.TAB_ARP_RPA, config.TAB_PCR):
        rows = [r["_row"] for r in records(book, tab) if str(r.get("Status", "")).strip().lower() == "sending"]
        if rows:
            L = col_letter(status_cols(book, tab)["Status"] + 1)
            book.worksheet(tab).batch_update(
                [{"range": f"{L}{r}", "values": [[config.ST_CHECK]]} for r in rows], value_input_option="RAW")
            total += len(rows)
    return total


def slot_already_ran(book, slot: str) -> bool:
    """आज इसी स्लॉट का कोई बैच (BATCH_<जर्नल>_<HHMM>_..) लिखा जा चुका हो तो True — टाइमर दो बार चले तो दोहराव न हो।"""
    hhmm = slot.replace(":", "")
    today = config.now_ist_dt().strftime("%Y-%m-%d")
    for tab in (config.TAB_ARP_RPA, config.TAB_PCR):
        for r in records(book, tab):
            parts = str(r.get("Batch_ID", "")).strip().split("_")
            if len(parts) >= 3 and parts[0] == "BATCH" and parts[2] == hhmm \
                    and str(r.get("Sent_Time", "")).strip().startswith(today):
                return True
    return False


def active_rows(book, tab: str) -> list[dict]:
    return [r for r in records(book, tab) if str(r.get("Active", "")).strip().lower() == "yes"]


def _norm_slot(v) -> str:
    """'14:00', '14:00:00', '2:00 PM' — सब 'HH:MM' (24-घंटे) बन जाते हैं।"""
    s = str(v).strip()
    m = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?$", s)
    if m:
        h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3)
        if ap:
            h = h % 12 + (12 if ap.lower() == "pm" else 0)
        return f"{h:02d}:{mi:02d}"
    return s


def slot_plan(book, slot: str) -> dict:
    """Time_Slots_Schedule से: {'active': bool, 'drafts': {जर्नल: संख्या}}। पढ़ न सके तो डिफ़ॉल्ट।"""
    plan = {"active": True, "drafts": {j: config.DRAFTS_PER_SLOT for j in config.JOURNALS}}
    try:
        for r in records(book, config.TAB_SLOTS):
            if _norm_slot(r.get("Slot_Time", "")) != slot:
                continue
            plan["active"] = str(r.get("Active", "Yes")).strip().lower() == "yes"
            for j in config.JOURNALS:
                v = str(r.get(f"{j}_Drafts", "")).strip()
                if v:
                    plan["drafts"][j] = int(float(v))
            break
    except Exception:
        pass
    return plan
