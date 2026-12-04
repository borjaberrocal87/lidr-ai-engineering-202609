# Session 14 — supervisor flow fixtures

Two transcripts exercise the two branches of the human review gate:

- `sample_transcript_happy_path.txt` — a single, well-grounded component
  (OAuth/JWT authentication backend) with clear precedent in the historical
  corpus. The gate does **not** trip: the run goes from `START` to `END`
  unattended.
- `sample_transcript_edge_case.txt` — a backoffice with precedent plus an
  actuarial reinsurance engine with **no** precedent. The confidence signal falls
  below the threshold and the gate pauses for a human, who then approves, adjusts
  or rejects.

## Reproducing the deliverable trace

The trace is produced by the script; it is not committed as a fake example.

```bash
# Offline mechanics (needs OPENAI_API_KEY only, no Docker/Postgres)
uv run python scripts/run_supervisor_s14.py --memory --stub \
    --transcript examples/session-14/sample_transcript_happy_path.txt

# Deliverable run (stack up + corpus ingested): pauses at the gate and resumes
docker compose exec api python scripts/run_supervisor_s14.py \
    --transcript examples/session-14/sample_transcript_edge_case.txt \
    --decision approve \
    --out examples/session-14/trace_edge_case.txt
```

The rendered trace (`routing_history`, `agent_contributions`, the gate reasons and
the human decision) is copied into `docs/sesion-14-sistema-multi-agente.md`.
