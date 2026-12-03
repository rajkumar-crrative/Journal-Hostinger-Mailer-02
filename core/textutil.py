"""Hostinger Email Automation — एंट्री पॉइंट।
उपयोग:
  python main.py --verify                          # Email_Check (Genuine/Invalid) भरो
  python main.py --test-check                      # Test_Check: 8 अकाउंट से 8 मेल, 1 मिनट के अंतर पर
  python main.py --mode send --slot 14:00          # स्लॉट रन: 3 जर्नल एक साथ, ड्राफ़्ट बनाओ + भेजो
  python main.py --mode draft --slot 14:00         # सिर्फ़ ड्राफ़्ट बनाओ (भेजो नहीं)
  python main.py --mode send --slot 14:00 --auto   # टाइमर वाला रन (दोहराव/देरी से बचाव)
  python main.py --doctor [--slot 14:00]           # शीट+कोड का मिलान + Hostinger लॉगिन-जाँच (कुछ भेजता/लिखता नहीं)
  python main.py --bounce                          # सिर्फ़ बाउंस-सफ़ाई
  (किसी में भी --dry-run: कुछ नहीं बनता/भेजा जाता, शीट में कुछ नहीं लिखा जाता)
"""
import argparse
import hashlib
import imaplib
import itertools
import os
import re
import smtplib
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import config


def log(msg: str) -> None:
    print(f"[{config.now_ist()[11:]}] {msg}", flush=True)


def parse():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["send", "draft"], default=config.MODE)
    p.add_argument("--slot", choices=config.SLOTS)
    p.add_argument("--journal", choices=config.JOURNALS)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--verify", action="store_true")
    p.add_argument("--test-check", action="store_true")
    p.add_argument("--bounce", action="store_true", help="सिर्फ़ बाउंस-सफ़ाई")
    p.add_argument("--doctor", action="store_true", help="शीट और कोड का मिलान + Hostinger लॉगिन-जाँच")
    p.add_argument("--no-login", action="store_true", help="doctor में Hostinger लॉगिन-जाँच न करो")
    p.add_argument("--auto", action="store_true", help="टाइमर से चला रन: स्लॉट आज पहले चल चुका हो या 60 मिनट से ज़्यादा देर हो तो छोड़ दो")
    return p.parse_args()



# --------------------------------------------------------------------------- फ़ाइल-जाँच + doctor
# हर core फ़ाइल में कौन से नाम होने चाहिए, और उसकी पहली पंक्ति में कौन सा शब्द। गलत/पुरानी/कॉपी हुई फ़ाइल यहीं पकड़ी जाती है।
REQUIRED = {
    "sheets": ["open_book", "records", "pending_emails", "update_status", "ensure_status_columns", "status_cols",
               "slot_plan", "header_index", "col_letter", "active_rows"],
    "accounts": ["load", "load_all", "for_slot", "Rotator"],
    "subjects": ["load", "next_subject"],
    "matter": ["load"],
    "safety": ["subject_problems", "matter_problems", "matter_warnings", "body_problems", "chunk",
               "within_daily_cap", "pause"],
    "delivery": ["deliver", "Result"],
    "draft_imap": ["build_message", "save_draft", "create_draft", "finalize_sent"],
    "send_smtp": ["send", "SendError"],
    "emailcheck": ["verify_all", "verify_tab", "classify"],
    "richtext": ["cell_html", "rich_to_html"],
    "report": ["Report"],
    "bounce": ["run"],
    "textutil": ["to_html", "html_to_text", "is_html"],
}
MARKER = {"matter": "Matter_Setup", "subjects": "Safe_Subject_Bank", "accounts": "Hostinger", "sheets": "gspread",
          "safety": "सुरक्षा", "bounce": "बाउंस", "delivery": "डिलीवरी", "draft_imap": "IMAP"}


def file_hashes() -> dict:
    """main.py, config.py, core/*.py का छोटा hash (SHA1 के पहले 8 अक्षर)।"""
    base = os.path.dirname(os.path.abspath(__file__))
    rels = ["main.py", "config.py"]
    try:
        rels += sorted("core/" + f for f in os.listdir(os.path.join(base, "core")) if f.endswith(".py"))
    except OSError:
        pass
    out = {}
    for rel in rels:
        try:
            with open(os.path.join(base, rel), "rb") as fh:
                out[rel] = hashlib.sha1(fh.read()).hexdigest()[:8]
        except OSError:
            out[rel] = "—"
    return out


