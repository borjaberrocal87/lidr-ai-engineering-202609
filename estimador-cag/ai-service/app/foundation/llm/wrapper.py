"""Wrapper de abstracción de proveedores sobre LiteLLM.

Concentra en un único punto todo lo transversal a la llamada al LLM:

- **Selección de proveedor** mediante un `Router`. En modo `fallback` usa un
  modelo primario y salta al secundario solo si el primario falla; en modo
  `balanced` reparte las peticiones entre ambos. Ver `LLM_ROUTING_MODE`.
- **Caché exact-match** de la respuesta (`ResponseCache`), con flag `cache_hit`.
- **Coste estimado** a partir de una tabla de precios por millón de tokens.
- **Métricas** de la generación (tokens, latencia, truncamiento, fallback).

La lógica de negocio (construcción del prompt CAG, validación de la entrada,
mapeo al contrato del servicio) permanece en `llm_service.py`; el wrapper solo
habla con el proveedor.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal, TypeVar

import litellm
import structlog
from litellm.exceptions import Timeout as LiteLLMTimeout
from litellm.router import Router
from openai import OpenAIError
from pydantic import BaseModel, ValidationError

from app.foundation.cache.backends import ResponseCache, make_cache_key
from app.foundation.llm.errors import LLMProviderError
from app.foundation.llm.runtime_config import RuntimeModelConfig
from app.foundation.observability.metrics import record_llm_call

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

Provider = Literal["openai", "anthropic", "custom"]
RoutingMode = Literal["fallback", "balanced"]

StructuredModel = TypeVar("StructuredModel", bound=BaseModel)

# En modo `fallback` cada deployment tiene su propio `model_name` y el Router
# salta del primario al secundario solo si el primario falla. En modo `balanced`
# ambos comparten el mismo `model_name` y LiteLLM reparte las peticiones
# (routing_strategy por defecto: simple-shuffle).
ROUTER_PRIMARY_NAME = "primary"
ROUTER_FALLBACK_NAME = "fallback"
ROUTER_BALANCED_NAME = "estimator"

_DATE_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$|-\d{8}$")

# Coste por 1M de tokens (USD). Actualízalo cuando cambien los precios.
MODEL_COSTS: dict[str, dict[str, float]] = {
    "gpt-5": {"input": 1.25, "output": 10.00},
    "gpt-5-mini": {"input": 0.25, "output": 2.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "claude-haiku-4-5": {"input": 1.00, "output": 5.00},
    "claude-haiku-4-5-20251001": {"input": 1.00, "output": 5.00},
    "claude-sonnet-4-5": {"input": 3.00, "output": 15.00},
    "deepseek-v4-flash": {"input": 0.30, "output": 1.12},
}


@dataclass
class StreamMetrics:
    """Métricas de una generación en streaming, rellenadas al agotar el generador."""

    model: str = ""
    provider: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    truncated: bool = False
    cost_usd: float | None = None
    cache_hit: bool = False
    fallback_used: bool = False


def _normalise_model_name(model: str) -> str:
    """Elimina prefijos de proveedor (``openai/``) que LiteLLM puede devolver."""
    return model.split("/", 1)[1] if "/" in model else model


def _canonical_model_name(model: str) -> str:
    """Nombre comparable: sin prefijo de proveedor ni sufijo de fecha.

    Anthropic devuelve el snapshot fechado (``claude-haiku-4-5-20251001``) y
    OpenAI el suyo (``gpt-4o-mini-2024-07-18``) aunque el deployment se registre
    con el alias (``claude-haiku-4-5`` / ``gpt-4o-mini``).
    """
    return _DATE_SUFFIX.sub("", _normalise_model_name(model)).lower()


def provider_from_model(model: str) -> Provider:
    """Infiere el proveedor a partir del nombre del modelo."""
    name = _normalise_model_name(model).lower()
    if name.startswith("claude"):
        return "anthropic"
    if name.startswith(("gpt", "o1", "o3", "o4")):
        return "openai"
    return "custom"


@lru_cache(maxsize=64)
def _supported_params(model: str) -> frozenset[str] | None:
    """Parámetros que LiteLLM acepta para ``model`` (``None`` = desconocido).

    Se cachea por nombre de modelo: la consulta es local (tabla de LiteLLM) y
    se repite en cada llamada del pipeline RAG.
    """
    try:
        params = litellm.get_supported_openai_params(model=_normalise_model_name(model))
    except Exception:
        return None
    return frozenset(params) if params is not None else None


def _allows_temperature(model: str, temperature: float | None) -> bool:
    """True si ``temperature`` puede enviarse tal cual al modelo.

    La familia gpt-5 (y los modelos de razonamiento o1/o3/o4) solo admite
    ``temperature=1``; con cualquier otro valor se omite y se usa el default
    del proveedor. Para modelos desconocidos mantenemos el comportamiento
    histórico (se envía).
    """
    if temperature is None:
        return False
    canonical = _canonical_model_name(model)
    if canonical.startswith(("gpt-5", "o1", "o3", "o4")):
        return temperature == 1.0
    params = _supported_params(_normalise_model_name(model))
    return params is None or "temperature" in params


def _allows_reasoning_effort(model: str) -> bool:
    """True solo si el modelo declara soportar ``reasoning_effort``."""
    params = _supported_params(_normalise_model_name(model))
    return params is not None and "reasoning_effort" in params


def model_supports_reasoning_effort(model: str) -> bool:
    """Versión pública para los caminos que van directos al SDK (S12).

    El agente y el agente de estructura/recovery llaman a la Responses API sin
    pasar por el wrapper, así que necesitan saber si pueden enviar
    ``reasoning.effort``. Un modelo no-razonador (gpt-4o, gpt-4o-mini) rechaza
    ese parámetro con 400.
    """
    return _allows_reasoning_effort(model)


def _estimate_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    base = _canonical_model_name(model)
    costs = MODEL_COSTS.get(base) or MODEL_COSTS.get(model) or {"input": 0.0, "output": 0.0}
    return round((tokens_in * costs["input"] + tokens_out * costs["output"]) / 1_000_000, 6)


def _elapsed_ms(started_at: float) -> float:
    return round((time.perf_counter() - started_at) * 1000, 2)


def _extract_delta(chunk: Any) -> str:
    """Extrae el delta de texto de un chunk de streaming de LiteLLM."""
    try:
        delta = chunk.choices[0].delta
    except (AttributeError, IndexError):
        return ""
    content = getattr(delta, "content", None)
    return content or ""


_STRICT_UNSUPPORTED_KEYS = {
    "default",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "format",
    "minItems",
    "maxItems",
    "uniqueItems",
    "examples",
}


def _normalise_strict_schema(schema: Any) -> Any:
    """Adapta un JSON Schema de Pydantic al subconjunto estricto de OpenAI.

    OpenAI exige ``additionalProperties: false`` y que **todas** las propiedades
    figuren en ``required`` para cada objeto. Además rechaza palabras clave de
    validación que Pydantic emite (``minimum``, ``default``, ``maxLength``…);
    las quitamos del schema enviado al proveedor. La validación real sigue
    ocurriendo después con Pydantic.
    """
    if isinstance(schema, list):
        return [_normalise_strict_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema

    result = {
        key: _normalise_strict_schema(value)
        for key, value in schema.items()
        if key not in _STRICT_UNSUPPORTED_KEYS
    }

    if result.get("type") == "object" or "properties" in result:
        properties = result.get("properties")
        if isinstance(properties, dict):
            result["additionalProperties"] = False
            result["required"] = list(properties.keys())

    return result


def _response_format(mode: str, response_model: type[BaseModel]) -> dict[str, Any] | None:
    """Traduce el modo de salida estructurada al `response_format` de LiteLLM."""
    if mode == "json_schema":
        return {
            "type": "json_schema",
            "json_schema": {
                "name": response_model.__name__,
                "schema": _normalise_strict_schema(response_model.model_json_schema()),
                "strict": True,
            },
        }
    if mode == "json_object":
        return {"type": "json_object"}
    return None


def _coerce_json_text(content: str) -> str:
    """Extrae el objeto JSON de una respuesta que puede venir con fences o prosa."""
    text = content.strip()
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 3:
            text = parts[1]
        text = text.removeprefix("json").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


class LLMWrapper:
    """Cliente LLM unificado con fallback, caché, coste y logging."""

    def __init__(
        self,
        *,
        primary_model: str,
        cache: ResponseCache,
        primary_provider: Provider = "openai",
        fallback_model: str = "",
        fallback_provider: Provider | None = None,
        routing_mode: RoutingMode = "fallback",
        timeout: float = 30.0,
        num_retries: int = 2,
        openai_api_key: str | None = None,
        anthropic_api_key: str | None = None,
        custom_base_url: str = "",
        custom_api_key: str | None = None,
        runtime_config: RuntimeModelConfig | None = None,
    ) -> None:
        self._initial_primary_model = primary_model
        self._initial_fallback_model = fallback_model
        self.primary_provider = primary_provider
        self.fallback_provider = fallback_provider
        self._runtime_config = runtime_config
        self.routing_mode = routing_mode
        self.cache = cache
        self.timeout = timeout
        self.num_retries = num_retries
        self.openai_api_key = openai_api_key
        self.anthropic_api_key = anthropic_api_key
        self.custom_base_url = custom_base_url
        self.custom_api_key = custom_api_key

        if routing_mode == "balanced":
            primary_name = fallback_name = ROUTER_BALANCED_NAME
        else:
            primary_name, fallback_name = ROUTER_PRIMARY_NAME, ROUTER_FALLBACK_NAME
        self.router_model_name = primary_name

        deployments = [
            self._deployment(
                model_name=primary_name,
                model=primary_model,
                provider=primary_provider,
                timeout=timeout,
                openai_api_key=openai_api_key,
                anthropic_api_key=anthropic_api_key,
                custom_base_url=custom_base_url,
                custom_api_key=custom_api_key,
            )
        ]
        fallbacks: list[dict[str, list[str]]] = []
        if fallback_model:
            active_fallback_provider = fallback_provider or provider_from_model(fallback_model)
            deployments.append(
                self._deployment(
                    model_name=fallback_name,
                    model=fallback_model,
                    provider=active_fallback_provider,
                    timeout=timeout,
                    openai_api_key=openai_api_key,
                    anthropic_api_key=anthropic_api_key,
                    custom_base_url=custom_base_url,
                    custom_api_key=custom_api_key,
                )
            )
            fallbacks = [{primary_name: [fallback_name]}]

        self.router = Router(
            model_list=deployments,
            fallbacks=fallbacks,
            num_retries=num_retries,
        )

    # ------------------------------------------------------------------
    # Modelos efectivos (override runtime > default de settings)
    # ------------------------------------------------------------------

    @property
    def primary_model(self) -> str:
        """Modelo primario resuelto por llamada (Ajustes puede cambiarlo)."""
        if self._runtime_config is not None:
            return self._runtime_config.effective("PRIMARY_MODEL")
        return self._initial_primary_model

    @property
    def fallback_model(self) -> str:
        if self._runtime_config is not None:
            return self._runtime_config.effective("FALLBACK_MODEL")
        return self._initial_fallback_model

    def _runtime_override_active(self) -> bool:
        if self._runtime_config is None:
            return False
        return self._runtime_config.is_overridden(
            "PRIMARY_MODEL"
        ) or self._runtime_config.is_overridden("FALLBACK_MODEL")

    def _active_primary_provider(self) -> Provider:
        if self._runtime_config is not None and self._runtime_config.is_overridden("PRIMARY_MODEL"):
            return provider_from_model(self.primary_model)
        return self.primary_provider

    def _direct_kwargs(
        self,
        *,
        system_prompt: str,
        user_message: str,
        temperature: float | None,
        max_tokens: int,
        stream: bool = False,
        model: str | None = None,
    ) -> dict[str, Any]:
        target_model = model or self.primary_model
        provider = provider_from_model(target_model)
        kwargs: dict[str, Any] = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            "max_tokens": max_tokens,
            "timeout": self.timeout,
            "num_retries": self.num_retries,
        }
        if stream:
            kwargs["stream"] = True
        if provider != "anthropic" and _allows_temperature(target_model, temperature):
            kwargs["temperature"] = temperature
        kwargs.update(self._litellm_target(target_model, provider))
        return kwargs

    def _direct_candidates(self) -> list[tuple[str, Provider]]:
        primary_overridden = (
            self._runtime_config is not None and self._runtime_config.is_overridden("PRIMARY_MODEL")
        )
        primary_provider = (
            provider_from_model(self.primary_model) if primary_overridden else self.primary_provider
        )
        candidates: list[tuple[str, Provider]] = [(self.primary_model, primary_provider)]
        fallback = self.fallback_model
        if fallback and fallback != self.primary_model:
            fallback_overridden = (
                self._runtime_config is not None
                and self._runtime_config.is_overridden("FALLBACK_MODEL")
            )
            fallback_provider = (
                provider_from_model(fallback)
                if fallback_overridden
                else self.fallback_provider or provider_from_model(fallback)
            )
            candidates.append((fallback, fallback_provider))
        return candidates

    def _direct_complete(
        self, *, system_prompt: str, user_message: str, temperature: float | None, max_tokens: int
    ) -> Any:
        last_error: Exception | None = None
        for index, (model, provider) in enumerate(self._direct_candidates()):
            try:
                return litellm.completion(
                    **self._direct_kwargs(
                        system_prompt=system_prompt,
                        user_message=user_message,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        model=model,
                    )
                )
            except Exception as exc:
                last_error = exc
                if index == len(self._direct_candidates()) - 1:
                    logger.warning(
                        "llm.direct.fallback_failed",
                        model=model,
                        provider=provider,
                        error_type=type(exc).__name__,
                    )
                    break
                logger.warning(
                    "llm.direct.fallback",
                    failed_model=model,
                    fallback_model=self._direct_candidates()[index + 1][0],
                )
        raise LLMProviderError("Fallo del proveedor LLM con override de modelo.") from last_error

    @staticmethod
    def _deployment(
        *,
        model_name: str,
        model: str,
        provider: Provider,
        timeout: float,
        openai_api_key: str | None,
        anthropic_api_key: str | None,
        custom_base_url: str,
        custom_api_key: str | None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"model": model, "timeout": timeout}
        if provider == "openai":
            params["api_key"] = openai_api_key
        elif provider == "anthropic":
            params["api_key"] = anthropic_api_key
        else:
            # Servidores OpenAI-compatible (Ollama, vLLM, LM Studio, NaN API...).
            params["model"] = f"openai/{model}"
            params["api_key"] = custom_api_key
            params["api_base"] = custom_base_url
        return {"model_name": model_name, "litellm_params": params}

    def _cache_key(
        self,
        system_prompt: str,
        user_message: str,
        temperature: float | None,
        max_tokens: int,
        cache_key: str | None = None,
    ) -> str:
        """Clave de caché: material de dominio opaco, no el artefacto enviado.

        Si el llamante pasa `cache_key` (típicamente el dominio, que conoce el
        request y la versión del prompt), la caché deja de depender del texto
        renderizado. Si no, se cae al hash de `system_prompt`+`user_message`
        para llamantes genéricos.
        """
        key_material = cache_key if cache_key is not None else f"{system_prompt}\n{user_message}"
        return make_cache_key(
            cache_key=key_material,
            model=self.primary_model,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    def _call_kwargs(
        self,
        *,
        system_prompt: str,
        user_message: str,
        temperature: float | None,
        max_tokens: int,
        stream: bool = False,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.router_model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            "max_tokens": max_tokens,
        }
        if stream:
            kwargs["stream"] = True
        # Anthropic ignora `temperature` en este proyecto (su SDK no lo acepta).
        # Además, gpt-5/o1/o3/o4 solo aceptan temperature=1: si el valor
        # configurado no encaja, se omite en vez de romper la llamada.
        if self._active_primary_provider() != "anthropic" and _allows_temperature(
            self.primary_model, temperature
        ):
            kwargs["temperature"] = temperature
        return kwargs

    def complete(
        self,
        *,
        system_prompt: str,
        user_message: str,
        temperature: float | None,
        max_tokens: int,
        cache_key: str | None = None,
    ) -> dict[str, Any]:
        """Llamada bloqueante con caché y fallback. Devuelve la respuesta normalizada."""
        key = self._cache_key(system_prompt, user_message, temperature, max_tokens, cache_key)
        cached = self.cache.get(key)
        if cached is not None:
            # Se preservan `fallback_used` y `cost_usd` originales: un hit de caché
            # no vuelve a llamar al proveedor, pero sí recuerda quién lo atendió.
            return {**cached, "cache_hit": True}

        log = logger.bind(call_id=uuid.uuid4().hex[:12])
        log.info(
            "llm.call.start",
            model=self.primary_model,
            provider=self.primary_provider,
            max_tokens=max_tokens,
        )
        started_at = time.perf_counter()
        kwargs = self._call_kwargs(
            system_prompt=system_prompt,
            user_message=user_message,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        try:
            if self._runtime_override_active():
                response = self._direct_complete(
                    system_prompt=system_prompt,
                    user_message=user_message,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            else:
                response = self.router.completion(**kwargs)
        except (OpenAIError, LLMProviderError) as exc:
            log.error(
                "llm.call.error",
                error_type=type(exc).__name__,
                latency_ms=_elapsed_ms(started_at),
            )
            raise LLMProviderError(
                f"Fallo del proveedor LLM '{self._active_primary_provider()}'."
            ) from exc

        result = self._normalise(response, latency_ms=_elapsed_ms(started_at))
        # Sesión 16 — acumula tokens/coste en la petición en curso (no-op fuera
        # de una petición HTTP). Un hit de caché ya retornó arriba sin acumular:
        # no ha habido llamada real al proveedor.
        record_llm_call(
            tokens_in=result["input_tokens"],
            tokens_out=result["output_tokens"],
            cost_usd=result["cost_usd"],
        )
        log.info(
            "llm.call.end",
            model=result["model"],
            provider=result["provider"],
            input_tokens=result["input_tokens"],
            output_tokens=result["output_tokens"],
            cost_usd=result["cost_usd"],
            fallback_used=result["fallback_used"],
            latency_ms=result["latency_ms"],
            cache_hit=False,
        )
        if not result["truncated"] and result["estimation"]:
            self.cache.set(key, result)
        return {**result, "cache_hit": False}

    def complete_stream(
        self,
        *,
        system_prompt: str,
        user_message: str,
        temperature: float | None,
        max_tokens: int,
        metrics: StreamMetrics | None = None,
        cache_key: str | None = None,
    ) -> Iterator[str]:
        """Generador de texto con caché y fallback.

        En un acierto de caché, reproduce la estimación completa como un único
        chunk para que la UX del cliente no cambie.
        """
        key = self._cache_key(system_prompt, user_message, temperature, max_tokens, cache_key)
        cached = self.cache.get(key)
        if cached is not None:
            text = str(cached.get("estimation", ""))
            if metrics is not None:
                metrics.model = str(cached.get("model", self.primary_model))
                metrics.provider = str(cached.get("provider", self.primary_provider))
                metrics.input_tokens = cached.get("input_tokens")
                metrics.output_tokens = cached.get("output_tokens")
                metrics.truncated = bool(cached.get("truncated", False))
                metrics.cost_usd = cached.get("cost_usd", 0.0)
                metrics.cache_hit = True
                metrics.fallback_used = bool(cached.get("fallback_used", False))
            logger.info("llm.stream.cache_hit", chars=len(text))
            yield text
            return

        log = logger.bind(call_id=uuid.uuid4().hex[:12])
        log.info(
            "llm.stream.start",
            model=self.primary_model,
            provider=self.primary_provider,
            max_tokens=max_tokens,
        )
        started_at = time.perf_counter()
        kwargs = self._call_kwargs(
            system_prompt=system_prompt,
            user_message=user_message,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )
        parts: list[str] = []
        stream_model = self.primary_model
        stream_usage: Any = None
        try:
            if self._runtime_override_active():
                direct_kwargs = self._direct_kwargs(
                    system_prompt=system_prompt,
                    user_message=user_message,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=True,
                    model=self.primary_model,
                )
                response = litellm.completion(**direct_kwargs)
            else:
                response = self.router.completion(**kwargs)
            for chunk in response:
                chunk_model = getattr(chunk, "model", None)
                if chunk_model:
                    stream_model = _normalise_model_name(str(chunk_model))
                chunk_usage = getattr(chunk, "usage", None)
                if chunk_usage is not None:
                    stream_usage = chunk_usage
                delta = _extract_delta(chunk)
                if delta:
                    parts.append(delta)
                    yield delta
        except (OpenAIError, LLMProviderError) as exc:
            log.error(
                "llm.stream.error",
                error_type=type(exc).__name__,
                latency_ms=_elapsed_ms(started_at),
            )
            raise LLMProviderError(
                f"Fallo del proveedor LLM '{self._active_primary_provider()}'."
            ) from exc

        rendered = "".join(parts)
        latency_ms = _elapsed_ms(started_at)
        input_tokens = getattr(stream_usage, "prompt_tokens", None) if stream_usage else None
        output_tokens = getattr(stream_usage, "completion_tokens", None) if stream_usage else None
        provider = provider_from_model(stream_model)
        fallback_used = (
            bool(self.fallback_model)
            and _canonical_model_name(stream_model) == _canonical_model_name(self.fallback_model)
            and _canonical_model_name(stream_model) != _canonical_model_name(self.primary_model)
        )
        cost_usd = _estimate_cost(stream_model, input_tokens or 0, output_tokens or 0)
        record_llm_call(
            tokens_in=input_tokens or 0,
            tokens_out=output_tokens or 0,
            cost_usd=cost_usd,
        )
        if metrics is not None:
            metrics.model = stream_model
            metrics.provider = provider
            metrics.input_tokens = input_tokens
            metrics.output_tokens = output_tokens
            metrics.truncated = False
            metrics.cost_usd = cost_usd
            metrics.cache_hit = False
            metrics.fallback_used = fallback_used
        log.info(
            "llm.stream.end",
            chars=len(rendered),
            model=stream_model,
            fallback_used=fallback_used,
            latency_ms=latency_ms,
        )

        if rendered:
            self.cache.set(
                key,
                {
                    "estimation": rendered,
                    "model": stream_model,
                    "provider": provider,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "truncated": False,
                    "latency_ms": latency_ms,
                    "cost_usd": cost_usd,
                    "fallback_used": fallback_used,
                },
            )

    def complete_structured(
        self,
        *,
        system_prompt: str,
        user_message: str,
        response_model: type[StructuredModel],
        temperature: float | None,
        max_tokens: int,
        max_retries: int = 2,
        model_override: str | None = None,
        reasoning_effort: str | None = None,
        num_retries: int | None = None,
    ) -> tuple[StructuredModel, dict[str, Any]]:
        """Llamada estructurada a partir de un system + user prompt.

        Envuelve `complete_structured_messages` para no duplicar la lógica de
        esquema/reintento/fallback. `model_override` permite usar un modelo
        distinto del principal (p. ej. el extractor de metadata).
        `reasoning_effort` se reenvía a los modelos de razonamiento (gpt-5).
        """
        return self.complete_structured_messages(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            response_model=response_model,
            temperature=temperature,
            max_tokens=max_tokens,
            max_retries=max_retries,
            model_override=model_override,
            reasoning_effort=reasoning_effort,
            num_retries=num_retries,
        )

    def complete_structured_messages(
        self,
        *,
        messages: list[dict[str, str]],
        response_model: type[StructuredModel],
        temperature: float | None,
        max_tokens: int,
        max_retries: int = 2,
        model_override: str | None = None,
        reasoning_effort: str | None = None,
        num_retries: int | None = None,
    ) -> tuple[StructuredModel, dict[str, Any]]:
        """Llamada estructurada con un array `messages` completo (sesión 5).

        Necesaria para la estimación conversacional: system + historial + turno
        actual. Usa el `response_format` nativo de LiteLLM (JSON schema) y, si el
        proveedor no lo soporta, degrada a JSON mode y después a prompt libre.
        Ante un `ValidationError` de Pydantic, re-promptea al modelo con el error
        hasta `max_retries` veces. Respeta el fallback configurado (primario →
        secundario) y devuelve `(modelo_validado, meta)` con métricas acumuladas.
        """
        primary_model = model_override or self.primary_model
        primary_overridden = (
            self._runtime_config is not None and self._runtime_config.is_overridden("PRIMARY_MODEL")
        )
        if model_override is not None or primary_overridden:
            primary_provider = provider_from_model(primary_model)
        else:
            primary_provider = self.primary_provider

        candidates: list[tuple[str, Provider]] = [(primary_model, primary_provider)]
        if self.fallback_model and self.fallback_model != primary_model:
            fallback_overridden = (
                self._runtime_config is not None
                and self._runtime_config.is_overridden("FALLBACK_MODEL")
            )
            fallback_provider = (
                provider_from_model(self.fallback_model)
                if fallback_overridden
                else self.fallback_provider or provider_from_model(self.fallback_model)
            )
            candidates.append((self.fallback_model, fallback_provider))

        last_error: Exception | None = None
        for index, (model, provider) in enumerate(candidates):
            try:
                result, meta = self._structured_attempt(
                    model=model,
                    provider=provider,
                    messages=messages,
                    response_model=response_model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    max_retries=max_retries,
                    reasoning_effort=reasoning_effort,
                    num_retries=num_retries,
                )
            except LLMProviderError as exc:
                last_error = exc
                if index < len(candidates) - 1:
                    cause = exc.__cause__
                    logger.warning(
                        "llm.structured.fallback",
                        failed_model=model,
                        fallback_model=candidates[index + 1][0],
                        error_type=type(exc).__name__,
                        error=str(exc)[:200],
                        cause_type=type(cause).__name__ if cause is not None else None,
                        cause=str(cause)[:200] if cause is not None else None,
                    )
                    continue
                raise
            meta["fallback_used"] = index > 0
            return result, meta

        raise last_error or LLMProviderError("No se pudo generar la estimación estructurada.")

    def _structured_attempt(
        self,
        *,
        model: str,
        provider: Provider,
        messages: list[dict[str, str]],
        response_model: type[StructuredModel],
        temperature: float | None,
        max_tokens: int,
        max_retries: int,
        reasoning_effort: str | None = None,
        num_retries: int | None = None,
    ) -> tuple[StructuredModel, dict[str, Any]]:
        """Un proveedor: llama, valida y re-promptea ante errores de esquema."""
        target = self._litellm_target(model, provider)
        logger.info(
            "llm.structured.start",
            model=model,
            provider=provider,
            response_model=response_model.__name__,
        )
        started_at = time.perf_counter()
        conversation = list(messages)
        input_tokens = 0
        output_tokens = 0
        last_error: ValidationError | None = None

        for attempt in range(max_retries + 1):
            response = self._completion_with_schema(
                model=model,
                target=target,
                provider=provider,
                messages=conversation,
                response_model=response_model,
                temperature=temperature,
                max_tokens=max_tokens,
                reasoning_effort=reasoning_effort,
                num_retries=num_retries,
            )
            usage = getattr(response, "usage", None)
            input_tokens += getattr(usage, "prompt_tokens", 0) or 0
            output_tokens += getattr(usage, "completion_tokens", 0) or 0
            content = self._message_content(response)

            try:
                parsed = response_model.model_validate_json(_coerce_json_text(content))
            except ValidationError as exc:
                last_error = exc
                if attempt >= max_retries:
                    break
                logger.info(
                    "llm.structured.validation_retry",
                    attempt=attempt + 1,
                    error=str(exc)[:200],
                )
                conversation = [
                    *conversation,
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": (
                            "Tu respuesta no cumple el esquema requerido. Corrige estos "
                            f"errores y devuelve únicamente el JSON válido:\n{exc}"
                        ),
                    },
                ]
                continue

            latency_ms = _elapsed_ms(started_at)
            model_name = _normalise_model_name(str(getattr(response, "model", "") or model))
            meta: dict[str, Any] = {
                "model": model_name,
                "provider": provider_from_model(model_name),
                "input_tokens": input_tokens or None,
                "output_tokens": output_tokens or None,
                "cost_usd": _estimate_cost(model_name, input_tokens, output_tokens),
                "latency_ms": latency_ms,
                "retries": attempt,
            }
            record_llm_call(
                tokens_in=input_tokens,
                tokens_out=output_tokens,
                cost_usd=meta["cost_usd"],
            )
            logger.info(
                "llm.structured.end",
                model=meta["model"],
                provider=meta["provider"],
                cost_usd=meta["cost_usd"],
                retries=attempt,
                latency_ms=latency_ms,
            )
            return parsed, meta

        raise LLMProviderError(
            f"El modelo no devolvió un JSON válido tras {max_retries + 1} intentos."
        ) from last_error

    def _completion_with_schema(
        self,
        *,
        model: str,
        target: dict[str, Any],
        provider: Provider,
        messages: list[dict[str, str]],
        response_model: type[StructuredModel],
        temperature: float | None,
        max_tokens: int,
        reasoning_effort: str | None = None,
        num_retries: int | None = None,
    ) -> Any:
        """Intenta JSON schema → JSON mode → prompt libre según soporte del proveedor.

        Los parámetros opcionales se filtran por modelo: gpt-5/o1/o3/o4 solo
        admiten ``temperature=1`` y los modelos sin razonamiento (gpt-4o-mini)
        rechazan ``reasoning_effort``. Un timeout NO degrada el formato de
        salida: se relanza para no multiplicar la espera por tres.
        """
        kwargs: dict[str, Any] = {
            "messages": messages,
            "max_tokens": max_tokens,
            "timeout": self.timeout,
            "num_retries": self.num_retries if num_retries is None else num_retries,
        }
        if provider != "anthropic" and _allows_temperature(model, temperature):
            kwargs["temperature"] = temperature
        # Los modelos de razonamiento (familia gpt-5) aceptan este parámetro;
        # LiteLLM lo reenvía y traduce `max_tokens` a `max_completion_tokens`.
        if reasoning_effort is not None and _allows_reasoning_effort(model):
            kwargs["reasoning_effort"] = reasoning_effort

        last_exc: Exception | None = None
        for mode in ("json_schema", "json_object", "none"):
            try:
                return litellm.completion(
                    **target,
                    **kwargs,
                    response_format=_response_format(mode, response_model),
                )
            except (LiteLLMTimeout, TimeoutError) as exc:
                logger.warning(
                    "llm.structured.timeout",
                    mode=mode,
                    provider=provider,
                    model=model,
                    error=str(exc)[:160],
                )
                raise LLMProviderError(f"Timeout del proveedor LLM '{provider}'.") from exc
            except Exception as exc:  # se degrada el modo de salida
                last_exc = exc
                if mode == "none":
                    break
                logger.warning(
                    "llm.structured.format_retry",
                    mode=mode,
                    provider=provider,
                    error_type=type(exc).__name__,
                    error=str(exc)[:160],
                )

        raise LLMProviderError(f"Fallo del proveedor LLM '{provider}'.") from last_exc

    def _litellm_target(self, model: str, provider: Provider) -> dict[str, Any]:
        """Parámetros de llamada directa a LiteLLM para un modelo/proveedor."""
        if provider == "openai":
            return {"model": model, "api_key": self.openai_api_key}
        if provider == "anthropic":
            return {"model": model, "api_key": self.anthropic_api_key}
        return {
            "model": f"openai/{model}",
            "api_key": self.custom_api_key,
            "api_base": self.custom_base_url,
        }

    @staticmethod
    def _message_content(response: Any) -> str:
        choice = response.choices[0]
        message = getattr(choice, "message", None)
        if message is None:
            return ""
        content = getattr(message, "content", None)
        if isinstance(content, str) and content.strip():
            return content
        # Anthropic + response_format=json_schema: LiteLLM traduce el schema a
        # una tool call (`json_tool_call`) y el JSON viaja en `tool_calls`, no
        # en `content` (que queda vacío). Recuperamos `function.arguments`.
        for call in getattr(message, "tool_calls", None) or []:
            function = getattr(call, "function", None)
            arguments = getattr(function, "arguments", None) if function is not None else None
            if isinstance(arguments, str) and arguments.strip():
                return arguments
        return ""

    def _normalise(self, response: Any, *, latency_ms: float) -> dict[str, Any]:
        choice = response.choices[0]
        message = getattr(choice, "message", None)
        text = (getattr(message, "content", None) or "") if message is not None else ""
        finish_reason = (getattr(choice, "finish_reason", None) or "stop").lower()

        usage = getattr(response, "usage", None)
        input_tokens = getattr(usage, "prompt_tokens", None)
        output_tokens = getattr(usage, "completion_tokens", None)

        raw_model = getattr(response, "model", None) or self.primary_model
        model = _normalise_model_name(str(raw_model))
        fallback_used = (
            bool(self.fallback_model)
            and _canonical_model_name(model) == _canonical_model_name(self.fallback_model)
            and _canonical_model_name(model) != _canonical_model_name(self.primary_model)
        )

        return {
            "estimation": text,
            "model": model,
            "provider": provider_from_model(model),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "truncated": finish_reason == "length",
            "latency_ms": latency_ms,
            "cost_usd": _estimate_cost(model, input_tokens or 0, output_tokens or 0),
            "fallback_used": fallback_used,
        }
