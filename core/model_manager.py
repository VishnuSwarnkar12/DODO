"""
DODO — core/model_manager.py
==============================
Universal, auto-discovering, auto-switching AI model manager.

HOW IT WORKS:
  1. Reads API keys from config.json (groq, gemini, nvidia, openai, anthropic,
     plus any extra OpenAI-compatible endpoints in `extra_keys`).
  2. Queries each provider's /models endpoint to get the live model list.
     Anthropic has no /models endpoint — a curated known-models list is used.
  3. Each model is classified with capabilities: chat, vision, tools, fast, smart.
  4. Models are scored (vision+tools+fast score highest) and ranked.
  5. The best model is cached. On runtime failure, the failing model is
     blacklisted and the next best is selected automatically — DODO never
     surfaces "model not found" to the user.

PUBLIC API:
  get_available_models()           → list of model dicts
  switch_model(model_id)           → save new active model to config
  get_client_and_model()           → (OpenAI client, model_id)
  on_model_failure(model, error)   → blacklist + rediscover, returns (client, model_id)
  get_model_capabilities_text(id)  → human-readable capability string
  discover_all_async(callback)     → background discovery, calls callback(models_list)
  auto_discover()                  → blocking full discovery, returns (client, model, provider)

BACKWARD COMPAT:
  get_best_client_and_model()      → alias for get_client_and_model()
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from openai import OpenAI

# ── Paths ─────────────────────────────────────────────────────────────────────

_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")

# ── Thread safety ─────────────────────────────────────────────────────────────

_lock = threading.RLock()

# ── Global state ──────────────────────────────────────────────────────────────

# In-memory cache of discovered models (list of model dicts)
_model_cache: List[Dict[str, Any]] = []

# Active (best-scored) model slot
_active_client: Optional[OpenAI] = None
_active_model: str = ""
_active_provider: str = ""

# ── Dead models — NEVER probe these ──────────────────────────────────────────

_DEAD_MODELS: set[str] = {
    # Gemini dead (confirmed 2026-11-18)
    "gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-pro",
    "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.8-flash",
    "gemini-3.5-flash",
    # Groq dead
    "llama-3.3-70b-versatile", "llama-3.1-70b-versatile", "llama3-70b-8192",
    "llama3-8b-8192", "gemma2-9b-it", "mixtral-8x7b-32768", "llama-3.1-8b-instant",
    # NVIDIA dead (confirmed 2026-11-18)
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "meta/llama-3.3-70b-instruct", "meta/llama-3.1-70b-instruct",
    "meta/llama-3.1-8b-instruct", "meta/llama-3.2-11b-vision-instruct",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "google/gemma-4-31b-it", "google/gemma-3-12b-it",
    "minimaxai/minimax-m3.1-flash", "z-ai/glm-5.3-flash",
}

# Session-accumulated dead models (runtime failures)
_session_dead: set[str] = set()

# ── Skip keywords for model listing ──────────────────────────────────────────

_SKIP_KEYWORDS = [
    "whisper", "guard", "embed", "tts", "orpheus", "prompt-guard",
    "transcribe", "image-gen", "robotics", "computer-use", "nano",
    "safety", "retriev", "translate", "riva", "vision-only",
]

# ── Vision capability keywords ────────────────────────────────────────────────

_VISION_KEYWORDS = [
    "vision", "vl", "4o", "gemini", "claude-3", "gpt-4",
    "pixtral", "llava", "minicpm-v", "qwen-vl", "internvl",
    "mistral-nemo", "cogvlm",
]

# ── Smart (large/capable) model keywords ─────────────────────────────────────

_SMART_KEYWORDS = [
    "120b", "70b", "72b", "65b", "large", "pro", "opus",
    "sonnet", "plus", "ultra", "max",
]

# ── Anthropic known models (no /models endpoint) ──────────────────────────────

_ANTHROPIC_KNOWN_MODELS = [
    "claude-opus-4-5",
    "claude-sonnet-4-5",
    "claude-haiku-4-5",
    "claude-opus-4-0",
    "claude-sonnet-4-0",
    "claude-haiku-3-5",
    "claude-haiku-3-0",
]

# ── Provider definitions ──────────────────────────────────────────────────────

# Each entry: key_field → config.json key name, base_url → API root
_PROVIDER_DEFS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_field": "groq_api_key",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "key_field": "gemini_api_key",
    },
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "key_field": "nvidia_api_key",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "key_field": "openai_api_key",
    },
    "anthropic": {
        "base_url": "https://api.anthropic.com/v1",
        "key_field": "anthropic_api_key",
        "custom_discovery": True,  # no /models endpoint
    },
}

# Fallback model lists per provider (used when /models endpoint fails)
_FALLBACK_MODELS: Dict[str, List[str]] = {
    "groq":     ["openai/gpt-oss-20b", "allam-2-7b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"],
    "gemini":   ["gemini-flash-lite-latest", "gemini-flash-latest"],
    "nvidia":   [],
    "openai":   ["gpt-4o-mini", "gpt-4o", "gpt-4-turbo"],
    "anthropic": _ANTHROPIC_KNOWN_MODELS,
}


# ── Config I/O ────────────────────────────────────────────────────────────────

def _load_config() -> dict:
    try:
        with open(_CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_config(cfg: dict) -> None:
    try:
        with open(_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except OSError as e:
        print(f"[ModelManager] WARNING: could not save config: {e}")


# ── Capability detection ──────────────────────────────────────────────────────

def _detect_capabilities(model_id: str) -> List[str]:
    """
    Infer capabilities from the model identifier alone.
    Returns a subset of: ["chat", "vision", "tools", "smart"]
    "fast" is added later after a live latency probe.
    """
    mid = model_id.lower()
    caps: List[str] = ["chat"]  # every listed model is at least a chat model

    if any(kw in mid for kw in _VISION_KEYWORDS):
        caps.append("vision")

    if any(kw in mid for kw in _SMART_KEYWORDS):
        caps.append("smart")

    # Tools (function calling): assume all modern chat models support it
    # unless they are known lightweight / narrow models
    if not any(kw in mid for kw in ["allam", "nano", "tiny"]):
        caps.append("tools")

    return caps


def _score_model(model_info: Dict[str, Any]) -> int:
    """
    Higher is better.
    vision=4, tools=2, fast=3, smart=1
    """
    caps = model_info.get("capabilities", [])
    score = 0
    if "vision" in caps:
        score += 4
    if "tools" in caps:
        score += 2
    if "fast" in caps:
        score += 3
    if "smart" in caps:
        score += 1
    return score


# ── Model probing ─────────────────────────────────────────────────────────────

def _is_dead(model_id: str) -> bool:
    return model_id in _DEAD_MODELS or model_id in _session_dead


def _probe_model(
    client: OpenAI,
    model_id: str,
    timeout: int = 10,
) -> Tuple[bool, int]:
    """
    Send a minimal probe to test liveness and measure latency.
    Returns (ok, latency_ms). Marks permanent failures as dead.
    """
    if _is_dead(model_id):
        return False, 0
    try:
        t0 = time.perf_counter()
        resp = client.chat.completions.create(
            model=model_id,
            messages=[{"role": "user", "content": "Hi"}],
            max_tokens=5,
            temperature=0,
            timeout=timeout,
        )
        ms = int((time.perf_counter() - t0) * 1000)
        content = (resp.choices or [None])[0]
        if content and content.message and content.message.content is not None:
            return True, ms
        return False, 0
    except Exception as exc:
        err = str(exc)
        if any(c in err for c in ["404", "410", "400", "not found", "gone", "no longer", "deprecated"]):
            _session_dead.add(model_id)
        return False, 0


# ── Provider-level model listing ──────────────────────────────────────────────

def _should_skip(model_id: str) -> bool:
    mid = model_id.lower()
    return any(kw in mid for kw in _SKIP_KEYWORDS)


def _list_models_openai(client: OpenAI, provider: str) -> List[str]:
    """Fetch model list from an OpenAI-compatible /models endpoint."""
    try:
        raw = [m.id for m in client.models.list().data]
    except Exception:
        return _FALLBACK_MODELS.get(provider, [])

    return [m for m in raw if not _should_skip(m) and not _is_dead(m)]


def _list_models_anthropic() -> List[str]:
    """Return curated Anthropic model list (no public /models endpoint)."""
    return [m for m in _ANTHROPIC_KNOWN_MODELS if not _is_dead(m)]


# ── Full discovery for one provider ──────────────────────────────────────────

def _discover_provider(
    provider: str,
    base_url: str,
    api_key: str,
    is_anthropic: bool = False,
    probe: bool = True,
) -> List[Dict[str, Any]]:
    """
    Discover, probe, and classify models for a single provider.
    Returns a list of model info dicts.
    """
    if is_anthropic:
        # Anthropic uses openai SDK compatibility layer for chat; list is static
        client = OpenAI(api_key=api_key, base_url=base_url)
        model_ids = _list_models_anthropic()
    else:
        client = OpenAI(api_key=api_key, base_url=base_url)
        model_ids = _list_models_openai(client, provider)

    results: List[Dict[str, Any]] = []
    for mid in model_ids:
        if _is_dead(mid):
            continue
        caps = _detect_capabilities(mid)
        latency_ms = 0
        ok = True

        if probe:
            ok, latency_ms = _probe_model(client, mid)
            if not ok:
                continue
            if latency_ms < 2000:
                caps.append("fast")

        info: Dict[str, Any] = {
            "id": mid,
            "provider": provider,
            "base_url": base_url,
            "capabilities": caps,
            "latency_ms": latency_ms,
            "description": f"{provider} / {mid}",
            "_client": client,  # internal reference, not exposed publicly
        }
        results.append(info)

    return results


# ── Build provider list from config ──────────────────────────────────────────

def _build_provider_list(cfg: dict) -> List[Dict[str, Any]]:
    """
    Returns list of dicts: {provider, base_url, api_key, is_anthropic}
    for every provider that has a key in config.
    """
    providers = []

    for name, pdef in _PROVIDER_DEFS.items():
        key = cfg.get(pdef["key_field"], "").strip()
        if not key:
            continue
        providers.append({
            "provider": name,
            "base_url": pdef["base_url"],
            "api_key": key,
            "is_anthropic": pdef.get("custom_discovery", False),
        })

    # Extra custom OpenAI-compatible endpoints
    for extra in cfg.get("extra_keys", []):
        burl = extra.get("base_url", "").strip()
        akey = extra.get("api_key", "").strip()
        pname = extra.get("name", burl) or burl
        if burl and akey:
            providers.append({
                "provider": pname,
                "base_url": burl,
                "api_key": akey,
                "is_anthropic": False,
            })

    return providers


# ── Core discovery ────────────────────────────────────────────────────────────

def _run_discovery(probe: bool = True) -> List[Dict[str, Any]]:
    """
    Discover models from all configured providers.
    Returns a scored, sorted list of model dicts (best first).
    """
    cfg = _load_config()
    provider_configs = _build_provider_list(cfg)
    all_models: List[Dict[str, Any]] = []

    for pc in provider_configs:
        try:
            models = _discover_provider(
                provider=pc["provider"],
                base_url=pc["base_url"],
                api_key=pc["api_key"],
                is_anthropic=pc["is_anthropic"],
                probe=probe,
            )
            all_models.extend(models)
            print(
                f"[ModelManager] {pc['provider']}: "
                f"{len(models)} model(s) discovered"
            )
        except Exception as exc:
            print(f"[ModelManager] {pc['provider']}: discovery error — {exc}")

    # Sort: descending score, then ascending latency
    all_models.sort(
        key=lambda m: (-_score_model(m), m.get("latency_ms") or 999_999)
    )
    return all_models


# ── Cache helpers ─────────────────────────────────────────────────────────────

def _pick_best(models: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return first model that is not dead."""
    for m in models:
        if not _is_dead(m["id"]):
            return m
    return None


