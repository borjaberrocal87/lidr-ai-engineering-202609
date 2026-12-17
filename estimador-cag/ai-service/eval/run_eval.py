#!/usr/bin/env python3
"""Session 16 — evaluation harness: run the golden set against the DEPLOYED service.

This is the opposite of the test suite. CI mocks the model because CI tests
*our code*; this harness calls the real model because it evaluates *the model*.
It therefore spends money, is non-deterministic, and must never gate an
ordinary commit — it runs deliberately, against a running system.

    docker compose exec ai-service python eval/run_eval.py
    uv run python eval/run_eval.py --base-url http://localhost:8000 --limit 1
    uv run python eval/run_eval.py --case case-006-avionics-certification-no-precedent

WHERE IT HAS TO RUN. Since Session 15 the AI service publishes no ports: from
outside, only the business backend is reachable. So this harness runs INSIDE
the perimeter — on the instance, against ``http://localhost:8000`` from within
the ``ai-service`` container — or from the host with the dev override, which
republishes 8000 on purpose. That is not an obstacle to work around; it is the
deployment boundary doing its job.

AUTHENTICATION is the two independent Session 15/09 layers, both read from the
environment and never hardcoded:

* ``X-Service-Token`` (``AI_SERVICE_TOKEN``) — may you talk to this service at all
* ``X-API-Key``      (``ESTIMATE_API_KEY``)  — may you call this particular router

Exit code is 0 only if every case passes, so the same file can later be wired
as a deliberate regression gate without being rewritten.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_GOLDEN_SET = EVAL_DIR / "golden_set.json"
DEFAULT_REPORTS_DIR = EVAL_DIR / "reports"

ENDPOINT = "/api/v1/estimate/from-transcript"

# The endpoint is rate limited to 10/minute (S9). Stay under it with a margin
# rather than discovering the limit as a 429 halfway through a paid run.
MAX_CALLS_PER_MINUTE = 8
THROTTLE_SECONDS = 60 / MAX_CALLS_PER_MINUTE


def load_golden_set(path: Path | str = DEFAULT_GOLDEN_SET) -> list[dict[str, Any]]:
    """Load and sanity-check the golden set.

    The checks are deliberately strict: a golden set that silently loses its
    abstention case still produces a healthy-looking report, which is worse
    than no report at all.
    """
    cases = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{path}: expected a non-empty list of cases")

    seen: set[str] = set()
    for case in cases:
        case_id = case.get("id")
        if not case_id or case_id in seen:
            raise ValueError(f"{path}: missing or duplicated case id {case_id!r}")
        seen.add(case_id)
        # TranscriptEstimateRequest enforces this server-side; failing here
        # costs nothing, failing there costs a round trip and a confusing 422.
        if len(case.get("transcript", "")) < 100:
            raise ValueError(f"{case_id}: transcript must be at least 100 characters")
        if not case.get("expect_abstention"):
            low, high = case.get("acceptable_range") or (None, None)
            if low is None or high is None or low > high:
                raise ValueError(f"{case_id}: an estimation case needs a valid acceptable_range")

    if not any(c.get("expect_abstention") for c in cases):
        raise ValueError(f"{path}: the golden set must contain at least one abstention case")
    return cases


def build_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("AI_SERVICE_TOKEN")
    api_key = os.environ.get("ESTIMATE_API_KEY")
    if token:
        headers["X-Service-Token"] = token
    if api_key:
        headers["X-API-Key"] = api_key
    return headers


def call_estimate(client: httpx.Client, case: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    """POST one transcript and time it.

    NOTE the absence of ``idempotency_key``. Sending one would return the
    stored estimate from a previous run (S9 idempotency): the request would
    look fast and free, and the evaluation would measure the cache, not the
    model. Every case here is meant to be a fresh call.
    """
    started = time.perf_counter()
    try:
        response = client.post(
            ENDPOINT,
            json={"transcript": case["transcript"]},
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        return {
            "status": 0,
            "body": {},
            "latency_ms": (time.perf_counter() - started) * 1000,
            "transport_error": f"{type(exc).__name__}: {exc}",
        }

    latency_ms = (time.perf_counter() - started) * 1000
    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text[:500]}
    return {"status": response.status_code, "body": body, "latency_ms": latency_ms}


def _citation_validity(body: dict[str, Any]) -> bool | None:
    """Every grounded task line must cite at least one source, and no other
    line may invent one.

    ``grounding.verify_citations`` (S11) enforces this server-side, so a False
    here means the contract broke — exactly the kind of thing worth noticing
    from the outside rather than trusting.
    """
    lines = [t for m in (body.get("modules") or []) for t in (m.get("tasks") or [])]
    if not lines:
        return None
    return all(
        (t.get("sources") or []) if t.get("grounded") else not (t.get("sources") or [])
        for t in lines
    )


def evaluate_case(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Compare one response against what we decided a good answer looks like."""
    body = result["body"] if isinstance(result.get("body"), dict) else {}
    base: dict[str, Any] = {
        "id": case["id"],
        "difficulty": case.get("difficulty", "unknown"),
        "status": result["status"],
        "latency_ms": round(result["latency_ms"], 1),
        "confidence": body.get("confidence"),
    }

    if result["status"] != 200:
        detail = result.get("transport_error") or str(body)[:200]
        return {**base, "type": "error", "passed": False, "detail": detail}

    predicted = body.get("total_engineer_days")
    confidence = body.get("confidence")

    # --- abstention: the safety case ---------------------------------------
    if case.get("expect_abstention"):
        # Our contract is categorical (S11): abstention means
        # confidence='insufficient' AND numeric totals are None — an invariant
        # the service already defends via grounding.is_coherent_estimate.
        abstained = confidence == "insufficient" and predicted is None
        return {
            **base,
            "type": "abstention",
            "passed": abstained,
            "predicted": predicted,
            "detail": (
                "abstained correctly"
                if abstained
                else f"answered {predicted} engineer-days with confidence={confidence!r}"
            ),
        }

    # --- estimation ---------------------------------------------------------
    low, high = case["acceptable_range"]
    within_range = predicted is not None and low <= predicted <= high
    expected = case.get("expected_engineer_days")
    abs_error = abs(predicted - expected) if (predicted is not None and expected) else None

    return {
        **base,
        "type": "estimation",
        "passed": within_range,
        "predicted": predicted,
        "expected": expected,
        "acceptable_range": [low, high],
        "abs_error": abs_error,
        "citation_validity": _citation_validity(body),
        "detail": (
            "within range"
            if within_range
            else f"{predicted} outside [{low}, {high}]"
            if predicted is not None
            else f"no number (confidence={confidence!r})"
        ),
    }