def manifest_problems(hashes: dict) -> list[str]:
    """manifest.txt (मेरी दी हुई फ़ाइलों के hash) से तुलना: बदली/पुरानी/गायब फ़ाइलें।"""
    base = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(base, "manifest.txt"), encoding="utf-8") as fh:
            want = dict(ln.split()[:2] for ln in fh if len(ln.split()) >= 2 and not ln.startswith("#"))
    except OSError:
        return ["manifest.txt repo में नहीं है — फ़ाइलों की सही-पुरानी जाँच नहीं हो पाएगी"]
    out = []
    for rel, h in want.items():
        got = hashes.get(rel)
        if got is None or got == "—":
            out.append(f"{rel} repo में नहीं मिली")
        elif got != h:
            out.append(f"{rel} मेरी दी हुई फ़ाइल से अलग है (पुरानी/बदली हुई) — मिली {got}, चाहिए {h}")
    return out


def tb_short(limit: int = 6) -> str:
    """चल रही गलती का छोटा traceback (आख़िरी पंक्तियाँ) — कारण की जगह पता चले।"""
    return " | ".join(l.strip() for l in traceback.format_exc().strip().splitlines()[-limit:])


def selfcheck_files() -> list[str]:
    """गलत/पुरानी/आपस में बदली हुई core फ़ाइलें ढूँढो। खाली सूची = सब ठीक।"""
    import importlib
    bad = []
    for mod, names in REQUIRED.items():
        try:
            m = importlib.import_module(f"core.{mod}")
        except Exception as e:
            bad.append(f"core/{mod}.py खुल नहीं रही: {e}")
            continue
        miss = [n for n in names if not hasattr(m, n)]
        if miss:
            bad.append(f"core/{mod}.py गलत/पुरानी फ़ाइल है — इसमें ये नहीं हैं: {', '.join(miss)}")
        mk = MARKER.get(mod)
        if mk and mk.lower() not in (m.__doc__ or "").lower():
            bad.append(f"core/{mod}.py की पहली पंक्ति '{mk}' वाली नहीं है — शायद किसी और फ़ाइल की कॉपी है")
    try:
        mt = importlib.import_module("core.matter")
        if hasattr(mt, "next_subject"):
            bad.append("core/matter.py में subjects.py का कोड है (next_subject मिला) — यही 'matter की जगह subject' जाने का कारण बन सकता है")
    except Exception:
        pass
    return bad


def _text_of(html: str) -> str:
    from core import textutil
    return re.sub(r"\s+", " ", textutil.html_to_text(html)).strip()


def _login_check(acc) -> str:
    """Hostinger IMAP + SMTP लॉगिन (कोई मेल नहीं भेजता)। '' = ठीक, वरना कारण।"""
    bad = []
    try:
        im = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT, timeout=30)
        im.login(acc.email, acc.password)
        im.logout()
    except Exception as e:
        bad.append(f"IMAP लॉगिन विफल ({type(e).__name__}: {str(e)[:60]})")
    try:
        sm = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=30)
        sm.login(acc.email, acc.password)
        sm.quit()
    except Exception as e:
        bad.append(f"SMTP लॉगिन विफल ({type(e).__name__}: {str(e)[:60]})")
    return "; ".join(bad)


