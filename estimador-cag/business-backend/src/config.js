export function loadConfig(env = process.env) {
  return {
    port: Number(env.PORT || 3000),
    estimatorApiBaseUrl: env.ESTIMATOR_API_BASE_URL || "http://localhost:8000",
    aiServiceToken: env.AI_SERVICE_TOKEN || "",
    estimatorTimeoutMs: Number(env.ESTIMATOR_TIMEOUT_MS || 60000),
    databaseUrl: env.DATABASE_URL || "",
    chunkingTimeoutMs: Number(env.CHUNKING_TIMEOUT_MS || 600000),
    configTimeoutMs: Number(env.CONFIG_TIMEOUT_MS || 3000),
    configCacheTtlMs: Number(env.CONFIG_CACHE_TTL_MS || 15000),
    ragRetrievalApiKey: env.RAG_RETRIEVAL_API_KEY || "",
    ragEstimateApiKey: env.RAG_ESTIMATE_API_KEY || "",
    ragTimeoutMs: Number(env.RAG_TIMEOUT_MS || 120000),
    ragGenerateTimeoutMs: Number(env.RAG_GENERATE_TIMEOUT_MS || 300000),
    // El agente encadena varias llamadas al modelo en una sola petición.
    agentTimeoutMs: Number(env.AGENT_TIMEOUT_MS || 600000),
    // El grafo hace dos llamadas al modelo más la recuperación: más corto.
    graphTimeoutMs: Number(env.GRAPH_TIMEOUT_MS || 300000),
    corpusIndexTimeoutMs: Number(env.CORPUS_INDEX_TIMEOUT_MS || 10000),
    nodeEnv: env.NODE_ENV || "development",
  };
}
