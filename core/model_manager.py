"""
DODO — core/model_manager.py
==============================
Universal, fast, auto-discovering, auto-switching AI model manager.

HOW IT WORKS:
  1. Accepts ANY API key(s) in config.json (Groq, Gemini, OpenAI, Anthropic, NVIDIA,
     plus unlimited custom OpenAI-compatible endpoints in `extra_keys`).
  2. Startup fast-path (<5ms, ZERO blocking network calls): restores cached models from
     `memory/model_cache.json` + saved active model from `config.json`.
  3. Live parallel discovery (`ThreadPoolExecutor`, 5s probe timeout): queries each
     provider's `/models` endpoint, filters out audio/image-gen/dead models, probes
     candidates concurrently (~2-5s total instead of 224s sequential!), scores every
     model, and saves results to `memory/model_cache.json`.
  4. Classifies every model's capabilities (`chat`, `vision`, `tools`, `fast`, `smart`)
     and generates a human-readable guide of what you can do with it.
  5. Automatic failover: if any model fails at runtime (404/410/400/429/quota), it is
     permanently blacklisted for the session and DODO switches to the next best working
     model automatically.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

from openai import OpenAI

# ── Paths ─────────────────────────────────────────────────────────────────────

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CONFIG_PATH = os.path.join(_ROOT_DIR, "config.json")
_CACHE_PATH = os.path.join(_ROOT_DIR, "memory", "model_cache.json")
_CACHE_TTL_SECS = 6 * 3600  # Refresh live model cache every 6 hours max

# ── Thread safety ─────────────────────────────────────────────────────────────

_lock = threading.RLock()

# ── Global state ──────────────────────────────────────────────────────────────

_model_cache: List[Dict[str, Any]] = []
_cache_loaded_from_disk: bool = False
_bg_discovery_started: bool = False

_active_client: Optional[OpenAI] = None
_active_model: str = ""
_active_provider: str = ""
_active_base_url: str = ""

# ── Dead / broken models — NEVER probe these ─────────────────────────────────
# Stored without leading "models/" prefix; _is_dead normalizes both forms.

_DEAD_MODELS: set[str] = {
    # Gemini EOL / empty / non-functioning for standard chat
    "gemini-2.0-flash", "gemini-2.0-flash-lite", "gemini-1.5-flash", "gemini-1.5-pro",
    "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro",
    "gemini-3-flash-preview", "gemini-3.1-pro-preview", "gemini-3.1-pro-preview-customtools",
    "gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash",
    "gemini-4-argon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-neon",
    "gemini-flash-latest", "gemini-pro-latest",
    "gemini-omni-flash-preview", "gemini-omni-1.1-flash", "gemini-omni-1.2-flash",
    "gemma-4-31b-it",
    # Groq dead / deprecated
    "llama-3.3-70b-versatile", "llama-3.1-70b-versatile", "llama3-70b-8192",
    "llama3-8b-8192", "gemma2-9b-it", "mixtral-8x7b-32768", "llama-3.1-8b-instant",
    # NVIDIA dead / timeout
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "meta/llama-3.3-70b-instruct", "meta/llama-3.1-70b-instruct",
    "meta/llama-3.1-8b-instruct", "meta/llama-3.2-11b-vision-instruct",
    "nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/cosmos-reason2-8b",
    "google/gemma-4-31b-it", "google/gemma-3-12b-it", "google/gemma-3-4b-it",
    "minimaxai/minimax-m3.1-flash", "z-ai/glm-5.3-flash",
    "mistralai/mistral-large-4-1t-a52b", "moonshotai/kimi-k3.1-pro",
    "stepfun-ai/step-5-preview", "thinkingmachines/inkling-2-small",
}

_session_dead: set[str] = set()

# ── Skip keywords for non-chat endpoints returned by /models ─────────────────

_SKIP_KEYWORDS = [
    "whisper", "guard", "embed", "tts", "orpheus", "prompt-guard",
    "transcribe", "image-gen", "-image", "robotics", "computer-use", "nano",
    "safety", "retriev", "translate", "riva", "vision-only",
    "lyria", "native-audio", "-live", "deep-research", "antigravity",
    "genie-", "decision-", "aqa", "gliner", "video-detector", "nvclip",
    "starcoder", "audio",
]

# ── Capability detection keywords ─────────────────────────────────────────────

_VISION_KEYWORDS = [
    "vision", "vl", "4o", "4.1", "gpt-5", "o3", "o4", "gemini", "gemma-3", "gemma-4",
    "claude-3", "claude-sonnet-4", "claude-opus-4", "claude-haiku-4",
    "gpt-4", "pixtral", "llava", "minicpm-v", "internvl",
    "llama-4", "mistral-nemo", "cogvlm", "kimi-k",
]

_SMART_KEYWORDS = [
    "120b", "70b", "72b", "65b", "31b", "27b", "26b", "large", "pro",
    "opus", "sonnet", "plus", "ultra", "max", "4o", "gpt-5",
]

_NO_TOOLS_KEYWORDS = [
    "allam", "nano", "tiny", "gemma",
]

_ANTHROPIC_KNOWN_MODELS = [
    "claude-sonnet-4-5",
    "claude-haiku-4-5",
    "claude-opus-4-5",
    "claude-sonnet-4-0",
    "claude-haiku-3-5",
]

# ── Built-in provider definitions ─────────────────────────────────────────────

_PROVIDER_DEFS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_field": "groq_api_key",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "key_field": "gemini_api_key",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "key_field": "openai_api_key",
    },
    "anthropic": {
        "base_url": "https://api.anthropic.com/v1",
        "key_field": "anthropic_api_key",
        "custom_discovery": True,
    },
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "key_field": "nvidia_api_key",
    },
}

_FALLBACK_MODELS: Dict[str, List[str]] = {
    "groq":      ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b", "allam-2-7b"],
    "gemini":    ["models/gemini-3.1-flash-lite", "models/gemini-flash-lite-latest"],
    "openai":    ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
    "anthropic": _ANTHROPIC_KNOWN_MODELS,
    "nvidia":    ["nvidia/nemotron-3.5-bolt-e4b", "poolside/laguna-xs-2.1"],
}


# ── Helpers & normalization ──────────────────────────────────────────────────

def _normalize_id(model_id: str) -> str:
    """Strip optional 'models/' prefix for dead-list matching."""
    mid = (model_id or "").strip()
    return mid[7:] if mid.startswith("models/") else mid


def _is_dead(model_id: str) -> bool:
    if not model_id:
        return True
    norm = _normalize_id(model_id)
    return (
        model_id in _DEAD_MODELS
        or norm in _DEAD_MODELS
        or model_id in _session_dead
        or norm in _session_dead
    )


def _should_skip(model_id: str) -> bool:
    mid = model_id.lower()
    return any(kw in mid for kw in _SKIP_KEYWORDS)


def _is_placeholder_key(key: str) -> bool:
    k = (key or "").strip()
    return not k or k.startswith("YOUR_") or len(k) < 10


# ── Config & Disk Cache I/O ──────────────────────────────────────────────────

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


def _keys_fingerprint(cfg: dict) -> str:
    """Short hash of configured API keys so cache invalidates if user edits keys."""
    parts = [cfg.get(pdef["key_field"], "") for pdef in _PROVIDER_DEFS.values()]
    for ex in cfg.get("extra_keys", []):
        parts.append(f"{ex.get('base_url', '')}:{ex.get('api_key', '')}")
    raw = "|".join(parts).encode("utf-8", errors="replace")
    return hashlib.sha256(raw).hexdigest()[:16]


def _load_disk_cache(cfg: dict) -> Optional[List[Dict[str, Any]]]:
    """Load persisted model discovery results if present and matching current keys."""
    try:
        if not os.path.exists(_CACHE_PATH):
            return None
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("fingerprint") != _keys_fingerprint(cfg):
            return None
        models = data.get("models", [])
        if not models:
            return None
        # Attach fresh client lookup metadata cleanly; omit stale dead entries
        return [m for m in models if not _is_dead(m.get("id", ""))]
    except Exception:
        return None


def _disk_cache_is_fresh(cfg: dict) -> bool:
    try:
        if not os.path.exists(_CACHE_PATH):
            return False
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("fingerprint") != _keys_fingerprint(cfg):
            return False
        age = time.time() - float(data.get("updated_at", 0))
        return age < _CACHE_TTL_SECS and bool(data.get("models"))
    except Exception:
        return False


def _save_disk_cache(cfg: dict, models: List[Dict[str, Any]]) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        public = [{k: v for k, v in m.items() if not k.startswith("_")} for m in models]
        payload = {
            "updated_at": time.time(),
            "fingerprint": _keys_fingerprint(cfg),
            "models": public,
        }
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[ModelManager] WARNING: could not save model cache: {e}")


# ── Provider resolution & OpenAI clients ─────────────────────────────────────

def _build_provider_list(cfg: dict) -> List[Dict[str, Any]]:
    """Return list of {provider, base_url, api_key, is_anthropic} for all valid keys."""
    providers: List[Dict[str, Any]] = []

    for name, pdef in _PROVIDER_DEFS.items():
        key = (cfg.get(pdef["key_field"]) or "").strip()
        if _is_placeholder_key(key):
            continue
        providers.append({
            "provider": name,
            "base_url": pdef["base_url"],
            "api_key": key,
            "is_anthropic": pdef.get("custom_discovery", False),
        })

    for extra in cfg.get("extra_keys", []):
        burl = (extra.get("base_url") or "").strip()
        akey = (extra.get("api_key") or "").strip()
        pname = (extra.get("name") or burl).strip()
        if burl and not _is_placeholder_key(akey):
            providers.append({
                "provider": pname,
                "base_url": burl,
                "api_key": akey,
                "is_anthropic": False,
            })

    return providers


def _get_key_for_provider(cfg: dict, provider: str, base_url: str = "") -> str:
    if provider in _PROVIDER_DEFS:
        return (cfg.get(_PROVIDER_DEFS[provider]["key_field"]) or "").strip()
    for extra in cfg.get("extra_keys", []):
        if extra.get("name") == provider or (base_url and extra.get("base_url") == base_url):
            return (extra.get("api_key") or "").strip()
    return ""


def _client_for(model_info: Dict[str, Any], cfg: Optional[dict] = None) -> Optional[OpenAI]:
    """Return existing OpenAI client or construct one from config.json."""
    client = model_info.get("_client")
    if client is not None:
        return client

    cfg = cfg or _load_config()
    provider = model_info.get("provider", "")
    base_url = model_info.get("base_url") or _PROVIDER_DEFS.get(provider, {}).get("base_url", "")
    api_key = _get_key_for_provider(cfg, provider, base_url)
    if _is_placeholder_key(api_key) or not base_url:
        return None
    client = OpenAI(api_key=api_key, base_url=base_url)
    model_info["_client"] = client
    return client


# ── Capability detection & scoring ────────────────────────────────────────────

def _detect_capabilities(model_id: str, provider: str = "") -> List[str]:
    """Infer capabilities: ['chat', 'vision', 'tools', 'smart']."""
    mid = model_id.lower()
    caps: List[str] = ["chat"]

    if any(kw in mid for kw in _VISION_KEYWORDS) or provider == "anthropic":
        caps.append("vision")

    if any(kw in mid for kw in _SMART_KEYWORDS):
        caps.append("smart")

    if not any(kw in mid for kw in _NO_TOOLS_KEYWORDS):
        caps.append("tools")

    return caps


def _score_model(model_info: Dict[str, Any]) -> int:
    """
    Score candidate models.
    Tool reliability + fast speed + vision are prioritized so everyday assistant tasks
    work fast AND vision models stay easily accessible.
      tools=4, fast=3, vision=3, smart=2, groq/openai bonus=+1 (reliable tool-calling)
    """
    caps = model_info.get("capabilities", [])
    prov = (model_info.get("provider") or "").lower()
    score = 0
    if "tools" in caps:
        score += 4
    if "fast" in caps:
        score += 3
    if "vision" in caps:
        score += 3
    if "smart" in caps:
        score += 2
    if prov in ("groq", "openai", "gemini", "anthropic"):
        score += 1
    return score


def get_model_capabilities_text(model_id: str) -> str:
    """Short capability line, e.g. '✅ Chat  👁️ Vision  🔧 Tools  ⚡ Fast (~0.5s)'."""
    with _lock:
        for m in _model_cache:
            if m.get("id") == model_id:
                caps = m.get("capabilities", [])
                lat = m.get("latency_ms", 0)
                parts = ["✅ Chat"]
                if "vision" in caps:
                    parts.append("👁️ Vision")
                if "tools" in caps:
                    parts.append("🔧 Tools")
                if "fast" in caps:
                    parts.append(f"⚡ Fast (~{lat / 1000:.1f}s)")
                elif lat:
                    parts.append(f"🕐 ~{lat / 1000:.1f}s")
                if "smart" in caps:
                    parts.append("🧠 Smart")
                return "  ".join(parts)

    # Fallback inference if model isn't in cache yet
    caps = _detect_capabilities(model_id)
    parts = ["✅ Chat"]
    if "vision" in caps:
        parts.append("👁️ Vision")
    if "tools" in caps:
        parts.append("🔧 Tools")
    if "smart" in caps:
        parts.append("🧠 Smart")
    return "  ".join(parts)


def get_model_usage_guide(model_id: str) -> List[str]:
    """Return concrete, user-friendly bullets explaining what the user can do with `model_id`."""
    caps = []
    lat = 0
    with _lock:
        for m in _model_cache:
            if m.get("id") == model_id:
                caps = m.get("capabilities", [])
                lat = m.get("latency_ms", 0)
                break
    if not caps:
        caps = _detect_capabilities(model_id)

    actions = [
        "💬 Fast AI chat, coding, writing & summarizing PDF/Word/text attachments",
    ]
    if "tools" in caps:
        actions.append("🔧 Run DODO tools: web search, email, music, reminders, apps, terminal & files")
    else:
        actions.append("ℹ️ Chat-only model (tool actions still run via DODO's fast local router)")
    if "vision" in caps:
        actions.append("👁️ Vision access: analyze attached images, screenshots & live camera feed")
    else:
        actions.append("👁️ Image/camera vision automatically routes to your connected Vision model (e.g. Gemini)")
    if lat:
        actions.append(f"⚡ Measured response latency: ~{lat}ms")
    return actions


# ── Parallel probing ──────────────────────────────────────────────────────────

def _probe_model(client: OpenAI, model_id: str, timeout: int = 5) -> Tuple[bool, int]:
    """Quick live probe. Rejects empty-content responses or API errors."""
    if _is_dead(model_id):
        return False, 0
    try:
        t0 = time.perf_counter()
        resp = client.chat.completions.create(
            model=model_id,
            messages=[{"role": "user", "content": "Reply with OK"}],
            max_tokens=128,
            temperature=0,
            timeout=timeout,
        )
        ms = int((time.perf_counter() - t0) * 1000)
        choice = (resp.choices or [None])[0]
        content = choice.message.content if choice and choice.message else None
        if content is not None and str(content).strip():
            return True, ms
        return False, 0
    except Exception as exc:
        err = str(exc).lower()
        if any(c in err for c in ["404", "410", "400", "not found", "gone", "no longer", "deprecated", "unsupported"]):
            _session_dead.add(model_id)
            _session_dead.add(_normalize_id(model_id))
        return False, 0


def _list_models_openai(client: OpenAI, provider: str) -> List[str]:
    """Fetch model list from /models endpoint with fallback list."""
    try:
        raw = [m.id for m in client.models.list(timeout=6).data]
    except Exception:
        return [m for m in _FALLBACK_MODELS.get(provider, []) if not _is_dead(m)]

    filtered = [m for m in raw if not _should_skip(m) and not _is_dead(m)]
    return filtered or [m for m in _FALLBACK_MODELS.get(provider, []) if not _is_dead(m)]


def _list_models_anthropic() -> List[str]:
    return [m for m in _ANTHROPIC_KNOWN_MODELS if not _is_dead(m)]


def _discover_provider(pc: Dict[str, Any], probe: bool = True) -> List[Dict[str, Any]]:
    """Discover & probe all candidate models for one provider concurrently."""
    provider = pc["provider"]
    base_url = pc["base_url"]
    api_key = pc["api_key"]
    is_anthropic = pc["is_anthropic"]

    client = OpenAI(api_key=api_key, base_url=base_url)
    probe_client = OpenAI(api_key=api_key, base_url=base_url, max_retries=0, timeout=5.0)
    if is_anthropic:
        model_ids = _list_models_anthropic()
    else:
        model_ids = _list_models_openai(probe_client, provider)

    # Cap candidates per provider so huge catalogs probe fast (prioritize fallback/known good first)
    priority_list = _FALLBACK_MODELS.get(provider, [])
    ordered_ids: List[str] = []
    seen = set()
    for mid in priority_list + model_ids:
        if mid not in seen and not _is_dead(mid):
            # When using Gemini /models list, only keep items actually in /models if live list succeeded
            if provider == "gemini" and model_ids and mid not in model_ids:
                continue
            seen.add(mid)
            ordered_ids.append(mid)

    ordered_ids = ordered_ids[:15]

    if not probe:
        results = []
        for mid in ordered_ids:
            caps = _detect_capabilities(mid, provider)
            results.append({
                "id": mid,
                "provider": provider,
                "base_url": base_url,
                "capabilities": caps,
                "latency_ms": 0,
                "description": get_model_capabilities_text(mid),
                "_client": client,
            })
        return results

    results: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(ordered_ids)))) as pool:
        future_map = {pool.submit(_probe_model, probe_client, mid, 5): mid for mid in ordered_ids}
        for fut in as_completed(future_map):
            mid = future_map[fut]
            try:
                ok, latency_ms = fut.result()
            except Exception:
                ok, latency_ms = False, 0
            if not ok:
                continue
            caps = _detect_capabilities(mid, provider)
            if latency_ms < 2000 and "fast" not in caps:
                caps.append("fast")
            info: Dict[str, Any] = {
                "id": mid,
                "provider": provider,
                "base_url": base_url,
                "capabilities": caps,
                "latency_ms": latency_ms,
                "description": "",
                "_client": client,
            }
            results.append(info)

    return results


def _run_discovery(probe: bool = True) -> List[Dict[str, Any]]:
    """Concurrently discover models across ALL configured API keys."""
    cfg = _load_config()
    provider_configs = _build_provider_list(cfg)
    if not provider_configs:
        return []

    all_models: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(5, len(provider_configs))) as pool:
        futs = {pool.submit(_discover_provider, pc, probe): pc["provider"] for pc in provider_configs}
        for fut in as_completed(futs):
            pname = futs[fut]
            try:
                models = fut.result()
                all_models.extend(models)
                print(f"[ModelManager] {pname}: {len(models)} working model(s)")
            except Exception as exc:
                print(f"[ModelManager] {pname}: discovery error — {exc}")

    # Sort descending by score, then ascending latency
    all_models.sort(key=lambda m: (-_score_model(m), m.get("latency_ms") or 999_999))

    # Populate description field cleanly
    for m in all_models:
        caps = m.get("capabilities", [])
        lat = m.get("latency_ms", 0)
        parts = ["Chat"]
        if "vision" in caps:
            parts.append("Vision")
        if "tools" in caps:
            parts.append("Tools")
        if "fast" in caps and lat:
            parts.append(f"Fast ~{lat / 1000:.1f}s")
        elif lat:
            parts.append(f"~{lat / 1000:.1f}s")
        if "smart" in caps:
            parts.append("Smart")
        m["description"] = " · ".join(parts)

    if all_models and probe:
        _save_disk_cache(cfg, all_models)

    return all_models


# ── Fast state hydration (NO blocking network calls!) ─────────────────────────

def _ensure_hydrated() -> None:
    """
    Populate `_model_cache` and `_active_client`/`_active_model` from `config.json` +
    `memory/model_cache.json` immediately in <5ms, with ZERO network requests.
    """
    global _model_cache, _cache_loaded_from_disk, _active_client, _active_model, _active_provider, _active_base_url

    with _lock:
        if _cache_loaded_from_disk and _model_cache:
            return

        cfg = _load_config()
        disk_models = _load_disk_cache(cfg)
        if disk_models:
            # Attach lazy clients
            for m in disk_models:
                m["_client"] = None
            _model_cache = disk_models
            _cache_loaded_from_disk = True

        # Pick active model without network I/O
        preferred_id = (cfg.get("active_model_id") or cfg.get("active_model") or "").strip()
        if "/" in preferred_id and preferred_id.split("/", 1)[0] in _PROVIDER_DEFS and preferred_id.count("/") > 1:
            # Normalize legacy "groq/openai/gpt-oss-20b" -> "openai/gpt-oss-20b"
            preferred_id = preferred_id.split("/", 1)[1]

        chosen: Optional[Dict[str, Any]] = None
        if preferred_id and not _is_dead(preferred_id):
            for m in _model_cache:
                if m.get("id") == preferred_id:
                    chosen = m
                    break

        if chosen is None and _model_cache:
            chosen = _pick_best(_model_cache)

        if chosen is not None:
            client = _client_for(chosen, cfg)
            if client:
                _active_client = client
                _active_model = chosen["id"]
                _active_provider = chosen["provider"]
                _active_base_url = chosen.get("base_url", "")
                return

        # Direct config fallback if no disk cache exists yet
        prov = (cfg.get("ai_provider") or "groq").lower()
        provider_list = _build_provider_list(cfg)
        # Prefer active ai_provider first, then any configured provider
        provider_list.sort(key=lambda p: 0 if p["provider"] == prov else 1)
        for pc in provider_list:
            pname = pc["provider"]
            model_field = {
                "groq": "groq_model",
                "gemini": "gemini_model",
                "nvidia": "nvidia_model",
                "openai": "openai_model",
            }.get(pname)
            candidate_id = (cfg.get(model_field) or "").strip() if model_field else ""
            if not candidate_id or _is_dead(candidate_id):
                fallbacks = [m for m in _FALLBACK_MODELS.get(pname, []) if not _is_dead(m)]
                candidate_id = fallbacks[0] if fallbacks else ""
            if candidate_id:
                _active_provider = pname
                _active_base_url = pc["base_url"]
                _active_model = candidate_id
                _active_client = OpenAI(api_key=pc["api_key"], base_url=pc["base_url"])
                if not _model_cache:
                    # Seed cache quickly from configured providers without probing
                    _seed_cache_from_config(cfg, provider_list)
                _cache_loaded_from_disk = True
                return


def _seed_cache_from_config(cfg: dict, provider_list: List[Dict[str, Any]]) -> None:
    """Quickly seed known working defaults from user's keys so dropdown isn't empty on cold start."""
    global _model_cache
    seeded: List[Dict[str, Any]] = []
    for pc in provider_list:
        pname = pc["provider"]
        for mid in _FALLBACK_MODELS.get(pname, []):
            if _is_dead(mid):
                continue
            caps = _detect_capabilities(mid, pname)
            seeded.append({
                "id": mid,
                "provider": pname,
                "base_url": pc["base_url"],
                "capabilities": caps,
                "latency_ms": 0,
                "description": " · ".join(["Chat"] + (["Vision"] if "vision" in caps else []) + (["Tools"] if "tools" in caps else [])),
                "_client": None,
            })
    if seeded:
        _model_cache = seeded


def _maybe_refresh_in_background() -> None:
    """If cache is missing or expired, refresh quietly in the background without blocking caller."""
    global _bg_discovery_started
    if _bg_discovery_started:
        return
    cfg = _load_config()
    if _disk_cache_is_fresh(cfg):
        return
    _bg_discovery_started = True
    discover_all_async(lambda _models: None)


def _pick_best(models: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for m in models:
        if not _is_dead(m.get("id", "")):
            return m
    return None


# ── Public API ────────────────────────────────────────────────────────────────

def has_any_valid_api_key(cfg: Optional[dict] = None) -> bool:
    """Return True if at least one usable API key or custom endpoint is configured."""
    cfg = cfg or _load_config()
    return len(_build_provider_list(cfg)) > 0


def get_cached_active_model_id() -> str:
    """Return current active model ID instantly with zero network calls (for UI startup)."""
    _ensure_hydrated()
    _maybe_refresh_in_background()
    return _active_model


def get_available_models() -> List[Dict[str, Any]]:
    """
    Return discovered (or seeded) models instantaneously.
    Each dict contains: id, provider, base_url, capabilities, latency_ms, description.
    """
    _ensure_hydrated()
    _maybe_refresh_in_background()
    with _lock:
        return [
            {k: v for k, v in m.items() if not k.startswith("_")}
            for m in _model_cache
            if not _is_dead(m.get("id", ""))
        ]


def switch_model(model_id: str) -> bool:
    """Switch active model to `model_id` and persist selection cleanly to config.json."""
    global _active_client, _active_model, _active_provider, _active_base_url

    _ensure_hydrated()
    cfg = _load_config()

    with _lock:
        for m in _model_cache:
            if m.get("id") == model_id:
                client = _client_for(m, cfg)
                if client is None:
                    return False
                _active_model = model_id
                _active_provider = m.get("provider", "")
                _active_base_url = m.get("base_url", "")
                _active_client = client

                cfg["ai_provider"] = _active_provider
                cfg["active_model_id"] = model_id
                cfg["active_model"] = model_id
                if _active_provider == "groq":
                    cfg["groq_model"] = model_id
                elif _active_provider == "gemini":
                    cfg["gemini_model"] = model_id
                elif _active_provider == "nvidia":
                    cfg["nvidia_model"] = model_id
                elif _active_provider == "openai":
                    cfg["openai_model"] = model_id
                _save_config(cfg)
                print(f"[ModelManager] Switched to {model_id} ({_active_provider})")
                return True

    print(f"[ModelManager] switch_model: '{model_id}' not found in cache")
    return False


def get_client_and_model() -> Tuple[Optional[OpenAI], str]:
    """
    Return (client, model_id) immediately using hydrated state.
    Only blocks on live discovery if zero configured/cached models could be resolved.
    """
    _ensure_hydrated()
    _maybe_refresh_in_background()

    with _lock:
        if _active_client and _active_model and not _is_dead(_active_model):
            return _active_client, _active_model

    client, model, _ = auto_discover()
    return client, model


get_best_client_and_model = get_client_and_model


def on_model_failure(model: str, error: str) -> Tuple[Optional[OpenAI], str]:
    """
    Mark `model` dead for this session, fail over immediately to the next best working
    model in cache, or run discovery if cache is exhausted.
    """
    global _active_client, _active_model, _active_provider, _active_base_url

    with _lock:
        print(f"[ModelManager] Model failed: {model} — {str(error)[:80]}")
        if model:
            _session_dead.add(model)
            _session_dead.add(_normalize_id(model))
        _active_client = None
        _active_model = ""

        cfg = _load_config()
        best = _pick_best(_model_cache)
        if best:
            client = _client_for(best, cfg)
            if client:
                _active_model = best["id"]
                _active_provider = best["provider"]
                _active_base_url = best.get("base_url", "")
                _active_client = client
                print(f"[ModelManager] Failover to {_active_model} ({_active_provider})")
                return _active_client, _active_model

    client, model_id, _ = auto_discover()
    return client, model_id


def active_model_has_capability(capability: str) -> bool:
    """Check if the active model has a capability ('vision', 'tools', 'fast', 'smart')."""
    _ensure_hydrated()
    with _lock:
        for m in _model_cache:
            if m.get("id") == _active_model:
                return capability in m.get("capabilities", [])
    return capability in _detect_capabilities(_active_model, _active_provider)


def get_vision_client_and_model() -> Tuple[Optional[OpenAI], str]:
    """
    Return (client, model_id) for the best available vision-capable model.
    Prefers the active model if it has vision; otherwise picks highest-scored vision
    model from cache, or constructs directly from any configured vision key (Gemini/OpenAI/Anthropic).
    """
    _ensure_hydrated()
    cfg = _load_config()

    with _lock:
        # 1. Active model supports vision
        if _active_client and _active_model and not _is_dead(_active_model):
            if active_model_has_capability("vision"):
                return _active_client, _active_model

        # 2. Best vision model in cache
        vision_models = [
            m for m in _model_cache
            if "vision" in m.get("capabilities", []) and not _is_dead(m.get("id", ""))
        ]
        if vision_models:
            vision_models.sort(key=lambda m: (-_score_model(m), m.get("latency_ms") or 999_999))
            for vm in vision_models:
                client = _client_for(vm, cfg)
                if client:
                    return client, vm["id"]

    # 3. Direct key fallback (Gemini -> OpenAI -> Anthropic) even before cache populates
    for prov, mid_list in [
        ("gemini", _FALLBACK_MODELS["gemini"]),
        ("openai", _FALLBACK_MODELS["openai"]),
        ("anthropic", _ANTHROPIC_KNOWN_MODELS),
    ]:
        pdef = _PROVIDER_DEFS[prov]
        key = (cfg.get(pdef["key_field"]) or "").strip()
        if not _is_placeholder_key(key):
            for mid in mid_list:
                if not _is_dead(mid):
                    return OpenAI(api_key=key, base_url=pdef["base_url"]), mid

    return None, ""


def get_all_vision_candidates() -> List[Tuple[OpenAI, str]]:
    """Return all viable (client, model_id) pairs with vision capability for resilient fallback."""
    _ensure_hydrated()
    cfg = _load_config()
    candidates: List[Tuple[OpenAI, str]] = []
    seen: set[str] = set()

    with _lock:
        vision_models = [
            m for m in _model_cache
            if "vision" in m.get("capabilities", []) and not _is_dead(m.get("id", ""))
        ]
        vision_models.sort(key=lambda m: (-_score_model(m), m.get("latency_ms") or 999_999))
        for vm in vision_models:
            mid = vm["id"]
            if mid in seen:
                continue
            c = _client_for(vm, cfg)
            if c:
                seen.add(mid)
                candidates.append((c, mid))

    for prov in ("gemini", "openai", "anthropic"):
        pdef = _PROVIDER_DEFS[prov]
        key = (cfg.get(pdef["key_field"]) or "").strip()
        if _is_placeholder_key(key):
            continue
        for mid in _FALLBACK_MODELS.get(prov, []):
            if mid not in seen and not _is_dead(mid):
                seen.add(mid)
                candidates.append((OpenAI(api_key=key, base_url=pdef["base_url"]), mid))

    return candidates


def discover_all_async(callback: Callable[[List[Dict[str, Any]]], None]) -> threading.Thread:
    """Run full parallel discovery in a background thread and invoke `callback(models_list)`."""
    def _worker():
        global _model_cache, _cache_loaded_from_disk, _active_client, _active_model, _active_provider, _active_base_url
        try:
            models = _run_discovery(probe=True)
            cfg = _load_config()
            with _lock:
                _model_cache = models
                _cache_loaded_from_disk = True
                # Keep current active model if it still works; otherwise pick best
                current_ok = any(m["id"] == _active_model for m in models)
                if not current_ok or not _active_model:
                    best = _pick_best(models)
                    if best:
                        _active_model = best["id"]
                        _active_provider = best["provider"]
                        _active_base_url = best.get("base_url", "")
                        _active_client = _client_for(best, cfg)
                        cfg["active_model"] = _active_model
                        cfg["active_model_id"] = _active_model
                        cfg["ai_provider"] = _active_provider
                        _save_config(cfg)
            public = [{k: v for k, v in m.items() if not k.startswith("_")} for m in models]
            callback(public)
        except Exception as exc:
            print(f"[ModelManager] discover_all_async error: {exc}")
            callback([])

    t = threading.Thread(target=_worker, name="ModelDiscovery", daemon=True)
    t.start()
    return t


def auto_discover(save: bool = True) -> Tuple[Optional[OpenAI], str, str]:
    """Blocking parallel discovery across all configured providers."""
    global _model_cache, _cache_loaded_from_disk, _active_client, _active_model, _active_provider, _active_base_url

    models = _run_discovery(probe=True)
    cfg = _load_config()

    with _lock:
        _model_cache = models
        _cache_loaded_from_disk = True
        best = _pick_best(models)
        if not best:
            print("[ModelManager] WARNING: No working model found across any provider!")
            return None, "", ""

        _active_model = best["id"]
        _active_provider = best["provider"]
        _active_base_url = best.get("base_url", "")
        _active_client = _client_for(best, cfg)

        if save:
            cfg["active_model"] = _active_model
            cfg["active_model_id"] = _active_model
            cfg["ai_provider"] = _active_provider
            if _active_provider == "groq":
                cfg["groq_model"] = _active_model
            elif _active_provider == "gemini":
                cfg["gemini_model"] = _active_model
            elif _active_provider == "nvidia":
                cfg["nvidia_model"] = _active_model
            elif _active_provider == "openai":
                cfg["openai_model"] = _active_model
            _save_config(cfg)

        print(
            f"[ModelManager] Active: provider={_active_provider}, "
            f"model={_active_model}, caps={best.get('capabilities')}, "
            f"latency={best.get('latency_ms')}ms"
        )
        return _active_client, _active_model, _active_provider


def reset_cache() -> None:
    """Clear in-memory cache so updated keys in config.json take effect immediately."""
    global _model_cache, _cache_loaded_from_disk, _bg_discovery_started
    global _active_client, _active_model, _active_provider, _active_base_url
    with _lock:
        _model_cache = []
        _cache_loaded_from_disk = False
        _bg_discovery_started = False
        _active_client = None
        _active_model = ""
        _active_provider = ""
        _active_base_url = ""
        _session_dead.clear()


def run_model_check(print_results: bool = True) -> Dict[str, Any]:
    """Run parallel model probe across all configured keys and optionally print summary."""
    t0 = time.perf_counter()
    models = _run_discovery(probe=True)
    elapsed = time.perf_counter() - t0
    results: Dict[str, Any] = {}
    for m in models:
        key = f"{m['provider']}/{m['id']}"
        results[key] = {
            "ok": True,
            "latency_ms": m["latency_ms"],
            "capabilities": m["capabilities"],
        }
        if print_results:
            print(f"  ✅ {key:<55} {m['latency_ms']:4d}ms  {m['capabilities']}")
    if print_results:
        print(f"Discovered {len(models)} working models in {elapsed:.2f}s")
    return results


if __name__ == "__main__":
    print("=" * 70)
    print("DODO Universal Model Manager — Parallel Probe")
    print("=" * 70)
    run_model_check(print_results=True)
    c, m, p = auto_discover()
    if c:
        print(f"\nSelected: [{p}] {m}")
        print(get_model_capabilities_text(m))
        for line in get_model_usage_guide(m):
            print(" ", line)
