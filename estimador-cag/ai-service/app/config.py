from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Sesión 15 — el servicio IA vive en `ai-service/`: BASE_DIR apunta ahí (los
# datos del catálogo y el corpus se resuelven relativos a este directorio).
BASE_DIR = Path(__file__).resolve().parent.parent
# El `.env` es único y compartido (compose + servicio): vive en la raíz del
# repo, un nivel por encima de `ai-service/`.
ENV_FILE = BASE_DIR.parent / ".env"

APP_NAME = "Estimador de Software CAG"
DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-haiku-4-5",
}
DEFAULT_TEMPERATURE = 0.2


def reveal_secret(value: SecretStr | str | None) -> str | None:
    """Devuelve el valor en claro de un secreto, o `None` si está vacío.

    Acepta tanto `SecretStr` (producción) como `str` (tests) para no acoplar
    los dobles a la representación del secreto.
    """
    if value is None:
        return None
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "DEBUG"
    log_format: Literal["console", "json"] = "console"

    llm_provider: Literal["openai", "anthropic", "custom"] = "openai"
    llm_model: str = ""
    llm_fallback_model: str = ""
    llm_routing_mode: Literal["fallback", "balanced"] = "fallback"
    temperature: float = DEFAULT_TEMPERATURE

    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_max_tokens: int = 2048
    description_min_length: int = 20
    description_max_length: int = 50_000

    cache_backend: Literal["memory", "redis", "none"] = "memory"
    cache_ttl: int = 86_400
    redis_url: str = "redis://localhost:6379"

    # Sesión 4 — salida estructurada (JSON schema + validación + reintento).
    structured_max_retries: int = 2

    # Sesión 4 — guardrails de entrada/salida.
    guardrails_enabled: bool = True
    guardrail_moderation_enabled: bool = True

    # Sesión 4 — caché semántica (embeddings + Redis Stack / RediSearch).
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: float = 0.85
    semantic_cache_ttl: int = 86_400
    # Si true, se registran los aciertos potenciales pero no se sirven.
    semantic_cache_log_only: bool = False
    embedding_model: str = "text-embedding-3-small"
    # Endpoint OpenAI-compatible para embeddings (vacío = usar OpenAI estándar).
    embedding_base_url: str = ""
    embedding_api_key: SecretStr | None = None

    # Sesión 5 — memoria conversacional y adjuntos.
    # MAX_CONVERSATION_TURNS cuenta pares user+assistant. El system prompt es
    # invariante y se regenera cada turno, fuera de la ventana.
    max_conversation_turns: int = 6
    # Tope por adjunto extraído (caracteres), para proteger el prompt.
    max_attachment_chars: int = 60_000
    # Vacío => usa el modelo principal del servicio para extraer metadata.
    metadata_extractor_model: str = ""
    # Versión del prompt conversacional. Vacío => default del loader ("v3" tras
    # la sesión 5 del directo).
    conversational_prompt_version: str = ""

    # Sesión 5 (directo) — patrón Actor-Critic-Boss.
    # Vacío => usa el modelo principal del servicio como Critic.
    critic_model: str = ""
    boss_max_iterations: int = 2

    # Sesión 5 (directo) — compresión de memoria con anclas.
    # Vacío => usa el modelo principal del servicio para resumir/decidir anclas.
    compression_model: str = ""
    anchor_detection_mode: Literal["heuristic", "llm"] = "heuristic"

    # Sesión 7 (directo) — modelos de las estrategias de chunking con LLM.
    propositional_chunker_model: str = "gpt-4o-mini"
    contextual_chunker_model: str = "claude-sonnet-4-5"

    # Catálogo de modelos seleccionables en caliente desde Ajustes. Se filtra
    # por las API keys realmente configuradas.
    available_models: list[str] = [
        "gpt-5",
        "gpt-5-mini",
        "gpt-4o-mini",
        "gpt-4o",
        "claude-haiku-4-5",
        "claude-sonnet-4-5",
        "deepseek-v4-flash",
    ]

    # Sesión 6 — ingesta de datos, persistencia y PII.
    # Postgres (imagen pgvector) para el tracking de jobs y el mapping de PII.
    # En docker-compose se sobreescribe a vector-db:5432.
    database_url: str = "postgresql+psycopg://estimator:estimator@localhost:5433/estimator"
    # Sesión 8 (directo) / Sesión 11 (directo) — búsqueda con índice halfvec.
    # La migración 0005 crea ``ix_*_embedding_hnsw`` sobre
    # ``(embedding::halfvec(1536))`` con ``halfvec_cosine_ops``; activar esto
    # alinea el operador de la query con el índice. Se deja en ``True`` porque la
    # migración ya viene aplicada con la rama; sin ella, el cast por fila puede
    # empeorar el plan (ponlo a ``False`` por .env si corres sin 0005).
    search_use_halfvec: bool = True
    # Catálogo YAML de fuentes (se carga una vez al arrancar). Relativo a BASE_DIR
    # si no es absoluto.
    catalog_path: Path = Path("data/catalog/catalog.yaml")
    # Raíz donde se resuelven los `location` del catálogo.
    ingestion_data_root: Path = Path("data/seed")
    # Modelo spaCy que usa Presidio para detectar PERSON/LOC en español.
    presidio_spacy_model: str = "es_core_news_md"
    # Locale de Faker para generar pseudónimos consistentes por tipo de entidad.
    pseudonym_faker_locale: str = "es_ES"
    # Sal manual del HMAC que indexa el mapping de PII. Rotarla invalida los
    # mappings previos (palanca GDPR art. 17). Cambiar en producción.
    pseudonym_hash_salt: str = "change-me-in-prod"
    # Si está activo, la ingesta pseudonimiza el texto de las fuentes con PII
    # (``sensitivity.has_pii``) antes de marcarlas como completadas. Requiere el
    # modelo spaCy de Presidio; sólo se carga cuando hace falta.
    ingestion_pseudonymize_pii: bool = True

    # Sesión 9 — RAG end-to-end sobre transcripciones.
    # Modelo que extrae el brief estructurado de la transcripción. Barato y
    # rápido: la calidad fina la aporta la generación grounded.
    rag_brief_model: str = "gpt-5-mini"
    # Presupuesto de salida del brief. Menor que el de generación: el brief es
    # un objeto pequeño, pero los tokens de razonamiento también cuentan.
    rag_brief_max_tokens: int = 8_192
    # Modelo que produce la estimación final (módulos → tareas).
    rag_generation_model: str = "gpt-5"
    # Los modelos de razonamiento (familia gpt-5) aceptan este parámetro.
    rag_generation_reasoning_effort: Literal["minimal", "low", "medium", "high"] = "high"
    # Presupuesto de salida de la generación. Los tokens de razonamiento
    # consumen parte del presupuesto, de ahí el valor alto.
    rag_generation_max_tokens: int = 64_000
    # Sesión 10 — estructura interactiva (wizard). Es un paso de UI, no una
    # generación grounded: debe responder en decenas de segundos. Usa un modelo
    # rápido y un esfuerzo bajo por defecto, separado del S9.
    rag_structure_model: str = "gpt-5-mini"
    rag_structure_reasoning_effort: Literal["minimal", "low", "medium", "high"] = "low"
    rag_structure_max_tokens: int = 24_000
    # Deadline duro del endpoint. Si el proveedor se cuelga, la API corta y
    # devuelve 504 en vez de dejar la petición abierta más que el wizard.
    rag_structure_timeout_seconds: float = 180.0
    # Sesión 12 — capa agéntica. El bucle lo conduce nuestro código sobre la
    # Responses API; estos valores son el default del CLI y del endpoint.
    agent_model: str = "gpt-5"
    agent_reasoning_effort: Literal["minimal", "low", "medium", "high"] = "medium"
    # Salvaguarda del bucle: máximo de idas y vueltas con la API.
    agent_max_iterations: int = 10
    # search_budgets busca sobre budget_component + historical_task.
    agent_search_top_k: int = 8
    agent_search_distance_threshold: float = 0.6
    # Fase 2 híbrida: una tarea groundada por debajo de esta fiabilidad vuelve al
    # agente para una re-búsqueda (0.35 = "casó, pero flojo").
    agent_recovery_reliability_threshold: float = 0.35

    # Sesión 13 — grafo LangGraph de estimación. Solo dos nodos llaman al LLM
    # (extracción y clasificación) y usan un modelo barato; la consolidación es
    # determinista (modelo de costes de S12).
    graph_extraction_model: str = "gpt-5-mini"
    graph_extraction_max_tokens: int = 8_192
    # El nodo search_budgets reutiliza el backend de S12; estos son sus defaults.
    graph_search_top_k: int = 8
    graph_search_distance_threshold: float = 0.6
    # Observabilidad (Logfire). Sin token los spans corren en local y no exportan.
    logfire_service_name: str = "estimador-cag"
    logfire_token: SecretStr | None = None
    # Sesión 13 (en directo) — flujo multi-agente. El clasificador juzga la
    # complejidad y reformula el brief con un modelo barato; el análisis de
    # fiabilidad y la propuesta comercial usan un modelo más capaz.
    graph_classifier_model: str = "gpt-4o-mini"
    graph_classifier_max_tokens: int = 2_048
    graph_analysis_model: str = "gpt-4o"
    graph_analysis_max_tokens: int = 4_096
    graph_proposal_model: str = "gpt-4o"
    graph_proposal_max_tokens: int = 8_192
    # La propuesta es un paso bonus tras el gate 2; apagarla no toca el flujo.
    graph_proposal_enabled: bool = True
    # Mapa complejidad → reasoning_effort del agente de estructura (JSON en .env).
    graph_structure_effort_by_complexity: dict[str, str] = {
        "low": "low",
        "medium": "medium",
        "high": "high",
    }
    # Personas didácticas (Dragon Ball) en los prompts de los agentes.
    graph_personas_enabled: bool = False
    # TTL del feed de actividad en vivo del grafo (segundos).
    graph_activity_ttl: int = 3_600

    # Sesión 14 — flujo supervisor multi-agente. El router decide con un modelo
    # barato; el presupuesto de pasos es el techo duro a bucles y gasto. La
    # puerta humana se dispara por señal (confianza / fuera de rango / sin
    # precedente), no de forma incondicional.
    supervisor_routing_model: str = "gpt-5-mini"
    supervisor_max_steps: int = 12
    supervisor_confidence_threshold: float = 0.6
    supervisor_min_grounded_ratio: float = 0.5
    supervisor_audit_args_preview_chars: int = 200
    # Sesión 14 (en directo) — patrón de competición: dos estimadores con priores
    # opuestos en paralelo + un sintetizador que devuelve un rango (nunca media).
    # Apagado por defecto: el camino de referencia (consolidación determinista)
    # no cambia. La divergencia aritmética penaliza el confidence de la puerta.
    supervisor_competition_enabled: bool = False
    supervisor_competition_model: str = "gpt-4o"
    supervisor_competition_max_tokens: int = 2_048
    supervisor_divergence_penalty: float = 0.4
    # Sesión 14 (en directo) — sandboxing de escritura: un agente ``persistence_agent``
    # con la tool irreversible ``save_estimate`` tras la puerta humana. La pausa
    # humana es la autorización de la escritura sin vuelta atrás.
    supervisor_persistence_enabled: bool = False

    # Retrieval: k candidatos, umbral de distancia coseno (menor = más similar)
    # y presupuesto de contexto en tokens.
    rag_retrieval_top_k: int = 10
    rag_retrieval_distance_threshold: float = 0.6
    rag_max_context_tokens: int = 30_000
    # TTL de la caché de idempotencia de estimaciones (segundos).
    rag_idempotency_ttl: int = 86_400
    # API keys de los endpoints S09. Si una clave no está configurada, su
    # endpoint responde 401: el wizard debe enviar la cabecera X-API-Key.
    retrieval_api_key: SecretStr | None = None
    estimate_api_key: SecretStr | None = None

    # Sesión 15 — autenticación servicio-a-servicio. Token compartido backend
    # de negocio -> servicio IA, cabecera `X-Service-Token`. Capa 1 (quién
    # entra); las API keys de arriba son la capa 2 (qué puede hacer). Vacío =>
    # el middleware queda DESACTIVADO (útil en local y tests); el arranque
    # registra un warning para que un despliegue sin token no pase inadvertido.
    ai_service_token: SecretStr | None = None

    # Session 10 — hybrid search (vector + lexical) and reranking.
    # Default retrieval mode: "vector" reproduces the Session 9 baseline;
    # "hybrid" fuses dense and lexical branches with RRF. Overridable per
    # request and at runtime.
    retrieval_search_mode: Literal["vector", "hybrid"] = "vector"
    # Whether the cross-encoder reranks by default. Off keeps the baseline
    # cheap; recall-then-rerank turns on per request or at runtime.
    reranker_enabled: bool = False
    # Multilingual cross-encoder (ES+EN), small enough for CPU at teaching
    # latencies.
    reranker_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    # Recall width before fusion/reranking: retrieve this many cheap candidates
    # and let the cross-encoder cut them down to rerank_top_n.
    retrieval_recall_top_k: int = 50
    rerank_top_n: int = 5
    # RRF smoothing constant (Cormack et al. default). Larger = a document must
    # rank well in BOTH branches to win; smaller = a single #1 can dominate.
    rrf_k: int = 60

    # Sesión 10 — recuperación multifuente. Cada etapa es conmutable para poder
    # medirla en aislamiento: el pipeline completo es el camino MÁXIMO, no el
    # único. Estos son los defaults del .env; enrutado, plan de consulta y
    # vigencia también se cambian en caliente desde Ajustes.
    retrieval_multi_source_enabled: bool = True
    retrieval_routing_enabled: bool = True
    retrieval_query_plan_enabled: bool = True
    # La vigencia es un re-peso suave: apagada por defecto. Encenderla solo con
    # evidencia; nunca como un boost mágico.
    retrieval_freshness_enabled: bool = False
    # Modelos pequeños y rápidos para el clasificador de fuentes y el plan de
    # consulta. Ambos están en AVAILABLE_MODELS y se cambian en Ajustes.
    router_model: str = "gpt-4o-mini"
    query_plan_model: str = "gpt-4o-mini"
    # Vida media exponencial de la vigencia: weight = 0.5 ** (edad/vida_media).
    # ≈2,5 años: los presupuestos envejecen despacio, la recencia solo desempata.
    freshness_half_life_days: int = 900
    # Topes del plan de consulta (sub-queries) y del enrutador (fuentes).
    query_max_subqueries: int = 4
    router_max_targets: int = 3
    # Consenso de horas por tarea: vecinos que se promedian y suelo de distancia.
    # Superar el suelo significa "sin análogo" y la tarea se marca en rojo.
    task_hours_top_k: int = 5
    task_hours_distance_threshold: float = 0.45

    # Sesión 11 (directo) — calidad de la generación. Tres palancas conmutables
    # en caliente desde Ajustes; los defaults reproducen el camino completo.
    # 1) Gate semántico: capa sobre la verificación de citas. Prueba que la cifra
    #    esté respaldada por la evidencia citada, no solo que la cita exista.
    hallucination_gate_enabled: bool = True
    # Modelo del juez estricto (una llamada batched por estimación). Barato basta;
    # está en AVAILABLE_MODELS y se cambia en Ajustes.
    hallucination_judge_model: str = "gpt-5-mini"
    # Tolerancia relativa del techo por evidencia: pasarse más de esta fracción
    # por encima de las horas históricas citadas degrada la línea (0.5 = +50%).
    hallucination_numeric_tolerance: float = 0.5
    # 2) Augmentación del contexto: compresión extractiva y reordenado por
    #    extremos, medibles por separado.
    augmentation_enabled: bool = True
    augmentation_compress: bool = True
    augmentation_reorder: bool = True
    # 3) Síntesis de horas: si la dispersión de los análogos cruza este umbral
    #    (coeficiente de variación), se emite un rango además del punto.
    synthesis_enabled: bool = True
    synthesis_contradiction_threshold: float = 0.35

    open_ai_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    custom_llm_base_url: str = ""
    custom_llm_api_key: SecretStr | None = None

    @model_validator(mode="after")
    def _resolve_model(self) -> "Settings":
        """Deriva el modelo por defecto del proveedor activo.

        Así no se puede arrancar con una pareja proveedor/modelo incoherente
        (p. ej. `openai` con un modelo de Anthropic) por olvidar `LLM_MODEL`.
        El proveedor `custom` no tiene default: exige modelo explícito.
        """
        if self.llm_model:
            return self
        default = DEFAULT_MODELS.get(self.llm_provider)
        if default is None:
            raise ValueError(f"LLM_MODEL es obligatorio para el proveedor {self.llm_provider!r}.")
        self.llm_model = default
        return self

    @property
    def is_configured(self) -> bool:
        """Indica si el proveedor activo tiene todo lo necesario para llamar."""
        if self.llm_provider == "openai":
            return bool(reveal_secret(self.open_ai_key))
        if self.llm_provider == "anthropic":
            return bool(reveal_secret(self.anthropic_api_key))
        if self.llm_provider == "custom":
            return bool(reveal_secret(self.custom_llm_api_key)) and bool(self.custom_llm_base_url)
        return False

    @property
    def has_moderation(self) -> bool:
        """La moderación usa la API de OpenAI; sin clave propia se desactiva."""
        return self.guardrail_moderation_enabled and bool(reveal_secret(self.open_ai_key))

    @property
    def has_embeddings(self) -> bool:
        """Hay embeddings si se configura un endpoint propio o si hay clave OpenAI."""
        if self.embedding_base_url and reveal_secret(self.embedding_api_key):
            return True
        return bool(reveal_secret(self.open_ai_key))


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
