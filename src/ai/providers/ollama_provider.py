"""
Ollama Local Model Provider implementation.
Handles local offline execution for Qwen3.5 4B and 9B with VRAM eviction,
cross-process model lifecycle synchronization, and context cap enforcement.

Inspection finding F-16 remediation:
  * Never fabricates output. Any transport error, timeout or empty answer raises
    ModelUnavailableError; the Model Gateway then fails over or hands off honestly.
  * Non-blocking I/O (httpx.AsyncClient) instead of urllib inside `async def`, so a
    15-30 s cold start no longer stalls the whole event loop.
  * Timeouts are sized from measured cold starts on the target laptop
    (4B ~15 s, 9B ~28 s; see evidence/claude-inspection/benchmarks).
  * `think: false` and only the `response` field is returned, so model reasoning text
    never reaches customers.
"""
import asyncio
import json
import logging
import os
import time
from typing import Dict, Any, List, Optional, AsyncIterator, Tuple

import httpx

from src.ai.providers.base import BaseModelProvider
from src.ai.config import ai_config
from src.ai.resource_monitor import InferenceTracker
from src.ai.model_lifecycle import lifecycle_manager, VoiceModelSafetyError  # noqa: F401 (re-exported)

logger = logging.getLogger("SalesAI.OllamaProvider")

MAX_9B_CONTEXT_TOKENS = 4096
# Measured cold-load times on the reference laptop are 15 s (4B) and 28 s (9B) when RAM
# is free, but up to ~70-90+ s for 9B under memory pressure (16 GB host, ~0.4 GB free
# during the full test run). 9B is only used for background reasoning, so it gets a
# longer budget; interactive 4B turns keep 60 s.
# Local pipeline measurements (2026-11-30 / 2026-12-02, evidence/local-pipeline): a cold 9B
# load took 130 s on an otherwise idle host and exceeded 180 s right after a reboot (empty
# page cache, dev + test stacks running). The background-only 9B budget is therefore 300 s.
DEFAULT_GENERATION_TIMEOUT_S = 60.0
COLD_START_TIMEOUT_S = 300.0
# A 4B request that finds the model NOT resident (first turn after boot, or the restore
# after a 9B task) pays a cold load first: measured 5 s idle, but over 60 s under memory
# pressure (local pipeline run 2026-12-02). Resident turns keep the 60 s interactive budget.
COLD_LOAD_4B_TIMEOUT_S = 180.0


class ModelUnavailableError(RuntimeError):
    """The local model could not produce an answer (down, timed out, empty, malformed)."""


def effective_context_length(model: str, requested: Optional[int]) -> int:
    """Context window actually sent to Ollama; 9B is clamped to the hardware cap."""
    num_ctx = requested or 4096
    if "9b" in model.lower() and num_ctx > MAX_9B_CONTEXT_TOKENS:
        logger.warning(
            f"Requested context length {num_ctx} exceeds 9B hardware cap ({MAX_9B_CONTEXT_TOKENS}). Clamping."
        )
        num_ctx = MAX_9B_CONTEXT_TOKENS
    return num_ctx


