"""Modelos del pipeline de embeddings.

Entrada: presupuestos históricos normalizados (un presupuesto con lista de
componentes). Salida: chunks listos para embeber y, una vez vectorizados, los
vectores con sus estadísticas agregadas.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.schemas.agent_trace import AgentTrace


class Sector(StrEnum):
    """Sector de negocio del cliente (universo cerrado del sample)."""

    FINANCE = "finance"
    ECOMMERCE = "ecommerce"
    HEALTHCARE = "healthcare"
    INDUSTRIAL = "industrial"
    LOGISTICS = "logistics"
    EDUCATION = "education"
    MEDIA = "media"
    GOVERNMENT = "government"


class Complexity(StrEnum):
    """Bucket de complejidad del componente."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ClientMetadata(BaseModel):
    """Cliente del presupuesto. Viaja como contexto filtrable; no se embebe."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Nombre de la empresa cliente.")
    sector: Sector = Field(..., description="Sector de negocio del cliente.")
    country: str = Field(..., description="Código de país, p. ej. 'ES'.")


class BudgetComponent(BaseModel):
    """Una línea de un presupuesto histórico."""

    model_config = ConfigDict(extra="forbid")

    component_id: str = Field(
        ..., description="Id estable dentro del presupuesto, p. ej. 'AUTH-001'."
    )
    name: str = Field(..., description="Nombre corto y legible del componente.")
    description: str = Field(..., description="Descripción detallada del trabajo.")
    tech_stack: list[str] = Field(
        default_factory=list, description="Tecnologías implicadas en el componente."
    )
    estimated_hours: int = Field(..., ge=0, description="Horas estimadas para el componente.")
    complexity: Complexity = Field(..., description="Bucket de complejidad.")
    dependencies: list[str] = Field(
        default_factory=list, description="component_id de los que depende este componente."
    )
    # Sesión 9 — agrupación funcional de la tarea dentro del presupuesto. El
    # corpus task-level la usa para pintar ``Module:`` en el texto embebible.
    module: str | None = Field(default=None, description="Módulo funcional del componente.")


class Budget(BaseModel):
    """Presupuesto histórico completo."""

    model_config = ConfigDict(extra="forbid")

    budget_id: str = Field(..., description="Id estable del presupuesto, p. ej. 'BUD-2024-014'.")
    client_metadata: ClientMetadata
    project_summary: str = Field(..., description="Resumen en una línea del proyecto.")
    main_technology: str = Field(..., description="Tecnología principal del proyecto.")
    year: int = Field(..., ge=2000, le=2100, description="Año en que se produjo el presupuesto.")
    total_estimated_hours: int = Field(..., ge=0, description="Suma de horas de los componentes.")
    components: list[BudgetComponent] = Field(
        ..., min_length=1, description="Líneas del presupuesto."
    )


class Chunk(BaseModel):
    """Fragmento listo para embeber.

    ``text`` es lo que se manda a la API de embeddings; ``metadata`` lleva los
    campos filtrables que viajan con el chunk pero NO se embeben.
    """

    chunk_id: str = Field(..., description="Id trazable con formato '{budget_id}::{component_id}'.")
    text: str = Field(
        ..., description="Texto embebible: contexto del padre + detalle del componente."
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Campos filtrables que no se embeben."
    )
    token_count: int = Field(..., ge=0, description="Tokens de ``text`` según tiktoken.")


class EmbeddedChunk(Chunk):
    """Un :class:`Chunk` con su vector de embedding adjunto."""

    embedding: list[float] = Field(
        ..., description="Vector denso (1536 dims con text-embedding-3-small)."
    )


class IngestRequest(BaseModel):
    """Payload de ``POST /api/v1/embeddings/ingest`` (contrato persistente).

    Una petición = un documento. ``content`` es el JSON completo del
    presupuesto, validado contra :class:`Budget`, de modo que un corpus mal
    formado falla con 422 antes de tocar la base de datos o la API de
    embeddings.
    """

    model_config = ConfigDict(extra="forbid")

    source_path: str = Field(
        ...,
        min_length=1,
        max_length=1024,
        description="Procedencia del documento; única por ingesta.",
    )
    document_type: str = Field(
        ...,
        min_length=1,
        max_length=50,
        description="Familia documental, p. ej. 'historical_budget'.",
    )
    # Sesión 9 — vocabulario de tipos de chunk. El corpus de presupuestos usa
    # ``budget_component``; el corpus task-level, ``historical_task``.
    chunk_type: str = Field(
        default="budget_component",
        min_length=1,
        max_length=50,
        description="Tipo de chunk persistido (columna filtrable).",
    )
    content: Budget = Field(..., description="JSON completo del presupuesto.")


class IngestResponse(BaseModel):
    """Respuesta de ``POST /api/v1/embeddings/ingest``.

    Los vectores ya no viajan por HTTP: viven en pgvector. Solo se devuelven
    identificadores y métricas de la ingesta.
    """

    document_id: int = Field(..., description="Clave primaria del documento persistido.")
    chunks_created: int = Field(..., ge=0, description="Chunks persistidos para este documento.")
    embedding_dimension: int = Field(..., description="Dimensionalidad de los vectores guardados.")
    ingestion_time_ms: int = Field(..., ge=0, description="Tiempo de pared de la ingesta.")


class SearchRequest(BaseModel):
    """Payload de ``POST /api/v1/search``."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, description="Consulta semántica en texto libre.")
    k: int = Field(default=5, ge=1, le=50, description="Número de chunks más cercanos.")


