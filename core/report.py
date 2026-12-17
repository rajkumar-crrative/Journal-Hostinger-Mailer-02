"""रन रिपोर्ट: कंसोल + GitHub Actions Summary।"""
import os
import threading
from collections import defaultdict

import config


class Report:
    def __init__(self, mode: str, slot: str, month: str):
        self.mode, self.slot, self.month = mode, slot, month
        self.stats = defaultdict(lambda: {"ok": 0, "fail": 0, "drafts": 0})
        self.notes: list[str] = []
        self.ids = defaultdict(list)          # जर्नल → जिन ID से मेल गए
        self.froms = {}                       # जर्नल → {'main': लॉगिन ID, 'ids': {From ID: [ड्राफ़्ट, ईमेल]}}
        self._lock = threading.Lock()

    def ok(self, journal, n=1, draft=False):
        with self._lock:
            self.stats[journal]["ok"] += n
            self.stats[journal]["drafts"] += int(draft)

    def fail(self, journal, n=1, why=""):
        with self._lock:
            self.stats[journal]["fail"] += n
            if why:
                self.notes.append(f"{journal}: {why}")

    def use_id(self, journal, email):
        with self._lock:
            if email not in self.ids[journal]:
                self.ids[journal].append(email)

    def use_from(self, journal, main, sender, emails):
        with self._lock:
            d = self.froms.setdefault(journal, {"main": main, "ids": {}})
            x = d["ids"].setdefault(sender, [0, 0])
            x[0] += 1
            x[1] += emails

    def note(self, text):
        with self._lock:
            self.notes.append(text)

    def render(self) -> str:
        lines = [f"## रिपोर्ट — मोड={self.mode}, स्लॉट={self.slot}, महीना={self.month}",
                 "| जर्नल | भेजने वाली ID | सफल | विफल | ड्राफ़्ट |", "|---|---|---|---|---|"]
        for j, s in self.stats.items():
            lines.append(f"| {j} | {', '.join(self.ids.get(j, [])) or '-'} | {s['ok']} | {s['fail']} | {s['drafts']} |")
        if self.froms:
            lines += ["", "### किस जर्नल में किस From ID से मेल गए",
                      "| जर्नल | स्लॉट | मुख्य ID (लॉगिन) | इस्तेमाल हुई From IDs (ड्राफ़्ट × ईमेल) | कुल IDs |", "|---|---|---|---|---|"]
            order = [j for j in config.JOURNALS if j in self.froms]
            for j in order:
                d = self.froms[j]
                used = ", ".join(f"{a} ({c[0]}×{c[1] // max(c[0], 1)})" for a, c in d["ids"].items())
                total = len(config.from_ids(d["main"]))
                lines.append(f"| {j} | {self.slot} | {d['main']} | {used} | {len(d['ids'])}/{total} इस्तेमाल |")
        lines += [f"- {n}" for n in self.notes]
        return "\n".join(lines)

    def emit(self):
        text = self.render()
        print(text)
        path = os.getenv("GITHUB_STEP_SUMMARY")
        if path:
            with open(path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
