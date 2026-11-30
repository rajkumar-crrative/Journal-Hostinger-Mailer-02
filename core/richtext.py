"""Google Sheets के rich-text (रंग, बोल्ड, साइज़, लिंक) को ईमेल-HTML में बदलना।
Sheets API का textFormatRuns पढ़ता है; बिना इसके सिर्फ़ सादा टेक्स्ट मिलता है।"""
import html as _html
import re

import config
from core import sheets, textutil

_URL = re.compile(r"(https?://[^\s<>\"']+)")
_FIELDS = ("sheets(data(rowData(values(formattedValue,effectiveFormat(textFormat),"
           "textFormatRuns))))")


def _color(fmt: dict):
    """textFormat से CSS रंग (#rrggbb) या None (काला/अनिर्दिष्ट)।"""
    c = None
    style = fmt.get("foregroundColorStyle") or {}
    if "rgbColor" in style:
        c = style["rgbColor"]
    elif "foregroundColor" in fmt:
        c = fmt["foregroundColor"]
    if c is None:
        return None
    r, g, b = (round(float(c.get(k, 0)) * 255) for k in ("red", "green", "blue"))
    if (r, g, b) == (0, 0, 0):
        return None
    return f"#{r:02x}{g:02x}{b:02x}"


def _norm(fmt: dict) -> dict:
    return {
        "color": _color(fmt),
        "bold": bool(fmt.get("bold")),
        "italic": bool(fmt.get("italic")),
        "underline": bool(fmt.get("underline")),
        "strike": bool(fmt.get("strikethrough")),
        "size": fmt.get("fontSize"),
        "family": fmt.get("fontFamily"),
        "link": (fmt.get("link") or {}).get("uri"),
    }


def _linkify(escaped: str) -> str:
    return _URL.sub(lambda m: textutil._link(m), escaped)


def _style(f: dict, base: dict) -> str:
    s = []
    if f["color"]:
        s.append(f"color:{f['color']}")
    if f["bold"] != base["bold"]:
        s.append("font-weight:bold" if f["bold"] else "font-weight:normal")
    if f["italic"] != base["italic"]:
        s.append("font-style:italic" if f["italic"] else "font-style:normal")
    deco = []
    if f["underline"]:
        deco.append("underline")
    if f["strike"]:
        deco.append("line-through")
    if deco:
        s.append("text-decoration:" + " ".join(deco))
    if f["size"] and f["size"] != base["size"]:
        s.append(f"font-size:{round(float(f['size']) * config.MATTER_FONT_SCALE, 1)}pt")
    return ";".join(s)


def rich_to_html(text: str, runs: list, base_fmt: dict, month: str) -> str:
    """text + textFormatRuns → HTML। startIndex UTF-16 इकाइयों में होता है।"""
    base = _norm(base_fmt or {})
    u16 = text.encode("utf-16-le")
    total = len(u16) // 2
    if not runs:
        runs = [{"format": {}}]
    starts = [int(r.get("startIndex", 0)) for r in runs] + [total]
    out = []
    for i, run in enumerate(runs):
        s, e = starts[i], min(starts[i + 1], total)
        if e <= s:
            continue
        seg = u16[2 * s:2 * e].decode("utf-16-le", "ignore").replace("{MONTH_UPPER}", month.upper()).replace("{MONTH}", month)
        f = _norm({**(base_fmt or {}), **(run.get("format") or {})})
        # रन में रंग/लिंक न हो तो cell का रंग (base) लागू
        esc = _html.escape(seg)
        link = f["link"]
        if not link:
            esc = _linkify(esc)
        esc = esc.replace("\n", "<br>\n")
        st = _style(f, base)
        if link:
            st = (st + ";" if st else "") + ("" if f["color"] else "color:#1155cc;") + "text-decoration:underline"
            out.append(f'<a href="{_html.escape(link)}" style="{st}">{esc}</a>')
        elif st:
            out.append(f'<span style="{st}">{esc}</span>')
        else:
            out.append(esc)
    size = round(float(base["size"] or 10) * config.MATTER_FONT_SCALE, 1)
    fam = base["family"] or "Arial"
    return (f'<div style="font-family:{fam},Helvetica,sans-serif;font-size:{size}pt;'
            f'line-height:1.5;color:#000;">{"".join(out)}</div>')


def cell_data(book, tab: str, row: int, col: int) -> dict:
    """एक सेल का फ़ॉर्मेटिंग-डेटा (Sheets API, includeGridData)।"""
    rng = f"'{tab}'!{sheets.col_letter(col)}{row}"
    meta = book.fetch_sheet_metadata({"includeGridData": "true", "ranges": rng, "fields": _FIELDS})
    return meta["sheets"][0]["data"][0]["rowData"][0]["values"][0]


def cell_html(book, tab: str, row: int, col: int, month: str) -> str:
    cd = cell_data(book, tab, row, col)
    text = cd.get("formattedValue", "")
    base = (cd.get("effectiveFormat") or {}).get("textFormat") or {}
    return rich_to_html(text, cd.get("textFormatRuns") or [], base, month)
