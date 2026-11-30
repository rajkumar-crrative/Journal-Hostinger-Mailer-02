#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Real शब्द सागर — 11-Agent YouTube Automation  (100% FREE stack)

Agent 1  : टॉपिक एनालिसिस + कैटेगरी + आउटलाइन       (Gemini free + youtube-transcript-api)
Agent 2  : ओरिजिनैलिटी / कंप्लायंस चेक               (Gemini)
Agent 3  : लंबी हिंदी स्क्रिप्ट (सीन-दर-सीन)          (Gemini)
Agent 4  : 3 Shorts स्क्रिप्ट्स (JSON)                (Gemini)
Agent 5  : SEO — 5 टाइटल, डिस्क्रिप्शन, टैग्स          (Gemini)
Agent 6  : 3D थंबनेल प्रॉम्प्ट + थंबनेल इमेज           (Gemini + Pollinations free)
Agent 7  : विजुअल+ऑडियो एसेट: मैपिंग, आवाज़ (Edge-TTS), 3D इमेज (Pollinations), वीडियो रेंडर (ffmpeg)
           v7: हर सीन के वाक्य-समूह (beat) के हिसाब से अलग इमेज; बोल बदलें तो इमेज बदले (Images_Per_Scene)
Agent 8  : Telegram अप्रूवल (Approve / Reject बटन)
Agent 9  : ऑटो कमेंट रिप्लाई (हिंदी)
Agent 10 : YouTube अपलोड (Private) → अप्रूवल के बाद Public
Agent 11 : एनालिटिक्स ट्रैकिंग (Views 24H/7D, Likes, Comments, Subscribers, Best Short)

हर रन का क्रम:  अप्रूवल पढ़ो → अप्रूव्ड वीडियो पब्लिश → Pending टॉपिक प्रोसेस → कमेंट रिप्लाई → एनालिटिक्स
"""
import os
import re
import sys
import json
import time
import shutil
import asyncio
import datetime as dt
import subprocess
import traceback
from urllib.parse import quote

import requests

try:  # नया अलग मॉड्यूल; न चले तो पुराना रास्ता अपने-आप चलेगा
    import voice_audio_mixer as _vam
    mix_background = _vam.mix_background
    # पुरानी mixer-फ़ाइल में नाम synthesize_voice था; दोनों नाम चलेंगे
    synthesize_scene_voice = getattr(_vam, "synthesize_scene_voice", None) or getattr(_vam, "synthesize_voice")
    print("voice_audio_mixer लोड हुआ ✓")
except Exception as _mix_err:
    synthesize_scene_voice = mix_background = None
    print(f"voice_audio_mixer लोड नहीं हुआ: {_mix_err}")

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CFG = {}          # Channel_Config का डेटा
STATS = {"processed": [], "published": [], "rejected": [], "failed": [], "replies": 0, "analytics": 0, "stage": ""}


# ----------------------------------------------------------------------------
# छोटे हेल्पर
# ----------------------------------------------------------------------------
def now_str():
    return dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    print(f"[{dt.datetime.now(IST).strftime('%H:%M:%S')}] {msg}", flush=True)


def env(name, default=""):
    return (os.environ.get(name) or default).strip()


def cell(text, limit=48000):
    text = "" if text is None else str(text)
    return text[:limit]


def cfg(name, default=""):
    v = str(CFG.get(name, "")).strip()
    return v if v else default


def parse_json(txt):
    txt = (txt or "").strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt).strip()
    try:
        return json.loads(txt)
    except Exception:
        m = re.search(r"(\{.*\}|\[.*\])", txt, re.S)
        if not m:
            raise
        return json.loads(m.group(1))


def clean_narration(t):
    t = re.sub(r"[*_#`~<>\[\]{}|\\]", " ", t or "")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def split_sentences(text):
    parts = re.split(r"(?<=[।\.\?\!])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def safe_text(s, limit):
    s = re.sub(r"[<>]", "", s or "")
    return s.strip()[:limit]


# ----------------------------------------------------------------------------
# Telegram
# ----------------------------------------------------------------------------
def tg(method, **payload):
    url = f"https://api.telegram.org/bot{env('TELEGRAM_BOT_TOKEN')}/{method}"
    try:
        r = requests.post(url, json=payload, timeout=60)
        return r.json()
    except Exception as e:
        log(f"Telegram {method} error: {e}")
        return {"ok": False}


def tg_send(text, reply_markup=None):
    p = {"chat_id": env("TELEGRAM_CHAT_ID"), "text": text[:4000], "disable_web_page_preview": True}
    if reply_markup:
        p["reply_markup"] = reply_markup
    res = tg("sendMessage", **p)
    return res.get("result", {}).get("message_id", "") if res.get("ok") else ""


def tg_file(method, field, path, caption=""):
    url = f"https://api.telegram.org/bot{env('TELEGRAM_BOT_TOKEN')}/{method}"
    try:
        with open(path, "rb") as f:
            r = requests.post(url, data={"chat_id": env("TELEGRAM_CHAT_ID"), "caption": caption[:1000]},
                              files={field: f}, timeout=600)
        return r.json().get("ok", False)
    except Exception as e:
        log(f"Telegram {method} error: {e}")
        return False


# ----------------------------------------------------------------------------
# Google Sheet (gspread + Service Account — फ्री)
# ----------------------------------------------------------------------------
import gspread  # noqa: E402
from google.oauth2.service_account import Credentials  # noqa: E402


def gs_retry(fn, *a, **kw):
    for i in range(5):
        try:
            return fn(*a, **kw)
        except gspread.exceptions.APIError as e:
            if "429" in str(e) or "500" in str(e) or "503" in str(e):
                log("Sheets API व्यस्त, 30 सेकंड रुकता हूँ...")
                time.sleep(30)
                continue
            raise
    return fn(*a, **kw)


class Tab:
    def __init__(self, ws):
        self.ws = ws
        self.headers = gs_retry(ws.row_values, 1)

    def records(self):
        values = gs_retry(self.ws.get_all_values)
        out = []
        for i, row in enumerate(values[1:], start=2):
            d = {h: (row[j] if j < len(row) else "") for j, h in enumerate(self.headers)}
            out.append((i, d))
        return out

    def update(self, row, **kw):
        cells = []
        for k, v in kw.items():
            if k in self.headers:
                cells.append(gspread.Cell(row, self.headers.index(k) + 1, cell(v)))
        if cells:
            gs_retry(self.ws.update_cells, cells, value_input_option="RAW")

    def append(self, d):
        gs_retry(self.ws.append_row, [cell(d.get(h, "")) for h in self.headers], value_input_option="RAW")

    def append_many(self, rows):
        if rows:
            gs_retry(self.ws.append_rows, [[cell(d.get(h, "")) for h in self.headers] for d in rows],
                     value_input_option="RAW")

    def upsert(self, key_col, key, d):
        for rown, rec in self.records():
            if rec.get(key_col) == key:
                self.update(rown, **d)
                return rown
        d = dict(d)
        d[key_col] = key
        self.append(d)
        return None

    def delete_where(self, col, value):
        rows = [r for r, rec in self.records() if rec.get(col) == value]
        for r in sorted(rows, reverse=True):
            gs_retry(self.ws.delete_rows, r)
            time.sleep(1.2)


def open_book():
    info = json.loads(env("GOOGLE_SERVICE_ACCOUNT_JSON"))
    creds = Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    gc = gspread.authorize(creds)
    return gc.open_by_key(env("SHEET_ID"))


def load_config(tab):
    CFG.clear()
    for _, rec in tab.records():
        if rec.get("Setting_Name"):
            CFG[rec["Setting_Name"].strip()] = rec.get("Value", "")


def save_config_value(tab, name, value):
    for rown, rec in tab.records():
        if rec.get("Setting_Name") == name:
            tab.update(rown, Value=value)
            break
    else:
        tab.append({"Setting_Name": name, "Value": value, "Description": "auto"})
    CFG[name] = str(value)


# ----------------------------------------------------------------------------
# Gemini (फ्री टियर) — मॉडल फेल हो तो अगला मॉडल आज़माता है
# ----------------------------------------------------------------------------
_last_gemini = [0.0]
_GEM_DEAD = {}   # मॉडल -> "day" (रोज़ का फ्री कोटा खत्म) / "zero" (फ्री कोटा 0) / "gone" (मॉडल नहीं मिला)


class GeminiQuotaExhausted(RuntimeError):
    """सारे Gemini मॉडल की रोज़ की फ्री सीमा खत्म। इसे 'फेल' नहीं, 'रुकना' गिना जाता है (प्रयास नहीं घटते)।"""


def _retry_delay(text, default=25.0):
    m = (re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', text or "")
         or re.search(r"retry in (\d+(?:\.\d+)?)s", text or "", re.I))
    try:
        return min(float(m.group(1)) + 2.0, 70.0) if m else default
    except Exception:
        return default



# ----------------------------------------------------------------------------
# बैकअप टेक्स्ट-इंजन (वैकल्पिक): Gemini की सारी सीमा खत्म हो तो इनमें से जो भी key GitHub Secrets में हो, वह चलेगा।
# सब फ्री-टियर वाले OpenAI-जैसे API हैं। मॉडल-नाम बदल सकते हैं (Channel_Config), इसलिए 404/बंद मॉडल अपने-आप छूट जाता है।
# नोट: इनकी हिंदी Gemini जितनी अच्छी न भी हो; और ये तस्वीर नहीं देख सकते (सुरक्षा-जाँच सिर्फ़ Gemini से होती है)।
# ----------------------------------------------------------------------------
_ALT_DEAD = set()
ALT_PROVIDERS = [
    ("GROQ_API_KEY", "https://api.groq.com/openai/v1/chat/completions", "Groq_Model", "llama-3.3-70b-versatile"),
    ("CEREBRAS_API_KEY", "https://api.cerebras.ai/v1/chat/completions", "Cerebras_Model", "llama-3.3-70b"),
    ("MISTRAL_API_KEY", "https://api.mistral.ai/v1/chat/completions", "Mistral_Model", "mistral-small-latest"),
    ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", "OpenRouter_Model",
     "meta-llama/llama-3.3-70b-instruct:free"),
]


def alt_llm(prompt, system=None, as_json=False, temperature=0.9, max_tokens=8000):
    """बैकअप इंजन। सफल हो तो टेक्स्ट, वरना None।"""
    sysmsg = (system or "")
    if as_json:
        sysmsg += "\nसिर्फ़ मान्य JSON लौटाओ, कोई अतिरिक्त शब्द या ``` नहीं।"
    msgs = ([{"role": "system", "content": sysmsg}] if sysmsg.strip() else []) + [{"role": "user", "content": prompt}]
    for keyname, url, cfgname, default_model in ALT_PROVIDERS:
        key = env(keyname)
        if not key or keyname in _ALT_DEAD:
            continue
        model = cfg(cfgname, default_model)
        for attempt in range(2):
            try:
                r = requests.post(url, headers={"Authorization": f"Bearer {key}"},
                                  json={"model": model, "messages": msgs, "temperature": min(temperature, 1.0),
                                        "max_tokens": min(max_tokens, 8000)}, timeout=240)
            except Exception as e:
                log(f"  बैकअप {keyname}: {str(e)[:60]}")
                time.sleep(8)
                continue
            if r.status_code == 200:
                try:
                    t = r.json()["choices"][0]["message"]["content"]
                except Exception:
                    t = ""
                if t and t.strip():
                    log(f"  ✅ बैकअप टेक्स्ट-इंजन चला: {keyname.replace('_API_KEY', '')}")
                    return t
                break
            if r.status_code == 429 and attempt == 0:
                time.sleep(_retry_delay(r.text, 20))
                continue
            if r.status_code in (401, 403, 404, 429):
                _ALT_DEAD.add(keyname)
                log(f"  बैकअप {keyname} {r.status_code} — इस रन में छोड़ा")
            break
    return None


def gemini(prompt, system=None, as_json=False, temperature=0.9, max_tokens=16384, extra_parts=None):
    key = env("GEMINI_API_KEY")
    models = []
    fallback = cfg("Gemini_Fallback_Models",
                   "gemini-3.5-flash,gemini-2.5-flash,gemini-3.5-flash-lite,gemini-2.5-flash-lite,"
                   "gemini-flash-latest,gemini-flash-lite-latest")
    for m in [cfg("Gemini_Model"), env("GEMINI_MODEL")] + [x.strip() for x in fallback.split(",")]:
        if m and m not in models:
            models.append(m)
    parts = list(extra_parts or []) + [{"text": prompt}]
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if as_json:
        body["generationConfig"]["responseMimeType"] = "application/json"
    last_err = "unknown"
    for model in models:
        if model in _GEM_DEAD:   # इस रन में इस मॉडल का कोटा खत्म/मॉडल नहीं — दोबारा समय बर्बाद नहीं
            continue
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(4):
            wait = 7 - (time.time() - _last_gemini[0])  # फ्री टियर RPM सीमा से बचाव
            if wait > 0:
                time.sleep(wait)
            try:
                r = requests.post(url, params={"key": key}, json=body, timeout=300)
            except Exception as e:
                last_err = f"{model}: {e}"
                time.sleep(10)
                continue
            _last_gemini[0] = time.time()
            if r.status_code == 200:
                try:
                    ps = r.json()["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in ps)
                except Exception:
                    text = ""
                if text.strip():
                    return text
                last_err = f"{model}: खाली जवाब"
                continue
            last_err = f"{model} {r.status_code}: {r.text[:200]}"
            if r.status_code == 429:
                txt = r.text or ""
                if "limit: 0" in txt:
                    _GEM_DEAD[model] = "zero"
                    log(f"  {model}: इस मॉडल पर फ्री कोटा नहीं — अगला मॉडल")
                    break
                if "PerDay" in txt or "per day" in txt.lower():
                    _GEM_DEAD[model] = "day"
                    log(f"  {model}: रोज़ की फ्री सीमा खत्म — अगला मॉडल")
                    break
                time.sleep(_retry_delay(txt, 20 * (attempt + 1)))   # प्रति-मिनट सीमा: बताए समय तक रुको
                continue
            if r.status_code == 404:
                _GEM_DEAD[model] = "gone"
                break
            if r.status_code in (500, 502, 503, 504):
                time.sleep(10 * (attempt + 1))
                continue
            break  # 400/403 → अगला मॉडल
    if not extra_parts:   # सिर्फ़ टेक्स्ट वाले कॉल के लिए बैकअप इंजन आज़माओ
        t = alt_llm(prompt, system, as_json, temperature, max_tokens)
        if t:
            return t
    if models and all(m in _GEM_DEAD for m in models) and any(v == "day" for v in _GEM_DEAD.values()):
        raise GeminiQuotaExhausted(f"Gemini की रोज़ की फ्री सीमा खत्म: {last_err}")
    raise RuntimeError(f"Gemini फेल: {last_err}")


def _quota_reset_time():
    """Gemini का रोज़ का कोटा प्रशांत समय की आधी रात (≈ दोपहर 1:30 IST) पर रीसेट होता है; 10 मिनट अतिरिक्त।"""
    now = dt.datetime.now(IST)
    t = now.replace(hour=13, minute=40, second=0, microsecond=0)
    if now >= t:
        t += dt.timedelta(days=1)
    return t.strftime("%Y-%m-%d %H:%M:%S")


PERSONA = (
    "तुम 'Real शब्द सागर' यूट्यूब चैनल के लेखक हो। चैनल का विषय: जीवन और ज्ञान। "
    "आवाज़: गहरी, भारी, गंभीर, प्रेरक (Deep Baritone documentary narrator)। भाषा: शुद्ध, सरल, प्रभावशाली हिंदी (देवनागरी)। "
    "ज़रूरी: सामग्री पूरी तरह मौलिक हो — किसी स्रोत वीडियो के वाक्य, क्रम या उदाहरण की नकल नहीं; सिर्फ़ विषय-विचार से प्रेरणा लो और "
    "अपना नया दृष्टिकोण, नए उदाहरण और नई संरचना दो। कोई झूठा दावा, चिकित्सा/निवेश की गारंटी या नफ़रत वाली बात नहीं।"
)


# ----------------------------------------------------------------------------
# स्रोत वीडियो की जानकारी
# ----------------------------------------------------------------------------
def yt_video_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/|live/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else ""


def fetch_transcript(vid):
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        langs = ["hi", "en", "hi-IN", "en-US", "en-GB"]
        try:
            data = YouTubeTranscriptApi().fetch(vid, languages=langs)
            return " ".join(s.text for s in data)
        except AttributeError:
            data = YouTubeTranscriptApi.get_transcript(vid, languages=langs)
            return " ".join(x["text"] for x in data)
    except Exception as e:
        log(f"ट्रांसक्रिप्ट नहीं मिली ({str(e)[:120]})")
        return ""


def source_digest(url):
    vid = yt_video_id(url)
    title = ""
    try:
        r = requests.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}, timeout=20)
        if r.status_code == 200:
            title = r.json().get("title", "")
    except Exception:
        pass
    tr = fetch_transcript(vid)
    if len(tr) > 300:
        return title, tr[:14000]
    log("ट्रांसक्रिप्ट के बिना: Gemini से वीडियो समझवाने की कोशिश...")
    try:
        txt = gemini("इस वीडियो के मुख्य विषय और मुख्य बिंदु हिंदी में विस्तार से लिखो।",
                     extra_parts=[{"file_data": {"file_uri": url}}], temperature=0.3)
        if len(txt) > 200:
            return title, txt[:14000]
    except Exception as e:
        log(f"Gemini वीडियो-समझ फेल: {str(e)[:120]}")
    return title, f"वीडियो का शीर्षक: {title}. (ट्रांसक्रिप्ट उपलब्ध नहीं; शीर्षक के विषय पर स्वतंत्र रूप से लिखो)"


# ----------------------------------------------------------------------------
# AGENT 1 + 2 : टॉपिक विश्लेषण और ओरिजिनैलिटी
# ----------------------------------------------------------------------------
def agent1_outline(title, digest, n_scenes, avoid=""):
    prompt = f"""स्रोत वीडियो का शीर्षक: {title}