class SearchHit(BaseModel):
    """Un chunk rankeado.

    ``chunk_id`` es la clave primaria de la base de datos; el id trazable del
    corpus (``BUD-X::COMP-Y``) viaja dentro de ``metadata``.
    """

    chunk_id: int
    document_id: int
    chunk_type: str
    content: str
    distance: float = Field(..., description="Distancia coseno (menor = más similar).")
    metadata: dict[str, Any]


class SearchResponse(BaseModel):
    """Respuesta de ``POST /api/v1/search``."""

    query: str
    k: int
    search_time_ms: int = Field(..., ge=0)
    results: list[SearchHit]


# --- Sesión 9 — RAG end-to-end sobre transcripciones -------------------------
# La estimación grounded es un contrato distinto del `EstimationResult` de la
# Sesión 4: aquí se trabaja en engineer-days, con módulos → tareas y citas
# obligatorias a los chunks históricos que respaldan cada cifra.

Scale = Literal["small", "medium", "large", "unknown"]
Confidence = Literal["high", "medium", "low", "insufficient"]
Relevance = Literal["primary", "supporting", "tangential"]
Impact = Literal["high", "medium", "low"]


class ProjectBrief(BaseModel):
    """Brief estructurado destilado de una transcripción de reunión.

    Es la salida de la etapa de comprensión: una transcripción tiene digresiones
    y ruido, así que extraemos solo lo que gobierna el retrieval (qué construir,
    con qué tecnología y bajo qué restricciones) en vez de embeber el texto
    crudo.
    """

    functionality: str = Field(description="Resumen funcional del proyecto.")
    technologies: list[str] = Field(default_factory=list)
    sector: str | None = Field(default=None, description="Sector del cliente, si se menciona.")
    scale: Scale = "unknown"
    country: str | None = Field(default=None, description="Código de país, p. ej. 'ES'.")
    regulations: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)


