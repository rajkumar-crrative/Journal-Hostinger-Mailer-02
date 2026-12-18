"""Hostinger Email Automation — एंट्री पॉइंट।
उपयोग:
  python main.py --verify                          # Email_Check (Genuine/Invalid) भरो
  python main.py --test-check                      # Test_Check: 8 अकाउंट से 8 मेल, 1 मिनट के अंतर पर
  python main.py --mode send --slot 06:00          # स्लॉट रन: 3 जर्नल एक साथ, ड्राफ़्ट बनाओ + भेजो
  python main.py --mode draft --slot 06:00         # सिर्फ़ ड्राफ़्ट बनाओ (भेजो नहीं)
  (किसी में भी --dry-run: कुछ नहीं बनता/भेजा जाता, शीट में कुछ नहीं लिखा जाता)
"""
import argparse
import itertools
import os
import time
from concurrent.futures import ThreadPoolExecutor

import config


def log(msg: str) -> None:
    print(f"[{config.now_ist()[11:]}] {msg}", flush=True)


def parse():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["send", "draft"], default=config.MODE)
    p.add_argument("--slot")
    p.add_argument("--journal", choices=config.JOURNALS)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--verify", action="store_true")
    p.add_argument("--test-check", action="store_true")
    p.add_argument("--bounce", action="store_true", help="सिर्फ़ बाउंस-सफ़ाई")
    return p.parse_args()


def body_peek(html: str) -> str:
    """लॉग के लिए बॉडी की झलक: कुल अक्षर + शुरुआत (ताकि दिखे कि matter गया, subject नहीं)।"""
    import re
    t = " ".join(re.sub(r"<[^>]+>", " ", html or "").split())
    return f"{len(t)} अक्षर | {t[:70]}…"


# --------------------------------------------------------------------------- verify
def run_verify(book) -> None:
    from core import emailcheck
    for tab, c in emailcheck.verify_all(book).items():
        log(f"[Email_Check] {tab}: {c}")


