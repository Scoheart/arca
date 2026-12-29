"""Append bounded, content-free operational samples. A gap is not counted as uptime."""

import json
import time
from pathlib import Path


class Health:
    def __init__(self, home: Path):
        self.path = home / "health.jsonl"
        self.next = 0.0

    def sample(self, status):
        if time.monotonic() < self.next:
            return
        now = int(time.time())
        self.next = time.monotonic() + 60
        row = {
            "at": now,
            "states": {x["id"]: x["status"] for x in status["agents"] if x["enabled"]},
        }
        if self.path.exists() and self.path.stat().st_size > 2_000_000:
            tail = self.path.read_bytes().splitlines()[-1500:]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(b"\n".join(tail) + b"\n")
            tmp.replace(self.path)
        with self.path.open("a") as out:
            out.write(json.dumps(row, separators=(",", ":")) + "\n")

    def report(self):
        if not self.path.exists():
            return {}
        now = int(time.time())
        rows = []
        for line in self.path.read_text().splitlines():
            try:
                sample = json.loads(line)
                if sample["at"] >= now - 86400:
                    rows.append(sample)
            except (ValueError, KeyError, TypeError):
                continue
        result = {}
        for name in sorted({n for r in rows for n in r["states"]}):
            marks = [(r["at"], r["states"].get(name)) for r in rows]
            valid = [t for t, s in marks if s == "connected"]
            longest = 0
            start = previous = None
            for t, s in marks:
                if s != "connected":
                    start = previous = None
                    continue
                if previous is None or t - previous > 90:
                    start = t
                longest = max(longest, t - start)
                previous = t
            result[name] = dict(
                connectedSamples=len(valid),
                totalSamples=sum(1 for _, s in marks if s),
                longestObservedSeconds=longest,
                lastSample=marks[-1][0],
            )
        return result