class RetrievedChunk(BaseModel):
    """Un chunk devuelto por el retriever con filtros de metadata.

    ``id`` es la clave primaria del chunk (el ``source id`` que se cita aguas
    abajo). ``sector`` y ``project_year`` se aplanan desde el JSONB del chunk
    para que generador y validador de citas vean una forma estable y tipada.
    """

    id: int
    document_id: int
    content: str
    sector: str | None = None
    project_year: int | None = None
    chunk_type: str
    distance: float = Field(description="Distancia coseno (menor = más similar).")
    budget_id: str | None = Field(
        default=None,
        description="Traceable parent budget id from JSONB metadata; used to grade "
        "precision by budget in the Session 10 evaluation.",
    )
    # Campos de la recuperación multifuente. Tienen default para no romper a los
    # consumidores de la Sesión 9, que solo conocían presupuestos.
    collection: str = Field(
        default="budget",
        description="Fuente de procedencia: budget / transcript / technical_doc. "
        "Viaja con el chunk para atribución, auditoría y depuración.",
    )
    source_id: str | None = Field(
        default=None,
        description="Id trazable del documento padre en cualquier fuente "
        "(budget_id, transcript_id, doc_id). Se usa para medir precisión.",
    )
    relevance_score: float | None = Field(
        default=None,
        description="Score final tras fusión/reranking (y vigencia), antes del corte. "
        "Mayor = mejor. None en el camino vectorial puro.",
    )
    document_date: date | None = Field(
        default=None,
        description="Fecha usada por la vigencia (año del presupuesto o fecha de reunión). "
        "None cuando la fuente no tiene una fecha utilizable.",
    )
    estimated_hours: int | None = Field(
        default=None,
        description="Horas históricas registradas en este chunk (componente de presupuesto "
        "o tarea histórica). None para fuentes sin horas. Lo lee el consenso de horas.",
    )


class RetrievalOutcome(BaseModel):
    """Resultado de la etapa de retrieval."""

    chunks: list[RetrievedChunk]
    low_confidence: bool = Field(
        description="True cuando ningún chunk superó el umbral (soft-fail)."
    )
    candidates_evaluated: int = Field(
        ge=0, description="Chunks puntuados antes de aplicar umbral y límite."
    )


class Citation(BaseModel):
    """Referencia de la estimación a un chunk recuperado."""

    source_id: int = Field(description="Id de BD del chunk citado (RetrievedChunk.id).")
    relevance: Relevance
    used_for: str = Field(description="Qué aportó esta fuente a la estimación.")


class Assumption(BaseModel):
    """Componente de la estimación NO respaldado por ninguna fuente."""

    description: str
    impact: Impact
    rationale: str


class SourceReference(BaseModel):
    """A verifiable, line-level citation back to a single retrieved chunk.

    Session 11 lifts citation from the coarse, estimate-global ``Citation``
    down to the individual estimate line: every grounded line carries the
    concrete chunk it derived from plus the verbatim evidence that backs it,
    so a reader (and ``grounding.verify_citations``) can check the claim
    instead of trusting it.
    """

    model_config = ConfigDict(extra="forbid")

    chunk_id: str = Field(
        description="Id of the retrieved chunk supporting this line — the `id` "
        "attribute of the <source> element it was taken from."
    )
    document_id: str = Field(
        description="Traceable parent document (budget_id for budget/task chunks, "
        "source_id for transcripts and technical docs) — the `document_id` "
        "attribute of the same <source> element."
    )
    evidence: str = Field(
        min_length=1,
        description="Verbatim span or figure copied from the source that backs "
        "this line. Quote the source; do not paraphrase.",
    )


