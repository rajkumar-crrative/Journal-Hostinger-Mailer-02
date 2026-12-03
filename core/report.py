"""रन रिपोर्ट: कंसोल + GitHub Actions Summary।"""
import os
import threading
from collections import defaultdict


class Report:
    def __init__(self, mode: str, slot: str, month: str):
        self.mode, self.slot, self.month = mode, slot, month
        self.stats = defaultdict(lambda: {"ok": 0, "fail": 0, "drafts": 0})
        self.notes: list[str] = []
        self.errors = 0                       # गंभीर गलतियाँ (matter/subject/अकाउंट/थ्रेड) — रन लाल होगा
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

    def error(self, journal, why):
        with self._lock:
            self.errors += 1
        self.fail(journal, 0, why)

    def note(self, text):
        with self._lock:
            self.notes.append(text)

    def render(self) -> str:
        lines = [f"## रिपोर्ट — मोड={self.mode}, स्लॉट={self.slot}, महीना={self.month}",
                 "| जर्नल | सफल | विफल | ड्राफ़्ट |", "|---|---|---|---|"]
        for j, s in self.stats.items():
            lines.append(f"| {j} | {s['ok']} | {s['fail']} | {s['drafts']} |")
        lines += [f"- {n}" for n in self.notes]
        return "\n".join(lines)

    def emit(self):
        text = self.render()
        print(text)
        path = os.getenv("GITHUB_STEP_SUMMARY")
        if path:
            with open(path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
