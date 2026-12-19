"""Local-only inference backends, hardware inventory, and model selection.

No third-party Python packages are required. VRAM fit is intentionally a
conservative estimate, not a promise that the backend can allocate a model.
"""
from __future__ import annotations

import base64
import csv
import ctypes
import datetime as dt
import ipaddress
import json
import math
import mimetypes
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_CONFIG = Path(__file__).with_name("models.json")
MIB = 1024 * 1024
DEFAULT_CONTEXT = 4096
MAX_IMAGE_BYTES = 20 * MIB


class BackendError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class RoutingError(RuntimeError):
    pass


@dataclass
class HardwareInfo:
    gpu_name: str | None = None
    total_vram_mb: int | None = None
    free_vram_mb: int | None = None
    gpu_utilization: int | None = None
    gpu_temperature_c: float | None = None
    gpu_driver: str | None = None
    total_ram_mb: int | None = None
    available_ram_mb: int | None = None
    cpu_threads: int | None = None
    os: str = ""
    measured_at: str = ""
    errors: list[str] = field(default_factory=list)


@dataclass
class ModelInfo:
    name: str
    backend: str
    capabilities: list[str] = field(default_factory=lambda: ["chat"])
    size_mb: int | None = None
    quantization: str | None = None
    parameter_size: str | None = None
    max_context: int | None = None
    loaded: bool = False
    loaded_vram_mb: int | None = None
    loaded_context: int | None = None
    aliases: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return f"{self.backend}/{self.name}"


@dataclass(frozen=True)
class Route:
    model: str
    backend: str
    context: int
    estimated_vram_mb: int | None
    available_vram_mb: int | None
    reason: str
    loaded: bool = False

    @property
    def id(self) -> str:
        return f"{self.backend}/{self.model}"