class EstimationTask(BaseModel):
    """Una tarea concreta dentro de un módulo funcional, en engineer-days.

    Each task is an estimate *line*. When ``grounded`` is True the line derives
    from historical evidence and carries at least one ``SourceReference``; when
    False the line has no sufficient source data — it must not invent hours and
    should surface its scope as an ``Assumption`` instead.

    ``sources`` is the legacy int-id citation from Session 9. It is kept for
    backward compatibility and synchronised from ``citations`` after validation;
    new generators populate ``citations`` only.
    """

    name: str
    description: str | None = Field(default=None, description="Alcance en una línea.")
    engineer_days: int | None = Field(
        default=None,
        ge=0,
        description="Esfuerzo en engineer-days. None en la generación estructura-primero "
        "(S10): el LLM propone la estructura y las horas se derivan después por "
        "búsqueda vectorial por tarea, no aquí. Debe ser None cuando "
        "``grounded`` es False (sin datos => sin horas inventadas).",
    )
    grounded: bool = Field(
        default=False,
        description="True iff this line is backed by retrieved source data. False "
        "means 'no sufficient source data': the line carries no sources and no "
        "invented hours.",
    )
    citations: list[SourceReference] = Field(
        default_factory=list,
        description="Per-line citations. Non-empty iff ``grounded`` is True.",
    )
    sources: list[int] = Field(
        default_factory=list,
        description="Legacy chunk ids from Session 9. Do not populate in new prompts; "
        "it is synchronised from ``citations`` after validation.",
    )

    @model_validator(mode="after")
    def _grounding_integrity(self) -> EstimationTask:
        """Enforce the Session 11 line-level grounding contract.

        A grounded line must cite at least one source; an ungrounded line must
        neither cite sources nor invent hours. Legacy objects built by Session 9
        tests with only ``sources`` and ``engineer_days`` are tolerated: the
        validator only activates when the new fields are explicitly provided.
        """
        legacy_sources_only = not self.citations and bool(self.sources)
        if legacy_sources_only and ("citations" not in self.model_fields_set or not self.grounded):
            # Session 9 estimates carry only legacy sources. Treat them as
            # grounded instead of rejecting an otherwise valid cached estimate.
            # The citations-in-fields-set guard keeps a new response that
            # explicitly claims grounded=True without citations an error.
            self.grounded = True
            return self
        if "grounded" not in self.model_fields_set and not self.citations:
            return self
        if self.grounded and not self.citations:
            raise ValueError("a grounded line must cite at least one source")
        if not self.grounded and self.citations:
            raise ValueError("an ungrounded line (grounded=False) must not carry citations")
        if not self.grounded and self.sources:
            raise ValueError("an ungrounded line (grounded=False) must not carry legacy sources")
        if not self.grounded and self.engineer_days is not None:
            raise ValueError(
                "an ungrounded line (grounded=False) must leave engineer_days null; "
                "do not invent hours without source data"
            )
        if self.citations:
            self.sources = [
                int(citation.chunk_id)
                for citation in self.citations
                if citation.chunk_id.lstrip("-").isdigit()
            ]
        return self


class EstimationModule(BaseModel):
    """Bloque funcional (Auth, Pagos, Datos, Frontend, Infra, QA, PM…) que
    agrupa las tareas concretas necesarias para entregarlo."""

    name: str
    description: str | None = Field(default=None, description="Qué cubre este bloque funcional.")
    tasks: list[EstimationTask] = Field(default_factory=list)


class GroundedEstimate(BaseModel):
    """Estimación grounded producida a partir de presupuestos históricos.

    Basada en engineer-days y con citas obligatorias, distinta del
    ``EstimationResult`` de la Sesión 4 (euros/semanas/fases). El desglose se
    organiza en módulos funcionales, cada uno descompuesto en tareas concretas.
    Cuando el contexto recuperado es insuficiente, ``confidence='insufficient'``
    y los totales numéricos quedan a ``None`` con ``modules`` vacío (lo impone
    :func:`app.generation.rag.grounding.is_coherent_estimate`).
    """

    total_engineer_days: int | None = None
    modules: list[EstimationModule] = Field(default_factory=list)
    duration_weeks: int | None = None
    sources: list[Citation] = Field(default_factory=list)
    assumptions: list[Assumption] = Field(default_factory=list)
    confidence: Confidence
    reasoning: str = Field(description="Cómo se derivó la estimación de las fuentes.")
    insufficient_context_explanation: str | None = None


# ---- Sesión 11 — verificación programática de citaciones ---------------------

LineCitationStatus = Literal["grounded", "dangling", "insufficient"]


class LineCitation(BaseModel):
    """The citation status of a single estimate line."""

    module: str = Field(description="Module the line belongs to.")
    component: str = Field(description="The line (task) name.")
    status: LineCitationStatus = Field(
        description="grounded = all cited chunks were retrieved; dangling = at "
        "least one cited chunk_id was never in the context or points to the wrong "
        "document; insufficient = the line is flagged as having no sufficient "
        "source data."
    )
    cited_chunk_ids: list[str] = Field(default_factory=list)
    dangling_chunk_ids: list[str] = Field(
        default_factory=list, description="Cited ids that were never retrieved."
    )
    document_mismatches: list[str] = Field(
        default_factory=list,
        description="Citations whose chunk exists but whose document_id does not "
        "match the retrieved parent budget/document.",
    )
    reason: str | None = Field(
        default=None, description="Human-readable reason when status is not grounded."
    )


