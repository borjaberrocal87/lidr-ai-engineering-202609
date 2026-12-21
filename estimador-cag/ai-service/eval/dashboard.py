#!/usr/bin/env python3
"""Session 16 — the production monitor: latency, cost and error rate from the logs.

The golden set measures quality WHEN YOU ASK. This measures what production does
ALL THE TIME. They are complementary: one is the lab test, the other is the
vital signs monitor.

It reads the structured JSON the AI service already writes to stdout and keeps
only ``request_completed`` — the single per-request event emitted by the
``request_context`` middleware in ``app/main.py``, which carries latency, token
counts, derived cost and status. Everything below is arithmetic on that one
event; there is no agent, no collector and no external service.

    # straight off a pipe (local stack)
    docker compose logs --no-log-prefix ai-service \\
      | python3 eval/dashboard.py --html eval/reports/dashboard.html

    # or from a file (e.g. pulled from the EC2 instance)
    python3 eval/dashboard.py --log-file ai.log --html eval/reports/dashboard.html

TWO THINGS IT DOES NOT SHOW, both on purpose:

* The health probes. ``/health`` and ``/health/ready`` are called every 30 s;
  counted, they would be most of the rows and "the p95 latency of the service"
  would really be the p95 of a liveness probe. The middleware never emits the
  event for them (see ``_METRICS_EXEMPT_PATHS`` in ``app/main.py``).
* LLM calls that bypass ``LLMWrapper`` (e.g. the Session 12 agent if it drives
  the raw API by hand). Their tokens never reach the accumulator, so those
  requests appear with a cost of 0 — a documented blind spot, not a free lunch.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVENT = "request_completed"


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #


def parse_events(lines: Iterable[str]) -> list[dict[str, Any]]:
    """Pull the ``request_completed`` records out of a log stream.

    Tolerant by design: a log file is a mixed bag — uvicorn's own access lines,
    Alembic output, a stray traceback, and (in development) structlog's
    human-readable console renderer instead of JSON. Anything that is not a JSON
    object carrying our event is skipped rather than fatal.
    """
    events: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line or EVENT not in line:
            continue
        # `docker compose logs` without --no-log-prefix writes "service  | {...}".
        if "|" in line and not line.startswith("{"):
            line = line.split("|", 1)[1].strip()
        brace = line.find("{")
        if brace == -1:
            continue
        try:
            record = json.loads(line[brace:])
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("event") == EVENT:
            events.append(record)
    return events


# --------------------------------------------------------------------------- #
# Aggregating
# --------------------------------------------------------------------------- #


def percentile(values: list[float], pct: int) -> float | None:
    """Nearest-rank percentile, so a single sample is still a valid p95."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = max(1, min(len(ordered), round(pct / 100 * len(ordered) + 0.5)))
    return ordered[rank - 1]


def _endpoint_key(record: dict[str, Any]) -> str:
    return f"{record.get('method', '?')} {record.get('path', '?')}"