@dataclass
class ChatResult:
    message: dict[str, Any]
    stats: dict[str, Any]
    route: Route
    finish_reason: str | None = None


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _ram() -> tuple[int | None, int | None]:
    if os.name == "nt":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        state = MEMORYSTATUSEX()
        state.dwLength = ctypes.sizeof(state)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            return state.ullTotalPhys // MIB, state.ullAvailPhys // MIB
    elif platform.system() == "Linux":
        try:
            values = dict(re.findall(r"^(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M))
            return int(values["MemTotal"]) // 1024, int(values["MemAvailable"]) // 1024
        except (OSError, KeyError, ValueError):
            pass
    return None, None


def probe_hardware() -> HardwareInfo:
    result = HardwareInfo(cpu_threads=os.cpu_count(), os=platform.platform(),
                          measured_at=dt.datetime.now(dt.timezone.utc).isoformat())
    try:
        result.total_ram_mb, result.available_ram_mb = _ram()
    except (OSError, AttributeError) as exc:
        result.errors.append(f"RAM probe failed: {exc}")
    try:
        command = ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,utilization.gpu,temperature.gpu,driver_version",
                   "--format=csv,noheader,nounits"]
        process = subprocess.run(command, capture_output=True, text=True, check=True,
                                 timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rows = [[cell.strip() for cell in row] for row in csv.reader(process.stdout.splitlines()) if len(row) >= 6]
        if not rows:
            raise ValueError("no GPU rows returned")
        # This harness targets one inference GPU; prefer the GPU with most free memory.
        row = max(rows, key=lambda x: _as_int(x[2]) or 0)
        result.gpu_name, result.gpu_driver = row[0], row[5]
        result.total_vram_mb, result.free_vram_mb = _as_int(row[1]), _as_int(row[2])
        result.gpu_utilization = _as_int(row[3])
        temperature = _as_int(row[4])
        result.gpu_temperature_c = float(temperature) if temperature is not None else None
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        result.errors.append(f"NVIDIA VRAM probe unavailable: {exc}")
    return result


def classify_task(prompt: str, *, image: Any = None, tools: bool = False) -> str:
    if image:
        return "vision"
    if re.search(r"```|\b(code|coding|bug|debug|implement|refactor|repository|workspace|script|python|javascript|programming|function)\b", prompt, re.I):
        return "coding"
    if tools:
        return "agent"
    if re.search(r"\b(analy[sz]e|compare|plan|reason|trade.?off|prove|derive|calculate|complex|evaluate|review|investigate|research)\b|explain why", prompt, re.I):
        return "reasoning"
    return "fast"


def _read_config(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8-sig") as f:
            config = json.load(f)
    except FileNotFoundError:
        return {"routes": {}, "default": []}
    except (OSError, json.JSONDecodeError) as exc:
        raise RoutingError(f"Cannot read model configuration {path}: {exc}") from exc
    if not isinstance(config, dict):
        raise RoutingError(f"Model configuration {path} must be a JSON object")
    return config


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        # A local server must not silently redirect any prompts or images externally.
        raise BackendError(f"Backend refused: HTTP redirect ({code})", retryable=False)


def _base_url(raw: str, allow_remote: bool) -> str:
    raw = raw.strip().rstrip("/")
    if "://" not in raw:
        raw = "http://" + raw
    parts = urllib.parse.urlsplit(raw)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment):
        raise RoutingError(f"Invalid inference endpoint: {raw!r}")
    hostname = parts.hostname.lower()
    try:
        loopback = ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        loopback = hostname == "localhost"
    if not allow_remote and not loopback:
        raise RoutingError("Non-loopback inference endpoints require explicit allow_remote=True")
    if not allow_remote and hostname == "localhost":
        # Localhost must resolve to loopback only; avoid sending files to an arbitrary host.
        try:
            addresses = {x[4][0] for x in socket.getaddrinfo(hostname, parts.port or 80)}
            if not addresses or any(not ipaddress.ip_address(x.split("%", 1)[0]).is_loopback for x in addresses):
                raise RoutingError("localhost did not resolve exclusively to loopback addresses")
        except OSError as exc:
            raise RoutingError("Cannot resolve localhost") from exc
    return raw


def _known_caps(name: str) -> list[str]:
    lower = name.lower()
    if any(word in lower for word in ("embedding", "embed-", "bge-", "nomic-embed")):
        return ["embedding"]
    caps = ["chat"]
    if any(word in lower for word in ("qwen3.5", "qwen3.6", "qwen3.8", "qwen4", "qwen3_5", "qwen3_6", "gemma4", "gemma-4", "ministral-3", "ministral3")):
        caps += ["tools", "vision", "reasoning", "coding"]
    elif any(word in lower for word in ("qwen3", "qwen2.5", "qwen2_5", "hermes", "mistral", "gpt-oss")):
        caps += ["tools", "coding", "reasoning"]
    elif "inkling" in lower or "sovereign" in lower:
        caps += ["reasoning", "coding", "vision"]
    return caps


def _normalize_caps(caps: Iterable[Any]) -> list[str]:
    mapping = {"completion": "chat", "function_calling": "tools", "tool_calling": "tools",
               "function-calling": "tools", "thinking": "reasoning", "image": "vision"}
    if caps is None:
        return []
    if isinstance(caps, dict):
        caps = [cap for cap, enabled in caps.items() if enabled]
    if isinstance(caps, str):
        caps = [caps]
    if not isinstance(caps, (list, tuple, set)):
        return []
    return sorted({mapping.get(str(cap).lower(), str(cap).lower()) for cap in caps})


def _cloud_model(name: str, raw: dict | None = None) -> bool:
    # Ollama's cloud model tags can be exposed through a local URL; those
    # are not local inference, even though this HTTP client is loopback-only.
    lower = name.lower()
    return bool(re.search(r"(?:^|[:/_-])cloud(?:$|[:/_-])", lower) or
                (raw and (raw.get("remote_model") or raw.get("remote_host") or raw.get("cloud"))))


class Runtime:
    """Discover, score and call configured local Ollama/OpenAI-style backends."""

    def __init__(self, config_path: str | Path | None = None, *, allow_remote: bool = False,
                 timeout: float = 600, discovery_timeout: float = 3):
        self.config_path = Path(config_path) if config_path is not None else DEFAULT_CONFIG
        self.config = _read_config(self.config_path)
        self.allow_remote = allow_remote
        self.timeout = timeout
        self.discovery_timeout = discovery_timeout
        self.backends = self._make_backends()
        # No ambient HTTP proxies, and no HTTP redirects: prompts and images stay local.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        self.hardware = HardwareInfo()
        self.models: list[ModelInfo] = []
        self.errors: dict[str, str] = {}
        self._refreshed = False

    def _make_backends(self) -> dict[str, dict[str, Any]]:
        definitions = self.config.get("backends")
        if definitions is None:
            definitions = [{"id": "ollama", "type": "ollama", "url": os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")}]
        elif isinstance(definitions, dict):
            definitions = [dict(spec, id=key) for key, spec in definitions.items() if isinstance(spec, dict)]
        elif isinstance(definitions, list):
            definitions = list(definitions)
        else:
            raise RoutingError("backends must be a list or mapping of endpoint definitions")
        extra_url = os.environ.get("LOCAL_AI_OPENAI_URL")
        if extra_url and not any(isinstance(x, dict) and x.get("id", x.get("name")) == "openai" for x in definitions):
            definitions.append({"id": "openai", "type": "openai", "url": extra_url})
        result: dict[str, dict[str, Any]] = {}
        for spec in definitions:
            if not isinstance(spec, dict) or spec.get("enabled", True) is False:
                continue
            kind = str(spec.get("type", spec.get("kind", "ollama"))).lower()
            provider = str(spec.get("provider", kind)).lower()
            if kind in {"llama.cpp", "llamacpp", "lamq", "openai-compatible", "lmstudio", "lm-studio"}:
                kind = "openai"
            if kind not in {"ollama", "openai"}:
                raise RoutingError(f"Unsupported backend type: {kind}")
            identifier = str(spec.get("id", spec.get("name", kind)))
            if not identifier or identifier in result or "/" in identifier:
                raise RoutingError(f"Invalid or duplicate backend ID: {identifier!r}")
            url = str(spec.get("url", spec.get("base_url", "http://127.0.0.1:11434" if kind == "ollama" else "http://127.0.0.1:8080")))
            if kind == "ollama" and identifier == "ollama":
                url = os.environ.get("LOCAL_AI_OLLAMA_URL", url)
            if kind == "openai" and identifier == "openai" and extra_url:
                url = extra_url
            base = _base_url(url, self.allow_remote)
            if kind == "openai" and base.endswith("/v1"):
                base = base[:-3]
            if kind == "openai" and (identifier.lower() in {"lmstudio", "lm-studio"} or urllib.parse.urlsplit(base).port == 1234):
                provider = "lmstudio"
            result[identifier] = {**spec, "id": identifier, "type": kind, "provider": provider, "url": base}
        return result

    def _request(self, backend: dict[str, Any], path: str, payload: dict | None = None,
                 *, timeout: float | None = None) -> Any:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        key_env = backend.get("api_key_env")
        if key_env:
            key = os.environ.get(str(key_env))
            if key:
                headers["Authorization"] = f"Bearer {key}"
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(backend["url"] + path, data=data, headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout if timeout is None else timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read(2048).decode("utf-8", "replace")
            except OSError:
                detail = ""
            # Don't echo JSON request bodies or arbitrarily long backend errors.
            detail = " ".join(detail.split())[:500]
            raise BackendError(f"{backend['id']} returned HTTP {exc.code}: {detail or exc.reason}",
                               retryable=exc.code in {404, 408, 413, 429, 500, 502, 503, 504} or "memory" in detail.lower()) from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise BackendError(f"{backend['id']} at {backend['url']} failed: {exc}") from exc

    def _model_spec(self, model: ModelInfo | str, backend: str | None = None) -> dict[str, Any]:
        if isinstance(model, ModelInfo):
            name, backend = model.name, model.backend
            names = [name, *model.aliases]
        else:
            name = model
            names = [name]
        definitions = self.config.get("models", {})
        if isinstance(definitions, list):
            definitions = {str(item.get("name", item.get("id", ""))): item for item in definitions if isinstance(item, dict)}
        if not isinstance(definitions, dict):
            return {}
        # Qualified backend/model overrides generic model configuration.
        for candidate in names:
            spec = definitions.get(f"{backend}/{candidate}", definitions.get(candidate))
            if isinstance(spec, dict):
                return spec
        for key, spec in definitions.items():
            if not isinstance(spec, dict) or not isinstance(spec.get("aliases"), list):
                continue
            if "/" in str(key) and str(key).split("/", 1)[0] in self.backends and not str(key).startswith(f"{backend}/"):
                continue
            if set(names).intersection(spec["aliases"]):
                return spec
        return {}

    def _make_model(self, backend: dict, name: str, raw: dict, running: dict | None = None) -> ModelInfo:
        spec = self._model_spec(name, backend["id"])
        details = raw.get("details") if isinstance(raw.get("details"), dict) else {}
        if isinstance(spec.get("capabilities"), (list, tuple, set)):
            capabilities = _normalize_caps(spec["capabilities"])
        else:
            capabilities = _normalize_caps(raw.get("capabilities", [])) or _known_caps(name)
        size = _as_int(raw.get("size"))
        size_mb = _as_int(spec.get("size_mb")) or (math.ceil(size / MIB) if size is not None else None)
        loaded_vram = _as_int((running or {}).get("size_vram"))
        raw_meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        loaded_context = (_as_int((running or {}).get("context_length"))
                          or _as_int(raw_meta.get("n_ctx")))
        # An OpenAI-style local endpoint may serve an already-resident model, but
        # only trust that for memory accounting if config explicitly declares it.
        loaded = running is not None or bool(spec.get("loaded", backend.get("loaded", False)))
        if loaded_vram is None and loaded:
            loaded_vram_mb = _as_int(spec.get("loaded_vram_mb")) or _as_int(backend.get("loaded_vram_mb"))
        else:
            loaded_vram_mb = math.ceil(loaded_vram / MIB) if loaded_vram is not None else None
        return ModelInfo(name=name, backend=backend["id"], capabilities=capabilities, size_mb=size_mb,
                         quantization=str(details.get("quantization_level") or spec.get("quantization") or "") or None,
                         parameter_size=str(details.get("parameter_size") or "") or None,
                         max_context=_as_int(spec.get("max_context")) or _as_int(raw.get("context_length")) or _as_int(backend.get("max_context")),
                         loaded=loaded, loaded_vram_mb=loaded_vram_mb,
                         loaded_context=loaded_context or _as_int(spec.get("loaded_context")) or _as_int(backend.get("loaded_context")),
                         aliases=[x for x in spec.get("aliases", []) if isinstance(x, str)])

    def _lmstudio_models(self, backend: dict, records: list[dict]) -> list[ModelInfo]:
        """Enrich OpenAI-visible LM Studio IDs from its native model inventory."""
        try:
            native = self._request(backend, "/api/v1/models", timeout=self.discovery_timeout).get("models", [])
        except (BackendError, AttributeError, TypeError):
            # Older LM Studio versions may only support the v0 inventory.
            try:
                old = self._request(backend, "/api/v0/models", timeout=self.discovery_timeout).get("data", [])
                native = [{"key": item.get("id"), "type": item.get("type"),
                           "max_context_length": item.get("max_context_length"),
                           "quantization": {"name": item.get("quantization")},
                           "loaded_instances": [{"id": item.get("id"), "config": {"context_length": item.get("context_length")}}] if item.get("state") == "loaded" else []}
                          for item in old if isinstance(item, dict)]
            except (BackendError, AttributeError, TypeError):
                native = []
        models: list[ModelInfo] = []
        for raw in records:
            if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
                continue
            name = raw["id"]
            model = self._make_model(backend, name, raw)
            record = next((item for item in native if isinstance(item, dict) and
                           (item.get("key") == name or any(isinstance(i, dict) and i.get("id") == name for i in item.get("loaded_instances", [])))), None)
            if record is not None:
                instances = [i for i in record.get("loaded_instances", []) if isinstance(i, dict)]
                matched = next((i for i in instances if i.get("id") == name), None)
                if matched is None and len(instances) == 1:
                    matched = instances[0]
                aliases = [record.get("key"), record.get("display_name"), *(i.get("id") for i in instances)]
                model.aliases = sorted(set(model.aliases + [x for x in aliases if isinstance(x, str) and x != model.name]))
                model.loaded = matched is not None
                config = matched.get("config", {}) if matched else {}
                if matched and isinstance(config, dict):
                    model.loaded_context = _as_int(config.get("context_length")) or model.loaded_context
                if not model.loaded:
                    model.loaded_context = None
                    model.loaded_vram_mb = None
                bytes_on_disk = _as_int(record.get("size_bytes"))
                if bytes_on_disk is not None:
                    model.size_mb = math.ceil(bytes_on_disk / MIB)
                model.max_context = _as_int(record.get("max_context_length")) or model.max_context
                quant = record.get("quantization")
                if isinstance(quant, dict) and quant.get("name"):
                    model.quantization = str(quant["name"])
                if record.get("params_string"):
                    model.parameter_size = str(record["params_string"])
                caps = record.get("capabilities")
                if isinstance(caps, dict):
                    # Native metadata is authoritative for supported modalities.
                    for key, cap in (("vision", "vision"), ("trained_for_tool_use", "tools")):
                        if key in caps:
                            if caps[key] and cap not in model.capabilities:
                                model.capabilities.append(cap)
                            elif not caps[key] and cap in model.capabilities:
                                model.capabilities.remove(cap)
                if record.get("type") in {"embedding", "embeddings"}:
                    model.capabilities = ["embedding"]
            models.append(model)
        return models

    def refresh(self) -> dict[str, Any]:
        self.hardware = probe_hardware()
        self.models = []
        self.errors = {}
        for identifier, backend in self.backends.items():
            try:
                if backend["type"] == "ollama":
                    records = self._request(backend, "/api/tags", timeout=self.discovery_timeout).get("models", [])
                    try:
                        processes = self._request(backend, "/api/ps", timeout=self.discovery_timeout).get("models", [])
                    except BackendError:
                        processes = []
                    running = {x.get("name", x.get("model")): x for x in processes if isinstance(x, dict)}
                    for raw in records:
                        if not isinstance(raw, dict):
                            continue
                        name = raw.get("name", raw.get("model"))
                        if not isinstance(name, str):
                            continue
                        if _cloud_model(name, raw):
                            continue
                        model = self._make_model(backend, name, raw, running.get(name))
                        # /api/show supplies first-party capabilities and context for Ollama models.
                        try:
                            shown = self._request(backend, "/api/show", {"model": name}, timeout=self.discovery_timeout)
                            if isinstance(shown, dict) and _cloud_model(name, shown):
                                continue
                            if isinstance(shown.get("capabilities"), list):
                                verified = _normalize_caps(shown["capabilities"])
                                # Coding is task-specific (not an Ollama API capability).
                                model.capabilities = sorted(set(verified + [cap for cap in model.capabilities if cap == "coding"]))
                            if model.max_context is None:
                                info = shown.get("model_info", {})
                                if isinstance(info, dict):
                                    contexts = [_as_int(value) for key, value in info.items() if key.endswith(".context_length")]
                                    model.max_context = next((value for value in contexts if value is not None), None)
                        except BackendError:
                            pass
                        self.models.append(model)
                else:
                    records = self._request(backend, "/v1/models", timeout=self.discovery_timeout).get("data", [])
                    if backend.get("provider") in {"lmstudio", "lm-studio"}:
                        self.models.extend(self._lmstudio_models(backend, records))
                    else:
                        for raw in records:
                            if isinstance(raw, dict) and isinstance(raw.get("id"), str):
                                self.models.append(self._make_model(backend, raw["id"], raw))
            except (BackendError, AttributeError, TypeError) as exc:
                self.errors[identifier] = str(exc)
        self._refreshed = True
        return self.status()

    def status(self) -> dict[str, Any]:
        return {"hardware": asdict(self.hardware), "models": [asdict(x) for x in self.models],
                "backends": {key: {"type": spec["type"], "url": spec["url"]} for key, spec in self.backends.items()},
                "errors": dict(self.errors)}

    @staticmethod
    def _match(model: ModelInfo, selector: str) -> bool:
        if selector in {model.name, model.id, *model.aliases, *(f"{model.backend}/{alias}" for alias in model.aliases)}:
            return True
        # A bare Ollama name may select its :latest tag, never arbitrary quantizations.
        return model.name.endswith(":latest") and selector in {model.name[:-7], f"{model.backend}/{model.name[:-7]}"}

    def _fit(self, model: ModelInfo, requested_context: int | None, force: bool) -> tuple[Route | None, str]:
        spec = self._model_spec(model)
        backend = self.backends[model.backend]
        baseline = _as_int(spec.get("baseline_context")) or DEFAULT_CONTEXT
        desired = requested_context if requested_context is not None else (_as_int(spec.get("default_context")) or _as_int(self.config.get("default_context")) or DEFAULT_CONTEXT)
        cap = model.max_context or _as_int(spec.get("max_context")) or _as_int(backend.get("max_context")) or 32768
        if not 256 <= desired <= 1048576 or cap < 256:
            return None, "context must be between 256 and 1,048,576 tokens"
        desired = min(desired, cap)
        # An OpenAI-compatible server allocates context at startup. Do not claim
        # to change server context via a non-standard request field.
        if backend["type"] == "openai" and model.loaded_context:
            desired = min(desired, model.loaded_context)
        if backend.get("provider") in {"lmstudio", "lm-studio"} and not model.loaded and not force and not backend.get("allow_jit", False):
            return None, "LM Studio model not confirmed loaded; load it with a chosen context first (or configure allow_jit)"
        threshold = _as_int(spec.get("min_free_vram_mb")) or _as_int(spec.get("vram_mb"))
        old = self.config.get("min_free_vram_mb", {})
        if threshold is None and isinstance(old, dict):
            threshold = _as_int(old.get(model.id, old.get(model.name)))
        if threshold is None and model.size_mb is not None:
            # File sizes do not equal live allocation. Reserve a runtime cushion.
            threshold = math.ceil(model.size_mb * 1.06) + 768
        cost_per_1k = _as_int(spec.get("context_mb_per_1k")) or 96
        free = self.hardware.free_vram_mb
        effective = free
        if not force and self.hardware.gpu_temperature_c is not None and self.hardware.gpu_temperature_c >= 85:
            return None, "GPU temperature is at or above 85 C; let it cool before starting another request"
        # The isolated Ollama server is configured for one loaded model. Its own
        # scheduler can replace the resident model, so credit only its reported
        # allocations, never unknown processes or another backend's VRAM.
        if effective is not None:
            if model.loaded and model.loaded_vram_mb:
                effective += model.loaded_vram_mb
            elif backend.get("replace_resident") and backend["type"] == "ollama":
                effective += sum(m.loaded_vram_mb or 0 for m in self.models if m.backend == model.backend and m.loaded)
            if self.hardware.total_vram_mb:
                effective = min(effective, self.hardware.total_vram_mb)
        # A running endpoint with known loaded context has already demonstrated fit.
        if model.loaded and model.loaded_context and desired <= model.loaded_context:
            threshold = model.loaded_vram_mb or threshold
            return Route(model.name, model.backend, desired, threshold, effective,
                         f"already loaded at {model.loaded_context} tokens; reusing model", True), ""
        ram_required = _as_int(spec.get("min_free_ram_mb"))
        if not force and ram_required is not None and (self.hardware.available_ram_mb is None or self.hardware.available_ram_mb < ram_required):
            return None, f"needs {ram_required} MiB free host RAM"
        if threshold is None and not force:
            return None, "no credible VRAM estimate; set model min_free_vram_mb or use explicit --force"
        if effective is None and not force:
            return None, "live GPU memory unknown; refresh or use explicit --force"
        def estimate(ctx: int) -> int | None:
            if threshold is None:
                return None
            # Do not subtract from baseline threshold for a smaller requested context.
            return threshold + math.ceil(max(0, ctx - baseline) / 1024 * cost_per_1k)
        chosen = desired
        required = estimate(chosen)
        if (not force and effective is not None and required is not None and required > effective
                and requested_context is None and desired > baseline):
            affordable = baseline + max(0, (effective - threshold) * 1024 // cost_per_1k)
            chosen = max(256, min(desired, affordable // 512 * 512))
            required = estimate(chosen)
        if not force and effective is not None and required is not None and required > effective:
            return None, f"estimated {required} MiB VRAM, {effective} MiB available"
        reason = (f"{required if required is not None else 'unknown'} MiB estimated; "
                  f"{effective if effective is not None else 'unknown'} MiB available; context {chosen}")
        if chosen < desired:
            reason += "; context reduced to fit"
        if force:
            reason += "; memory guard overridden"
        if model.loaded:
            reason += "; already loaded"
        return Route(model.name, model.backend, chosen, required, effective, reason, model.loaded), ""

    def route(self, task: str = "auto", prompt: str = "", image: Any = None, tools: bool = False,
              context: int | None = None, force: bool = False, model: str | None = None) -> list[Route]:
        if not self._refreshed:
            self.refresh()
        else:
            self.hardware = probe_hardware()
        task = classify_task(prompt, image=image, tools=tools) if task == "auto" else task.lower()
        route_config = self.config.get("routes", {})
        if not isinstance(route_config, dict):
            route_config = {}
        selectors = ([model] if model else route_config.get(task))
        if selectors is None and task == "agent":
            selectors = route_config.get("coding") or route_config.get("reasoning")
        if selectors is None:
            selectors = self.config.get("default", [])
        if isinstance(selectors, str):
            selectors = [selectors]
        if not isinstance(selectors, list):
            selectors = []
        # Explicit route order determines the quality/speed preference. Within an
        # equal preference, a loaded model is first to avoid needless reloads.
        candidates: list[ModelInfo] = []
        for selector in selectors:
            if isinstance(selector, dict):
                selector = selector.get("id", selector.get("model", ""))
            if isinstance(selector, str):
                candidates.extend(sorted((item for item in self.models if self._match(item, selector) and item not in candidates),
                                         key=lambda x: not x.loaded))
        if not selectors and not model:
            candidates = sorted(self.models, key=lambda x: (not x.loaded, x.size_mb or 0 if task == "fast" else -(x.size_mb or 0)))
        required = {"chat"}
        if image or task == "vision":
            required.add("vision")
        if tools or task == "agent":
            required.add("tools")
        routes: list[Route] = []
        rejected: list[str] = []
        for item in candidates:
            missing = required.difference(item.capabilities)
            if missing:
                rejected.append(f"{item.id}: missing {', '.join(sorted(missing))}")
                continue
            route, rejection = self._fit(item, context, force)
            if route:
                routes.append(route)
            else:
                rejected.append(f"{item.id}: {rejection}")
        if not routes:
            found = ", ".join(x.id for x in self.models) or "none"
            issues = "; ".join(rejected) or "no installed model matched the configured route"
            errors = f" Backend status: {self.errors}" if self.errors else ""
            raise RoutingError(f"No usable model for {task!r}: {issues}. Detected models: {found}.{errors}")
        return routes

    @staticmethod
    def _image_data(path: str | os.PathLike[str]) -> tuple[str, str]:
        file = Path(path)
        if not file.is_file():
            raise BackendError(f"Image file not found: {file}", retryable=False)
        if file.stat().st_size > MAX_IMAGE_BYTES:
            raise BackendError("Image exceeds 20 MiB; resize it before inference", retryable=False)
        mime = mimetypes.guess_type(file.name)[0]
        if mime not in {"image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"}:
            raise BackendError("Unsupported image type; use PNG, JPEG, WEBP, GIF or BMP", retryable=False)
        return mime, base64.b64encode(file.read_bytes()).decode("ascii")

    @staticmethod
    def _messages(messages: list[dict], kind: str, image: str | os.PathLike[str] | None) -> list[dict]:
        result: list[dict] = []
        pending: list[tuple[str, str]] = []
        for original in messages:
            role = original.get("role")
            if role not in {"system", "user", "assistant", "tool"}:
                raise BackendError(f"Unsupported message role {role!r}", retryable=False)
            content = original.get("content")
            msg = {"role": role, "content": "" if content is None else content}
            if role == "assistant":
                calls = []
                for index, call in enumerate(original.get("tool_calls", []) or []):
                    fn = call.get("function", {})
                    call_id = str(call.get("id") or f"call_{len(result)}_{index}")
                    function_name = str(fn.get("name", ""))
                    arguments = fn.get("arguments", {})
                    pending.append((call_id, function_name))
                    if kind == "openai":
                        if not isinstance(arguments, str):
                            arguments = json.dumps(arguments, ensure_ascii=False)
                        calls.append({"id": call_id, "type": "function", "function": {"name": function_name, "arguments": arguments}})
                    else:
                        if isinstance(arguments, str):
                            try:
                                arguments = json.loads(arguments)
                            except json.JSONDecodeError as exc:
                                raise BackendError("Cannot replay malformed Ollama tool-call arguments", retryable=False) from exc
                        calls.append({"function": {"name": function_name, "arguments": arguments}})
                if calls:
                    msg["tool_calls"] = calls
                if kind == "ollama" and isinstance(original.get("thinking"), str):
                    msg["thinking"] = original["thinking"]
                if kind == "openai" and isinstance(original.get("reasoning_content"), str):
                    msg["reasoning_content"] = original["reasoning_content"]
            if role == "tool":
                target = original.get("tool_call_id")
                name = original.get("tool_name", original.get("name"))
                matched = next(((cid, cname) for cid, cname in pending if (target and cid == target) or (not target and name and cname == name)), None)
                if matched is None and pending:
                    matched = pending[0]
                if matched:
                    pending.remove(matched)
                    target = target or matched[0]
                    name = name or matched[1]
                if kind == "openai":
                    if not target:
                        raise BackendError("OpenAI tool result is missing tool_call_id", retryable=False)
                    msg["tool_call_id"] = target
                elif name:
                    msg["tool_name"] = name
            if kind == "ollama" and role == "user" and original.get("images"):
                msg["images"] = original["images"]
            result.append(msg)
        if image:
            user_message = next((msg for msg in reversed(result) if msg["role"] == "user"), None)
            if user_message is None:
                raise BackendError("An attached image requires a user message", retryable=False)
            mime, encoded = Runtime._image_data(image)
            if kind == "openai":
                if isinstance(user_message["content"], str):
                    user_message["content"] = [{"type": "text", "text": user_message["content"]}]
                user_message["content"] = list(user_message["content"]) + [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}]
            else:
                user_message["images"] = list(user_message.get("images", [])) + [encoded]
        return result

    @staticmethod
    def _normal_message(raw: dict) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": raw.get("content") or ""}
        if isinstance(raw.get("thinking"), str):
            message["thinking"] = raw["thinking"]
        if isinstance(raw.get("reasoning_content"), str):
            message["reasoning_content"] = raw["reasoning_content"]
        calls = []
        for index, raw_call in enumerate(raw.get("tool_calls", []) or []):
            fn = raw_call.get("function", {})
            args = fn.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    pass  # Caller must reject malformed arguments; don't silently execute.
            calls.append({"id": str(raw_call.get("id") or f"call_{time.monotonic_ns()}_{index}"), "type": "function",
                          "function": {"name": fn.get("name", ""), "arguments": args}})
        message["tool_calls"] = calls
        return message

    def chat(self, route: Route, messages: list[dict], *, tools: list[dict] | None = None,
             temperature: float = 0.2, max_tokens: int | None = None,
             image: str | os.PathLike[str] | None = None, think: bool | str | None = None,
             keep_alive: str = "5m") -> ChatResult:
        if route.backend not in self.backends:
            raise BackendError(f"Unknown backend: {route.backend}", retryable=False)
        if max_tokens is not None and max_tokens <= 0:
            raise BackendError("max_tokens must be positive", retryable=False)
        backend = self.backends[route.backend]
        kind = backend["type"]
        wire = self._messages(messages, kind, image)
        payload: dict[str, Any] = {"model": route.model, "messages": wire, "stream": False}
        if tools:
            payload["tools"] = tools
        if kind == "ollama":
            options: dict[str, Any] = {"num_ctx": route.context, "temperature": temperature}
            if max_tokens is not None:
                options["num_predict"] = min(max_tokens, route.context)
            payload.update(options=options, keep_alive=keep_alive)
            info = next((model for model in self.models if model.id == route.id), None)
            if think is not None and (info is None or "reasoning" in info.capabilities):
                payload["think"] = think
            path = "/api/chat"
        else:
            payload["temperature"] = temperature
            if max_tokens is not None:
                payload["max_tokens"] = min(max_tokens, route.context)
            # OpenAI-like servers diverge in support for thinking flags. Use
            # only a configured field name, instead of sending arbitrary options.
            think_field = backend.get("think_field")
            if think is not None and isinstance(think_field, str) and think_field:
                payload[think_field] = think
            path = "/v1/chat/completions"
        started = time.perf_counter()
        response = self._request(backend, path, payload)
        wall = time.perf_counter() - started
        if not isinstance(response, dict):
            raise BackendError("Unexpected non-object response from inference backend")
        if response.get("error"):
            raise BackendError(f"{backend['id']} inference failed: {str(response['error'])[:500]}")
        if kind == "ollama":
            raw = response.get("message")
            prompt_tokens = _as_int(response.get("prompt_eval_count"))
            completion = _as_int(response.get("eval_count"))
            generation = (_as_int(response.get("eval_duration")) or 0) / 1e9
            load = (_as_int(response.get("load_duration")) or 0) / 1e9
            prefill = (_as_int(response.get("prompt_eval_duration")) or 0) / 1e9
            finish = response.get("done_reason")
            rate = completion / generation if completion is not None and generation > 0 else None
            rate_kind = "decode" if rate is not None else None
        else:
            choices = response.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise BackendError("OpenAI-compatible backend returned no completion choices")
            raw, finish = choices[0].get("message"), choices[0].get("finish_reason")
            usage = response.get("usage", {}) or {}
            prompt_tokens = _as_int(usage.get("prompt_tokens"))
            completion = _as_int(usage.get("completion_tokens"))
            timings = response.get("timings", {}) or {}
            generation = float(timings["predicted_ms"]) / 1000 if isinstance(timings.get("predicted_ms"), (float, int)) else None
            prefill = float(timings["prompt_ms"]) / 1000 if isinstance(timings.get("prompt_ms"), (float, int)) else None
            load = None
            rate = completion / generation if completion is not None and generation is not None and generation > 0 else None
            rate_kind = "decode" if rate is not None else None
        if not isinstance(raw, dict):
            raise BackendError("Inference backend returned no assistant message")
        stats = {"wall_seconds": wall, "prompt_tokens": prompt_tokens, "completion_tokens": completion,
                 "tokens_per_second": rate, "tokens_per_second_kind": rate_kind, "load_seconds": load,
                 "prefill_seconds": prefill, "generation_seconds": generation,
                 "end_to_end_tokens_per_second": completion / wall if completion is not None and wall > 0 else None,
                 "think_requested": think, "think_option_sent": "think" in payload or (isinstance(backend.get("think_field"), str) and backend["think_field"] in payload)}
        return ChatResult(self._normal_message(raw), stats, route, str(finish) if finish is not None else None)

    def complete(self, routes: Iterable[Route], messages: list[dict], **kwargs: Any) -> ChatResult:
        """Try route candidates. This does not execute tools or retry tool side effects."""
        failures = []
        for candidate in routes:
            try:
                result = self.chat(candidate, messages, **kwargs)
                if failures:
                    result.stats["fallback_errors"] = list(failures)
                return result
            except BackendError as exc:
                if not exc.retryable:
                    raise
                failures.append(f"{candidate.id}: {exc}")
        raise BackendError("All candidate models failed: " + ("; ".join(failures) or "no candidates"))