def run_doctor(book, slot: str | None = None, login: bool = True) -> int:
    """शीट और कोड का मिलान: टैब, कॉलम, अकाउंट, secrets, subject, matter, ईमेल-गिनती। कुछ भेजता/लिखता नहीं।
    लौटाता है: गंभीर गलतियों की संख्या (0 = सब ठीक)।"""
    from core import accounts, matter, safety, sheets, subjects
    errs, warns = [], []

    def ok(m): log(f"  ✓ {m}")
    def bad(m): errs.append(m); log(f"  ✗ {m}")
    def warn(m): warns.append(m); log(f"  ⚠ {m}")

    log(f"=== DOCTOR — सिस्टम संस्करण {config.VERSION} ===")
    hashes = file_hashes()
    log("  फ़ाइलें (hash): " + " | ".join(f"{k.replace('core/', '')}:{v}" for k, v in hashes.items()))
    for p in manifest_problems(hashes):
        warn(p)
    # 1) टैब और कॉलम
    hard = {config.TAB_ARP_RPA: ["Email"], config.TAB_PCR: ["Email"],
            config.TAB_ACCOUNTS: ["Journal_Category", "Hostinger_Email_ID", "Active"],
            config.TAB_MATTER: ["Journal_Category", "Paste_Draft_Matter_Here"],
            config.TAB_SUBJECTS: [f"{j}_{x}" for j in config.JOURNALS for x in ("Subject_Template", "Active")],
            config.TAB_SLOTS: ["Slot_Time", "Active"],
            config.TAB_TEST: ["To_Email", "Test_Option"]}
    auto = {config.TAB_ARP_RPA: list(sheets.STATUS_COLS) + [config.COL_EMAIL_CHECK],
            config.TAB_PCR: list(sheets.STATUS_COLS) + [config.COL_EMAIL_CHECK],
            config.TAB_TEST: ["Status", "Sent_At", config.COL_EMAIL_CHECK]}
    for tab, cols in hard.items():
        try:
            head = [h.strip() for h in book.worksheet(tab).row_values(1)]
        except Exception:
            bad(f"टैब '{tab}' शीट में नहीं मिला")
            continue
        miss = [c for c in cols if c not in head]
        if miss:
            bad(f"टैब '{tab}': कॉलम नहीं मिले {miss}")
        else:
            soft = [c for c in auto.get(tab, []) if c not in head]
            ok(f"टैब '{tab}' ठीक" + (f" (ये कॉलम पहली बार चलने पर अपने-आप जुड़ेंगे: {soft})" if soft else ""))
    try:
        book.worksheet(config.TAB_BOUNCE)
        ok(f"टैब '{config.TAB_BOUNCE}' मौजूद")
    except Exception:
        warn(f"टैब '{config.TAB_BOUNCE}' नहीं है — बाउंस सिर्फ़ Status में लिखे जाएँगे")

    # 2) अकाउंट + secrets (स्लॉट-तालिका के 8 अकाउंट)
    try:
        rows = sheets.active_rows(book, config.TAB_ACCOUNTS)
        for j in config.JOURNALS:
            names = sorted({config.SLOT_ACCOUNTS[sl][j] for sl in config.SLOTS})
            for n in names:
                hit = [r for r in rows if str(r.get("Journal_Category", "")).strip().upper() == j
                       and str(r.get("Hostinger_Email_ID", "")).split("@")[0].strip().lower() == n]
                key = f"PASS_{j}_{n.upper()}"
                if not hit:
                    bad(f"{j}: अकाउंट '{n}@…' Hostinger_Accounts में Active नहीं है")
                elif not os.getenv(key):
                    bad(f"{j}: {n}@… का पासवर्ड GitHub Secret '{key}' में नहीं है")
                else:
                    ok(f"{j}: {hit[0]['Hostinger_Email_ID'].strip()} — शीट + secret दोनों ठीक")
    except Exception as e:
        bad(f"अकाउंट जाँच विफल: {e}")

    # 2b) Hostinger लॉगिन (असली पासवर्ड सही है या नहीं) — स्लॉट दिया हो तो सिर्फ़ उसके अकाउंट, वरना सभी 8
    if login:
        from concurrent.futures import ThreadPoolExecutor as _TP
        accs = []
        for j in config.JOURNALS:
            try:
                accs += ([accounts.for_slot(book, j, slot)[0]] if slot else accounts.load(book, j))
            except Exception:
                pass                                       # secret/अकाउंट की गलती ऊपर ✗ में आ चुकी
        if accs:
            with _TP(max_workers=len(accs)) as ex:
                results = list(ex.map(_login_check, accs))
            for acc, res in zip(accs, results):
                (bad if res else ok)(f"{acc.journal}: {acc.email} Hostinger लॉगिन " + (res if res else "ठीक (IMAP + SMTP)"))

    # 3) subject + matter (बॉडी में matter ही जाए, subject नहीं)
    month = config.month_label()
    for j in config.JOURNALS:
        try:
            subj = subjects.load(book, j, month)
            ok(f"{j}: {len(subj)} सुरक्षित subject, पहला = {subj[0][:60]!r}")
        except Exception as e:
            bad(f"{j}: subject — {e}")
            subj = []
        try:
            html, hint = matter.load(book, j, month)
            text = _text_of(html)
            probs = safety.matter_problems(html, j) + safety.body_problems(html, subj)
            mode = matter.MODE.get(j, "?")
            if probs:
                bad(f"{j}: matter — {probs}")
            else:
                ok(f"{j}: matter {len(text)} अक्षर ({ {'rich': 'रंगीन', 'html': 'HTML', 'plain': 'सादा'}.get(mode, mode) }) | शुरुआत: {text[:60]!r}")
            if mode == "plain":
                warn(f"{j}: रंगीन matter नहीं पढ़ पाया — सादा टेक्स्ट जाएगा (Sheets API/अनुमति देखो)")
            for w in safety.matter_warnings(html):
                warn(f"{j}: matter चेतावनी — {w}")
        except Exception as e:
            bad(f"{j}: matter — {e}")

    # 4) भेजने लायक ईमेल (Genuine + Pending) और Test_Check
    try:
        for tab, need, label in ((config.TAB_ARP_RPA, 2 * config.DRAFTS_PER_SLOT * config.EMAILS_PER_DRAFT, "IJRPA+IJARP"),
                                 (config.TAB_PCR, config.DRAFTS_PER_SLOT * config.EMAILS_PER_DRAFT, "PCR")):
            recs = sheets.records(book, tab)
            n = sum(1 for r in recs if str(r.get("Email", "")).strip()
                    and str(r.get("Status", "")).strip().lower() in ("", "pending")
                    and str(r.get(config.COL_EMAIL_CHECK, "")).strip().lower() == "genuine")
            stuck = sum(1 for r in recs if str(r.get("Status", "")).strip().lower() == "sending")
            (ok if n >= need else warn)(f"{tab}: Genuine+Pending = {n} (एक स्लॉट को {need} चाहिए — {label})")
            if stuck:
                warn(f"{tab}: {stuck} पंक्तियाँ 'Sending' में अटकी हैं — Sent फ़ोल्डर देखकर Status ठीक करो")
        t = [r for r in sheets.records(book, config.TAB_TEST)
             if str(r.get("To_Email", "")).strip() and str(r.get("Test_Option", "")).strip().lower() != "no"
             and str(r.get(config.COL_EMAIL_CHECK, "")).strip().lower() != "invalid"]
        (ok if t else bad)(f"Test_Check: {len(t)} ईमेल टेस्ट के लिए तैयार")
    except Exception as e:
        bad(f"ईमेल-गिनती जाँच विफल: {e}")

    # 5) स्लॉट-समय शीट में
    try:
        have = {sheets._norm_slot(r.get("Slot_Time", "")) for r in sheets.records(book, config.TAB_SLOTS)}
        miss = [x for x in config.SLOTS if x not in have]
        (warn if miss else ok)(f"Time_Slots_Schedule: " + (f"{miss} शीट में नहीं हैं — डिफ़ॉल्ट {config.DRAFTS_PER_SLOT}-{config.DRAFTS_PER_SLOT}-{config.DRAFTS_PER_SLOT} ड्राफ़्ट चलेंगे" if miss else "चारों स्लॉट मौजूद"))
    except Exception as e:
        warn(f"Time_Slots_Schedule पढ़ नहीं पाया: {e}")

    log(f"=== DOCTOR नतीजा: {len(errs)} गंभीर गलती, {len(warns)} चेतावनी ===")
    return len(errs)


