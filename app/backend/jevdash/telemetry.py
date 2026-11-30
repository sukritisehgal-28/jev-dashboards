"""First-party telemetry: a local, append-only event log and the summaries built from it.

Privacy rule: events describe decisions, timings and costs. They never contain data values,
column names or file contents, and nothing leaves the machine.

Events (one JSON object per line in storage/events.jsonl):
  request          every /api call: route template, method, status, duration
  dataset_created  source kind, row and column counts
  jev_call         one Jev (or mock) call: kind, latency, tokens, cost, decisions + confidence
  spec_built       time to compute a dashboard spec, and whether it was a live refresh
  override         the user answered an "is this in cents?" question: Jev's p, the answer, agreement

    python -m jevdash.telemetry backfill   # create jev_call events for datasets analyzed earlier
"""

from __future__ import annotations

import json
import sys
import threading
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

CONF_BINS = [0.0, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0001]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Telemetry:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()

    def emit(self, event: str, **fields) -> None:
        record = {"ts": fields.pop("ts", None) or _now(), "event": event, **fields}
        line = json.dumps(record, default=float)
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a") as f:
                f.write(line + "\n")

    def events(self) -> list[dict]:
        if not self.path.exists():
            return []
        with open(self.path) as f:
            return [json.loads(line) for line in f if line.strip()]

    # ---------- helpers used by the API ----------

    def jev_column_call(self, dataset_id: str, answer: dict) -> None:
        """Log one per-column call. Only the decisions and their confidence, never the sample."""
        self.emit(
            "jev_call", dataset_id=dataset_id, kind="column", source=answer["source"],
            latency_ms=answer["latency_ms"], input_tokens=answer["input_tokens"], cost_usd=answer["cost_usd"],
            type=answer["type"], type_conf=max(answer["type_p"].values()),
            role=answer["role"], role_conf=max(answer["role_p"].values()),
            cents=answer["cents"], filter=answer["filter"],
        )

    # ---------- summary ----------

    def summary(self) -> dict:
        ev = self.events()
        by: dict[str, list[dict]] = defaultdict(list)
        for e in ev:
            by[e["event"]].append(e)

        calls = by["jev_call"]
        real = [c for c in calls if not str(c.get("source", "")).startswith("mock")]
        lat = np.array([c["latency_ms"] for c in real]) if real else np.array([])
        col_calls = [c for c in calls if c.get("kind") == "column"]

        def pct(a: np.ndarray, q: float) -> float | None:
            return round(float(np.percentile(a, q)), 1) if len(a) else None

        conf = np.array([c["type_conf"] for c in col_calls]) if col_calls else np.array([])
        hist = np.histogram(conf, bins=CONF_BINS)[0].tolist() if len(conf) else [0] * (len(CONF_BINS) - 1)
        # Short labels: each bin is named by its lower edge; the ends say "<" and "≥".
        labels = [f"<{CONF_BINS[1]:.2f}", *(f"{lo:.2f}" for lo in CONF_BINS[1:-2]), f"≥{CONF_BINS[-2]:.2f}"]

        units = [c for c in calls if c.get("kind") == "units"]
        unit_ps = [p for u in units for p in u.get("cents", [])]
        unsure = sum(1 for p in unit_ps if 0.2 <= p <= 0.8)

        overrides = by["override"]
        agreed = sum(1 for o in overrides if o["agreed"])

        per_day: Counter = Counter(c["ts"][:10] for c in calls)
        requests = by["request"]
        routes: dict[str, list[float]] = defaultdict(list)
        errors = 0
        for r in requests:
            routes[f'{r["method"]} {r["route"]}'].append(r["duration_ms"])
            errors += r["status"] >= 400
        spec = np.array([s["duration_ms"] for s in by["spec_built"]])

        return {
            "since": ev[0]["ts"] if ev else None,
            "jev": {
                "calls": len(calls), "real_calls": len(real), "mock_calls": len(calls) - len(real),
                "cost_usd": round(sum(c["cost_usd"] for c in calls), 6),
                "input_tokens": int(sum(c["input_tokens"] for c in calls)),
                "latency_p50_ms": pct(lat, 50), "latency_p95_ms": pct(lat, 95),
                "per_day": [{"day": d, "calls": n} for d, n in sorted(per_day.items())],
            },
            "decisions": {
                "columns": len(col_calls),
                "type_confidence": [{"bin": b, "count": n} for b, n in zip(labels, hist)],
                "low_confidence_share": round(float(np.mean(conf < 0.8)), 4) if len(conf) else None,
                "types": [{"type": t, "count": n} for t, n in Counter(c["type"] for c in col_calls).most_common()],
                "unit_questions": len(unit_ps), "unit_unsure": unsure,
            },
            "overrides": {
                "count": len(overrides), "agreed_with_jev": agreed,
                "agreement_rate": round(agreed / len(overrides), 4) if overrides else None,
                "recent": [{k: o[k] for k in ("ts", "p", "jev_divide", "user_divide", "agreed")} for o in overrides[-10:]][::-1],
            },
            "datasets": dict(Counter(d["source"] for d in by["dataset_created"])),
            "spec": {"builds": len(spec), "p50_ms": pct(spec, 50), "p95_ms": pct(spec, 95),
                     "live_refreshes": sum(1 for s in by["spec_built"] if s.get("refresh"))},
            "requests": {
                "count": len(requests), "errors": errors,
                "routes": sorted(({"route": k, "count": len(v), "p50_ms": pct(np.array(v), 50), "p95_ms": pct(np.array(v), 95)}
                                  for k, v in routes.items()), key=lambda r: -r["count"]),
            },
        }


def backfill(storage: Path) -> int:
    """Turn decisions saved in each dataset's meta.json into jev_call events (once per dataset)."""
    tel = Telemetry(storage / "events.jsonl")
    done = {e["dataset_id"] for e in tel.events() if e["event"] == "jev_call"}
    n = 0
    for meta_path in sorted(storage.glob("*/meta.json")):
        meta = json.loads(meta_path.read_text())
        if meta["id"] in done or not meta.get("decisions"):
            continue
        ts = (meta.get("runs") or [{}])[0].get("at") or meta["created_at"]
        tel.emit("dataset_created", ts=ts, dataset_id=meta["id"], source=meta["source"]["kind"],
                 rows=None, columns=len(meta["decisions"]))
        for answer in meta["decisions"].values():
            tel.emit("jev_call", ts=ts, dataset_id=meta["id"], kind="column", source=answer["source"],
                     latency_ms=answer["latency_ms"], input_tokens=answer["input_tokens"], cost_usd=answer["cost_usd"],
                     type=answer["type"], type_conf=max(answer["type_p"].values()),
                     role=answer["role"], role_conf=max(answer["role_p"].values()),
                     cents=answer["cents"], filter=answer["filter"])
            n += 1
        cents = [a["cents_table"] for a in meta["decisions"].values() if "cents_table" in a]
        if cents:
            tel.emit("jev_call", ts=ts, dataset_id=meta["id"], kind="units", source=next(iter(meta["decisions"].values()))["source"],
                     latency_ms=0.0, input_tokens=0, cost_usd=0.0, cents=cents)
    return n


if __name__ == "__main__":
    if sys.argv[1:] == ["backfill"]:
        root = Path(__file__).resolve().parents[1] / "storage"
        print(f"backfilled {backfill(root)} column decisions from {root}")
    else:
        sys.exit("usage: python -m jevdash.telemetry backfill")
