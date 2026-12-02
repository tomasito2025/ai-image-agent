from __future__ import annotations

import time
from contextlib import contextmanager


DEFAULT_BUDGETS = {
    "task_detection": 0.1,
    "context_capture": 0.5,
    "navigation": 1.0,
    "extraction": 0.3,
    "vision": 1.5,
    "execution": 0.5,
    "verification": 0.5,
}


class PerfTrace:
    def __init__(self, budgets=None):
        self.start = time.perf_counter()
        self.events = []
        self.durations = {}
        self.budgets = {**DEFAULT_BUDGETS, **(budgets or {})}

    def mark(self, name):
        elapsed = time.perf_counter() - self.start
        self.events.append({"name": name, "elapsed": round(elapsed, 4)})
        return elapsed

    @contextmanager
    def phase(self, name, category="local"):
        started = time.perf_counter()
        self.mark(f"{name}.start")
        try:
            yield
        finally:
            duration = time.perf_counter() - started
            self.durations[name] = self.durations.get(name, 0.0) + duration
            self.events.append({"name": f"{name}.end", "elapsed": round(time.perf_counter() - self.start, 4), "duration": round(duration, 4), "category": category})

    @property
    def total(self):
        return time.perf_counter() - self.start

    def warnings(self):
        return [{"phase": n, "expected": b, "actual": self.durations[n]} for n, b in self.budgets.items() if self.durations.get(n, 0) > b]

    def summary(self):
        external = sum(v for k, v in self.durations.items() if k.startswith("external_"))
        browser = sum(v for k, v in self.durations.items() if k in {"connect_cdp", "task_detection", "context_capture", "navigation"})
        vision = self.durations.get("vision", 0.0)
        execution = self.durations.get("execution", 0.0) + self.durations.get("verification", 0.0)
        total = self.total
        return {"total": total, "local_processing": max(0.0, total - external), "external_latency": external, "browser_latency": browser, "vision_latency": vision, "execution_latency": execution, "phases": dict(self.durations), "warnings": self.warnings()}