# --------------------------------------------------------------------------- test
def run_test_check(book) -> None:
    """Test_Check की सभी eligible ईमेल (Test_Option != no, Status != Sent, Genuine) एक साथ BCC में।
    8 अकाउंट में से हर एक एक मेल भेजता है (अपने जर्नल का matter + subject), हर मेल के बीच 1 मिनट।
    पूरा होने पर सभी पंक्तियों में Status=Sent और Sent_At (IST)।"""
    from core import accounts, delivery, emailcheck, matter, safety, sheets, subjects
    try:
        ws = book.worksheet(config.TAB_TEST)
    except Exception:
        log(f"'{config.TAB_TEST}' टैब नहीं मिला — टेस्ट छोड़ा।")
        return
    log(f"[Email_Check] Test_Check: " + str(emailcheck.verify_tab(
        book, config.TAB_TEST, set(), pharma_check=False, email_col="To_Email")))
    month = config.month_label()

    import re as _re
    rows, recipients, seen = [], [], set()
    allrows = sheets.records(book, config.TAB_TEST)
    log(f"Test_Check: शीट में {len(allrows)} पंक्तियाँ पढ़ीं")
    for r in allrows:
        cell = str(r.get("To_Email", "")).strip()
        opt = str(r.get("Test_Option", "")).strip().lower()
        st = str(r.get("Status", "")).strip().lower()
        chk = str(r.get(config.COL_EMAIL_CHECK, "")).strip().lower()
        if not cell:
            continue
        if st == "sent" and config.TEST_IGNORE_SENT:
            log(f"  पंक्ति {r['_row']}: पहले Sent था, पर हाथ का टेस्ट है — फिर भेजेंगे")
        if opt == "no":
            log(f"  पंक्ति {r['_row']}: Test_Option=no — छोड़ा"); continue
        if st == "sent" and not config.TEST_IGNORE_SENT:
            log(f"  पंक्ति {r['_row']}: पहले से Sent — छोड़ा"); continue
        if chk != "genuine":
            log(f"  पंक्ति {r['_row']}: {cell} Email_Check={chk or 'खाली'} — छोड़ा"); continue
        rows.append(r["_row"])
        for to in _re.split(r"[,;\s]+", cell):           # एक सेल में कई ईमेल हों तो भी
            if to and to.lower() not in seen:
                seen.add(to.lower())
                recipients.append(to)
                log(f"  पंक्ति {r['_row']}: {to} ✓ To में जुड़ी")
    recipients = recipients[: config.EMAILS_PER_DRAFT]
    if not recipients:
        log("Test_Check: भेजने के लिए कोई ईमेल नहीं।")
        return
    log(f"Test_Check: {len(recipients)} ईमेल एक ही मेल के To में, हर अकाउंट से 1 मेल।")

    accs = accounts.load_all(book)
    html_of, skip = {}, {}
    for j in config.JOURNALS:
        try:
            html = matter.load(book, j, month)[0]
            if (bad := safety.matter_problems(html, j)):
                raise RuntimeError(f"matter अस्वीकृत: {bad}")
            html_of[j] = html
        except Exception as e:
            skip[j] = str(e)
            log(f"{j}: {e} — इस जर्नल के अकाउंट से मेल छोड़े जाएँगे")

    ok, tried = 0, 0
    for acc in accs:
        if acc.journal in skip:
            continue
        if tried:
            time.sleep(config.TEST_GAP)                      # हर मेल के बीच 1 मिनट
        tried += 1
        subject = subjects.next_subject(book, acc.journal, month)
        res = delivery.deliver(acc, recipients, subject, html_of[acc.journal], "send", recipients_in_to=True)   # टेस्ट: आपकी ईमेल To में
        flag = "OK  " if res.outcome == "done" else "FAIL"
        log(f"  {flag} {acc.journal} | {acc.email} | {len(recipients)} ईमेल To में | {subject} | {res.outcome} {res.note}\n      बॉडी: {body_peek(html_of[acc.journal])}")
        ok += res.outcome == "done"
    status = "Sent" if ok == len(accs) else "Partial"
    stamp = config.now_ist()
    ci, si = sheets.header_index(book, config.TAB_TEST, "Status"), sheets.header_index(book, config.TAB_TEST, "Sent_At")
    if not config.DRY_RUN:
        for col, val in ((ci, status), (si, stamp)):
            L = sheets.col_letter(col + 1)
            ws.batch_update([{"range": f"{L}{r}", "values": [[val]]} for r in rows])
    log(f"Test_Check: {ok}/{len(accs)} मेल गए → {len(rows)} पंक्तियों में Status={status} @ {stamp} IST")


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
                   book_factory, sheets, safety, delivery, accounts, slot_idx=None) -> None:
    """एक जर्नल के सारे ड्राफ़्ट एक-एक करके, 2-4 मिनट के अंतर पर। बाक़ी जर्नल साथ-साथ अपने थ्रेड में।"""
    try:
        book = book_factory()
        if slot_idx is None:
            slot_idx = config.SLOTS.index(slot) if slot in config.SLOTS else 0
        wrong = [x.email for x in accs if not x.email.lower().endswith("@" + config.JOURNAL_DOMAIN.get(journal, "?"))]
        if wrong:                                            # गलत जर्नल की ID लगी हो तो उस जर्नल से कुछ नहीं जाएगा
            log(f"[गलती] {journal}: Hostinger_Accounts में ये ID इस जर्नल की नहीं हैं: {', '.join(wrong)} — {journal} रोका")
            report.fail(journal, 0, f"{journal}: गलत ID {', '.join(wrong)} (Hostinger_Accounts जाँचो)")
            return
        primary = config.primary_account(journal, slot, slot_idx, accs)
        if primary is None:                                  # तय ID Active सूची में नहीं → दूसरी ID नहीं लगाएँगे
            want = config.SLOT_ACCOUNTS.get(slot, {}).get(journal)
            log(f"[गलती] {journal}: स्लॉट {slot} की तय ID '{want}@{config.JOURNAL_DOMAIN[journal]}' Hostinger_Accounts में Active नहीं — {journal} रोका")
            report.fail(journal, 0, f"{journal}: तय ID {want}@{config.JOURNAL_DOMAIN[journal]} Active नहीं")
            return
        if not config.ALLOW_ACCOUNT_FALLBACK:                # सिर्फ़ तय ID; बंद/थ्रॉटल हो तो दूसरे स्लॉट की ID नहीं, जर्नल रुकेगा
            accs, primary = [accs[primary]], 0
        rot = accounts.Rotator(accs, primary)
        log(f"  {journal}: स्लॉट {slot} का अकाउंट = {accs[primary].email} (सारे ड्राफ़्ट इसी से)")
        subj = itertools.cycle(subj_list)
        # रोज़ नया subject: दिन के हिसाब से शुरुआत (दिन×20 + स्लॉट×5), इसलिए आज के 20 subject कल दोहराते नहीं
        offset = (config.now_ist_dt().toordinal() * 20 + slot_idx * len(groups)) % len(subj_list)
        for _ in range(offset):
            next(subj)
        hhmm = slot.replace(":", "")
        from_ids = config.from_ids(accs[primary].email)      # इस लॉगिन की From IDs (मुख्य + alias)
        from_start = (config.now_ist_dt().toordinal() + slot_idx) % len(from_ids)   # रोज़/स्लॉट के साथ शुरुआत खिसकती है
        log(f"  {journal}: From IDs ({len(from_ids)}): {', '.join(from_ids)}")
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
                try:
                    sheets.update_status(book, journal, rows, config.ST_SENDING, batch, config.now_ist())  # दावा
                    sender = from_ids[(from_start + n - 1) % len(from_ids)] if acc.email.lower() == accs[primary].email.lower() else acc.email
                    res = delivery.deliver(acc, emails, subject, html, mode, from_addr=sender)
                except Exception as e:                       # भेजने से पहले की अनजानी गलती → ईमेल "Sending" में अटकें नहीं
                    try:
                        sheets.update_status(book, journal, rows, config.ST_PENDING, "", "")
                    except Exception:
                        pass
                    log(f"[गलती] {journal} {batch}: डिलीवरी से पहले अनजानी गलती — {len(rows)} ईमेल Pending में लौटाईं, {journal} रोका: {str(e)[:120]}")
                    report.fail(journal, 0, f"{journal} {batch}: अनजानी गलती — {str(e)[:120]}")
                    return
                ok_n, bad_n = _apply(book, sheets, journal, rows, emails, res, mode, batch)
                log(f"  {journal} {batch} | लॉगिन {acc.email} | From {res.sender or sender} | {len(emails)} ईमेल (To {min(len(emails), config.TO_COUNT)} + Bcc {max(0, len(emails) - config.TO_COUNT)}) | {res.outcome} "
                    f"(गए {ok_n}, विफल {bad_n}) {res.note}\n      विषय: {subject}\n      बॉडी: {body_peek(html)}")
                if res.outcome == "done":
                    report.use_id(journal, acc.email)
                    report.use_from(journal, acc.email, res.sender or sender, len(emails))
                    if (res.sender or sender).lower() != sender.lower():
                        report.note(f"{journal}: {batch} — From alias {sender} सर्वर ने ठुकराई, मुख्य ID {res.sender} से गया")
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
            if acc is None and not placed:
                report.note(f"{journal}: सारे अकाउंट बंद — जर्नल रोका, ईमेल Pending हैं")
                return
            if n < len(groups):
                safety.pause("batch")                        # अगले ड्राफ़्ट से पहले 2-4 मिनट
    except Exception as e:
        report.fail(journal, 0, f"{journal} थ्रेड एरर: {e}")