def _client_for(model_info: Dict[str, Any]) -> OpenAI:
    """Return the cached client embedded in a model info dict."""
    client = model_info.get("_client")
    if client is None:
        client = OpenAI(
            api_key="",  # will fail — shouldn't happen in normal flow
            base_url=model_info["base_url"],
        )
    return client


# ── Public API ────────────────────────────────────────────────────────────────

def get_available_models() -> List[Dict[str, Any]]:
    """
    Return the cached list of discovered models. Each dict contains:
      id, provider, base_url, capabilities, latency_ms, description
    (Internal "_client" key is stripped.)
    """
    with _lock:
        return [
            {k: v for k, v in m.items() if not k.startswith("_")}
            for m in _model_cache
        ]


def switch_model(model_id: str) -> bool:
    """
    Switch the active model to `model_id`. Saves selection to config.json.
    Returns True if the model was found in the cache, False otherwise.
    """
    global _active_client, _active_model, _active_provider

    with _lock:
        for m in _model_cache:
            if m["id"] == model_id:
                _active_model = model_id
                _active_provider = m["provider"]
                _active_client = _client_for(m)

                cfg = _load_config()
                cfg["active_model"] = model_id
                cfg["ai_provider"] = m["provider"]
                _save_config(cfg)
                print(f"[ModelManager] Switched to {model_id} ({m['provider']})")
                return True

    print(f"[ModelManager] switch_model: '{model_id}' not found in cache")
    return False