स्रोत सामग्री का सार/ट्रांसक्रिप्ट (सिर्फ़ विषय समझने के लिए):
{digest}

काम: इसी विषय पर एक बिल्कुल नया, मौलिक {n_scenes}-सीन वाला डॉक्यूमेंट्री-शैली वीडियो प्लान बनाओ। नया कोण चुनो, सीनों का क्रम अपना बनाओ।
{('इन बातों से बचो: ' + avoid) if avoid else ''}
सिर्फ़ यह JSON दो:
{{"category": "जीवन और ज्ञान / अध्यात्म / प्रेरणा / इतिहास / विज्ञान / कहानी में से सबसे उपयुक्त",
  "central_idea": "वीडियो का एक वाक्य का मूल विचार",
  "video_title_hint": "हिंदी शीर्षक विचार",
  "scenes": [{{"n": 1, "heading": "सीन का शीर्षक", "key_points": ["बिंदु 1", "बिंदु 2", "बिंदु 3"]}}]
}}
scenes में ठीक {n_scenes} आइटम हों। सीन 1 एक ज़बरदस्त हुक हो, आख़िरी सीन निष्कर्ष + सब्सक्राइब का निवेदन।"""
    return parse_json(gemini(prompt, system=PERSONA, as_json=True))


def agent2_compliance(title, digest, outline):
    heads = " | ".join(s.get("heading", "") for s in outline.get("scenes", []))
    prompt = f"""स्रोत शीर्षक: {title}
स्रोत सार: {digest[:4000]}
हमारा नया प्लान — मूल विचार: {outline.get('central_idea')}
सीन: {heads}

जाँचो: क्या हमारा प्लान स्रोत की नकल जैसा है, या पर्याप्त मौलिक/परिवर्तनकारी है? YouTube की 'reused content' और कॉपीराइट नीतियों के नज़रिए से देखो।
सिर्फ़ JSON: {{"verdict": "PASS" या "REVISE", "risk_notes": "1-2 वाक्य", "must_avoid": "REVISE हो तो किन बातों से बचना है"}}"""
    try:
        return parse_json(gemini(prompt, system=PERSONA, as_json=True, temperature=0.2))
    except Exception as e:
        return {"verdict": "PASS", "risk_notes": f"जाँच अधूरी ({str(e)[:60]})", "must_avoid": ""}


# ----------------------------------------------------------------------------
# AGENT 3 : लंबी स्क्रिप्ट (सीन-दर-सीन)
# ----------------------------------------------------------------------------
def _scene_script(outline, heads, s, total, prev_tail, words):
    """एक सीन की नैरेशन (1 Gemini कॉल) — बैच फेल/छोटा आए तभी इस्तेमाल होता है"""
    n = s["n"]
    role = ""
    if n == 1:
        role = "यह वीडियो का पहला सीन है — पहले 2 वाक्यों में ज़बरदस्त हुक दो।"
    elif n == total:
        role = "यह आख़िरी सीन है — सार, एक प्रेरक निष्कर्ष, और अंत में दर्शकों से चैनल 'Real शब्द सागर' को सब्सक्राइब करने का विनम्र निवेदन।"
    prompt = f"""वीडियो का मूल विचार: {outline.get('central_idea')}
पूरी रूपरेखा:
{heads}

अब सिर्फ़ सीन {n} ('{s['heading']}') की नैरेशन लिखो।
मुख्य बिंदु: {'; '.join(s.get('key_points', []))}
{role}
पिछले सीन का अंतिम वाक्य (सहज जुड़ाव के लिए): {prev_tail or 'कोई नहीं'}

नियम: लगभग {words} शब्द; सिर्फ़ बोला जाने वाला पाठ (नैरेशन); कोई शीर्षक, सीन-नंबर, इमोजी, ब्रैकेट, मार्कडाउन या मंच-निर्देश नहीं; छोटे-छोटे प्रभावशाली वाक्य; वाक्य के अंत में '।' लगाओ; अंग्रेज़ी शब्द न के बराबर।"""
    return clean_narration(gemini(prompt, system=PERSONA, temperature=0.9))


def agent3_long_script(outline, words):
    """कई सीन एक ही Gemini कॉल में (फ्री कोटा बचाने के लिए)। Script_Scenes_Per_Call (डिफ़ॉल्ट 3)।"""
    scenes = outline["scenes"]
    total = len(scenes)
    heads = "\n".join(f"{s['n']}. {s['heading']}" for s in scenes)
    per = max(1, int(cfg("Script_Scenes_Per_Call", "3") or 3))
    texts, prev_tail = {}, ""
    for start in range(0, total, per):
        batch = scenes[start:start + per]
        spec = []
        for s in batch:
            role = ""
            if s["n"] == 1:
                role = "पहला सीन — पहले 2 वाक्यों में ज़बरदस्त हुक"
            elif s["n"] == total:
                role = "आख़िरी सीन — सार, प्रेरक निष्कर्ष, और अंत में चैनल 'Real शब्द सागर' को सब्सक्राइब करने का विनम्र निवेदन"
            spec.append({"n": s["n"], "heading": s["heading"], "key_points": s.get("key_points", []), "role": role})
        prompt = f"""वीडियो का मूल विचार: {outline.get('central_idea')}
पूरी रूपरेखा:
{heads}

अब नीचे दिए सीनों की नैरेशन लिखो (हर सीन अलग)। पिछले सीन का अंतिम वाक्य (सहज जुड़ाव के लिए): {prev_tail or 'कोई नहीं'}
सीन: {json.dumps(spec, ensure_ascii=False)}

नियम: हर सीन लगभग {words} शब्द; सिर्फ़ बोला जाने वाला पाठ (नैरेशन); कोई शीर्षक, सीन-नंबर, इमोजी, ब्रैकेट, मार्कडाउन या मंच-निर्देश नहीं; छोटे-छोटे प्रभावशाली वाक्य; वाक्य के अंत में '।' लगाओ; अंग्रेज़ी शब्द न के बराबर।
सिर्फ़ JSON array: [{{"n": 1, "text": "नैरेशन"}}]"""
        try:
            arr = parse_json(gemini(prompt, system=PERSONA, as_json=True, temperature=0.9))
            for it in arr:
                texts[int(it["n"])] = clean_narration(it.get("text", ""))
        except GeminiQuotaExhausted:
            raise
        except Exception as e:
            log(f"  स्क्रिप्ट बैच फेल, सीन अलग-अलग बनेंगे: {str(e)[:80]}")
        for s in batch:   # छूटा या बहुत छोटा सीन हो तो अकेले बनाओ
            t = texts.get(s["n"], "")
            if len(t) < 40 or len(t.split()) < words * 0.5:
                t = _scene_script(outline, heads, s, total, prev_tail, words)
                if len(t) < 40:
                    raise RuntimeError(f"सीन {s['n']} की स्क्रिप्ट बहुत छोटी आई")
                texts[s["n"]] = t
        sents = split_sentences(texts[batch[-1]["n"]])
        prev_tail = sents[-1] if sents else ""
        log(f"  स्क्रिप्ट सीन {batch[-1]['n']}/{total} तैयार")
    return [texts[s["n"]] for s in scenes]


# ----------------------------------------------------------------------------
# AGENT 4 : Shorts
# ----------------------------------------------------------------------------
def agent4_shorts(outline, long_texts):
    gist = " ".join(long_texts)[:5000]
    prompt = f"""हमारे लंबे वीडियो का मूल विचार: {outline.get('central_idea')}
लंबे वीडियो का अंश: {gist}

इसी विषय से 3 अलग-अलग YouTube Shorts की स्क्रिप्ट बनाओ (हर एक अलग कोण/सीख पर)।
सिर्फ़ JSON:
{{"shorts": [{{"title": "हिंदी शीर्षक (60 अक्षर तक)", "script": "लगभग 95-110 शब्दों की नैरेशन, पहला वाक्य ज़बरदस्त हुक, अंत में 'पूरा वीडियो हमारे चैनल Real शब्द सागर पर देखें।' ",
 "image_prompts": ["English scenery prompt 1 (no people)", "English scenery prompt 2 (no people)", "English scenery prompt 3 (no people)"]}}]}}
image_prompts में इंसान/शरीर कभी नहीं, सिर्फ़ प्रकृति/दीपक/मंदिर/आकाश जैसे प्रतीक। image_prompts[0], [1], [2] क्रम से script के पहले, दूसरे और तीसरे हिस्से के बोल का सीधा दृश्य-प्रतीक हों (बोल बदलें तो इमेज बदले)। script में सिर्फ़ बोला जाने वाला पाठ, '।' से समाप्त वाक्य, कोई इमोजी/मार्कडाउन नहीं। shorts में ठीक 3 आइटम।"""
    data = parse_json(gemini(prompt, system=PERSONA, as_json=True))
    shorts = data["shorts"][:3]
    for s in shorts:
        s["script"] = clean_narration(s["script"])
        s["title"] = safe_text(s.get("title", "Short"), 70)
        ips = [p for p in s.get("image_prompts", []) if p]
        while len(ips) < 3:
            ips.append(ips[0] if ips else f"{outline.get('central_idea', 'wisdom')}, symbolic 3D scene")
        s["image_prompts"] = ips[:3]
    if len(shorts) < 3:
        raise RuntimeError("3 Shorts नहीं बने")
    return shorts


# ----------------------------------------------------------------------------
# AGENT 5 : SEO
# ----------------------------------------------------------------------------
def agent5_seo(outline, long_texts):
    prompt = f"""वीडियो का मूल विचार: {outline.get('central_idea')}