def run_slot(book, a) -> None:
    from core import accounts, delivery, matter, report as rep, safety, sheets, subjects
    sheet_slots = list(config.SLOTS)                         # स्लॉट-समय सीधे कोड/Variable से — शीट के समय पर निर्भर नहीं
    slot = (a.slot or "").strip()
    if slot and ":" in slot:                                 # "8:00" → "08:00"
        h, m = slot.split(":", 1)
        slot = f"{int(h):02d}:{int(m):02d}"
    if slot and slot in sheet_slots:                         # ठीक स्लॉट-समय दिया (जैसे cron से 14:00) → वही स्लॉट
        slot_idx = sheet_slots.index(slot)
    else:                                                    # खाली या स्लॉट-समय से अलग (देर/मैनुअल रन) → 2 घंटे की विंडो से सक्रिय स्लॉट
        ref = slot or None
        slot_idx, elapsed, inside = config.slot_for_time(sheet_slots, ref)
        shown = ref or config.now_ist_dt().strftime("%H:%M")
        slot = sheet_slots[slot_idx]
        log(f"रन-समय {shown} → सक्रिय स्लॉट {slot} (क्रम {slot_idx + 1}); शुरू हुए {elapsed // 60} घं {elapsed % 60} मि, "
            + ("2 घंटे की विंडो के अंदर" if inside else "विंडो के बाहर — सबसे ताज़ा शुरू हुआ स्लॉट लिया"))
    month = config.month_label()
    report = rep.Report(a.mode, slot, month)
    if config.BOUNCE_CLEAN:                                  # खराब ईमेल पहले हटाओ, फिर नई चुनो
        try:                                                 # कोई भी गड़बड़ हो (फ़ाइल न मिले तब भी) तो मुख्य काम नहीं रुकता
            from core import bounce
            bounce.run(book, log)
        except Exception as e:
            log(f"बाउंस-सफ़ाई छोड़ी (काम जारी): {str(e)[:100]}")
    plan = sheets.slot_plan(book, slot, slot_idx)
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
            html = matter.load(book, j, month)[0]
            if (bad := safety.matter_problems(html, j)):
                raise RuntimeError(f"matter अस्वीकृत: {bad}")
            if (bp := delivery.body_problem("", html)):
                raise RuntimeError(f"{j} matter खराब: {bp} (Matter_Setup जाँचो)")
            for w in safety.matter_warnings(html):
                report.note(f"{j} matter चेतावनी: {w}")
            jobs.append((j, groups, html, subjects.load(book, j, month), accounts.load(book, j)))
        except Exception as e:
            import traceback
            log(f"[गलती] {j} की तैयारी: {traceback.format_exc()[-600:]}")      # पूरी जगह लॉग में दिखे
            report.fail(j, 0, str(e))
    if not jobs:
        report.emit()
        return

    log(f"स्लॉट {slot} | मोड={a.mode} | जर्नल: " + ", ".join(f"{j}={len(g)} ड्राफ़्ट" for j, g, *_ in jobs))
    log(f"इस स्लॉट ({slot}) में किस जर्नल का मेल किस ID से जाएगा:")
    for j, g, h, sl, accs in jobs:
        pi = config.primary_account(j, slot, slot_idx, accs)
        log(f"   {j:6} → {accs[pi].email if pi is not None else '⚠ तय ID Active नहीं'}   ({len(g)} ड्राफ़्ट × 50)"
            + (f"   From IDs: {', '.join(config.from_ids(accs[pi].email))}" if pi is not None else ""))
    deadline = time.time() + config.MAX_RUN_MINUTES * 60
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:    # तीनों जर्नल एक साथ (अलग अकाउंट, अलग थ्रेड)
        futs = [ex.submit(journal_worker, j, g, a.mode, slot, month, report, deadline, h, sl, accs,
                          sheets.open_book, sheets, safety, delivery, accounts, slot_idx)
                for j, g, h, sl, accs in jobs]
        for f in futs:
            f.result()
    report.emit()