def get_client_and_model() -> Tuple[Optional[OpenAI], str]:
    """
    Return (client, model_id) for the current best model.
    Runs a full auto_discover() if cache is empty or active model is dead.
    Thread-safe.
    """
    global _active_client, _active_model

    with _lock:
        if _active_client and _active_model and not _is_dead(_active_model):
            return _active_client, _active_model
        # Rediscover
        client, model, _ = auto_discover()
        return client, model


# Backward-compat alias
get_best_client_and_model = get_client_and_model


def on_model_failure(model: str, error: str) -> Tuple[Optional[OpenAI], str]:
    """
    Call when an LLM call fails at runtime.
    Blacklists the model and returns the next working (client, model_id).
    """
    global _active_client, _active_model

    with _lock:
        print(f"[ModelManager] Model failure: {model} — {str(error)[:80]}")
        _session_dead.add(model)
        _active_client = None
        _active_model = ""

        # Try to pick next best from existing cache without re-probing
        best = _pick_best(_model_cache)
        if best:
            _active_model = best["id"]
            _active_provider = best["provider"]
            _active_client = _client_for(best)
            print(f"[ModelManager] Failover to {_active_model}")
            return _active_client, _active_model

    # Cache exhausted — do a full rediscovery
    client, model_id, _ = auto_discover()
    return client, model_id


