"""Matter_Setup से matter — टेस्ट और बैच दोनों में यही एक फ़ंक्शन (कोई हार्डकोड matter नहीं)।
शीट का रंगीन (rich text) matter रंग/बोल्ड/साइज़/लिंक के साथ HTML में बदलकर लौटता है।"""
import config
from core import richtext, sheets, textutil

_cache: dict = {}
MODE: dict = {}                # journal -> "rich" (रंगीन) / "html" (शीट में असली HTML) / "plain" (सादा, चेतावनी के साथ)


def load(book, journal: str, month: str | None = None) -> tuple[str, str]:
    """(html, topic_hint)। {MONTH} बदलता है। रंगीन फ़ॉर्मेटिंग न पढ़ सके तो सादा टेक्स्ट-HTML (चेतावनी के साथ)।"""
    month = month or config.month_label()
    key = (journal, month)
    if key in _cache:
        return _cache[key]
    now_key = config.now_ist()[:7]
    rows = [r for r in sheets.records(book, config.TAB_MATTER)
            if str(r.get("Journal_Category", "")).strip().upper() == journal]
    if not rows:
        raise RuntimeError(f"{journal}: Matter_Setup में पंक्ति नहीं")

    def is_this_month(r):
        v = str(r.get("Issue_Month", "")).strip()
        return v.startswith(now_key) or v.lower() == month.lower()

    row = next((r for r in rows if is_this_month(r)), rows[0])
    raw = str(row.get("Paste_Draft_Matter_Here", ""))
    if not raw.strip() or raw.strip().startswith("[Paste"):
        raise RuntimeError(f"{journal}: matter अभी paste नहीं हुआ")

    if textutil.is_html(raw):                      # शीट में असली HTML पड़ा हो तो जस का तस
        html = raw.replace("{MONTH_UPPER}", month.upper()).replace("{MONTH}", month)
        MODE[journal] = "html"
    else:
        try:
            col = sheets.header_index(book, config.TAB_MATTER, "Paste_Draft_Matter_Here") + 1
            html = richtext.cell_html(book, config.TAB_MATTER, row["_row"], col, month)
            MODE[journal] = "rich"
        except Exception as e:
            print(f"[चेतावनी] {journal}: रंगीन matter नहीं पढ़ पाया ({e}) — सादा टेक्स्ट इस्तेमाल हो रहा है")
            html = textutil.to_html(raw.replace("{MONTH_UPPER}", month.upper()).replace("{MONTH}", month))
            MODE[journal] = "plain"
    _cache[key] = (html, str(row.get("Subject_Topic_Hint", "")))
    return _cache[key]