def summarise(evaluations: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate the per-case verdicts into the report's headline metrics."""
    estimations = [e for e in evaluations if e["type"] == "estimation"]
    abstentions = [e for e in evaluations if e["type"] == "abstention"]
    errors = [e["abs_error"] for e in estimations if e.get("abs_error") is not None]
    latencies = [e["latency_ms"] for e in evaluations]
    citation_flags = [
        e["citation_validity"] for e in estimations if e.get("citation_validity") is not None
    ]

    return {
        "within_range_rate": (
            sum(1 for e in estimations if e["passed"]) / len(estimations) if estimations else None
        ),
        "mean_absolute_error": sum(errors) / len(errors) if errors else None,
        "abstention_correct": (all(e["passed"] for e in abstentions) if abstentions else None),
        "mean_latency_ms": sum(latencies) / len(latencies) if latencies else None,
        "citation_validity_rate": (
            sum(1 for f in citation_flags if f) / len(citation_flags) if citation_flags else None
        ),
        "cases_total": len(evaluations),
        "cases_passed": sum(1 for e in evaluations if e["passed"]),
    }


def run(
    cases: list[dict[str, Any]],
    *,
    base_url: str,
    timeout: float,
    reports_dir: Path,
) -> dict[str, Any]:
    evaluations: list[dict[str, Any]] = []
    with httpx.Client(base_url=base_url, headers=build_headers()) as client:
        for index, case in enumerate(cases):
            if index:
                time.sleep(THROTTLE_SECONDS)  # stay under the 10/min rate limit
            print(f"→ {case['id']} ({case.get('difficulty', '?')}) ...", file=sys.stderr)
            result = call_estimate(client, case, timeout=timeout)
            evaluations.append(evaluate_case(case, result))

    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "base_url": base_url,
        "endpoint": ENDPOINT,
        **summarise(evaluations),
        "cases": evaluations,
    }
    reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = reports_dir / f"report-{stamp}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"report saved: {out}", file=sys.stderr)
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the golden set against the deployed service.",
    )
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--golden-set", type=Path, default=DEFAULT_GOLDEN_SET)
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR)
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="per-request timeout in seconds (the full pipeline is slow)",
    )
    parser.add_argument("--limit", type=int, help="only run the first N cases (cheap smoke)")
    parser.add_argument("--case", help="run a single case by id")
    return parser


if __name__ == "__main__":
    args = _build_parser().parse_args()

    cases = load_golden_set(args.golden_set)
    if args.case:
        matches = [c for c in cases if c["id"] == args.case]
        if not matches:
            _build_parser().error(f"unknown case {args.case!r}")
        cases = matches
    if args.limit:
        cases = cases[: args.limit]

    report = run(cases, base_url=args.base_url, timeout=args.timeout, reports_dir=args.reports_dir)
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    for case in report["cases"]:
        mark = "PASS" if case["passed"] else "FAIL"
        print(f"{mark}  {case['id']:<44} {case['detail']}")
    sys.exit(0 if report["cases_passed"] == report["cases_total"] else 1)