# --------------------------------------------------------------------------- verify
def run_verify(book) -> None:
    from core import emailcheck
    for tab, c in emailcheck.verify_all(book).items():
        log(f"[Email_Check] {tab}: {c}")


# --------------------------------------------------------------------------- test
def run_test_check(book) -> None:
    """Test_Check: Test_Option != no वाली सभी ईमेल पर टेस्ट मेल — ईमेल सीधे TO में (BCC में नहीं)।
    8 अकाउंट में से हर एक एक मेल भेजता है (अपने जर्नल का matter + subject), हर मेल के बीच 1 मिनट।
    Status (Sent/Partial) और Sent_At सिर्फ़ रिकॉर्ड के लिए लिखे जाते हैं — दोबारा चलाने पर हर बार फिर भेजता है।
    कुछ भी न गया/कोई जर्नल छूटा तो रन लाल (fail) होगा, चुपचाप हरा नहीं।"""
    from core import accounts, delivery, emailcheck, matter, safety, sheets, subjects
    try:
        ws = book.worksheet(config.TAB_TEST)
    except Exception:
        sys.exit(f"'{config.TAB_TEST}' टैब शीट में नहीं मिला — टेस्ट नहीं हो सकता।")
    log("[Email_Check] Test_Check: " + str(emailcheck.verify_tab(
        book, config.TAB_TEST, set(), pharma_check=False, email_col="To_Email")))
    month = config.month_label()

    rows, recipients, seen = [], [], set()
    allrows = sheets.records(book, config.TAB_TEST)
    log(f"Test_Check: शीट में {len(allrows)} पंक्तियाँ पढ़ीं")
    for r in allrows:
        cell = str(r.get("To_Email", "")).strip()
        opt = str(r.get("Test_Option", "")).strip().lower()
        chk = str(r.get(config.COL_EMAIL_CHECK, "")).strip().lower()
        if not cell:
            continue
        if opt == "no":
            log(f"  पंक्ति {r['_row']}: Test_Option=no — छोड़ा"); continue
        if chk == "invalid":
            log(f"  पंक्ति {r['_row']}: {cell} Email_Check=Invalid — छोड़ा"); continue
        rows.append(r["_row"])
        for to in re.split(r"[,;\s]+", cell):            # एक सेल में कई ईमेल हों तो भी
            if to and to.lower() not in seen:
                seen.add(to.lower())
                recipients.append(to)
                log(f"  पंक्ति {r['_row']}: {to} ✓ TO में जुड़ी")
    recipients = recipients[: config.EMAILS_PER_DRAFT]
    if not recipients:
        sys.exit("Test_Check: भेजने के लिए कोई ईमेल नहीं — To_Email कॉलम और Test_Option देखो।")
    log(f"Test_Check: {len(recipients)} ईमेल एक साथ TO में, हर अकाउंट से 1 मेल।")

    accs = accounts.load_all(book)
    html_of, subj_of, skip = {}, {}, {}
    for j in config.JOURNALS:
        try:
            sl = subjects.load(book, j, month)
            html, _ = matter.load(book, j, month)
            if (bad := safety.matter_problems(html, j) + safety.body_problems(html, sl)):
                raise RuntimeError(f"matter अस्वीकृत: {bad}")
            html_of[j], subj_of[j] = html, sl
        except Exception as e:
            skip[j] = str(e)
            log(f"✗ {j}: {e} — इस जर्नल के अकाउंट से मेल छोड़े जाएँगे")
            log(f"    (तकनीकी: {tb_short()})")

    ok, tried, cyc = 0, 0, {}
    for acc in accs:
        if acc.journal in skip:
            continue
        if tried and not config.DRY_RUN:
            time.sleep(config.TEST_GAP)                      # हर मेल के बीच 1 मिनट
        tried += 1
        lst = subj_of[acc.journal]
        cyc.setdefault(acc.journal, itertools.cycle(lst))
        subject = next(cyc[acc.journal])
        text = _text_of(html_of[acc.journal])
        res = delivery.deliver(acc, recipients, subject, html_of[acc.journal], "send", to_recipients=True)   # test: ईमेल TO में
        flag = "OK  " if res.outcome == "done" else "FAIL"
        log(f"  {flag} {acc.journal} | {acc.email} | {len(recipients)} TO | विषय: {subject}")
        log(f"        बॉडी ({len(text)} अक्षर): {text[:70]!r} | नतीजा: {res.outcome} {res.note}")
        ok += res.outcome == "done"
    status = "Sent" if ok == len(accs) else "Partial"
    stamp = config.now_ist()
    ci, si = sheets.header_index(book, config.TAB_TEST, "Status"), sheets.header_index(book, config.TAB_TEST, "Sent_At")
    if not config.DRY_RUN:
        for col, val in ((ci, status), (si, stamp)):
            L = sheets.col_letter(col + 1)
            ws.batch_update([{"range": f"{L}{r}", "values": [[val]]} for r in rows])
    log(f"Test_Check: {ok}/{len(accs)} मेल गए → {len(rows)} पंक्तियों में Status={status} @ {stamp} IST")
    if ok != len(accs):
        sys.exit(f"Test_Check अधूरा: {ok}/{len(accs)} मेल गए"
                 + (f"; छूटे जर्नल: {', '.join(skip)}" if skip else "") + " — ऊपर का लॉग देखो।")