def _version_check():
    """हर रन की शुरुआत में वर्ज़न + ज़रूरी फ़ाइलों की मौजूदगी — पुरानी/गायब फ़ाइल तुरंत दिखे।"""
    import hashlib
    base = os.path.dirname(os.path.abspath(__file__))
    need = ["config.py", "core/sheets.py", "core/subjects.py", "core/safety.py", "core/delivery.py", "core/draft_imap.py",
            "core/send_smtp.py", "core/bounce.py", "core/matter.py", "core/richtext.py"]
    parts, missing = [], []
    for f in need:
        fp = os.path.join(base, f)
        if os.path.exists(fp):
            parts.append(f"{f.split('/')[-1]}:{hashlib.md5(open(fp,'rb').read()).hexdigest()[:5]}")
        else:
            missing.append(f)
    log(f"वर्ज़न {getattr(config, 'VERSION', 'पुराना config')} | " + " ".join(parts))
    if missing:
        log(f"[गलती] ये फ़ाइलें repo में नहीं मिलीं: {', '.join(missing)}")
    import glob, re as _re                                # दूसरे/पुराने सिस्टम की फ़ाइल मिल गई हो तो भेजने से पहले ही रोको
    miss = {}
    for fp in [os.path.join(base, "main.py")] + sorted(glob.glob(os.path.join(base, "core", "*.py"))):
        try:
            src = open(fp, encoding="utf-8").read()
        except Exception:
            continue
        for name in sorted(set(_re.findall(r"\bconfig\.([A-Z][A-Z0-9_]+)\b", src))):
            if not hasattr(config, name):
                miss.setdefault(os.path.basename(fp), []).append(name)
    if miss:
        for fn, names in miss.items():
            log(f"[गलती] {fn} को config.{', config.'.join(names)} चाहिए, पर config.py में नहीं है — यह फ़ाइल किसी और/पुराने सिस्टम की है।")
        log("[रोका] फ़ाइलें आपस में मेल नहीं खातीं — कुछ नहीं भेजा। सारी फ़ाइलें एक ही सही सेट से डालो।")
        raise SystemExit(1)
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and os.environ.get("AUTO_RUN") != "1":
        log("[रोका] यह GitHub schedule से अपने-आप शुरू हुआ रन है और AUTO_RUN=1 नहीं — कुछ नहीं भेजा।")
        raise SystemExit(0)


def main():
    a = parse()
    if a.dry_run:
        os.environ["DRY_RUN"] = "1"
        config.DRY_RUN = True
    from core import sheets
    _version_check()
    book = sheets.open_book()
    if a.verify:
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