class CitationReport(BaseModel):
    """Aggregate result of verifying an estimate's citations against the context."""

    total_lines: int = Field(ge=0)
    grounded_lines: int = Field(ge=0, description="Lines whose every citation was retrieved.")
    dangling_lines: int = Field(ge=0, description="Lines with at least one fabricated citation.")
    insufficient_lines: int = Field(ge=0, description="Lines flagged as no sufficient data.")
    verified_citations: int = Field(
        ge=0, description="Count of individual citations that resolved to a retrieved chunk."
    )
    dangling_citations: list[str] = Field(
        default_factory=list,
        description="Sorted, de-duplicated cited ids that were never retrieved "
        "(line-level and estimate-global). Empty means every citation is real.",
    )
    dangling_global_citations: list[str] = Field(
        default_factory=list,
        description="Estimate-global Citation.source_id values that were never retrieved.",
    )
    document_mismatches: list[str] = Field(
        default_factory=list,
        description="Sorted, de-duplicated document mismatches across all lines.",
    )
    lines: list[LineCitation] = Field(default_factory=list)

    @property
    def has_dangling(self) -> bool:
        """True when any citation points outside the retrieved context.

        A document mismatch counts even when the chunk id exists, and a
        grounded line with no citations counts as dangling too.
        """
        return bool(self.dangling_citations or self.document_mismatches or self.dangling_lines)


# ---- Sesión 11 (directo) — calidad semántica de la generación ---------------
# La verificación de citas de la Sesión 11 (pre-work) prueba integridad
# REFERENCIAL: cada chunk citado existía en el contexto. Estos modelos cubren la
# capa siguiente, la SEMÁNTICA: que la cifra esté respaldada por esa evidencia y
# que el desacuerdo entre análogos no se esconda tras un punto medio.

LineQuality = Literal["grounded", "degraded", "insufficient"]


class HourRange(BaseModel):
    """Intervalo de horas cuando los análogos históricos discrepan.

    ``estimated_hours`` sigue siendo el número editable; el rango viaja al lado
    como señal de incertidumbre honesta, no lo sustituye.
    """

    low_hours: int = Field(ge=0, description="Cota inferior del intervalo (h).")
    high_hours: int = Field(ge=0, description="Cota superior del intervalo (h).")
    reason: str = Field(min_length=1, description="Por qué los análogos discrepan, en una frase.")

    @model_validator(mode="after")
    def _ordered_range(self) -> HourRange:
        if self.high_hours < self.low_hours:
            raise ValueError("high_hours debe ser >= low_hours")
        return self


class LineVerdict(BaseModel):
    """Dictamen del juez semántico sobre una línea de la estimación."""

    module: str = Field(description="Módulo de la línea (eco para emparejar).")
    component: str = Field(description="Nombre de la tarea (eco para emparejar).")
    entailed: bool = Field(
        description="True solo si la evidencia citada respalda la cifra y el alcance."
    )
    reason: str = Field(default="", description="Explicación breve del dictamen.")


class LineQualityGate(BaseModel):
    """Resultado del gate semántico para una línea concreta."""

    module: str
    component: str
    status: LineQuality = Field(
        description="grounded = cifra soportada por la evidencia; degraded = cita "
        "real pero cifra no soportada (alucinación semántica); insufficient = la "
        "línea no tiene datos de origen."
    )
    evidence_days: float | None = Field(
        default=None,
        ge=0.0,
        description="Techo determinista en engineer-days: horas históricas de los "
        "chunks que la línea cita.",
    )
    deviation: float | None = Field(
        default=None, ge=0.0, description="Desviación relativa frente al techo."
    )
    reason: str | None = Field(
        default=None, description="Motivo legible cuando el estado no es grounded."
    )