class OllamaProvider(BaseModelProvider):
    _warmup_lock: Optional[asyncio.Lock] = None
    _warmup_last_ok: Dict[str, float] = {}
    _WARMUP_TTL_S: float = 240.0

    def __init__(self, base_url: Optional[str] = None):
        self.base_url = (base_url or ai_config.ollama_base_url).rstrip("/")
        self._http_client: Optional[httpx.AsyncClient] = None
        self._resident_cache: Tuple[float, set] = (0.0, set())
        self._last_direct_reply: Optional[str] = None

    def _client(self) -> httpx.AsyncClient:
        """Reusable pooled HTTP client eliminating per-request TCP setup overhead (Task 09)."""
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                limits=httpx.Limits(max_keepalive_connections=8, max_connections=16, keepalive_expiry=30.0)
            )
        return self._http_client

    async def aclose(self) -> None:
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
            self._http_client = None

    def consume_last_direct_reply(self) -> Optional[str]:
        reply = self._last_direct_reply
        self._last_direct_reply = None
        return reply

    def _payload(self, model: str, prompt: str, system_prompt: Optional[str], max_tokens: int,
                 temperature: float, num_ctx: int, stream: bool,
                 response_format: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "stream": stream,
            "think": False,
            "options": {"num_predict": max_tokens, "temperature": temperature, "num_ctx": num_ctx},
        }
        if system_prompt:
            payload["system"] = system_prompt
        if response_format:
            # Ollama structured outputs: a JSON Schema object constrains decoding (grammar).
            payload["format"] = response_format
        return payload

    # ------------------------------------------------------------------ lifecycle helpers
    def _deadline(self, model: str, timeout: Optional[float]) -> float:
        """End-to-end deadline for one request (model load + generation). An explicit timeout
        wins; 9B (background only) gets its 300 s budget; 4B gets the cold-load budget plus the
        warm generation budget, the load part only being spent when the model is not resident."""
        if timeout:
            return float(timeout)
        if "9b" in model.lower():
            return COLD_START_TIMEOUT_S
        return COLD_LOAD_4B_TIMEOUT_S + DEFAULT_GENERATION_TIMEOUT_S

    @staticmethod
    def _load_budget(model: str) -> float:
        return COLD_START_TIMEOUT_S if "9b" in model.lower() else COLD_LOAD_4B_TIMEOUT_S

    async def _resident_models(self, *, use_cache: bool = True) -> set:
        """Ollama's own residency list. Unreachable Ollama fails the request at once (no long
        wait on a dead endpoint). Cached briefly (2s) inside active turns to avoid redundant
        /api/ps round-trips."""
        now = time.monotonic()
        if use_cache and (now - self._resident_cache[0]) < 2.0 and self._resident_cache[1]:
            return set(self._resident_cache[1])
        try:
            r = await self._client().get(f"{self.base_url}/api/ps", timeout=httpx.Timeout(3.0, connect=2.0))
            r.raise_for_status()
            models = {m.get("name") or m.get("model") for m in r.json().get("models", [])}
            self._resident_cache = (now, models)
            return models
        except Exception as exc:  # noqa: BLE001
            self._resident_cache = (0.0, set())
            raise ModelUnavailableError(f"Ollama unreachable at {self.base_url}: {type(exc).__name__}: {exc}") from exc

    async def _ensure_loaded(self, model: str, load_budget: float, keep_alive: str = "30m") -> Dict[str, Any]:
        """Explicit model preparation, only ever called while the request's lease is held (so it
        cannot bypass mutual exclusion). Loading is measured separately from generation: a cold
        load is an empty-prompt request; generation afterwards runs on the warm budget."""
        if model in await self._resident_models():
            return {"cold_load": False, "load_ms": 0, "placement": lifecycle_manager.model_placement(model)}
        t0 = time.monotonic()
        num_ctx = effective_context_length(model, None)
        try:
            resp = await self._client().post(
                f"{self.base_url}/api/generate",
                json={
                    "model": model,
                    "prompt": "",
                    "keep_alive": keep_alive,
                    "options": {"num_ctx": num_ctx},
                },
                timeout=httpx.Timeout(load_budget, connect=5.0),
            )
            resp.raise_for_status()
            self._resident_cache = (time.monotonic(), {model})
        except Exception as exc:  # noqa: BLE001
            raise ModelUnavailableError(
                f"Loading {model} failed after {time.monotonic() - t0:.1f}s (budget {load_budget:.0f}s): "
                f"{type(exc).__name__}: {exc}") from exc
        placement = lifecycle_manager.model_placement(model)
        if placement and placement.get("gpu_fraction") is not None and placement["gpu_fraction"] < 1.0:
            logger.warning(f"{model} loaded only {placement['gpu_fraction']:.0%} on the GPU (VRAM held elsewhere); "
                           "generation will be CPU-bound and slow.")
        return {"cold_load": True, "load_ms": round((time.monotonic() - t0) * 1000), "placement": placement}

    def _generation_budget(self, model: str, deadline_at: float) -> float:
        """Read budget for the generation phase: 60 s for interactive 4B, what is left of the
        end-to-end deadline for 9B; never more than what is left."""
        left = max(0.5, deadline_at - time.monotonic())
        return left if "9b" in model.lower() else min(DEFAULT_GENERATION_TIMEOUT_S, left)

    # ------------------------------------------------------------------ generation
    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.2,
        channel: Optional[str] = None,
        context_length: Optional[int] = None,
        timeout: Optional[float] = None,
        response_format: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        target_model = model or ai_config.primary_llm
        is_reasoning = "9b" in target_model.lower()
        deadline = self._deadline(target_model, timeout)
        deadline_at = time.monotonic() + deadline
        actual_model = target_model
        try:
            with lifecycle_manager.inference_slot(target_model, is_complex_reasoning=is_reasoning,
                                                  channel=channel, ttl_s=deadline) as actual_model:
                num_ctx = effective_context_length(actual_model, context_length)
                tracker = InferenceTracker(actual_model)
                try:
                    async with asyncio.timeout(deadline):
                        load = await self._ensure_loaded(actual_model, min(deadline, self._load_budget(actual_model)))
                        gen_budget = self._generation_budget(actual_model, deadline_at)
                        resp = await self._client().post(
                            f"{self.base_url}/api/generate",
                            json=self._payload(actual_model, prompt, system_prompt, max_tokens, temperature, num_ctx, False,
                                              response_format),
                            timeout=httpx.Timeout(gen_budget, connect=5.0),
                        )
                        resp.raise_for_status()
                        data = resp.json()
                except ModelUnavailableError:
                    tracker.finish()
                    raise
                except Exception as exc:  # noqa: BLE001 - every failure is reported, never masked
                    tracker.finish()
                    raise ModelUnavailableError(
                        f"Ollama generation failed for {actual_model}: {type(exc).__name__}: {exc}") from exc
                content = (data.get("response") or "").strip()
                if not content:
                    raise ModelUnavailableError(f"Model {actual_model} returned an empty response.")
                tracker.record_first_token()
                tracker.record_tokens(data.get("eval_count") or len(content.split()))
                metrics = tracker.finish()
                metrics.update({"load_ms": load["load_ms"], "cold_load": load["cold_load"],
                                "placement": load["placement"]})
                # Server-side phase timings reported by Ollama (nanoseconds -> ms): separates
                # model loading, prompt processing and token generation for latency analysis.
                for src_key, dst_key in (("load_duration", "ollama_load_ms"), ("prompt_eval_duration", "prompt_eval_ms"),
                                         ("eval_duration", "eval_ms"), ("total_duration", "ollama_total_ms")):
                    if data.get(src_key) is not None:
                        metrics[dst_key] = round(data[src_key] / 1e6, 1)
                metrics["prompt_eval_count"] = data.get("prompt_eval_count")
                metrics["eval_count"] = data.get("eval_count")
                return {"content": content, "model": actual_model, "metrics": metrics, "num_ctx": num_ctx}
        finally:
            if is_reasoning:
                try:
                    lifecycle_manager.evict_gpu_model(actual_model)
                except Exception as evict_err:  # noqa: BLE001
                    logger.warning(f"Post-reasoning eviction of {actual_model} failed: {evict_err}")

    async def plan_tool_calls(
        self,
        prompt: str,
        tools: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        channel: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Asks the model which typed tools to call (Ollama native tool calling, /api/chat).
        Returns [{"name": str, "arguments": dict}]. The caller must still authorize and
        schema-validate every call; this only proposes (F-17).
        """
        self._last_direct_reply = None
        target_model = model or ai_config.primary_llm
        deadline = self._deadline(target_model, timeout)
        deadline_at = time.monotonic() + deadline
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [{"role": "user", "content": prompt}]
        with lifecycle_manager.inference_slot(target_model, channel=channel, ttl_s=deadline) as actual_model:
            try:
                async with asyncio.timeout(deadline):
                    await self._ensure_loaded(actual_model, min(deadline, self._load_budget(actual_model)))
                    gen_budget = self._generation_budget(actual_model, deadline_at)
                    resp = await self._client().post(
                        f"{self.base_url}/api/chat",
                        json={
                            "model": actual_model, "messages": messages, "tools": tools, "stream": False,
                            "think": False, "options": {"temperature": 0.0, "num_ctx": 4096}
                        },
                        timeout=httpx.Timeout(gen_budget, connect=5.0),
                    )
                    resp.raise_for_status()
                    message = resp.json().get("message") or {}
            except ModelUnavailableError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ModelUnavailableError(f"Tool planning failed for {actual_model}: {type(exc).__name__}: {exc}") from exc
        schema_by_name = {
            (t.get("function") or {}).get("name"): ((t.get("function") or {}).get("parameters") or {})
            for t in (tools or [])
        }
        calls = []
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            # Trim whitespace on string arguments and coerce unambiguous single-key aliases
            cleaned: Dict[str, Any] = {
                k: (v.strip() if isinstance(v, str) else v) for k, v in args.items()
            }
            tool_name = fn.get("name")
            if tool_name:
                req = (schema_by_name.get(tool_name) or {}).get("required") or []
                if len(req) == 1 and req[0] not in cleaned and len(cleaned) == 1:
                    only_val = next(iter(cleaned.values()))
                    if isinstance(only_val, str) and only_val:
                        cleaned = {req[0]: only_val}
                calls.append({"name": tool_name, "arguments": cleaned})
        if not calls:
            direct = (message.get("content") or "").strip()
            if direct:
                self._last_direct_reply = direct
        return calls

    async def stream(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.2,
        channel: Optional[str] = None,
        timeout: Optional[float] = None
    ) -> AsyncIterator[str]:
        """Streams real response tokens from Ollama while holding a generation lease.
        The lease is released when the stream ends, fails, times out, or the consumer closes
        the generator (aclose / cancellation)."""
        target_model = model or ai_config.primary_llm
        deadline = self._deadline(target_model, timeout)
        deadline_at = time.monotonic() + deadline
        produced = False
        with lifecycle_manager.inference_slot(target_model, channel=channel, ttl_s=deadline) as actual_model:
            num_ctx = effective_context_length(actual_model, None)
            try:
                await self._ensure_loaded(actual_model, min(deadline, self._load_budget(actual_model)))
                gen_budget = self._generation_budget(actual_model, deadline_at)
                async with httpx.AsyncClient(timeout=httpx.Timeout(gen_budget, connect=5.0)) as client:
                    async with client.stream(
                        "POST", f"{self.base_url}/api/generate",
                        json=self._payload(actual_model, prompt, system_prompt, max_tokens, temperature, num_ctx, True),
                    ) as resp:
                        resp.raise_for_status()
                        async for line in resp.aiter_lines():
                            # The read timeout bounds each chunk; this bounds the whole stream.
                            if time.monotonic() > deadline_at:
                                raise TimeoutError(f"stream exceeded its {deadline:.0f}s end-to-end deadline")
                            if not line:
                                continue
                            chunk = json.loads(line)
                            token = chunk.get("response") or ""
                            if token:
                                produced = True
                                yield token
                            if chunk.get("done"):
                                break
            except ModelUnavailableError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ModelUnavailableError(f"Ollama stream failed for {actual_model}: {type(exc).__name__}: {exc}") from exc
            if not produced:
                raise ModelUnavailableError(f"Model {actual_model} streamed no tokens.")

    async def embed(self, texts: List[str], model: Optional[str] = None) -> List[List[float]]:
        """Real embeddings from Ollama's /api/embed (no synthetic vectors)."""
        target_model = model or "embeddinggemma:latest"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
                resp = await client.post(f"{self.base_url}/api/embed", json={"model": target_model, "input": texts,
                                                  "options": {"num_gpu": 0}})  # embeddings on CPU (AGENTS.md 1.9)
                resp.raise_for_status()
                vectors = resp.json().get("embeddings") or []
        except Exception as exc:  # noqa: BLE001
            raise ModelUnavailableError(f"Embedding with {target_model} failed: {exc}") from exc
        if len(vectors) != len(texts):
            raise ModelUnavailableError(f"Embedding model {target_model} returned {len(vectors)} vectors for {len(texts)} texts.")
        return vectors

    async def rerank(self, query: str, documents: List[str], top_k: int = 5,
                     model: Optional[str] = None) -> List[Dict[str, Any]]:
        # No reranker model is installed; refuse instead of returning made-up scores.
        raise ModelUnavailableError("No reranker model is configured for the Ollama provider.")

    async def warm_up(self, model: Optional[str] = None, keep_alive: str = "30m") -> bool:
        """Loads the primary model ahead of the first customer turn with the exact `num_ctx`
        used on real turns (avoids cold reload on the first AI request). Goes through the same
        inference slot as a real request: it cannot load 4B while 9B holds a lease, and it
        evicts nothing that is generating."""
        target_model = model or ai_config.primary_llm
        try:
            budget = self._load_budget(target_model)
            with lifecycle_manager.inference_slot(target_model, ttl_s=budget) as actual:
                result = await self._ensure_loaded(actual, budget, keep_alive=keep_alive)
            self.__class__._warmup_last_ok[actual] = time.monotonic()
            logger.info(f"Warm-up of {actual}: {result}")
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Warm-up of {target_model} failed: {exc}")
            return False

    @classmethod
    async def warm_up_once(
        cls,
        model: Optional[str] = None,
        keep_alive: str = "30m",
        *,
        force: bool = False,
    ) -> bool:
        """Non-blocking, single-flight warm-up hook safe to schedule on voice session startup.
        Skips automatically during pytest (unless force=True) and fails open when Ollama is offline."""
        if not force and os.environ.get("PYTEST_CURRENT_TEST"):
            return False
        target_model = model or ai_config.primary_llm
        now = time.monotonic()
        if not force and (now - cls._warmup_last_ok.get(target_model, 0.0)) < cls._WARMUP_TTL_S:
            return True
        if cls._warmup_lock is None:
            cls._warmup_lock = asyncio.Lock()
        if cls._warmup_lock.locked():
            return False
        async with cls._warmup_lock:
            now = time.monotonic()
            if not force and (now - cls._warmup_last_ok.get(target_model, 0.0)) < cls._WARMUP_TTL_S:
                return True
            provider = cls()
            try:
                return await provider.warm_up(model=target_model, keep_alive=keep_alive)
            finally:
                await provider.aclose()

    async def unload(self, model: str) -> bool:
        return lifecycle_manager.evict_gpu_model(model)