def get_model_capabilities_text(model_id: str) -> str:
    """
    Returns a human-readable capability string, e.g.:
    "✅ Chat  ✅ Vision  ✅ Function calling  ⚡ Fast (~1.7s)"
    """
    with _lock:
        for m in _model_cache:
            if m["id"] == model_id:
                caps = m.get("capabilities", [])
                lat = m.get("latency_ms", 0)
                parts = []
                if "chat" in caps:
                    parts.append("✅ Chat")
                if "vision" in caps:
                    parts.append("✅ Vision")
                if "tools" in caps:
                    parts.append("✅ Function calling")
                if "fast" in caps:
                    parts.append(f"⚡ Fast (~{lat/1000:.1f}s)")
                elif lat:
                    parts.append(f"🕐 ~{lat/1000:.1f}s")
                if "smart" in caps:
                    parts.append("🧠 Smart")
                return "  ".join(parts) if parts else "✅ Chat"

    return "❓ Unknown model"


def discover_all_async(callback: Callable[[List[Dict[str, Any]]], None]) -> threading.Thread:
    """
    Run full model discovery in a background thread.
    Calls callback(models_list) when done.
    Returns the Thread object.
    """
    def _worker():
        global _model_cache, _active_client, _active_model, _active_provider
        try:
            models = _run_discovery(probe=True)
            with _lock:
                _model_cache = models
                best = _pick_best(models)
                if best:
                    _active_model = best["id"]
                    _active_provider = best["provider"]
                    _active_client = _client_for(best)
            public = [{k: v for k, v in m.items() if not k.startswith("_")} for m in models]
            callback(public)
        except Exception as exc:
            print(f"[ModelManager] discover_all_async error: {exc}")
            callback([])

    t = threading.Thread(target=_worker, name="ModelDiscovery", daemon=True)
    t.start()
    return t


def auto_discover(save: bool = True) -> Tuple[Optional[OpenAI], str, str]:
    """
    Blocking full discovery across all providers.
    Returns (client, model_id, provider) for the best available model.
    Updates the global cache and active state.
    """
    global _model_cache, _active_client, _active_model, _active_provider

    models = _run_discovery(probe=True)

    with _lock:
        _model_cache = models
        best = _pick_best(models)
        if not best:
            print("[ModelManager] WARNING: No working model found across any provider!")
            return None, "", ""

        _active_model = best["id"]
        _active_provider = best["provider"]
        _active_client = _client_for(best)

        if save:
            cfg = _load_config()
            cfg["active_model"] = _active_model
            cfg["ai_provider"] = _active_provider
            _save_config(cfg)

        print(
            f"[ModelManager] Active: provider={_active_provider}, "
            f"model={_active_model}, "
            f"caps={best.get('capabilities')}, "
            f"latency={best.get('latency_ms')}ms"
        )
        return _active_client, _active_model, _active_provider


# ── Diagnostic: probe all models across all providers ─────────────────────────