class HallucinationReport(BaseModel):
    """Agregado del gate semántico sobre toda la estimación."""

    total_lines: int = Field(ge=0)
    grounded_lines: int = Field(ge=0)
    degraded_lines: int = Field(ge=0, description="Líneas con alucinación semántica.")
    insufficient_lines: int = Field(ge=0)
    lines: list[LineQualityGate] = Field(default_factory=list)

    @property
    def has_degraded(self) -> bool:
        """True cuando alguna línea cita evidencia real pero una cifra no soportada."""
        return self.degraded_lines > 0


# ---- Sesión 11 (directo) — expansión incremental del corpus -----------------


class IndexRunRequest(BaseModel):
    """Lote de documentos nuevos para crecer el corpus (``POST /index/runs``)."""

    model_config = ConfigDict(extra="forbid")

    documents: list[Budget] = Field(min_length=1, max_length=100)
    document_type: str = Field(default="historical_budget", max_length=64)
    chunk_type: str = Field(default="budget_component", max_length=64)


class IndexRunResponse(BaseModel):
    """Acuse 202 del lote aceptado: job para seguir el progreso."""

    job_id: uuid.UUID
    documents_total: int = Field(ge=0)
    status: str


class IndexJobView(BaseModel):
    """Estado de un job de expansión (para el polling del cliente)."""

    job_id: uuid.UUID
    status: str
    documents_processed: int = Field(ge=0)
    error_message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class CollectionStats(BaseModel):
    """Tamaño y estado del índice de UNA colección de chunks."""

    collection: str
    documents: int = Field(ge=0)
    chunks: int = Field(ge=0)
    hnsw_indexed: bool


class CorpusStats(BaseModel):
    """Foto del corpus por colección, para el panel de crecimiento del índice."""

    collections: list[CollectionStats] = Field(default_factory=list)
    total_chunks: int = Field(ge=0)


# ---- Modelos HTTP de los routers S09 ----------------------------------------
# Nombrados `RetrievalQuery`/`TranscriptEstimateRequest` (no `SearchRequest`) para
# no colisionar con el contrato de la Sesión 8.


class RetrievalQuery(BaseModel):
    """Payload de ``POST /api/v1/retrieval/search`` (umbral + filtros)."""

    model_config = ConfigDict(extra="forbid")

    query_text: str = Field(min_length=10, max_length=2000)
    top_k: int = Field(default=10, ge=1, le=30)
    distance_threshold: float = Field(default=0.6, ge=0.0, le=2.0)
    sectors: list[str] | None = None
    project_year_min: int | None = Field(default=None, ge=2010, le=2100)
    project_year_max: int | None = Field(default=None, ge=2010, le=2100)
    chunk_types: list[str] | None = None
    # Session 10 overrides (None = fall back to runtime → settings).
    search_mode: Literal["vector", "hybrid"] | None = None
    rerank: bool | None = None


class TranscriptEstimateRequest(BaseModel):
    """Payload de ``POST /api/v1/estimate/from-transcript``."""

    model_config = ConfigDict(extra="forbid")

    transcript: str = Field(min_length=100, max_length=50_000)
    idempotency_key: str | None = Field(default=None, max_length=128)


# ---- Modelos por etapa para el wizard --------------------------------------


class BriefRequest(BaseModel):
    """Payload de ``POST /api/v1/estimate/stages/brief``."""

    model_config = ConfigDict(extra="forbid")

    transcript: str = Field(min_length=100, max_length=50_000)


class BriefOutcome(BaseModel):
    """Salida de la comprensión: brief estructurado + texto canónico de búsqueda."""

    brief: ProjectBrief
    retrieval_text: str = Field(description="Texto alineado con el corpus que se embebe.")


class ContextAssemblyRequest(BaseModel):
    """Payload de ``POST /api/v1/estimate/stages/assemble``.

    ``max_context_tokens`` cae al valor del servidor (``RAG_MAX_CONTEXT_TOKENS``)
    si se omite; un valor pequeño permite demostrar el truncado por chunks.
    """

    model_config = ConfigDict(extra="forbid")

    chunks: list[RetrievedChunk]
    max_context_tokens: int | None = Field(default=None, ge=256, le=64_000)