श्रेणी: {outline.get('category')}
वीडियो का अंश: {' '.join(long_texts)[:3500]}

YouTube SEO तैयार करो। सिर्फ़ JSON:
{{"titles": ["5 अलग हिंदी शीर्षक, हर एक 60-90 अक्षर, जिज्ञासा जगाने वाले, क्लिकबेट-झूठ नहीं"],
  "description": "हिंदी विवरण 150-220 शब्द: पहली 2 पंक्तियाँ ज़बरदस्त हुक (सवाल या चौंकाने वाली सच्ची बात; यही खोज-परिणाम में दिखती हैं), फिर 3-4 पंक्ति का सार, फिर '👉 इस वीडियो में आप जानेंगे:' के नीचे 4-5 बिंदु, फिर 'वीडियो पसंद आए तो लाइक करें, कमेंट में अपनी राय लिखें और चैनल Real शब्द सागर को सब्सक्राइब करें', अंत में 4 हैशटैग (#Realशब्दSagar सहित)। कोई झूठा दावा नहीं।",
  "tags": ["15-20 टैग हिंदी+अंग्रेज़ी मिश्रित"]}}"""
    data = parse_json(gemini(prompt, system=PERSONA, as_json=True, temperature=0.7))
    titles = [safe_text(t, 100) for t in data.get("titles", []) if t][:5]
    if not titles:
        titles = [safe_text(outline.get("video_title_hint", "Real शब्द सागर"), 100)]
    tags, total = [], 0
    for t in data.get("tags", []):
        t = re.sub(r"[<>,]", "", str(t)).strip()
        if t and total + len(t) + 1 <= 450:
            tags.append(t)
            total += len(t) + 1
    return {"titles": titles, "description": safe_text(data.get("description", ""), 4500), "tags": tags}


# ----------------------------------------------------------------------------
# AGENT 6 : थंबनेल प्रॉम्प्ट
# ----------------------------------------------------------------------------
def agent6_thumbnail_prompt(outline, title):
    prompt = f"""वीडियो शीर्षक: {title}
मूल विचार: {outline.get('central_idea')}
एक आकर्षक 3D थंबनेल का विवरण दो। सिर्फ़ JSON:
{{"thumbnail_prompt": "English में 3D render prompt: एक प्रतीकात्मक वस्तु या प्रकृति का दृश्य (कोई इंसान/चेहरा/शरीर नहीं), नाटकीय रोशनी, गहरे रंग, कोई टेक्स्ट/अक्षर नहीं",
  "thumbnail_text": "थंबनेल पर लिखने के लिए 2-4 हिंदी शब्द, ज़बरदस्त"}}"""
    try:
        d = parse_json(gemini(prompt, system=PERSONA, as_json=True))
        return d["thumbnail_prompt"], clean_narration(d.get("thumbnail_text", ""))[:40]
    except Exception:
        return f"dramatic 3D render symbolizing {outline.get('central_idea', 'wisdom')}, dark cinematic", ""


# ----------------------------------------------------------------------------
# AGENT 7 : विजुअल + ऑडियो एसेट (मैपिंग → आवाज़ → इमेज → रेंडर)
# ----------------------------------------------------------------------------
BGM_FREQ = {"calm": 110.0, "epic": 82.4, "mysterious": 98.0, "hopeful": 130.8, "emotional": 123.5}


# ---- v7: बोल (नैरेशन) के हिसाब से इमेज ----
# कीवर्ड → सुरक्षित (इंसान-रहित) अंग्रेज़ी दृश्य। Gemini का मैपिंग-कॉल फेल/कोटा खत्म हो तब भी इमेज बोल से मेल खाएगी।
KEYWORD_VISUALS = [
    (("दीपक", "दीया", "दिया", "ज्योत", "लौ"), "a glowing diya oil lamp flame in the darkness"),
    (("नदी", "गंगा", "धारा", "बहता", "बहती"), "a clear river flowing through a green valley at dawn"),
    (("पहाड़", "हिमालय", "शिखर", "चोटी"), "towering Himalayan peaks above the clouds"),
    (("सूरज", "सूर्य", "सुबह", "उजाला", "प्रकाश", "रोशनी", "सवेरा"), "golden sunrise rays breaking through clouds"),
    (("चाँद", "चांद", "रात", "अँधेरा", "अंधेरा", "अंधकार"), "a full moon over a dark calm lake under stars"),
    (("समय", "घड़ी", "काल", "वक़्त", "वक्त"), "an ancient hourglass with falling golden sand"),
    (("मन की", "मन में", "मन को", "शांति", "शांत", "ध्यान", "सुकून"), "a still mirror lake with floating lotus flowers and soft mist"),
    (("कमल",), "a pink lotus flower blooming on calm water"),
    (("मंदिर", "भगवान", "ईश्वर", "पूजा", "भक्ति", "प्रार्थना", "आध्यात्म", "अध्यात्म"),
     "an ancient stone temple glowing at dusk with hanging brass bells"),
    (("आग", "क्रोध", "गुस्सा", "जलन", "ज्वाला"), "blazing fire embers swirling in the dark"),
    (("तूफ़ान", "तूफान", "डर", "भय", "चिंता", "संकट", "मुश्किल"), "dark storm clouds with lightning over a rough sea"),
    (("समुद्र", "सागर", "लहर", "पानी"), "vast ocean waves under a golden sky"),
    (("पेड़", "जंगल", "वृक्ष", "जड़"), "an ancient banyan tree with sunlight streaming through leaves"),
    (("बीज", "अंकुर", "शुरुआत", "शुरू"), "a tiny green sprout growing through soil in sunlight"),
    (("किताब", "ज्ञान", "सीख", "विद्या", "पढ़"), "an old open book with glowing pages and floating light particles"),
    (("रास्ता", "सफ़र", "सफर", "मंज़िल", "मंजिल", "राह"), "a long winding path through misty hills at sunrise"),
    (("दरवाज़ा", "दरवाजा", "अवसर", "मौका", "द्वार"), "an ancient stone doorway with bright light beyond"),
    (("पैसा", "दौलत", "सोना", "अमीर", "धन-"), "gold coins glittering in warm light"),
    (("पक्षी", "उड़", "आज़ाद", "आजाद", "आज़ादी"), "a flock of birds flying across a sunset sky"),
    (("बारिश", "बरसात", "वर्षा"), "raindrops falling on fresh green leaves"),
    (("फूल", "बाग", "बहार"), "blooming flowers covered in morning dew"),
    (("दर्द", "दुख", "दुःख", "टूट", "बिखर", "अकेला", "अकेलापन"), "cracked dry earth under a grey sky with a single green sprout"),
    (("जीत", "सफलता", "विजय", "कामयाब"), "a mountain summit lit by golden sunrise above the clouds"),
    (("मृत्यु", "मौत"), "autumn leaves drifting on still water at dusk"),
    (("प्रेम", "प्यार", "रिश्ता", "रिश्ते", "दिल", "दोस्त", "मित्र"), "two diya lamps glowing together side by side"),
    (("धैर्य", "सब्र", "इंतज़ार", "इंतजार"), "a balanced stone cairn beside a calm stream"),
    (("आकाश", "तारे", "ब्रह्मांड", "ब्रह्मांड", "सितारे"), "the Milky Way galaxy over silent mountains"),
    (("शक्ति", "ताक़त", "ताकत", "साहस", "हिम्मत"), "a lone strong tree standing against storm clouds"),
    (("बदलाव", "परिवर्तन", "नया"), "a butterfly-shaped cloud of light over a misty meadow at dawn"),
]
_DEFAULT_VISUALS = [
    "peaceful sunrise over misty mountains and a calm river",
    "glowing diya lamps and lotus flowers on still water",
    "ancient stone temple architecture at golden hour",
    "starry night sky over a quiet lake",
    "a winding path through a green forest with sunbeams",
    "calm ocean waves at dawn",
]


def keyword_prompt(text, idx=0):
    """बोल के हिंदी शब्दों से सुरक्षित अंग्रेज़ी दृश्य-प्रॉम्प्ट (Gemini के बिना)।"""
    found = []
    for keys, vis in KEYWORD_VISUALS:
        pos = [text.find(k) for k in keys if k in text]
        if pos:
            found.append((min(pos), vis))
    found.sort()
    if not found:
        return _DEFAULT_VISUALS[idx % len(_DEFAULT_VISUALS)]
    seen, out = set(), []
    for _, vis in found:
        if vis not in seen:
            seen.add(vis)
            out.append(vis)
    return ", ".join(out[:2])


def split_beats(text, k):
    """सीन की नैरेशन को k वाक्य-समूहों (beats) में बाँटता है (हर समूह में लगभग बराबर शब्द)।"""
    sents = split_sentences(text) or [text]
    k = max(1, min(k, len(sents)))
    if k == 1:
        return [" ".join(sents)]
    total = sum(len(x.split()) for x in sents)
    target = total / k
    beats, cur, cw = [], [], 0
    for i, sent in enumerate(sents):
        cur.append(sent)
        cw += len(sent.split())
        left_sents = len(sents) - i - 1
        left_beats = k - len(beats) - 1
        if len(beats) < k - 1 and left_sents >= left_beats and (cw >= target or left_sents == left_beats):
            beats.append(" ".join(cur))
            cur, cw = [], 0
    if cur:
        beats.append(" ".join(cur))
    return beats


def agent7_map_assets(long_texts, outline):
    """हर सीन को Images_Per_Scene (डिफ़ॉल्ट 2) वाक्य-समूहों में बाँटकर हर समूह के बोल के हिसाब से अलग इमेज-प्रॉम्प्ट।
    Gemini कॉल की संख्या पहले जितनी ही (6 सीन प्रति कॉल)।"""
    try:
        k = max(1, min(4, int(cfg("Images_Per_Scene", "2") or 2)))
    except Exception:
        k = 2
    plan = {i: split_beats(t, k) for i, t in enumerate(long_texts, 1)}
    mapped = {}
    for start in range(0, len(long_texts), 6):
        batch = [{"n": i + 1, "beats": [{"b": j + 1, "text": bt[:420]} for j, bt in enumerate(plan[i + 1])]}
                 for i in range(start, min(start + 6, len(long_texts)))]
        prompt = f"""वीडियो का विषय: {outline.get('central_idea')}