def run_model_check(print_results: bool = True) -> Dict[str, Any]:
    """
    Test ALL available models across ALL providers.
    Returns {provider/model_id: {ok, latency_ms, capabilities}}.
    Use for debugging or generating a status report.
    """
    cfg = _load_config()
    provider_configs = _build_provider_list(cfg)
    results: Dict[str, Any] = {}

    for pc in provider_configs:
        pname = pc["provider"]
        if print_results:
            print(f"\n[{pname.upper()}]  base_url={pc['base_url']}")

        if pc["is_anthropic"]:
            client = OpenAI(api_key=pc["api_key"], base_url=pc["base_url"])
            model_ids = _list_models_anthropic()
        else:
            client = OpenAI(api_key=pc["api_key"], base_url=pc["base_url"])
            model_ids = _list_models_openai(client, pname)

        if print_results:
            print(f"  → {len(model_ids)} candidate(s)")

        for mid in model_ids:
            ok, ms = _probe_model(client, mid)
            caps = _detect_capabilities(mid)
            if ok and ms < 2000:
                caps.append("fast")
            tag = f"OK  {ms}ms" if ok else "FAIL"
            if print_results:
                print(f"  {'✅' if ok else '❌'}  {mid:<55}  {tag}")
            results[f"{pname}/{mid}"] = {"ok": ok, "latency_ms": ms, "capabilities": caps}

    return results



def active_model_has_capability(capability: str) -> bool:
    """Check if the current active model has a given capability (e.g. 'vision', 'tools')."""
    with _lock:
        for m in _model_cache:
            if m["id"] == _active_model:
                return capability in m.get("capabilities", [])
    # If not in cache, infer from model name
    if capability == "vision":
        return any(kw in _active_model.lower() for kw in _VISION_KEYWORDS)
    return True  # assume chat/tools for unknown models


def get_vision_client_and_model() -> Tuple[Optional["OpenAI"], str]:
    """
    Return (client, model_id) for the best vision-capable model.
    Prefers the active model if it has vision; otherwise searches cache.
    Returns (None, '') if no vision model is available.
    """
    with _lock:
        # Check if active model already has vision
        if _active_client and _active_model:
            for m in _model_cache:
                if m["id"] == _active_model and "vision" in m.get("capabilities", []):
                    return _active_client, _active_model

        # Find best vision model in cache
        vision_models = [m for m in _model_cache if "vision" in m.get("capabilities", [])]
        if vision_models:
            vision_models.sort(key=lambda m: -_score(m))
            best = vision_models[0]
            return _client_for(best), best["id"]

    return None, ""


def get_available_models() -> List[Dict]:
    """Return cached list of discovered models (public fields only)."""
    with _lock:
        return [{k: v for k, v in m.items() if not k.startswith("_")}
                for m in _model_cache]


def switch_model(model_id: str) -> bool:
    """
    Switch the active model to model_id. Saves to config.json.
    Returns True on success, False if model not found in cache.
    """
    global _active_client, _active_model, _active_provider

    with _lock:
        for m in _model_cache:
            if m["id"] == model_id:
                _active_model = model_id
                _active_provider = m.get("provider", "")
                _active_client = _client_for(m)
                # Persist to config
                try:
                    cfg = _load_config()
                    cfg["ai_provider"] = _active_provider
                    prov = _active_provider
                    if prov == "groq":
                        cfg["groq_model"] = model_id
                    elif prov == "gemini":
                        cfg["gemini_model"] = model_id
                    elif prov == "nvidia":
                        cfg["nvidia_model"] = model_id
                    elif prov == "openai":
                        cfg["openai_model"] = model_id
                    cfg["active_model_id"] = model_id
                    _save_config(cfg)
                except Exception:
                    pass
                print(f"[ModelManager] Switched to {model_id}")
                return True
    return False


# Alias for backward compatibility
get_best_client_and_model = get_client_and_model

# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 70)
    print("DODO Model Manager — full probe")
    print("=" * 70)
    results = run_model_check(print_results=True)

    working = [(k, v["latency_ms"]) for k, v in results.items() if v["ok"]]
    working.sort(key=lambda x: x[1])

    print(f"\n{'='*70}")
    print(f"Working models ({len(working)}):")
    for name, ms in working:
        print(f"  {ms:5d}ms  {name}")

    print("\nRunning auto_discover to pick best...")
    client, model, provider = auto_discover()
    if client:
        print(f"\nSelected: [{provider}] {model}")
        print(f"Capabilities: {get_model_capabilities_text(model)}")
    else:
        print("\nWARNING: No working model found!")
