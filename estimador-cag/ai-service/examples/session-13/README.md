# Session 13 — estimation graph

Session 13 re-expresses the Session 12 estimation flow as an explicit LangGraph
inside the AI service. See
[`specs/sesion-13-grafo-langgraph-estimacion.md`](../../specs/sesion-13-grafo-langgraph-estimacion.md)
for the full brief.

## Run it

```bash
# Offline mechanics smoke: in-process checkpointer + canned retrieval, no DB.
# Still needs OPENAI_API_KEY for the two LLM nodes.
uv run python scripts/run_graph_s13.py --memory --stub \
    --transcript examples/session-12/sample_transcript_simple.txt --out /tmp/graph_simple.txt

# Deliverable run: real Postgres checkpointer + real S9-S10 retrieval.
# Requires the stack up and both corpora ingested.
docker compose exec ai-service python scripts/run_graph_s13.py \
    --transcript examples/session-12/sample_transcript_complex.txt \
    --out examples/session-13/trace_complex.txt
```

`trace_complex.txt` is the real deliverable run, reproduced in
[`docs/sesion-13-grafo-langgraph.md`](../../docs/sesion-13-grafo-langgraph.md).

## Session 13 sample transcript

`sample_transcript_marcador.txt` — a discovery meeting for **Marcador**, a live
football-scores platform (Sofascore/Livescore style) with a public **web** and a
**mobile app**. It exercises a wide, realistic decomposition: data-provider
ingestion and normalisation (with fallback), backend/API, real-time layer,
public web, mobile app, push notifications, backoffice, accounts and favourites,
monetization (ads + subscription), infrastructure/observability and product
analytics — plus peak-concurrency (500k concurrent users) and latency (<2 s)
constraints, and delivery phases.

Its real run is kept in `trace_marcador.txt` (13 components, 96 reference
matches, 474.3 h, `status="needs_review"` because one component — Match Center &
Public/Internal APIs — had no historical reference). It is a good example of the
Level 3 conditional branch: the validation flags the unbudgeted component instead
of silently inventing a number.

```bash
docker compose exec ai-service python scripts/run_graph_s13.py \
    --transcript examples/session-13/sample_transcript_marcador.txt \
    --estimation-id s13-marcador \
    --out examples/session-13/trace_marcador.txt
```

## Multi-agent sample transcript (Sesión 13 en directo)

`sample_transcript_huellas.txt` — a discovery meeting (in Spanish, with plenty of
digressions) for **Huellas**, a chain of veterinary clinics that wants online
booking, vaccination reminders, a mobile app, a Sage ERP integration, a vet-hours
dashboard, role-based access and a serial-port scale in one of the clinics. It is
built to exercise the live multi-agent flow: the classifier must reformulate a
messy transcript, the structure agent proposes a wide module→task tree, the
`Send` fan-out estimates many tasks in parallel, and the serial-port scale is
deliberately unusual enough to lack a historical analog and trigger the recovery
agent (Vegeta), leaving a visible weak point in the reliability report.

```bash
# Interactive: prints each human gate and reads the decision (JSON or Enter).
docker compose exec ai-service python scripts/run_graph_s13.py --live \
    --transcript examples/session-13/sample_transcript_huellas.txt \
    --estimation-id s13-huellas

# Unattended: accept every gate.
docker compose exec ai-service python scripts/run_graph_s13.py --live --auto \
    --transcript examples/session-13/sample_transcript_huellas.txt \
    --estimation-id s13-huellas --out examples/session-13/trace_huellas.txt
```

You can also paste it into the web wizard at `/graph-estimations/new`.