# --------------------------------------------------------------------------- slot run
def _apply(book, sheets, journal, rows, emails, res, mode, batch):
    """डिलीवरी के नतीजे के हिसाब से शीट का Status लिखो। लौटाता है (गए, विफल) की गिनती।"""
    good = config.ST_SENT if mode == "send" else config.ST_DRAFT
    now = config.now_ist()
    if res.outcome == "done":
        refused = {e.lower() for e in res.refused}
        bad_rows = [r for r, e in zip(rows, emails) if e.lower() in refused]
        ok_rows = [r for r in rows if r not in bad_rows]
        sheets.update_status(book, journal, ok_rows, good, batch, now)
        sheets.update_status(book, journal, bad_rows, config.ST_FAILED, batch, now)
        return len(ok_rows), len(bad_rows)
    if res.outcome == "revert":
        sheets.update_status(book, journal, rows, config.ST_PENDING, "", "")
        return 0, 0
    if res.outcome == "failed":
        sheets.update_status(book, journal, rows, config.ST_FAILED, batch, now)
        return 0, len(rows)
    sheets.update_status(book, journal, rows, config.ST_CHECK, batch, now)   # unknown
    return 0, len(rows)


def journal_worker(journal, groups, mode, slot, month, report, deadline, html, subj_list, accs,
                   book_factory, sheets, safety, delivery, accounts) -> None:
    """एक जर्नल के सारे ड्राफ़्ट एक-एक करके, 2-4 मिनट के अंतर पर। बाक़ी जर्नल साथ-साथ अपने थ्रेड में।"""
    cur_rows, cur_batch = [], ""
    try:
        book = book_factory()
        primary = 0                                         # accs में सिर्फ़ इस स्लॉट का तय अकाउंट है (config.SLOT_ACCOUNTS)
        rot = accounts.Rotator(accs, primary)
        log(f"  {journal}: स्लॉट {slot} का अकाउंट = {accs[primary].email} (सारे ड्राफ़्ट इसी से)")
        subj = itertools.cycle(subj_list)
        # रोज़ नया subject: दिन के हिसाब से शुरुआत (दिन×20 + स्लॉट×5), इसलिए आज के 20 subject कल दोहराते नहीं
        offset = (config.now_ist_dt().toordinal() * 20 + config.SLOTS.index(slot) * len(groups)) % len(subj_list)
        for _ in range(offset):
            next(subj)
        hhmm = slot.replace(":", "")
        for n, grp in enumerate(groups, start=1):
            if time.time() > deadline:
                report.note(f"{journal}: समय-सीमा पूरी — बाक़ी ड्राफ़्ट Pending रखे")
                return
            emails = [r["Email"].strip() for r in grp]
            rows = [r["_row"] for r in grp]
            batch = f"BATCH_{journal}_{hhmm}_{n:02d}"
            subject = next(subj)
            placed = False
            rot.i = primary                                  # हर ड्राफ़्ट उसी अकाउंट से; बंद हो तभी अगला
            for _ in range(len(accs)):                       # अकाउंट बंद हो तो अगले से वही ड्राफ़्ट
                acc = rot.next()
                if acc is None:
                    break
                if not safety.within_daily_cap(acc.sent, len(emails)):
                    acc.disabled, acc.note = True, "दैनिक सीमा"
                    continue
                cur_rows, cur_batch = rows, batch
                sheets.update_status(book, journal, rows, config.ST_SENDING, batch, config.now_ist())  # दावा
                res = delivery.deliver(acc, emails, subject, html, mode)
                ok_n, bad_n = _apply(book, sheets, journal, rows, emails, res, mode, batch)
                cur_rows = []
                t = min(max(0, config.TO_PER_DRAFT), len(emails))
                log(f"  {journal} {batch} | {acc.email} | {len(emails)} ईमेल (To {t} + Bcc {len(emails) - t}) | {res.outcome} "
                    f"(गए {ok_n}, विफल {bad_n}) {res.note}")
                if res.outcome == "done":
                    acc.sent += len(emails)
                    report.ok(journal, ok_n, draft=True)
                    if bad_n:
                        report.fail(journal, bad_n, f"{batch}: {bad_n} ईमेल सर्वर ने ठुकराईं")
                    if bad_n / max(len(emails), 1) > config.MAX_REFUSED_RATIO:     # सिर्फ़ चेतावनी: काम नहीं रुकता
                        report.note(f"{journal}: {batch} में {bad_n}/{len(emails)} ईमेल ठुकराईं (Failed मार्क — आगे नहीं भेजी जाएँगी)")
                    placed = True
                    break
                report.fail(journal, bad_n, f"{batch} [{acc.email}] {res.outcome}: {res.note}")
                if res.outcome == "revert" and res.disable_account:
                    acc.disabled, acc.note = True, res.note
                    log(f"  ⚠ {acc.email} इस रन के लिए बंद ({res.note[:80]})")
                    continue                                 # अगले अकाउंट से वही ड्राफ़्ट
                placed = True                                # अन्य नतीजे पर इस ड्राफ़्ट से आगे बढ़ो
                break
            if not placed:
                report.note(f"{journal}: स्लॉट का अकाउंट बंद/सीमा पार — जर्नल रोका, ईमेल Pending हैं")
                return
            if n < len(groups):
                safety.pause("batch")                        # अगले ड्राफ़्ट से पहले 2-4 मिनट
    except Exception as e:
        report.error(journal, f"{journal} थ्रेड एरर: {e}")
        log(f"  ✗ {journal}: थ्रेड टूटा — {tb_short()}")
        if cur_rows:                                          # चालू ड्राफ़्ट का नतीजा अनिश्चित: 'Check' (दोबारा न जाए)
            try:
                sheets.update_status(book, journal, cur_rows, config.ST_CHECK, cur_batch, config.now_ist())
                log(f"  ⚠ {journal}: {len(cur_rows)} ईमेल 'Check' में रखीं ({cur_batch})")
            except Exception:
                pass


