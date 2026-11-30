"""ईमेल सत्यापन: syntax, typo-डोमेन, role/छोटे नाम, duplicate, डोमेन MX/A जाँच, pharma-रूल।
Email_Check कॉलम में 'Genuine' या 'Invalid' लिखता है।"""
import re
import socket
from concurrent.futures import ThreadPoolExecutor

import config
from core import sheets

SYNTAX = re.compile(r"^[a-z0-9]([a-z0-9._%+-]*[a-z0-9])?@[a-z0-9.-]+\.[a-z]{2,}$", re.I)
TYPO_DOMAIN = re.compile(
    r"@(gamil\.com|gmial\.com|gmai\.com|gmail\.co|gmail\.con|yahooo\.com|yaho\.com|"
    r"hotmial\.com|hotmal\.com|gmail\.com[a-z0-9.]+)$", re.I)
WEIRD = re.compile(r"(\.@|@\.|\.\.|\s|[/:|%])")
ROLE = re.compile(r"^(admin|author|mail|test|check|noreply|no-reply)@", re.I)
SHORT_GMAIL = re.compile(r"^[a-z0-9]{1,3}@gmail\.com$", re.I)
BAD_PREFIX = re.compile(r"^(id-|email-|mail\.id-|gmail-)", re.I)
PHARMA_EMAIL = re.compile(r"(pharm|medic|clinic|drug|therap)", re.I)

try:
    import dns.resolver
    import dns.exception
    _HAVE_DNS = True
except ImportError:
    _HAVE_DNS = False

_domain_cache: dict[str, bool] = {}


def _domain_ok(domain: str) -> bool:
    """False सिर्फ़ तब जब डोमेन पक्का मौजूद नहीं (NXDOMAIN / कोई MX-A रिकॉर्ड नहीं)। अनिश्चित हो तो True।"""
    domain = domain.lower()
    if domain in _domain_cache:
        return _domain_cache[domain]
    ok = True
    if _HAVE_DNS:
        res = dns.resolver.Resolver()
        res.lifetime = 6
        try:
            try:
                res.resolve(domain, "MX")
            except dns.resolver.NoAnswer:
                res.resolve(domain, "A")
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            ok = False
        except Exception:  # timeout वग़ैरह — अनिश्चित, रोको मत
            ok = True
    else:
        try:
            socket.getaddrinfo(domain, None)
        except socket.gaierror as e:
            ok = e.errno not in (socket.EAI_NONAME,)
        except Exception:
            ok = True
    _domain_cache[domain] = ok
    return ok


def prefetch_domains(emails) -> None:
    domains = {e.split("@")[-1].lower() for e in emails if "@" in e}
    todo = [d for d in domains if d not in _domain_cache]
    if todo:
        with ThreadPoolExecutor(max_workers=20) as ex:
            list(ex.map(_domain_ok, todo))


def classify(email: str, seen: set, pharma_check: bool, use_mx: bool = True) -> str:
    """'' (खाली), 'Genuine' या 'Invalid'। seen में पहले आ चुके ईमेल = duplicate।"""
    e = (email or "").strip()
    if not e:
        return ""
    key = e.lower()
    dup = key in seen
    seen.add(key)
    if dup or not SYNTAX.match(e) or TYPO_DOMAIN.search(e) or WEIRD.search(e):
        return "Invalid"
    if ROLE.search(e) or SHORT_GMAIL.match(e) or BAD_PREFIX.search(e):
        return "Invalid"
    if pharma_check and PHARMA_EMAIL.search(e):
        return "Invalid"          # non-pharmacy टैब (IJRPA/IJARP) में pharmacy/medical ईमेल नहीं
    if use_mx and not _domain_ok(e.split("@")[-1]):
        return "Invalid"
    return "Genuine"


def verify_tab(book, tab: str, seen: set, pharma_check: bool, email_col: str = "Email",
               use_mx: bool = True) -> dict:
    """टैब का Email_Check कॉलम भरो। बदलाव हों तभी शीट में लिखता है। गिनती लौटाता है।"""
    ws = book.worksheet(tab)
    values = ws.get_all_values()
    if not values:
        return {}
    head = [h.strip() for h in values[0]]
    if email_col not in head:
        raise RuntimeError(f"{tab}: '{email_col}' कॉलम नहीं मिला")
    ei = head.index(email_col)
    if config.COL_EMAIL_CHECK in head:
        ci = head.index(config.COL_EMAIL_CHECK)
    else:
        ci = len(head)
        ws.update_cell(1, ci + 1, config.COL_EMAIL_CHECK)

    rows = values[1:]
    emails = [(r[ei] if ei < len(r) else "") for r in rows]
    if use_mx:
        prefetch_domains(emails)
    labels, changed = [], 0
    counts = {"Genuine": 0, "Invalid": 0}
    for r, em in zip(rows, emails):
        lab = classify(em, seen, pharma_check, use_mx)
        labels.append([lab])
        cur = r[ci] if ci < len(r) else ""
        if lab != cur:
            changed += 1
        if lab:
            counts[lab] += 1
    if changed and not config.DRY_RUN:
        col = sheets.col_letter(ci + 1)
        ws.batch_update([{"range": f"{col}2:{col}{len(rows) + 1}", "values": labels}],
                        value_input_option="RAW")
    counts["updated_rows"] = changed
    return counts


def verify_all(book) -> dict:
    """ARP_RPA (non-pharma) → PCR → Test_Check। duplicate की जाँच ARP_RPA+PCR में साझा।"""
    seen: set = set()
    out = {
        config.TAB_ARP_RPA: verify_tab(book, config.TAB_ARP_RPA, seen, pharma_check=True),
        config.TAB_PCR: verify_tab(book, config.TAB_PCR, seen, pharma_check=False),
    }
    try:
        out[config.TAB_TEST] = verify_tab(book, config.TAB_TEST, set(), pharma_check=False,
                                          email_col="To_Email")
    except Exception as e:
        out[config.TAB_TEST] = {"error": str(e)}
    return out