class ContextAssemblyOutcome(BaseModel):
    """Salida de la augmentación: bloque ``<source>`` y qué sobrevivió."""

    context_block: str
    kept_chunks: list[RetrievedChunk]
    dropped_count: int = Field(ge=0, description="Chunks descartados por el presupuesto.")
    token_count: int = Field(ge=0, description="Tokens del bloque de contexto.")


class GroundedGenerationRequest(BaseModel):
    """Payload de ``POST /api/v1/estimate/stages/generate``.

    ``kept_chunks`` son los chunks con los que se construyó el contexto; se usan
    para validar citas (sin source ids inventados) tras la generación.
    """

    model_config = ConfigDict(extra="forbid")

    context_block: str = Field(min_length=1)
    brief: ProjectBrief
    kept_chunks: list[RetrievedChunk] = Field(default_factory=list)
    include_hours: bool = Field(
        default=True,
        description="Cuando es False (S10), genera la estructura módulo→tarea SIN horas; "
        "las horas se derivan después por búsqueda vectorial. True preserva S9.",
    )


class GroundedGenerationOutcome(BaseModel):
    """Salida de la generación: estimación + señales de grounding para el wizard."""

    estimate: GroundedEstimate
    fabricated_source_ids: list[int] = Field(
        default_factory=list,
        description="Source ids citados que no están en kept_chunks (vacío = limpio). "
        "Legacy mirror of citation_report.dangling_citations.",
    )
    citation_report: CitationReport | None = Field(
        default=None,
        description="Session 11 per-line citation verification report (None for the "
        "full from-transcript pipeline, which logs the report instead).",
    )
    hallucination_report: HallucinationReport | None = Field(
        default=None,
        description="Sesión 11 (directo): auditoría semántica por línea (techo por "
        "evidencia + juez). None cuando el gate está apagado o no se ejecutó.",
    )
    coherent: bool = Field(
        description="False cuando una estimación insuficiente aún lleva números."
    )
    agent_trace: AgentTrace | None = Field(
        default=None,
        description="Sesión 12: traza del agente cuando la estructura la propuso él. "
        "None en la generación determinista.",
    )


# ---- Modelos de la generación estructura-primero (S10) ----------------------


class AgentOverrides(BaseModel):
    """Ajustes del agente que puede aportar un perfil (Sesión 12).

    Todos opcionales: un knob ausente cae al valor por defecto del servicio. Es
    el mismo ``config_payload`` que guarda el perfil de agente del business-backend.
    """

    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    max_iterations: int | None = Field(default=None, ge=1, le=20)
    search_top_k: int | None = Field(default=None, ge=1, le=30)
    search_distance_threshold: float | None = Field(default=None, ge=0.0, le=2.0)


class StructureRequest(BaseModel):
    """Payload de ``POST /api/v1/estimate/stages/structure`` (S10).

    El wizard genera la estructura módulo→tarea como descomposición libre del
    brief: sin retrieval y sin fuentes. Solo necesita el brief.
    """

    model_config = ConfigDict(extra="forbid")

    query: ProjectBrief
    agent: AgentOverrides | None = Field(
        default=None,
        description="Sesión 12: knobs del perfil para la variante agéntica. None en "
        "la generación determinista.",
    )


# ---- Modelos del consenso de horas por tarea (S10) -------------------------


class TaskNeighbor(BaseModel):
    """Una tarea histórica que casó con la tarea consultada (transparencia)."""

    source_id: int = Field(description="Id de BD del chunk historical_task.")
    budget_id: str | None = Field(default=None, description="Id trazable del proyecto padre.")
    estimated_hours: int = Field(ge=0, description="Horas registradas para esa tarea histórica.")
    distance: float = Field(
        description="Distancia coseno a la tarea consultada (menor = más cerca)."
    )