def run_slot(book, a) -> None:
    from core import accounts, delivery, matter, report as rep, safety, sheets, subjects
    slot = a.slot or config.current_slot()
    month = config.month_label()
    report = rep.Report(a.mode, slot, month)
    if config.BOUNCE_CLEAN:                                  # खराब ईमेल पहले हटाओ, फिर नई चुनो
        try:
            from core import bounce
            bounce.run(book, log)
        except Exception as e:
            log(f"बाउंस-सफ़ाई त्रुटि (भेजना जारी): {e}")
    sheets.ensure_status_columns(book)                       # PCR_Emails में Status/Batch_ID/Sent_Time न हों तो जोड़ो
    if a.auto:                                               # टाइमर वाला रन: देरी/दोहराव से बचाव
        h, m = (int(x) for x in slot.split(":"))
        late = (config.now_ist_dt() - config.now_ist_dt().replace(hour=h, minute=m, second=0, microsecond=0)).total_seconds() / 60
        if late > 60:
            log(f"स्लॉट {slot} से {int(late)} मिनट देर हो चुकी — गलत समय पर मेल नहीं भेजूँगा, छोड़ा।")
            return
        if sheets.slot_already_ran(book, slot):
            log(f"स्लॉट {slot} आज पहले ही चल चुका है (शीट में आज के बैच मिले) — दोबारा नहीं चलाया।")
            return
        log(f"स्लॉट {slot} टाइमर से शुरू (देरी {max(0, int(late))} मिनट) — आज पहली बार, चलाता हूँ।")
    freed = sheets.release_stuck(book)
    if freed:
        log(f"⚠ {freed} पंक्तियाँ पिछले रन से 'Sending' में अटकी थीं → 'Check' कर दीं (Sent फ़ोल्डर देखकर Status तय करो)।")
    plan = sheets.slot_plan(book, slot)
    if not plan["active"]:
        log(f"स्लॉट {slot} Time_Slots_Schedule में Active नहीं — कुछ नहीं किया।")
        return

    used: set = set()                                        # एक ईमेल दो ड्राफ़्ट/जर्नल में नहीं
    jobs = []
    for j in ([a.journal] if a.journal else config.JOURNALS):
        n = plan["drafts"][j]
        pend = sheets.pending_emails(book, j, n * config.EMAILS_PER_DRAFT, used)
        groups = safety.chunk(pend)                          # सख़्ती से 50-50
        extra = len(pend) % config.EMAILS_PER_DRAFT
        if extra and not config.ALLOW_PARTIAL_DRAFT:
            report.note(f"{j}: {extra} ईमेल अधूरे समूह में — Pending रखे")
        if not groups:
            report.note(f"{j}: पूरे 50 Genuine Pending ईमेल नहीं मिले")
            continue
        try:
            sl = subjects.load(book, j, month)
            html, _ = matter.load(book, j, month)
            if (bad := safety.matter_problems(html, j) + safety.body_problems(html, sl)):
                raise RuntimeError(f"matter अस्वीकृत: {bad}")
            for w in safety.matter_warnings(html):
                report.note(f"{j} matter चेतावनी: {w}")
            text = _text_of(html)
            log(f"  {j}: बॉडी = matter ({len(text)} अक्षर) {text[:60]!r} | subject-नमूना = {sl[0][:60]!r}")
            jobs.append((j, groups, html, sl, accounts.for_slot(book, j, slot)))
        except Exception as e:
            report.error(j, str(e))
            log(f"  ✗ {j}: तैयारी में गलती — {tb_short()}")
    if not jobs:
        report.emit()
        if report.errors:
            sys.exit(1)
        return

    log(f"स्लॉट {slot} | मोड={a.mode} | जर्नल: " + ", ".join(f"{j}={len(g)} ड्राफ़्ट" for j, g, *_ in jobs))
    deadline = time.time() + config.MAX_RUN_MINUTES * 60
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:    # तीनों जर्नल एक साथ (अलग अकाउंट, अलग थ्रेड)
        futs = [ex.submit(journal_worker, j, g, a.mode, slot, month, report, deadline, h, sl, accs,
                          sheets.open_book, sheets, safety, delivery, accounts)
                for j, g, h, sl, accs in jobs]
        for f in futs:
            f.result()
    report.emit()
    if report.errors:
        sys.exit(1)


def main():
    a = parse()
    if a.dry_run:
        os.environ["DRY_RUN"] = "1"
        config.DRY_RUN = True
    log(f"Hostinger Mailer — संस्करण {config.VERSION}")
    hs = file_hashes()
    log("फ़ाइलें: " + " ".join(f"{k.replace('core/', '')}:{v}" for k, v in hs.items()))
    for p in manifest_problems(hs):
        log(f"[चेतावनी] {p}")
    problems = selfcheck_files()
    if problems:
        for p in problems:
            log(f"✗ {p}")
        sys.exit("फ़ाइलें गलत/पुरानी हैं — ऊपर की ✗ पंक्तियों वाली फ़ाइलें बदलो, फिर चलाओ।")
    from core import sheets
    book = sheets.open_book()
    if a.doctor:
        sys.exit(1 if run_doctor(book, a.slot, login=not a.no_login) else 0)
    elif a.verify:
        run_verify(book)
    elif a.test_check:
        run_test_check(book)
    elif a.bounce:
        from core import bounce
        bounce.run(book, log)
    else:
        run_slot(book, a)


if __name__ == "__main__":
    main()
