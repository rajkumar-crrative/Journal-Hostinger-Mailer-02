"""matter को HTML/टेक्स्ट में बदलने के सहायक। असली HTML हो तो जस का तस रहता है।"""
import html
import re
from html.parser import HTMLParser

_TAG = re.compile(r"<\s*(html|body|div|p|br|table|span|a|b|i|u|strong|em|font|h[1-6]|ul|ol|li|img|style)\b", re.I)
_URL = re.compile(r"(https?://[^\s<>\"']+)")


def is_html(text: str) -> bool:
    return bool(_TAG.search(text or ""))


def _link(m):
    u, tail = m.group(1), ""
    while u and u[-1] in ".,;:!?)":
        tail, u = u[-1] + tail, u[:-1]
    return f'<a href="{u}">{u}</a>{tail}'


def to_html(text: str) -> str:
    """रंगीन HTML हो तो वैसा ही; सादा टेक्स्ट हो तो लाइन-ब्रेक और लिंक के साथ HTML।"""
    if is_html(text):
        return text
    esc = html.escape(text.replace("\r\n", "\n").strip("\n"))
    esc = _URL.sub(_link, esc)
    body = esc.replace("\n", "<br>\n")
    return ('<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;'
            f'line-height:1.6;color:#222;">{body}</div>')


class _T(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip, self.href, self.link_text = [], 0, None, ""

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.skip += 1
        elif tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
            self.out.append("\n")
        elif tag == "a":
            self.href, self.link_text = dict(attrs).get("href"), ""

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("p", "div", "li", "tr"):
            self.out.append("\n")
        elif tag == "a" and self.href:
            if self.link_text.strip() != self.href.strip():
                self.out.append(f" ({self.href})")
            self.href = None

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)
            if self.href:
                self.link_text += data


def html_to_text(src: str) -> str:
    if not is_html(src):
        return src
    p = _T()
    p.feed(src)
    text = html.unescape("".join(p.out))
    return re.sub(r"\n{3,}", "\n\n", text).strip()