class TaskHoursEstimate(BaseModel):
    """Horas derivadas para una tarea desde el corpus histórico.

    ``has_match=False`` (ningún vecino bajo el umbral) deja ``estimated_hours`` y
    ``reliability`` a null: la UI marca la fila en rojo y la persona aporta el
    número en el paso de validación.

    Session 11 adds ``grounded`` and ``sources``: the exact historical chunks
    whose recorded hours produced the consensus. ``grounded`` is the new name
    for "has a source-backed value"; ``has_match`` stays as the legacy flag.
    """

    module: str = Field(description="Módulo al que pertenece la tarea (eco).")
    task: str = Field(description="Nombre de la tarea (eco).")
    estimated_hours: int | None = Field(
        default=None, ge=0, description="Horas del consenso ponderado, o null si no hay match."
    )
    reliability: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="0..1 confianza en las horas (cercanía x acuerdo entre vecinos).",
    )
    has_match: bool = Field(description="Si algún vecino cruzó el umbral de distancia.")
    grounded: bool = Field(
        default=False,
        description="True iff the hours came from at least one retrieved historical "
        "chunk. Mirrors ``has_match``; the new pipeline sets both explicitly.",
    )
    dispersion: float | None = Field(
        default=None,
        ge=0.0,
        description="Dispersión de las horas de los vecinos (coeficiente de variación); "
        "más alto = menos acuerdo.",
    )
    neighbors: list[TaskNeighbor] = Field(
        default_factory=list, description="Tareas históricas de las que salieron las horas."
    )
    sources: list[SourceReference] = Field(
        default_factory=list,
        description="Verbatim line-level citations built from the matching historical "
        "chunks. Non-empty iff ``grounded`` is True.",
    )
    hour_range: HourRange | None = Field(
        default=None,
        description="Sesión 11 (directo): intervalo honesto cuando los vecinos "
        "históricos discrepan más que el umbral de contradicción. None si están "
        "de acuerdo o si la síntesis está apagada.",
    )

    @model_validator(mode="after")
    def _grounding_integrity(self) -> TaskHoursEstimate:
        """Keep ``grounded``, ``has_match`` and ``sources`` consistent.

        Legacy fixtures that only set ``has_match`` are tolerated: ``grounded``
        is derived from it. The pipeline sets both fields explicitly and must
        provide sources for a grounded line.
        """
        legacy_match_without_sources = self.has_match and not self.sources and not self.grounded
        if "grounded" not in self.model_fields_set or legacy_match_without_sources:
            self.grounded = self.has_match
        if legacy_match_without_sources:
            # Serialized Session 10 responses predate sources: has_match=True is
            # the authoritative flag, so do not reject the cached value.
            return self
        if self.grounded != self.has_match:
            raise ValueError("grounded and has_match must agree")
        if self.grounded and not self.sources and "sources" in self.model_fields_set:
            raise ValueError("a grounded line must cite at least one source")
        if not self.grounded and self.sources:
            raise ValueError("an ungrounded line (grounded=False) must not carry sources")
        if not self.grounded and self.estimated_hours is not None:
            raise ValueError("an ungrounded line (grounded=False) must leave estimated_hours null")
        return self


class TaskHoursTaskInput(BaseModel):
    """Una tarea a estimar (nombre + descripción opcional)."""

    name: str = Field(min_length=1)
    description: str | None = None


class TaskHoursModuleInput(BaseModel):
    """Un módulo con sus tareas, tal y como lo revisó la persona antes de las horas."""

    name: str = Field(min_length=1)
    tasks: list[TaskHoursTaskInput] = Field(default_factory=list)


class TaskHoursRequest(BaseModel):
    """Payload de ``POST /api/v1/estimate/tasks/hours``."""

    modules: list[TaskHoursModuleInput] = Field(min_length=1)
    agent: AgentOverrides | None = Field(
        default=None,
        description="Sesión 12: knobs del perfil para la variante agéntica híbrida.",
    )


class TaskHoursResult(BaseModel):
    """Horas por tarea, en el orden en que se enviaron."""

    tasks: list[TaskHoursEstimate] = Field(default_factory=list)
    agent_trace: AgentTrace | None = Field(
        default=None,
        description="Sesión 12: traza de la fase de recuperación cuando el agente "
        "re-buscó las tareas no groundadas. None si todo se resolvió de forma "
        "determinista.",
    )