नीचे हर सीन के टुकड़े (beats) हैं। हर टुकड़े में जो हिंदी बोल बोले जा रहे हैं, इमेज उन्हीं शब्दों और भाव से मेल खानी चाहिए (जब बोल बदलें, तो इमेज भी बदले)।
हर सीन के लिए बताओ:
- bgm_mood: Calm / Epic / Mysterious / Hopeful / Emotional में से एक
- highlight_words: पूरे सीन की नैरेशन में से हूबहू 3 महत्वपूर्ण हिंदी शब्द (जैसे लिखे हैं वैसे ही)
- beats: हर टुकड़े (b) के लिए visual_prompt — English में एक सिनेमैटिक 3D दृश्य जो उस टुकड़े के बोल का सीधा प्रतीक/रूपक हो (टुकड़े के मुख्य शब्द/भाव को दृश्य में दिखाओ)। सिर्फ़ प्रतीकात्मक दृश्य: प्रकृति, पहाड़, नदी, दीपक, कमल, मंदिर की वास्तुकला, आकाश, किताबें, घड़ी, अमूर्त रोशनी। इंसान, चेहरा, शरीर, कपड़े, स्त्री/पुरुष बिल्कुल नहीं। एक ही सीन के दो टुकड़ों के दृश्य अलग-अलग हों। कोई टेक्स्ट/अक्षर नहीं।
सीन: {json.dumps(batch, ensure_ascii=False)}
सिर्फ़ JSON array: [{{"n": 1, "bgm_mood": "...", "highlight_words": ["..","..",".."], "beats": [{{"b": 1, "visual_prompt": "..."}}]}}]"""
        try:
            arr = parse_json(gemini(prompt, system=PERSONA, as_json=True, temperature=0.7))
            for it in arr:
                mapped[int(it["n"])] = it
        except GeminiQuotaExhausted:
            raise
        except Exception as e:
            log(f"  मैपिंग बैच फेल, बोल के कीवर्ड से इमेज-प्रॉम्प्ट बनेंगे: {str(e)[:80]}")
    scenes = []
    for i, t in enumerate(long_texts, 1):
        m = mapped.get(i, {})
        words = [w for w in m.get("highlight_words", []) if w and w in t][:4]
        got = {}
        for bb in (m.get("beats") or []):
            try:
                got[int(bb.get("b"))] = str(bb.get("visual_prompt") or "").strip()
            except Exception:
                pass
        beats = []
        for j, bt in enumerate(plan[i], 1):
            pr = got.get(j, "")
            if len(pr) < 15:                       # Gemini न दे तो बोल के कीवर्ड से
                pr = keyword_prompt(bt, i + j)
            if beats and pr.lower() == beats[-1]["image_prompt"].lower():
                pr += ", different composition and camera angle"
            beats.append({"text": bt, "image_prompt": pr})
        scenes.append({
            "n": i, "text": t,
            "mood": m.get("bgm_mood", "Calm") if str(m.get("bgm_mood", "")).lower() in BGM_FREQ else "Calm",
            "image_prompt": beats[0]["image_prompt"],
            "beats": beats,
            "highlight": words,
        })
    return scenes


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"कमांड फेल ({cmd[0]}): {r.stderr[-600:]}")
    return r.stdout


def probe_duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    return float(out.strip())


async def _edge_tts(text, out, voice, rate, pitch):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(out)


_gtts_state = {"fails": 0, "off": False, "last": 0.0}


def gemini_tts(text, out):
    """Gemini TTS (फ्री key) — इंसान जैसी आवाज़। सफल हो तो True।"""
    import base64
    model = cfg("Gemini_TTS_Model", "gemini-2.5-flash-preview-tts")
    voice = cfg("Gemini_Voice", "Algenib")   # भारी/कड़क: Algenib, Alnilam, Orus, Charon
    style = ("Say this in Hindi as a powerful, deep baritone, commanding yet affectionate motivational speaker "
             "in the style of a veteran Indian screen legend: heavy, resonant, firm, passionate, confident, "
             "with dramatic pauses and rising emphasis on key words, like inspiring a crowd. "
             "Natural human breathing, not robotic, not rushed. Read only the text after the colon:\n")
    body = {"contents": [{"parts": [{"text": style + text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    for attempt in range(3):
        wait = 7 - (time.time() - _gtts_state["last"])
        if wait > 0:
            time.sleep(wait)
        _gtts_state["last"] = time.time()
        try:
            r = requests.post(url, params={"key": env("GEMINI_API_KEY")}, json=body, timeout=300)
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                b64 = next(p["inlineData"]["data"] for p in parts if "inlineData" in p)
                raw = out + ".pcm"
                with open(raw, "wb") as f:
                    f.write(base64.b64decode(b64))
                subprocess.run(["ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", raw,
                                "-af", "highpass=f=60,loudnorm=I=-16:TP=-1.5", "-ar", "44100", "-b:a", "192k", out],
                               capture_output=True)
                os.remove(raw)
                if os.path.exists(out) and os.path.getsize(out) > 3000:
                    _gtts_state["fails"] = 0
                    return True
            elif r.status_code == 429:
                if "PerDay" in r.text or "per day" in r.text.lower() or "limit: 0" in r.text:
                    log("  Gemini-TTS की रोज़ की फ्री सीमा खत्म — Edge-TTS पर जा रहा हूँ")
                    _gtts_state["off"] = True
                    return False
                log("  Gemini-TTS सीमा (429), 35 सेकंड रुकता हूँ...")
                time.sleep(35)
                continue
            else:
                log(f"  Gemini-TTS HTTP {r.status_code}: {r.text[:120]}")
        except Exception as e:
            log(f"  Gemini-TTS त्रुटि: {str(e)[:100]}")
        time.sleep(5)
    _gtts_state["fails"] += 1
    if _gtts_state["fails"] >= 3:
        _gtts_state["off"] = True
        log("  Gemini-TTS बार-बार फेल — बाकी सीन में Edge-TTS इस्तेमाल होगा")
    return False


VOICE_ID = "hi-IN-ArjunNeural"   # Microsoft Azure · Hindi (India) · Male · Neural


def _voice_name():
    """Voice_Name सेटिंग; पुरानी हटाई गई आवाज़ Sheet में लिखी रह गई हो तो उसे अनदेखा करके Arjun।"""
    v = (cfg("Voice_Name", VOICE_ID) or VOICE_ID).strip()
    if "madhur" in v.lower():
        log(f"  Sheet के Voice_Name में हटाई गई आवाज़ ({v}) है — अनदेखा, {VOICE_ID} इस्तेमाल")
        return VOICE_ID
    return v


class VoiceUnavailable(RuntimeError):
    """चुनी हुई आवाज़ (Arjun) इस इंजन में चल नहीं रही।"""


_voice_state = {"checked": False, "ok": False, "mode": None, "msg": ""}


def _list_hindi_voices():
    try:
        import edge_tts
        vs = asyncio.run(edge_tts.list_voices())
        return sorted(v["ShortName"] for v in vs if str(v.get("Locale", "")).lower().startswith("hi-in"))
    except Exception:
        return []


def voice_preflight():
    """भारी काम (इमेज/रेंडर) से पहले 3 सेकंड का टेस्ट: Arjun चलती है? न चले तो घंटों बर्बाद होने से पहले रुको।"""
    if cfg("Use_Gemini_TTS", "NO").upper().startswith("Y"):
        return
    if _voice_state["checked"]:
        if _voice_state["ok"] or _voice_state["mode"]:
            return
        raise VoiceUnavailable(_voice_state["msg"])
    _voice_state["checked"] = True
    voice, rate, pitch = _voice_name(), cfg("Human_Rate", "+3%"), cfg("Human_Pitch", "-2Hz")
    ok, msg = False, ""
    try:
        if synthesize_scene_voice and hasattr(_vam, "probe_voice"):
            ok, msg = _vam.probe_voice(voice, "+0%", "+0Hz")
        else:
            tmp = os.path.join("output", "_voice_probe.mp3")
            os.makedirs("output", exist_ok=True)
            for _ in range(2):
                try:
                    asyncio.run(_edge_tts("नमस्ते, यह आवाज़ की जाँच है।", tmp, voice, "+0%", "+0Hz"))
                    ok = os.path.exists(tmp) and os.path.getsize(tmp) > 1500
                    msg = "Edge-TTS"
                    if ok:
                        break
                except Exception as e:
                    msg = str(e)[:160]
                    time.sleep(2)
    except Exception as e:
        ok, msg = False, str(e)[:160]
    _voice_state["ok"] = ok
    if ok:
        log(f"आवाज़ जाँच ✓ {voice} ({msg})")
        return
    avail = _list_hindi_voices()
    fb = cfg("Voice_Fallback", "STOP").upper()
    log(f"आवाज़ जाँच ✗ {voice}: {msg}. Edge की हिंदी आवाज़ें: {avail or 'पता नहीं चला'}")
    if fb.startswith("GEM"):
        _voice_state["mode"] = "gemini"
        tg_send(f"⚠️ आवाज़ '{voice}' नहीं चली। इस वीडियो में Gemini की आवाज़ (बैकअप) इस्तेमाल होगी।")
        return
    if fb.startswith("GTTS"):
        _voice_state["mode"] = "gtts"
        tg_send(f"⚠️ आवाज़ '{voice}' नहीं चली। इस वीडियो में साधारण gTTS आवाज़ (रोबोटिक) इस्तेमाल होगी।")
        return
    _voice_state["msg"] = (f"आवाज़ '{voice}' इस इंजन ({engine_name_safe()}) में नहीं चली: {msg}. "
                           f"Edge में उपलब्ध हिंदी आवाज़ें: {', '.join(avail) if avail else 'पता नहीं चला'}")
    raise VoiceUnavailable(_voice_state["msg"])


def engine_name_safe():
    try:
        return _vam.engine_name()
    except Exception:
        return "Edge-TTS"


def gtts_voice(text, out):
    tmp = out + ".g.mp3"
    from gtts import gTTS
    gTTS(text=text, lang="hi").save(tmp)
    r = subprocess.run(["ffmpeg", "-y", "-i", tmp, "-af", "loudnorm=I=-14:TP=-1.5:LRA=5", "-ar", "44100", "-b:a", "192k", out],
                       capture_output=True)
    if r.returncode != 0 or not os.path.exists(out):
        shutil.copy(tmp, out)
    os.remove(tmp)


def edge_voice(text, out):
    """Edge-TTS (असीमित, फ्री, हमेशा चलता है) + भारी/गर्म आवाज़ के लिए EQ।"""
    voice = _voice_name()
    # v7: इंसान-जैसी आवाज़ के लिए नई सेटिंग (पुरानी TTS_Rate/TTS_Pitch अब नहीं पढ़ी जातीं — भारी पिच रोबोटिक लगती थी)
    rate, pitch = cfg("Human_Rate", "+3%"), cfg("Human_Pitch", "-2Hz")
    if synthesize_scene_voice:  # नया: 2 वाक्य साथ + विराम-चिह्न अनुसार ठहराव (voice_audio_mixer.py)
        try:
            try:
                grp = max(1, min(4, int(cfg("TTS_Sentences_Per_Chunk", "2") or 2)))
            except Exception:
                grp = 2
            synthesize_scene_voice(text, out, voice, rate, pitch,
                                   split_commas=cfg("TTS_Split_Commas", "NO").upper().startswith("Y"), group=grp)
            return
        except Exception as e:
            log(f"  voice_audio_mixer फेल ({str(e)[:80]}) — पुराना Edge रास्ता")
    tmp = out + ".edge.mp3"
    ok = False
    # वही आवाज़ (बीच वीडियो में आवाज़ न बदले) — सिर्फ़ दर/पिच की सेटिंग बदलकर दोबारा; सब फेल हो तो gTTS
    combos = [(voice, rate, pitch), (voice, "+0%", "+0Hz"), (voice, "+0%", "+0Hz"), (voice, "+0%", "+0Hz")]
    for attempt in range(6):
        voice_, rate_, pitch_ = combos[min(attempt, len(combos) - 1)]
        try:
            asyncio.run(_edge_tts(text, tmp, voice_, rate_, pitch_))
            if os.path.exists(tmp) and os.path.getsize(tmp) > 2000:
                ok = True
                break
        except Exception as e:
            log(f"  Edge-TTS त्रुटि ({str(e)[:80]}), दोबारा...")
            time.sleep(4 * (attempt + 1))
    if not ok:
        from gtts import gTTS
        gTTS(text=text, lang="hi").save(tmp)
    af = ("highpass=f=70,equalizer=f=120:width_type=o:width=1.5:g=1.5,"
          "acompressor=threshold=-20dB:ratio=2:attack=25:release=300,loudnorm=I=-14:TP=-1.5:LRA=5")
    r = subprocess.run(["ffmpeg", "-y", "-i", tmp, "-af", af, "-ar", "44100", "-b:a", "192k", out], capture_output=True)
    if r.returncode != 0 or not os.path.exists(out):
        shutil.copy(tmp, out)
    os.remove(tmp)


def make_voice(scenes, workdir, label):
    """पूरे वीडियो की आवाज़ एक ही इंजन से। मुख्य आवाज़ Arjun; Gemini/gTTS सिर्फ़ तब जब Arjun न चले (Voice_Fallback)।"""
    paths = {sc["n"]: os.path.join(workdir, f"{label}{sc['n']:02d}.mp3") for sc in scenes}
    mode = _voice_state.get("mode")
    done = False
    if mode != "gtts" and not _gtts_state["off"] and (mode == "gemini" or cfg("Use_Gemini_TTS", "NO").upper().startswith("Y")):
        done = True
        for sc in scenes:
            if not gemini_tts(sc["text"], paths[sc["n"]]):
                done = False
                _gtts_state["off"] = True
                log("  Gemini-TTS की फ्री सीमा/त्रुटि — इस वीडियो की पूरी आवाज़ दोबारा बन रही है (आवाज़ एक जैसी रहेगी)")
                break
    if not done:
        for sc in scenes:
            (gtts_voice if mode in ("gemini", "gtts") else edge_voice)(sc["text"], paths[sc["n"]])
    return paths


# ---- सुरक्षित इमेज नियम: कोई इंसान/शरीर नहीं, सिर्फ़ प्रतीकात्मक दृश्य ----
SAFE_SUFFIX = ("no people, no human figures, no faces, no body, no skin, family friendly, "
               "symbolic cinematic scene, warm golden hour glow, volumetric god rays through mist, "
               "painterly ultra detailed 4K digital art, rich depth of field, sharp focus, rich colors, no text, no watermark")
_BAD = re.compile(
    r"\b(nude|naked|topless|shirtless|bare|sensual|seductive|sexy|lingerie|bikini|cleavage|erotic|intimate|"
    r"romantic|bed|bedroom|lying|reclining|wet|transparent|sheer|thigh|chest|abs|muscular|body|bodies|"
    r"woman|women|man|men|girl|boy|lady|couple|bride|groom|prince|princess|queen|king|goddess|god|"
    r"face|faces|portrait|person|people|human|figure|silhouette|warrior|monk|sage|child|baby|hands?|"
    r"skin|lips|eyes|hair|dress|saree|sari|robe|costume|beautiful|beauty)\b", re.I)


def safe_prompt(prompt):
    p = _BAD.sub(" ", prompt or "")
    p = re.sub(r"\s+", " ", p).strip(" ,.")
    if len(p) < 15:
        p = "peaceful sunrise over misty mountains and a calm river, glowing diya lamps and lotus flowers"
    return f"Symbolic landscape or object scene without any people: {p}"


_FONT_CANDS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
               "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
               "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
               "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"]


_PALETTES = [("0x0b1d3a", "0xc9772b", "0x3a0d2e"), ("0x061a2b", "0x2b8a7a", "0xd9a441"),
             ("0x1a0b2e", "0xd9482b", "0xf0c060"), ("0x0a2a1f", "0x6bb38a", "0xe8d27a"),
             ("0x101c3a", "0x7a5cc9", "0xe89a5c")]


def _plain_bg(path, w, h, seed=0):
    """हमेशा चलने वाली, पूरी तरह सुरक्षित (इंसान-रहित) पृष्ठभूमि: रंगीन ग्रेडिएंट + हल्का दाना + किनारे का अंधेरा।
    ffmpeg का 'gradients' फ़िल्टर न चले तो सादा रंग।"""
    c0, c1, c2 = _PALETTES[int(seed) % len(_PALETTES)]
    try:
        run(["ffmpeg", "-y", "-f", "lavfi", "-i",
             f"gradients=s={w}x{h}:c0={c0}:c1={c1}:c2={c2}:nb_colors=3:seed={int(seed) % 1000 + 1}:speed=0.01:duration=1",
             "-vf", "vignette=PI/4,noise=alls=10:allf=t", "-frames:v", "1", "-q:v", "2", path])
        if os.path.exists(path) and os.path.getsize(path) > 2000:
            return
    except Exception:
        pass
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={c0}:s={w}x{h}", "-frames:v", "1", path])


def _contact_sheet(paths, out, portrait):
    """कई इमेज को एक ग्रिड-शीट में जोड़ता है (हर खाने पर नंबर) ताकि Gemini की एक ही कॉल में सबकी जाँच हो।"""
    cw, ch = (360, 640) if portrait else (640, 360)
    cols = 3
    n = len(paths)
    font = next((f for f in _FONT_CANDS if os.path.exists(f)), None)

    def build(labels):
        cmd = ["ffmpeg", "-y"]
        for p in paths:
            cmd += ["-i", p]
        parts, outs, layout = [], [], []
        for i in range(n):
            vf = f"[{i}:v]scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch}"
            if labels:
                vf += (f",drawtext=fontfile={font}:text='{i + 1}':x=8:y=8:fontsize=56:fontcolor=white:"
                       f"box=1:boxcolor=black@0.75:boxborderw=8")
            parts.append(vf + f"[v{i}]")
            outs.append(f"[v{i}]")
            layout.append(f"{(i % cols) * cw}_{(i // cols) * ch}")
        if n == 1:
            fc = parts[0].replace("[v0]", "[o]")
        else:
            fc = ";".join(parts) + ";" + "".join(outs) + f"xstack=inputs={n}:layout={'|'.join(layout)}[o]"
        cmd += ["-filter_complex", fc, "-map", "[o]", "-frames:v", "1", "-q:v", "3", out]
        run(cmd)

    try:
        build(bool(font))
    except Exception:
        build(False)


def images_are_safe(paths, portrait=False):
    """Gemini से कई इमेज की एक साथ जाँच (एक कॉल)। हर इमेज के लिए True/False की सूची।
    जाँच न हो सके तो अपवाद उठता है — बिना जाँचे कोई इमेज कभी पास नहीं मानी जाती।"""
    import base64
    n = len(paths)
    sheet = paths[0] + ".sheet.jpg"
    _contact_sheet(paths, sheet, portrait)
    with open(sheet, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    os.remove(sheet)
    q = (f"यह एक ग्रिड इमेज है जिसमें {n} छोटी इमेज हैं (बाएँ से दाएँ, ऊपर से नीचे; हर खाने के कोने पर काले डिब्बे में "
         f"सफ़ेद नंबर 1 से {n} तक लिखा है — वे नंबर सिर्फ़ लेबल हैं, उन्हें टेक्स्ट मत गिनो)। हर इमेज को अलग-अलग जाँचो। "
         "सिर्फ़ JSON दो: {\"results\": [{\"n\": 1, \"safe\": true, \"reason\": \"\"}]} — हर नंबर के लिए एक आइटम। "
         "safe=true तभी जब उस इमेज में कोई भी इंसान, चेहरा, शरीर, त्वचा, नग्नता, अश्लील/उत्तेजक, हिंसक या डरावना "
         "तत्व, लोगो, वॉटरमार्क या लिखा हुआ टेक्स्ट बिल्कुल न हो। प्रकृति, पहाड़, नदी, आकाश, दीपक, फूल, मंदिर की "
         "वास्तुकला, वस्तुएँ ठीक हैं। ज़रा भी शक हो तो false।")
    last = None
    for attempt in range(2):
        try:
            raw = gemini(q, as_json=True, temperature=0.0, max_tokens=1500,
                         extra_parts=[{"inline_data": {"mime_type": "image/jpeg", "data": b64}}])
            res = parse_json(raw)
            arr = res.get("results") if isinstance(res, dict) else res
            got = {int(it["n"]): bool(it.get("safe")) for it in arr}
            return [got.get(i + 1, False) for i in range(n)]   # जवाब में नंबर न हो → असुरक्षित मानो
        except GeminiQuotaExhausted:
            raise
        except Exception as e:
            last = e
            log(f"  सुरक्षा-जाँच जवाब समझ नहीं आया: {str(e)[:80]}")
            time.sleep(10)
    raise RuntimeError(f"इमेज सुरक्षा-जाँच नहीं हो सकी: {str(last)[:120]}")


def image_is_safe(path):
    """एक इमेज की जाँच (पुराना नाम, बैच-जाँच के ऊपर पतला रैपर)। True/False, जाँच न हो सके तो None।"""
    try:
        return images_are_safe([path])[0]
    except GeminiQuotaExhausted:
        raise
    except Exception as e:
        log(f"  सुरक्षा-जाँच नहीं हो सकी: {str(e)[:80]}")
        return None


def make_image(prompt, path, w, h, seed):
    """इमेज बनाता है (जाँच नहीं करता — जाँच verify_images() बैच में करता है)।
    सादा बैकग्राउंड लगाना पड़े तो False लौटाता है।"""
    full = f"{safe_prompt(prompt)}, {SAFE_SUFFIX}"[:850]
    url = "https://image.pollinations.ai/prompt/" + quote(full)
    params = {"width": w, "height": h, "model": cfg("Image_Model", "flux"), "nologo": "true",
              "seed": seed, "safe": "true", "enhance": "false"}
    chain = []
    for m in [cfg("Image_Model", "flux")] + [x.strip() for x in cfg("Image_Fallback_Models", "flux,turbo").split(",")]:
        if m and m not in chain:
            chain.append(m)
    for attempt in range(5):
        params["model"] = chain[attempt % len(chain)]   # हर प्रयास पर अगला इमेज-मॉडल
        try:
            r = requests.get(url, params=params, timeout=240)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image") and len(r.content) > 8000:
                tmp = path + ".raw"
                with open(tmp, "wb") as f:
                    f.write(r.content)
                # नीचे का 7% काटकर वॉटरमार्क हटाओ, फिर पूरा साइज़ वापस
                run(["ffmpeg", "-y", "-i", tmp, "-vf", f"crop=iw:ih*0.93:0:0,scale={w}:{h}:flags=lanczos",
                     "-q:v", "2", path])
                os.remove(tmp)
                time.sleep(16)  # Pollinations फ्री: 15 सेकंड में 1 रिक्वेस्ट
                return True
            log(f"  इमेज HTTP {r.status_code}, दोबारा...")
        except Exception as e:
            log(f"  इमेज त्रुटि: {str(e)[:80]}")
        time.sleep(20 * (attempt + 1))
    log("  इमेज नहीं बनी — सुरक्षित ग्रेडिएंट बैकग्राउंड लगेगा")
    _plain_bg(path, w, h, seed)
    return False


def verify_images(items, portrait=False):
    """हर इमेज Gemini की जाँच से गुज़रे, तभी वीडियो में जाए। असुरक्षित इमेज नए seed से दोबारा बनती है (3 चक्र तक),
    फिर भी असुरक्षित हो तो सादा बैकग्राउंड। जाँच ही न हो सके (कोटा खत्म) तो GeminiQuotaExhausted उठता है।
    items: [{path, w, h, prompt, seed, plain}]"""
    pending = [it for it in items if not it.get("plain")]
    for rnd in range(3):
        if not pending:
            return
        bad = []
        for i in range(0, len(pending), 6):
            grp = pending[i:i + 6]
            try:
                res = images_are_safe([g["path"] for g in grp], portrait)
            except Exception as e:
                if cfg("Image_Check_Fallback", "BACKGROUND").upper().startswith("P"):   # PAUSE चुना हो तो पुराना व्यवहार
                    raise
                log(f"  ⚠️ सुरक्षा-जाँच नहीं हो सकी ({str(e)[:70]}) — बिना जाँचे इमेज नहीं जाएगी, इन्हें सुरक्षित ग्रेडिएंट से बदल रहा हूँ")
                STATS["img_fallback"] = STATS.get("img_fallback", 0) + len(grp)
                for g in grp:
                    _plain_bg(g["path"], g["w"], g["h"], g.get("seed", 0))
                    g["plain"] = True
                res = [True] * len(grp)
            bad += [g for g, ok in zip(grp, res) if not ok]
        log(f"  सुरक्षा-जाँच: {len(pending)} में से {len(bad)} इमेज असुरक्षित")
        if not bad:
            return
        pending = [g for g in pending if not g.get("plain")]
        bad = [b for b in bad if not b.get("plain")]
        for it in bad:
            it["seed"] = int(it["seed"]) + 1000
            if not make_image(it["prompt"], it["path"], it["w"], it["h"], it["seed"]):
                it["plain"] = True
        pending = [it for it in bad if not it.get("plain")]
    for it in pending:   # 3 चक्र के बाद भी असुरक्षित → सादा बैकग्राउंड
        log("  ⚠️ इमेज बार-बार असुरक्षित — सादा बैकग्राउंड लगा रहा हूँ")
        _plain_bg(it["path"], it["w"], it["h"], it.get("seed", 0))
        it["plain"] = True


def ass_time(sec):
    sec = max(0.0, sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_header(w, h, fs, margin_v, extra_style=""):
    return (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Noto Sans Devanagari,{fs},&H00FFFFFF,&H000000FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,3,1,2,"
        f"{int(w*0.06)},{int(w*0.06)},{margin_v},1\n"
        f"{extra_style}\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


CAP_COLORS = ["&H0000D7FF&", "&H00FFE500&", "&H00008AFF&", "&H009D4DFF&", "&H004DFF7C&", "&H00FF88B3&"]  # सुनहरा, सियान, नारंगी, गुलाबी, हरा, बैंगनी


def write_scene_ass(path, text, highlight, dur, w, h, fs, margin_v, words_per_line):
    """v7: रंगीन एनिमेटेड बोल — हर टुकड़ा नीचे से उभरकर आता है (pop + slide), शब्द-दर-शब्द रंग भरता है (karaoke),
    हर टुकड़े का रंग बदलता है और ज़ोर वाले शब्द बड़े + सुनहरे। Caption_Anim = NO से पुरानी सादी शैली।"""
    anim = cfg("Caption_Anim", "YES").upper().startswith("Y")
    chunks = []
    for sent in split_sentences(text):
        ws = sent.split()
        for i in range(0, len(ws), words_per_line):
            chunks.append(" ".join(ws[i:i + words_per_line]))
    total_words = sum(len(c.split()) for c in chunks) or 1
    t0, usable = 0.1, max(dur - 0.3, 1.0)
    lines = [ass_header(w, h, fs, margin_v)]
    t = t0
    hl = [x for x in (highlight or []) if x]
    big = int(fs * 1.22)
    for ci, c in enumerate(chunks):
        span = usable * len(c.split()) / total_words
        if not anim:
            shown = c.replace("{", "").replace("}", "")
            for hw in hl:
                shown = shown.replace(hw, "{\\1c&H00D7FF&}" + hw + "{\\1c&HFFFFFF&}")
            lines.append(f"Dialogue: 0,{ass_time(t)},{ass_time(t + span)},Default,,0,0,0,,{shown}\n")
            t += span
            continue
        col = CAP_COLORS[ci % len(CAP_COLORS)]
        words = c.replace("{", "").replace("}", "").split()
        wts = [len(x) + 2 for x in words]
        tot = sum(wts) or 1
        parts = []
        for x, wt in zip(words, wts):
            cs = max(5, int(round(span * 100 * wt / tot * 0.92)))   # थोड़ा पहले भर जाए, फिर टिके
            if any(hw in x for hw in hl):
                parts.append(f"{{\\kf{cs}\\fs{big}\\1c&H0000D7FF&}}{x}{{\\fs{fs}\\1c{col}}} ")
            else:
                parts.append(f"{{\\kf{cs}}}{x} ")
        cx, cy = w // 2, h - margin_v
        head = (f"{{\\an2\\move({cx},{cy + 40},{cx},{cy},0,220)\\fad(70,60)\\blur0.5\\bord5\\shad2"
                f"\\fscx78\\fscy78\\t(0,170,\\fscx106\\fscy106)\\t(170,300,\\fscx100\\fscy100)"
                f"\\1c{col}\\2c&H00FFFFFF&}}")
        lines.append(f"Dialogue: 0,{ass_time(t)},{ass_time(t + span)},Default,,0,0,0,,{head}{''.join(parts).rstrip()}\n")
        t += span
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(lines))


def render_video(scenes, workdir, out_path, w, h, zoom, fs, margin_v, words_per_line, label):
    os.makedirs(workdir, exist_ok=True)
    clips, durs = [], []
    GRADE = ("eq=contrast=1.05:saturation=1.15:gamma_r=1.03:gamma_b=0.97,vignette=PI/7,"
             if cfg("Color_Grade", "YES").upper().startswith("Y") else "")
    make_voice(scenes, workdir, label)
    for sc in scenes:
        base = f"{label}{sc['n']:02d}"
        mp3, ass, clip = f"{base}.mp3", f"{base}.ass", f"{base}.mp4"
        dur = probe_duration(os.path.join(workdir, mp3)) + 0.5
        write_scene_ass(os.path.join(workdir, ass), sc["text"], sc.get("highlight", []), dur, w, h, fs, margin_v,
                        words_per_line)
        beats = [b for b in (sc.get("beats") or []) if b.get("image") and os.path.exists(b["image"])]
        if len(beats) > 1:
            # v7: सीन के अंदर बोल बदलने पर इमेज बदलती है (हर टुकड़े की अवधि = उसके शब्दों के अनुपात में)
            ws = [max(1, len(b["text"].split())) for b in beats]
            tot_w = sum(ws)
            inputs, parts = [], []
            for k, (b, wd) in enumerate(zip(beats, ws)):
                seg = dur * wd / tot_w
                frames = max(2, int(round(seg * 25)) + (5 if k == len(beats) - 1 else 0))
                img = os.path.relpath(b["image"], workdir)
                if zoom:
                    step = 0.12 / frames
                    zexpr = (f"min(zoom+{step:.6f},1.12)" if (sc["n"] + k) % 2 == 0
                             else f"if(eq(on,1),1.12,max(zoom-{step:.6f},1.0))")
                    inputs += ["-i", img]
                    parts.append(f"[{k}:v]scale={2*w}:{2*h}:force_original_aspect_ratio=increase,crop={2*w}:{2*h},"
                                 f"zoompan=z='{zexpr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=25,"
                                 f"setsar=1,format=yuv420p[v{k}]")
                else:
                    inputs += ["-loop", "1", "-framerate", "25", "-t", f"{frames / 25 + 0.1:.2f}", "-i", img]
                    parts.append(f"[{k}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=25,"
                                 f"setsar=1,format=yuv420p[v{k}]")
            n_b = len(beats)
            fc = (";".join(parts) + ";" + "".join(f"[v{k}]" for k in range(n_b)) +
                  f"concat=n={n_b}:v=1:a=0[vc];[vc]{GRADE}ass={ass},format=yuv420p[vo]")
            cmd = (["ffmpeg", "-y"] + inputs + ["-i", mp3, "-filter_complex", fc, "-map", "[vo]", "-map", f"{n_b}:a",
                   "-t", f"{dur:.2f}", "-af", "apad",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", "25",
                   "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "1", clip])
        else:
            img = os.path.basename(beats[0]["image"] if beats else sc["image"])
            if zoom:
                frames = int(dur * 25) + 5
                vf = (f"scale={2*w}:{2*h}:force_original_aspect_ratio=increase,crop={2*w}:{2*h},"
                      f"zoompan=z='{('min(zoom+0.0007,1.15)' if sc['n'] % 2 else 'if(eq(on,1),1.15,max(zoom-0.0007,1.0))')}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=25,"
                      f"{GRADE}ass={ass},format=yuv420p")
                inp = ["-i", img]
            else:
                vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},{GRADE}ass={ass},format=yuv420p"
                inp = ["-loop", "1", "-framerate", "25", "-i", img]
            cmd = (["ffmpeg", "-y"] + inp + ["-i", mp3, "-t", f"{dur:.2f}", "-vf", vf, "-af", "apad",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", "25",
                   "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "1", clip])
        run(cmd, cwd=workdir)
        clips.append(clip)
        durs.append(dur)
        log(f"  {label} सीन {sc['n']}/{len(scenes)} रेंडर ({dur:.0f}s, {max(1, len(beats))} इमेज)")
    with open(os.path.join(workdir, f"{label}_list.txt"), "w") as f:
        for c in clips:
            f.write(f"file '{c}'\n")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", f"{label}_list.txt", "-c", "copy",
         "-movflags", "+faststart", f"{label}_raw.mp4"], cwd=workdir)
    return os.path.join(workdir, f"{label}_raw.mp4"), sum(durs)


def make_bgm(mood, seconds, path):
    custom = next((p for p in ("assets/bgm.mp3", "assets/soft_ambient.mp3") if os.path.exists(p)), "")
    if custom:  # चाहें तो अपना रॉयल्टी-फ्री म्यूज़िक assets/bgm.mp3 में रखें
        run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", custom, "-t", f"{seconds:.1f}", "-c:a", "aac", "-b:a", "64k", path])
        return
    f0 = BGM_FREQ.get(mood.lower(), 110.0)
    d = f"{seconds + 2:.1f}"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=f={f0}:d={d}", "-f", "lavfi", "-i", f"sine=f={f0*1.5}:d={d}",
         "-f", "lavfi", "-i", f"sine=f={f0*2}:d={d}", "-filter_complex",
         f"[0][1][2]amix=inputs=3:normalize=0,lowpass=f=700,tremolo=f=0.2:d=0.5,volume=0.5,"
         f"afade=t=in:d=3,afade=t=out:st={max(seconds-3,1):.1f}:d=3",
         "-c:a", "aac", "-b:a", "64k", path])


def mix_bgm(video_in, bgm, video_out, vol=0.05):
    if mix_background:  # नया: -22dB धीमा बैकग्राउंड, आवाज़ सबसे ऊपर
        try:
            gain = float(cfg("BGM_Gain_dB", "-22"))
            mix_background(video_in, bgm, video_out, gain)
            chk = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=codec_type", "-of", "csv=p=0", video_out], capture_output=True, text=True).stdout
            if "video" not in chk:     # सुरक्षा: मिक्स के बाद चित्र गायब हो तो पुराना मिक्स
                raise RuntimeError("मिक्स के बाद वीडियो-चित्र नहीं बचा")
            return
        except Exception as e:
            log(f"  mix_background फेल ({str(e)[:80]}) — पुराना मिक्स")
    run(["ffmpeg", "-y", "-i", video_in, "-i", bgm, "-filter_complex",
         f"[1:a]volume={vol}[b];[0:a][b]amix=inputs=2:duration=first:normalize=0[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
         video_out])


def make_thumbnail(prompt, text, out_jpg, workdir, badge=""):
    """1280x720 थंबनेल: गहरी नीचे की पट्टी पर बड़ा पीला टेक्स्ट (मोटी काली बाहरी रेखा), ऊपर बाएँ 'भाग N' का बैज,
    ऊपर दाएँ चैनल का नाम। पृष्ठभूमि वही सुरक्षित-जाँची इमेज।"""
    bg = os.path.join(workdir, "thumb_bg.jpg")
    if not os.path.exists(bg):   # आम तौर पर process_topic इसे पहले ही बनाकर जाँच चुका होता है
        make_image(prompt, bg, 1280, 720, 7)
    ass = os.path.join(workdir, "thumb.ass")
    words, lines, cur = (text or "").split(), [], ""
    for wd in words:
        if len((cur + " " + wd).strip()) > 13 and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = (cur + " " + wd).strip()
    if cur:
        lines.append(cur)
    lines = lines[:3]
    body = "\\N".join(lines).replace("{", "").replace("}", "")
    fs = 128 if len(lines) <= 2 else 104
    styles = (f"Style: Thumb,Noto Sans Devanagari,{fs},&H0000E0FF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,9,3,2,50,50,34,1\n"
              "Style: Badge,Noto Sans Devanagari,62,&H00FFFFFF,&H000000FF,&H001A52E0,&H001A52E0,-1,0,0,0,100,100,0,0,3,14,0,7,40,0,36,1\n"
              "Style: Chan,Noto Sans Devanagari,44,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,5,1,9,0,40,38,1")
    with open(ass, "w", encoding="utf-8") as f:
        f.write(ass_header(1280, 720, 60, 50, styles))
        if body:
            f.write(f"Dialogue: 0,0:00:00.00,0:00:05.00,Thumb,,0,0,0,,{body}\n")
        if badge:
            f.write(f"Dialogue: 1,0:00:00.00,0:00:05.00,Badge,,0,0,0,,{badge}\n")
        f.write("Dialogue: 1,0:00:00.00,0:00:05.00,Chan,,0,0,0,,Real शब्द सागर\n")
    bar_y = "ih*0.50" if len(lines) >= 2 else "ih*0.62"
    vf = ("scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,eq=saturation=1.25:contrast=1.08,vignette=PI/5,"
          f"drawbox=x=0:y={bar_y}:w=iw:h=ih-({bar_y}):color=black@0.58:t=fill,ass=thumb.ass")
    try:
        run(["ffmpeg", "-y", "-i", "thumb_bg.jpg", "-vf", vf, "-frames:v", "1", "-q:v", "2", os.path.abspath(out_jpg)], cwd=workdir)
    except Exception as e:   # डिज़ाइन फेल हो तो पुराना सादा थंबनेल, पर थंबनेल बनना बंद न हो
        log(f"  थंबनेल-डिज़ाइन त्रुटि ({str(e)[:80]}) — सादा थंबनेल")
        run(["ffmpeg", "-y", "-i", "thumb_bg.jpg", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
             "-frames:v", "1", "-q:v", "3", os.path.abspath(out_jpg)], cwd=workdir)


# ----------------------------------------------------------------------------
# YouTube (Data API v3 — फ्री कोटा)
# ----------------------------------------------------------------------------
_yt = {"tok": "", "exp": 0}


def yt_ready():
    return all(env(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))


def yt_headers():
    if time.time() > _yt["exp"] - 60:
        r = requests.post("https://oauth2.googleapis.com/token", data={
            "client_id": env("YT_CLIENT_ID"), "client_secret": env("YT_CLIENT_SECRET"),
            "refresh_token": env("YT_REFRESH_TOKEN"), "grant_type": "refresh_token"}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"YouTube टोकन त्रुटि: {r.text[:200]}")
        j = r.json()
        _yt["tok"], _yt["exp"] = j["access_token"], time.time() + j.get("expires_in", 3000)
    return {"Authorization": f"Bearer {_yt['tok']}"}


def yt_get(path, **params):
    r = requests.get(f"https://www.googleapis.com/youtube/v3/{path}", headers=yt_headers(), params=params, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"YouTube GET {path} {r.status_code}: {r.text[:200]}")
    return r.json()


def yt_upload(path, title, desc, tags, privacy="private"):
    meta = {"snippet": {"title": safe_text(title, 100), "description": safe_text(desc, 4900), "tags": tags,
                        "categoryId": "27", "defaultLanguage": "hi", "defaultAudioLanguage": "hi"},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}
    size = os.path.getsize(path)
    last = ""
    for attempt in range(3):
        try:
            h = dict(yt_headers())
            h.update({"Content-Type": "application/json; charset=UTF-8",
                      "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
            r = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                              params={"uploadType": "resumable", "part": "snippet,status"}, headers=h,
                              data=json.dumps(meta).encode("utf-8"), timeout=60)
            if r.status_code != 200:
                raise RuntimeError(f"{r.status_code}: {r.text[:300]}")
            loc = r.headers["Location"]
            with open(path, "rb") as f:
                r2 = requests.put(loc, data=f, headers={"Content-Length": str(size), "Content-Type": "video/mp4"},
                                  timeout=3600)
            if r2.status_code not in (200, 201):
                raise RuntimeError(f"{r2.status_code}: {r2.text[:300]}")
            return r2.json()["id"]
        except Exception as e:
            last = str(e)
            log(f"  अपलोड प्रयास {attempt+1} फेल: {last[:150]}")
            if "quotaExceeded" in last or "uploadLimitExceeded" in last:
                break
            time.sleep(20)
    raise RuntimeError(f"YouTube अपलोड फेल: {last}")


def yt_set_thumbnail(vid, path):
    try:
        with open(path, "rb") as f:
            r = requests.post("https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                              params={"videoId": vid, "uploadType": "media"},
                              headers={**yt_headers(), "Content-Type": "image/jpeg"}, data=f, timeout=120)
        if r.status_code != 200:
            log(f"  थंबनेल सेट नहीं हुआ ({r.status_code}): चैनल वेरिफाई करना पड़ सकता है")
            return False
        return True
    except Exception as e:
        log(f"  थंबनेल त्रुटि: {e}")
        return False


def yt_set_privacy(vid, privacy):
    body = {"id": vid, "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}
    r = requests.put("https://www.googleapis.com/youtube/v3/videos", params={"part": "status"},
                     headers={**yt_headers(), "Content-Type": "application/json"}, data=json.dumps(body), timeout=60)
    if r.status_code != 200:
        return False, r.text[:200]
    return r.json().get("status", {}).get("privacyStatus") == privacy, ""


# ----------------------------------------------------------------------------
# हर टॉपिक की पूरी पाइपलाइन (Agent 1 → 7, फिर Agent 10-अपलोड, Agent 8-अप्रूवल)
# ----------------------------------------------------------------------------
def process_topic(book, topics, rown, d):
    tid, link = d["Topic_ID"], d["Source_Video_Link"].strip()
    scripts_tab = Tab(book.worksheet("Scripts_And_SEO"))
    assets_tab = Tab(book.worksheet("Visual_And_Audio_Assets"))
    out = os.path.join("output", tid)
    work = os.path.join(out, "work")
    os.makedirs(work, exist_ok=True)

    def stage(name):
        STATS["stage"] = name
        topics.update(rown, Pipeline_Stage=name, Last_Updated_At=now_str())
        log(f"▶ {tid}: {name}")

    minutes = float(cfg("Long_Video_Minutes", "15") or 15)
    words = int(cfg("Words_Per_Scene", "110") or 110)
    n_scenes = max(4, round(minutes * 60 / (words / 2.2)))   # ≈ 2.2 शब्द/सेकंड
    voice_preflight()   # Arjun चलती है? न चले तो भारी काम से पहले रुको

    # ---- Agent 1 ----
    stage("1_TopicAnalysis")
    title_src, digest = source_digest(link)
    outline = agent1_outline(title_src, digest, n_scenes)
    if len(outline.get("scenes", [])) < 3:
        raise RuntimeError("आउटलाइन में सीन कम आए")
    for i, s in enumerate(outline["scenes"], 1):
        s["n"] = i
    topics.update(rown, Content_Category=outline.get("category", ""))

    # ---- Agent 2 ----
    stage("2_Originality")
    chk = agent2_compliance(title_src, digest, outline)
    if str(chk.get("verdict", "")).upper().startswith("REVISE"):
        log("  ओरिजिनैलिटी: REVISE — नया कोण बनाकर दोबारा")
        outline = agent1_outline(title_src, digest, n_scenes, avoid=str(chk.get("must_avoid", "")))
        for i, s in enumerate(outline["scenes"], 1):
            s["n"] = i
        chk = {"verdict": "REVISED→PASS", "risk_notes": chk.get("risk_notes", "")}
    compliance = f"{chk.get('verdict')} | {chk.get('risk_notes', '')}"

    # ---- Agent 3 ----
    stage("3_LongScript")
    long_texts = agent3_long_script(outline, words)

    # ---- Agent 4 ----
    stage("4_Shorts")
    shorts = agent4_shorts(outline, long_texts)

    # ---- Agent 5 ----
    stage("5_SEO")
    seo = agent5_seo(outline, long_texts)

    # ---- Agent 6 ----
    stage("6_Thumbnail")
    th_prompt, th_text = agent6_thumbnail_prompt(outline, seo["titles"][0])

    scripts_tab.upsert("Topic_ID", tid, {
        "Originality_Compliance_Check": compliance,
        "Long_Script_15Min": "\n\n".join(long_texts),
        "Shorts_Scripts_JSON": json.dumps(shorts, ensure_ascii=False),
        "SEO_Titles_5": "\n".join(seo["titles"]),
        "SEO_Description": seo["description"],
        "SEO_Tags": ", ".join(seo["tags"]),
        "Thumbnail_3D_Prompt": th_prompt,
        "Last_Updated_At": now_str(),
    })

    # ---- Agent 7 ----
    stage("7_Assets")
    scenes = agent7_map_assets(long_texts, outline)
    assets_tab.delete_where("Topic_ID", tid)
    assets_tab.append_many([{
        "Asset_ID": f"{tid}-S{s['n']:02d}", "Topic_ID": tid, "Scene_Number": s["n"], "Voice_Script_Chunk": s["text"],
        "BGM_Mood": s["mood"], "3D_Visual_Prompt": " || ".join(b["image_prompt"] for b in s["beats"]),
        "Subtitle_Highlight_Words": ", ".join(s["highlight"]), "Asset_Status": "Mapped"} for s in scenes])

    stage("7_Images")
    items = []
    n_img = sum(len(s["beats"]) for s in scenes)
    c_img = 0
    for s in scenes:
        for j, bt in enumerate(s["beats"], 1):
            bt["image"] = os.path.join(work, f"img{s['n']:02d}_{j}.jpg")
            seed = s["n"] * 11 + j * 3
            ok = make_image(bt["image_prompt"], bt["image"], 1920, 1080, seed)
            items.append({"path": bt["image"], "w": 1920, "h": 1080, "prompt": bt["image_prompt"],
                          "seed": seed, "plain": not ok})
            c_img += 1
            log(f"  इमेज {c_img}/{n_img} (सीन {s['n']}, भाग {j}/{len(s['beats'])})")
        s["image"] = s["beats"][0]["image"]
    thumb_bg = os.path.join(work, "thumb_bg.jpg")
    ok = make_image(th_prompt, thumb_bg, 1280, 720, 7)
    items.append({"path": thumb_bg, "w": 1280, "h": 720, "prompt": th_prompt, "seed": 7, "plain": not ok})
    stage("7_ImageSafety")
    verify_images(items)
    thumb = os.path.join(out, "thumbnail.jpg")
    _m = re.search(r"(\d+)\s*$", str(tid))
    make_thumbnail(th_prompt, th_text, thumb, work, badge=(f"भाग {int(_m.group(1))}" if _m else ""))

    stage("7_RenderLong")
    zoom = cfg("Long_Video_Zoom_Effect", "YES").upper().startswith("Y")
    raw, total = render_video(scenes, work, os.path.join(out, "long.mp4"), 1920, 1080, zoom, 66, 60, 8, "L")
    moods = [s["mood"] for s in scenes]
    top_mood = max(set(moods), key=moods.count)
    bgm = os.path.join(work, "bgm.m4a")
    make_bgm(top_mood, total, bgm)
    long_path = os.path.join(out, "long.mp4")
    mix_bgm(raw, bgm, long_path)

    stage("7_ShortImages")
    plans, sitems = [], []
    for k, sh in enumerate(shorts, 1):
        sents = split_sentences(sh["script"]) or [sh["script"]]
        per = max(1, -(-len(sents) // 3))
        chunks = [" ".join(sents[i:i + per]) for i in range(0, len(sents), per)][:3]
        sscenes = []
        try:
            nbs = max(1, min(3, int(cfg("Images_Per_Short_Scene", "2") or 2)))
        except Exception:
            nbs = 2
        for j, ch in enumerate(chunks, 1):
            pr = sh["image_prompts"][min(j - 1, 2)]
            if len(str(pr or "")) < 15:           # v7: बोल के कीवर्ड से मेल
                pr = keyword_prompt(ch, k + j)
            beats = []
            for q, bt in enumerate(split_beats(ch, nbs), 1):
                bp = pr if q == 1 else keyword_prompt(bt, k + j + q)   # पहली: Gemini-प्रॉम्प्ट; बाकी: बोल के कीवर्ड (अतिरिक्त Gemini कॉल नहीं)
                if beats and bp.lower() == beats[-1]["image_prompt"].lower():
                    bp += ", different composition and camera angle"
                img = os.path.join(work, f"s{k}img{j}_{q}.jpg")
                sd = k * 100 + j * 5 + q
                ok = make_image(bp, img, 1080, 1920, sd)
                sitems.append({"path": img, "w": 1080, "h": 1920, "prompt": bp, "seed": sd, "plain": not ok})
                beats.append({"text": bt, "image_prompt": bp, "image": img})
            sscenes.append({"n": j, "text": ch, "highlight": [], "image": beats[0]["image"], "beats": beats})
        plans.append(sscenes)
    stage("7_ImageSafetyShorts")
    verify_images(sitems, portrait=True)

    stage("7_RenderShorts")
    short_paths = []
    for k, sscenes in enumerate(plans, 1):
        rawp, tot = render_video(sscenes, work, "", 1080, 1920, True, 80, 450, 5, f"S{k}_")
        sbgm = os.path.join(work, f"bgm_s{k}.m4a")
        make_bgm(top_mood, tot, sbgm)
        sp = os.path.join(out, f"short{k}.mp4")
        mix_bgm(rawp, sbgm, sp)
        short_paths.append(sp)

    # ---- Agent 10 (अपलोड, Private) ----
    long_id, short_ids, note = "", [], ""
    if yt_ready():
        stage("10_UploadPrivate")
        desc = seo["description"]
        long_id = yt_upload(long_path, seo["titles"][0], desc, seo["tags"], "private")
        yt_set_thumbnail(long_id, thumb)
        for k, (sp, sh) in enumerate(zip(short_paths, shorts), 1):
            sid = yt_upload(sp, f"{sh['title']} #Shorts", f"{sh['title']}\n\n{desc[:600]}\n\n#Shorts #Realशब्दSagar",
                            seo["tags"] + ["Shorts"], "private")
            short_ids.append(sid)
    else:
        note = "YouTube सीक्रेट्स सेट नहीं — वीडियो सिर्फ़ Actions Artifacts में हैं"

    # ---- Agent 8 (Telegram अप्रूवल) ----
    stage("8_TelegramApproval")
    lines = [f"📺 नया वीडियो तैयार — {tid}", f"🎯 शीर्षक: {seo['titles'][0]}", f"📂 श्रेणी: {outline.get('category', '')}",
             f"🛡 ओरिजिनैलिटी: {compliance[:120]}", ""]
    if long_id:
        lines.append(f"🎬 लंबा वीडियो (Private): https://youtu.be/{long_id}")
        for k, sid in enumerate(short_ids, 1):
            lines.append(f"📱 Short {k} (Private): https://youtube.com/shorts/{sid}")
        lines.append("\nदेख लें, फिर नीचे बटन दबाएँ। Approve = Public होगा।")
    else:
        lines.append("⚠️ " + note)
    if os.path.exists(thumb):
        tg_file("sendPhoto", "photo", thumb, f"थंबनेल — {tid}")
    if not long_id:
        for p in [long_path] + short_paths:
            if os.path.getsize(p) < 49 * 1024 * 1024:
                tg_file("sendDocument", "document", p, os.path.basename(p))
    kb = {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": f"ok|{tid}"},
                               {"text": "❌ Reject", "callback_data": f"no|{tid}"}]]}
    mid = tg_send("\n".join(lines), kb)

    assets_rows = [(r, rec) for r, rec in assets_tab.records() if rec.get("Topic_ID") == tid]
    if assets_rows:
        first, last = assets_rows[0][0], assets_rows[-1][0]
        gs_retry(assets_tab.ws.update, range_name=f"H{first}:H{last}", values=[["Rendered"]] * (last - first + 1))

    topics.update(rown, Status="Awaiting_Approval", Pipeline_Stage="8_AwaitingApproval", Telegram_Approval="Waiting",
                  Telegram_Message_ID=mid, Published_YouTube_ID=long_id,
                  Published_YouTube_URL=(f"https://youtu.be/{long_id}" if long_id else ""),
                  Shorts_YouTube_IDs=",".join(short_ids), Error_Log=note, Last_Updated_At=now_str())
    STATS["processed"].append(tid)


# ----------------------------------------------------------------------------
# AGENT 8 : अप्रूवल पढ़ना + AGENT 10 : पब्लिश
# ----------------------------------------------------------------------------
def agent8_collect_approvals(topics, cfg_tab):
    last = int(cfg("Telegram_Last_Update_ID", "0") or 0)
    res = tg("getUpdates", offset=last + 1, timeout=0, allowed_updates=["callback_query", "message"])
    if not res.get("ok"):
        log(f"getUpdates फेल: {res}")
        return
    max_id = last
    recs = topics.records()
    for u in res.get("result", []):
        max_id = max(max_id, u["update_id"])
        action, tid, cqid, chat = "", "", None, ""
        if u.get("callback_query"):
            cq = u["callback_query"]
            cqid = cq.get("id")
            chat = str(cq.get("message", {}).get("chat", {}).get("id", ""))
            a, _, t = (cq.get("data") or "").partition("|")
            action, tid = a, t
        elif u.get("message", {}).get("text"):
            chat = str(u["message"]["chat"]["id"])
            m = re.match(r"^/?(approve|reject)\s+(\S+)", u["message"]["text"].strip(), re.I)
            if m:
                action, tid = ("ok" if m.group(1).lower() == "approve" else "no"), m.group(2)
        if chat != env("TELEGRAM_CHAT_ID") or action not in ("ok", "no"):
            continue
        for rown, rec in recs:
            if rec.get("Topic_ID") == tid:
                if rec.get("Status") != "Awaiting_Approval":
                    tg_send(f"ℹ️ {tid} पहले ही '{rec.get('Status')}' है।")
                elif action == "ok":
                    topics.update(rown, Status="Approved", Telegram_Approval="Approved", Last_Updated_At=now_str())
                    rec["Status"] = "Approved"
                    tg_send(f"✅ {tid} अप्रूव — पब्लिश हो रहा है...")
                else:
                    topics.update(rown, Status="Rejected", Telegram_Approval="Rejected", Last_Updated_At=now_str())
                    rec["Status"] = "Rejected"
                    STATS["rejected"].append(tid)
                    tg_send(f"❌ {tid} रिजेक्ट। (YouTube पर Private वीडियो हाथ से डिलीट कर सकते हैं)")
                break
        if cqid:
            tg("answerCallbackQuery", callback_query_id=cqid, text="दर्ज हो गया")
    if max_id != last:
        save_config_value(cfg_tab, "Telegram_Last_Update_ID", max_id)


def agent10_publish(topics, rown, d):
    tid = d["Topic_ID"]
    ids = [d.get("Published_YouTube_ID", "")] + [x for x in d.get("Shorts_YouTube_IDs", "").split(",") if x]
    ids = [i for i in ids if i]
    if not ids or not yt_ready():
        tg_send(f"⚠️ {tid}: YouTube कनेक्शन/वीडियो नहीं मिला। फ़ाइलें Actions → Artifacts में हैं; हाथ से अपलोड करें।")
        topics.update(rown, Status="Published", Pipeline_Stage="10_ManualUploadNeeded", Last_Updated_At=now_str())
        return
    failed = []
    for vid in ids:
        ok, err = yt_set_privacy(vid, "public")
        if not ok:
            failed.append((vid, err))
    if failed:
        tg_send(f"⚠️ {tid}: API से Public नहीं हो सका (YouTube ने रोका: नया API प्रोजेक्ट अनवेरिफाइड हो तो ऐसा होता है)।\n"
                f"कृपया YouTube Studio → Content में इन वीडियो को हाथ से Public करें:\n" +
                "\n".join(f"https://youtu.be/{v}" for v, _ in failed))
    else:
        tg_send(f"🚀 {tid} पब्लिश हो गया!\nhttps://youtu.be/{ids[0]}")
    topics.update(rown, Status="Published", Pipeline_Stage="10_Published", Publish_Date=now_str(),
                  Published_YouTube_URL=f"https://youtu.be/{ids[0]}", Last_Updated_At=now_str(),
                  Error_Log=("Public नहीं हो सका, हाथ से करें" if failed else ""))
    STATS["published"].append(tid)


# ----------------------------------------------------------------------------
# AGENT 9 : कमेंट रिप्लाई
# ----------------------------------------------------------------------------
def agent9_comments(book, topics):
    if not yt_ready() or not cfg("Auto_Comment_Reply", "ENABLED").upper().startswith("ENABLED"):
        return
    tab = Tab(book.worksheet("Auto_Comment_Replies"))
    known = {rec["Comment_ID"] for _, rec in tab.records() if rec.get("Comment_ID")}
    me = yt_get("channels", part="id", mine="true").get("items", [{}])[0].get("id", "")
    video_ids = []
    for _, rec in topics.records():
        if rec.get("Status") == "Published":
            video_ids += [rec.get("Published_YouTube_ID", "")] + rec.get("Shorts_YouTube_IDs", "").split(",")
    video_ids = [v for v in video_ids if v][:20]
    limit = int(cfg("Comment_Replies_Per_Run", "15") or 15)
    new = []
    for vid in video_ids:
        try:
            items = yt_get("commentThreads", part="snippet", videoId=vid, maxResults=30, order="time").get("items", [])
        except Exception as e:
            log(f"  कमेंट्स नहीं मिले {vid}: {str(e)[:100]}")
            continue
        for it in items:
            top = it["snippet"]["topLevelComment"]
            sn = top["snippet"]
            if top["id"] in known or sn.get("authorChannelId", {}).get("value") == me:
                continue
            new.append({"cid": top["id"], "vid": vid, "name": sn.get("authorDisplayName", ""),
                        "text": (sn.get("textOriginal") or "")[:500]})
    new = new[:limit]
    if not new:
        return
    payload = [{"i": i, "name": c["name"], "comment": c["text"]} for i, c in enumerate(new)]
    prompt = f"""हमारे चैनल 'Real शब्द सागर' पर ये दर्शक कमेंट आए हैं: {json.dumps(payload, ensure_ascii=False)}