def _row(events: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = [float(e.get("latency_ms", 0) or 0) for e in events]
    costs = [float(e.get("cost_usd", 0) or 0) for e in events]
    # 0 is the status the middleware never sets; anything >= 400 is an error,
    # and so is a request that died before producing a status.
    failures = [e for e in events if int(e.get("status", 0) or 0) >= 400 or not e.get("status")]
    return {
        "requests": len(events),
        "errors": len(failures),
        "error_rate": len(failures) / len(events) if events else 0.0,
        "latency_mean_ms": sum(latencies) / len(latencies) if latencies else 0.0,
        "latency_p95_ms": percentile(latencies, 95) or 0.0,
        "cost_mean_usd": sum(costs) / len(costs) if costs else 0.0,
        "cost_total_usd": sum(costs),
        "tokens_total": sum(int(e.get("total_tokens", 0) or 0) for e in events),
        "llm_calls": sum(int(e.get("llm_calls", 0) or 0) for e in events),
    }


def aggregate(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Global row + one row per endpoint."""
    by_endpoint: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        by_endpoint.setdefault(_endpoint_key(event), []).append(event)
    endpoints = {key: _row(group) for key, group in sorted(by_endpoint.items())}
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "events": len(events),
        "global": _row(events),
        "endpoints": endpoints,
    }


# --------------------------------------------------------------------------- #
# Rendering (self-contained HTML, no JS, no CDN)
# --------------------------------------------------------------------------- #


def _fmt(value: float | None, *, digits: int = 1) -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}"


def _fmt_pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def render_html(summary: dict[str, Any]) -> str:
    """Render the aggregate into a static, dependency-free HTML page."""
    global_row = summary["global"]

    endpoint_rows = "".join(
        "<tr>"
        f"<td>{html.escape(endpoint)}</td>"
        f"<td>{row['requests']}</td>"
        f"<td>{_fmt_pct(row['error_rate'])}</td>"
        f"<td>{_fmt(row['latency_mean_ms'])}</td>"
        f"<td>{_fmt(row['latency_p95_ms'])}</td>"
        f"<td>{_fmt(row['cost_mean_usd'], digits=6)}</td>"
        f"<td>{_fmt(row['cost_total_usd'], digits=6)}</td>"
        f"<td>{row['tokens_total']}</td>"
        f"<td>{row['llm_calls']}</td>"
        "</tr>"
        for endpoint, row in summary["endpoints"].items()
    )

    cards = "".join(
        f'<div class="card"><div class="value">{value}</div><div class="label">{label}</div></div>'
        for label, value in [
            ("latency mean", f"{_fmt(global_row['latency_mean_ms'])} ms"),
            ("latency p95", f"{_fmt(global_row['latency_p95_ms'])} ms"),
            ("total cost", f"${_fmt(global_row['cost_total_usd'], digits=6)}"),
            ("error rate", _fmt_pct(global_row["error_rate"])),
            ("tokens", str(global_row["tokens_total"])),
            ("llm calls", str(global_row["llm_calls"])),
        ]
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>estimador-cag — production monitor</title>
<style>
  body {{
    font-family: -apple-system, Segoe UI, Roboto, sans-serif;
    margin: 2rem;
    color: #1a1a1a;
  }}
  h1 {{ font-size: 1.4rem; }}
  .cards {{ display: flex; gap: 1rem; flex-wrap: wrap; margin: 1rem 0 2rem; }}
  .card {{
    border: 1px solid #e0e0e0;
    border-radius: 8px;
    padding: 1rem 1.25rem;
    min-width: 180px;
  }}
  .card .value {{ font-size: 1.6rem; font-weight: 600; }}
  .card .label {{ font-size: .8rem; color: #666; }}
  table {{ border-collapse: collapse; width: 100%; font-size: .9rem; }}
  th, td {{ border: 1px solid #e0e0e0; padding: .45rem .6rem; text-align: right; }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{ background: #f5f5f5; }}
  .meta {{ color: #888; font-size: .8rem; margin-bottom: 1.5rem; }}
</style>
</head>
<body>
<h1>estimador-cag — production monitor</h1>
<p class="meta">generated {summary["generated_at"]} · {summary["events"]} requests</p>
<div class="cards">
{cards}
</div>
<table>
<thead><tr>
  <th>endpoint</th><th>requests</th><th>error rate</th><th>mean ms</th><th>p95 ms</th>
  <th>cost/req USD</th><th>total USD</th><th>tokens</th><th>llm calls</th>
</tr></thead>
<tbody>
{endpoint_rows}
</tbody>
</table>
</body>
</html>
"""


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Aggregate request_completed events into a production monitor.",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        help="read from this file instead of stdin",
    )
    parser.add_argument("--html", type=Path, help="write a self-contained HTML page here")
    parser.add_argument("--json", type=Path, help="write the raw aggregates as JSON here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.log_file:
        lines: Iterable[str] = args.log_file.read_text(encoding="utf-8").splitlines()
    else:
        lines = sys.stdin

    summary = aggregate(parse_events(lines))

    if args.json:
        args.json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"dashboard json saved: {args.json}", file=sys.stderr)
    if args.html:
        args.html.write_text(render_html(summary), encoding="utf-8")
        print(f"dashboard html saved: {args.html}", file=sys.stderr)
    if not args.json and not args.html:
        print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
