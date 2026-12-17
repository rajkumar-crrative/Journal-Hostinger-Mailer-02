"""रन रिपोर्ट: कंसोल + GitHub Actions Summary।"""
import os
import threading
from collections import defaultdict


class Report:
    def __init__(self, mode: str, slot: str, month: str):
        self.mode, self.slot, self.month = mode, slot, month
        self.dry = False                                  # dry-run में कुछ नहीं जाता — रिपोर्ट साफ़ लिखे
        self.stats = defaultdict(lambda: {"ok": 0, "fail": 0, "drafts": 0})
        self.notes: list[str] = []
        self.planned: dict[str, str] = {}                 # जर्नल → स्लॉट की तय ID
        self.by_acc = defaultdict(lambda: defaultdict(int))   # जर्नल → {ID: गए ईमेल}
        self.froms = defaultdict(lambda: defaultdict(int))    # जर्नल → {From ID: गए ईमेल}
        self.groups: dict[str, tuple] = {}                # जर्नल → (स्लॉट, लॉगिन/मुख्य ID, ग्रुप की From IDs)
        self.nocopy = defaultdict(int)                    # जर्नल → Sent में कॉपी न बनने वाले ड्राफ़्ट
        self._lock = threading.Lock()

    def group(self, journal, slot, login, ids):
        with self._lock:
            self.groups[journal] = (slot, login, tuple(ids))

    def ok(self, journal, n=1, draft=False, acct="", frm=""):
        with self._lock:
            if acct:
                self.by_acc[journal][acct] += n
            if frm:
                self.froms[journal][frm] += n
            self.stats[journal]["ok"] += n
            self.stats[journal]["drafts"] += int(draft)

    def fail(self, journal, n=1, why=""):
        with self._lock:
            self.stats[journal]["fail"] += n
            if why:
                self.notes.append(f"{journal}: {why}")

    def note(self, text):
        with self._lock:
            self.notes.append(text)

    def render(self) -> str:
        lines = []
        if self.dry:
            lines += ["## ⚠️ DRY-RUN — इस रन में कोई मेल नहीं गया, शीट में कुछ नहीं लिखा", "(नीचे की गिनती नकली है। असली भेजने के लिए workflow में dry_run=0 रखें)", ""]
        lines += [f"## रिपोर्ट — मोड={self.mode}, स्लॉट={self.slot}, महीना={self.month}",
                 "| जर्नल | तय ID | असल में गए (ID: ईमेल) | सफल | विफल | ड्राफ़्ट |", "|---|---|---|---|---|---|"]
        for j in sorted(set(self.stats) | set(self.planned)):
            s = self.stats[j]
            sent = ", ".join(f"{a}: {n}" for a, n in self.by_acc[j].items()) or "—"
            ok_id = "" if not self.planned.get(j) or set(a.lower() for a in self.by_acc[j]) <= {self.planned[j].lower()} else " ⚠ तय ID से अलग!"
            lines.append(f"| {j} | {self.planned.get(j, '—')} | {sent}{ok_id} | {s['ok']} | {s['fail']} | {s['drafts']} |")
            if self.nocopy[j]:
                self.notes.append(f"{j}: {self.nocopy[j]} ड्राफ़्ट की कॉपी Sent फ़ोल्डर में नहीं बनी (मेल गए, पर Sent में नहीं दिखेंगे)")
        if self.groups:
            lines += ["", "### From IDs — किस जर्नल में किस ग्रुप की किन IDs से मेल गए",
                      "| जर्नल | स्लॉट | मुख्य ID (लॉगिन/ग्रुप) | ग्रुप की From IDs | असल में From में गईं (ID: ईमेल) |", "|---|---|---|---|---|"]
            for j in sorted(self.groups):
                slot, login, ids = self.groups[j]
                used = ", ".join(f"{a}: {n}" for a, n in self.froms[j].items()) or "—"
                out = [a for a in self.froms[j] if a.lower() not in {x.lower() for x in ids}]
                flag = " ⚠ ग्रुप से बाहर की ID!" if out else ""
                lines.append(f"| {j} | {slot} | {login} | {', '.join(ids)} | {used}{flag} |")
        lines += [f"- {n}" for n in self.notes]
        return "\n".join(lines)

    def emit(self):
        text = self.render()
        print(text)
        path = os.getenv("GITHUB_STEP_SUMMARY")
        if path:
            with open(path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