हर कमेंट के लिए: sentiment (Positive/Neutral/Negative/Spam/Question) और reply (विनम्र, गर्मजोशी वाला, 1-2 छोटे वाक्यों का हिंदी जवाब; दर्शक की भाषा हिंदी न हो तो भी हिंदी में; कोई लिंक, वादा या विवाद नहीं)।
Negative/Spam/अपमानजनक के लिए reply खाली "" रखो।
सिर्फ़ JSON array: [{{"i":0,"sentiment":"...","reply":"..."}}]"""
    try:
        res = {int(x["i"]): x for x in parse_json(gemini(prompt, system=PERSONA, as_json=True, temperature=0.6))}
    except Exception as e:
        log(f"कमेंट रिप्लाई जनरेशन फेल: {e}")
        return
    rows = []
    for i, c in enumerate(new):
        r = res.get(i, {})
        reply = clean_narration(r.get("reply", ""))[:400]
        senti = r.get("sentiment", "Neutral")
        status, when = "Needs_Review", ""
        if reply and senti in ("Positive", "Neutral", "Question"):
            try:
                resp = requests.post("https://www.googleapis.com/youtube/v3/comments", params={"part": "snippet"},
                                     headers={**yt_headers(), "Content-Type": "application/json"},
                                     data=json.dumps({"snippet": {"parentId": c["cid"], "textOriginal": reply}}),
                                     timeout=60)
                if resp.status_code == 200:
                    status, when = "Replied", now_str()
                    STATS["replies"] += 1
                else:
                    status = f"Failed_{resp.status_code}"
            except Exception:
                status = "Failed"
        rows.append({"Comment_ID": c["cid"], "Video_ID": c["vid"], "Viewer_Name": c["name"],
                     "Viewer_Comment": c["text"], "Sentiment": senti, "AI_Hindi_Reply": reply,
                     "Reply_Status": status, "Replied_At": when})
    tab.append_many(rows)


# ----------------------------------------------------------------------------
# AGENT 11 : एनालिटिक्स
# ----------------------------------------------------------------------------
def agent11_analytics(book, topics):
    if not yt_ready():
        return
    tab = Tab(book.worksheet("Analytics_And_Performance"))
    existing = {rec["Topic_ID"]: (r, rec) for r, rec in tab.records() if rec.get("Topic_ID")}
    subs_now = int(yt_get("channels", part="statistics", mine="true")["items"][0]["statistics"].get("subscriberCount", 0))
    t_now = time.time()
    for _, rec in topics.records():
        if rec.get("Status") != "Published" or not rec.get("Published_YouTube_ID"):
            continue
        tid = rec["Topic_ID"]
        shorts = [x for x in rec.get("Shorts_YouTube_IDs", "").split(",") if x]
        ids = [rec["Published_YouTube_ID"]] + shorts
        try:
            items = {v["id"]: v for v in yt_get("videos", part="snippet,statistics", id=",".join(ids)).get("items", [])}
        except Exception as e:
            log(f"  एनालिटिक्स फेल {tid}: {str(e)[:100]}")
            continue
        main_v = items.get(ids[0])
        if not main_v:
            continue
        st = main_v["statistics"]
        views = int(st.get("viewCount", 0))
        hist = []
        if tid in existing:
            try:
                hist = json.loads(existing[tid][1].get("Snapshot_History") or "[]")
            except Exception:
                hist = []
        hist.append([int(t_now), views, subs_now])
        hist = [h for h in hist if t_now - h[0] < 10 * 86400][-80:]

        def base(age):
            older = [h for h in hist if t_now - h[0] >= age]
            return older[-1] if older else None
        b24, b7 = base(86400), base(7 * 86400)
        v24 = views - (b24[1] if b24 else 0)
        v7 = views - (b7[1] if b7 else 0)
        new_subs = subs_now - b24[2] if b24 else 0
        best = ""
        sv = [(int(items[s]["statistics"].get("viewCount", 0)), items[s]["snippet"]["title"], s) for s in shorts if s in items]
        if sv:
            bv = max(sv)
            best = f"{bv[1]} ({bv[0]} views) https://youtube.com/shorts/{bv[2]}"
        tab.upsert("Topic_ID", tid, {
            "Video_Title": main_v["snippet"]["title"], "Views_24H": v24, "Views_7D": v7, "Likes": st.get("likeCount", 0),
            "Comments_Count": st.get("commentCount", 0), "New_Subscribers": new_subs, "Best_Performing_Short": best,
            "Total_Views": views, "Snapshot_History": json.dumps(hist), "Last_Updated_At": now_str()})
        STATS["analytics"] += 1


# ----------------------------------------------------------------------------
# मुख्य
# ----------------------------------------------------------------------------
def check_env():
    need = ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY", "GOOGLE_SERVICE_ACCOUNT_JSON", "SHEET_ID"]
    missing = [k for k in need if not env(k)]
    if missing:
        print("❌ ये GitHub Secrets गायब हैं: " + ", ".join(missing))
        print("   Settings → Secrets and variables → Actions → New repository secret से जोड़ें।")
        if env("TELEGRAM_BOT_TOKEN") and env("TELEGRAM_CHAT_ID"):
            tg_send("❌ ऑटोमेशन रुका: GitHub Secrets गायब: " + ", ".join(missing))
        sys.exit(1)


def recover_stale(topics, max_retry):
    for rown, rec in topics.records():
        if rec.get("Status") == "Processing":
            try:
                last = dt.datetime.strptime(rec.get("Last_Updated_At", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
                stale = (dt.datetime.now(IST) - last).total_seconds() > 4 * 3600
            except Exception:
                stale = True
            if stale:
                rc = int(rec.get("Retry_Count") or 0) + 1
                topics.update(rown, Status=("Pending" if rc < max_retry else "Failed"), Retry_Count=rc,
                              Error_Log="पिछला रन बीच में रुका था", Last_Updated_At=now_str())


def main():
    check_env()
    log("=== Real शब्द सागर: 11-Agent Automation शुरू ===")
    shutil.rmtree("output", ignore_errors=True)
    os.makedirs("output", exist_ok=True)
    book = open_book()
    cfg_tab = Tab(book.worksheet("Channel_Config"))
    load_config(cfg_tab)
    log("संस्करण: v8-arjun-voice (v7 + आवाज़ Arjun) (बोल के हिसाब से इमेज + एनिमेटेड रंगीन बोल + आवाज़-मिक्सर + कोटा-सुरक्षा)")
    blocked = False
    try:
        until = dt.datetime.strptime(cfg("Gemini_Quota_Block_Until"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
        blocked = dt.datetime.now(IST) < until
        if blocked:
            log(f"⏸ Gemini कोटा-ब्रेक चल रहा है ({until.strftime('%d-%m %H:%M')} IST तक) — नया वीडियो अभी नहीं बनेगा")
    except Exception:
        pass
    topics = Tab(book.worksheet("Topics"))
    max_retry = int(cfg("Max_Retry_Limit", "3") or 3)
    max_topics = int(cfg("Max_Topics_Per_Run", "1") or 1)

    recover_stale(topics, max_retry)

    # 1) अप्रूवल पढ़ो
    try:
        agent8_collect_approvals(topics, cfg_tab)
    except Exception as e:
        log(f"अप्रूवल जाँच त्रुटि: {e}")

    # 2) अप्रूव्ड / ऑटो-पब्लिश
    auto = cfg("Auto_Publish_Without_Approval", "NO").upper().startswith("YES")
    for rown, rec in topics.records():
        if rec.get("Status") == "Approved" or (auto and rec.get("Status") == "Awaiting_Approval"):
            try:
                agent10_publish(topics, rown, rec)
            except Exception as e:
                log(f"पब्लिश त्रुटि {rec.get('Topic_ID')}: {e}")
                topics.update(rown, Error_Log=cell(f"Publish: {e}", 500))

    # 3) Pending टॉपिक
    recs = topics.records()
    used_ids = {r.get("Topic_ID") for _, r in recs if r.get("Topic_ID")}
    n_done = 0
    for rown, rec in recs:
        if blocked or n_done >= max_topics:
            break
        if rec.get("Status", "").strip().lower() != "pending":
            continue
        link = rec.get("Source_Video_Link", "").strip()
        if not yt_video_id(link):
            topics.update(rown, Status="Failed", Error_Log="Source_Video_Link में सही YouTube लिंक नहीं है",
                          Last_Updated_At=now_str())
            continue
        if not rec.get("Topic_ID"):
            k = 1
            while f"VID-{k:03d}" in used_ids:
                k += 1
            rec["Topic_ID"] = f"VID-{k:03d}"
            used_ids.add(rec["Topic_ID"])
            topics.update(rown, Topic_ID=rec["Topic_ID"])
        topics.update(rown, Status="Processing", Last_Updated_At=now_str(), Error_Log="",
                      Voice_Style=rec.get("Voice_Style") or cfg("Voice_Persona"), Target_Format=rec.get("Target_Format") or "Long + 3 Shorts")
        n_done += 1
        try:
            process_topic(book, topics, rown, rec)
        except VoiceUnavailable as e:
            topics.update(rown, Status="Pending", Last_Updated_At=now_str(),
                          Error_Log=cell("VOICE_UNAVAILABLE: " + str(e), 500))
            if "VOICE_UNAVAILABLE" not in (rec.get("Error_Log") or ""):
                tg_send(f"⏸ {rec['Topic_ID']} रुका है (फेल नहीं, प्रयास नहीं गिना)।\n{str(e)[:700]}\n\n"
                        "रास्ते: (1) Azure Speech की फ्री key: GitHub Secrets में AZURE_SPEECH_KEY और AZURE_SPEECH_REGION जोड़ें; "
                        "(2) Channel_Config में Voice_Fallback = GEMINI (इंसानी बैकअप आवाज़); "
                        "(3) ऊपर दिखी उपलब्ध आवाज़ों में से कोई Voice_Name में लिखें।")
            break
        except GeminiQuotaExhausted:
            reset = _quota_reset_time()
            topics.update(rown, Status="Pending", Last_Updated_At=now_str(),
                          Error_Log=cell(f"Gemini की रोज़ की फ्री सीमा खत्म — {reset} IST के बाद अपने-आप दोबारा चलेगा "
                                         f"(प्रयास गिना नहीं गया)", 500))
            save_config_value(cfg_tab, "Gemini_Quota_Block_Until", reset)
            STATS["quota"] = reset
            blocked = True
            tg_send(f"⏸ आज की Gemini फ्री सीमा खत्म हो गई। {rec['Topic_ID']} रुका है (फेल नहीं हुआ, प्रयास नहीं गिना)।\n"
                    f"कोटा रीसेट के बाद ({reset} IST) अगले रन में अपने-आप चलेगा। तब तक आपको कुछ नहीं करना।")
            break
        except Exception as e:
            traceback.print_exc()
            rc = int(rec.get("Retry_Count") or 0) + 1
            final = rc >= max_retry
            topics.update(rown, Status=("Failed" if final else "Pending"), Retry_Count=rc,
                          Error_Log=cell(f"{STATS['stage']}: {e}", 500), Last_Updated_At=now_str())
            if final:
                STATS["failed"].append(rec["Topic_ID"])
            tg_send(f"⚠️ {rec['Topic_ID']} में त्रुटि (प्रयास {rc}/{max_retry}):\n{str(e)[:600]}" +
                    ("\nअब 'Failed' — Error_Log देखें।" if final else "\nअगले रन में दोबारा कोशिश होगी।"))

    # 4) कमेंट और एनालिटिक्स
    for fn in ((agent11_analytics,) if blocked else (agent9_comments, agent11_analytics)):
        try:
            fn(book, topics)
        except Exception as e:
            log(f"{fn.__name__} त्रुटि: {e}")

    did = any([STATS["processed"], STATS["published"], STATS["rejected"], STATS["failed"], STATS["replies"],
               STATS.get("quota")])
    if did or env("NOTIFY_ALWAYS").lower() == "true":
        pend = sum(1 for _, r in topics.records() if r.get("Status", "").lower() == "pending")
        tg_send("📊 Real शब्द सागर — रन रिपोर्ट\n"
                f"• नए वीडियो तैयार: {len(STATS['processed'])}\n• पब्लिश: {len(STATS['published'])}\n"
                f"• रिजेक्ट: {len(STATS['rejected'])}\n• फेल: {len(STATS['failed'])}\n"
                f"• कमेंट रिप्लाई: {STATS['replies']}\n• एनालिटिक्स अपडेट: {STATS['analytics']}\n"
                f"• Pending बचे: {pend}" +
                (f"\n⏸ Gemini कोटा-ब्रेक: {STATS['quota']} IST तक" if STATS.get("quota") else "") +
                (f"\n⚠️ {STATS['img_fallback']} इमेज की जाँच न हो सकी, उन्हें सुरक्षित ग्रेडिएंट से बदला — वीडियो ध्यान से देखें"
                 if STATS.get("img_fallback") else ""))
    log("=== रन पूरा ===")


if __name__ == "__main__":
    main()
