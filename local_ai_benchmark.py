"""A small, reproducible local-agent benchmark; no model code or tool is executed.

Run explicitly with `python local_ai_benchmark.py`. This is a smoke benchmark
for routing, not a substitute for a larger independent model evaluation.
"""
from __future__ import annotations

import argparse
import dataclasses
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any


ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "outputs" / "benchmark.json"
SYSTEM = (
    "You are completing a small deterministic benchmark. Follow the user's exact output "
    "format. Do not add a preface, markdown, commentary, or code fences. "
    "When a tool is required, call it using the supplied schema."
)
CASES = (
    {
        "id": "arithmetic_json",
        "category": "reasoning",
        "prompt": "Compute 17 * 23 + 41. Return only a JSON object with the integer key value called result, and no other keys.",
        "expected": {"result": 432},
    },
    {
        "id": "structured_extraction",
        "category": "fast",
        "prompt": (
            "From this note: 'Order TX-149: 3 units at $12.40 each, no tax. "
            "Customer did not request rush shipping.' Return only a JSON object with exactly "
            "order_id (string), quantity (integer), total_cents (integer), and rush (boolean)."
        ),
        "expected": {"order_id": "TX-149", "quantity": 3, "total_cents": 3720, "rush": False},
    },
    {
        "id": "dependency_plan",
        "category": "reasoning",
        "prompt": (
            "Four jobs must each run once. C cannot start before A finishes. D cannot start "
            "before C finishes. B cannot start before D finishes. Give the only valid order, "
            "as a JSON object with exactly one key order containing an array of job letters."
        ),
        "expected": {"order": ["A", "C", "D", "B"]},
    },
    {
        "id": "python_trace",
        "category": "coding",
        "prompt": (
            "Do not run any code. Trace the following Python function and return only a JSON "
            "object with the key result, containing the actual function result.\n\n"
            "def f(xs):\n"
            "    out = []\n"
            "    for x in xs:\n"
            "        if x % 2 == 0:\n"
            "            out.append(x // 2)\n"
            "        elif out:\n"
            "            out[-1] += x\n"
            "    return out\n\n"
            "f([1, 8, 3, 2, 5, 6])"
        ),
        "expected": {"result": [7, 6, 3]},
    },
    {
        "id": "python_bug_diagnosis",
        "category": "coding",
        "prompt": (
            "The intended function should return True only if all nonempty list elements are positive. "
            "Read this code without executing it:\n\n"
            "def check(values):\n"
            "    for value in values:\n"
            "        if value <= 0:\n"
            "            return False\n"
            "        return True\n\n"
            "For check([2, -1]) return only a JSON object with exactly three boolean keys: "
            "actual, intended, and bug. Use bug=true if the implementation differs from the intended result."
        ),
        "expected": {"actual": True, "intended": False, "bug": True},
    },
)

# This schema is only simulated. No external service, command, or workspace tool is called.
BENCH_TOOL = {
    "type": "function",
    "function": {
        "name": "lookup_inventory",
        "description": "Look up the availability of one item in a specified warehouse.",
        "parameters": {
            "type": "object",
            "properties": {
                "item": {"type": "string", "description": "Exact item code"},
                "warehouse": {"type": "string", "description": "Warehouse code"},
            },
            "required": ["item", "warehouse"],
            "additionalProperties": False,
        },
    },
}
TOOL_PROMPT = (
    "Use lookup_inventory exactly once with item code CHARGER-65W and warehouse code YYZ. "
    "Do not guess the stock. After receiving its response, return only a JSON object with "
    "exactly the keys available (integer) and aisle (string)."
)
TOOL_ARGS = {"item": "CHARGER-65W", "warehouse": "YYZ"}
TOOL_RESULT = {"available": 7, "aisle": "B2"}


def _same_json(actual: Any, expected: Any) -> bool:
    """Compare exact JSON types too; Python otherwise accepts True == 1."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(_same_json(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(_same_json(a, e) for a, e in zip(actual, expected))
    return actual == expected


def _check_json(content: Any, expected: Any) -> tuple[bool, str]:
    if not isinstance(content, str):
        return False, "No text response"
    try:
        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError(f"Duplicate JSON key: {key}")
                obj[key] = value
            return obj

        parsed = json.loads(content.strip(), object_pairs_hook=unique)
    except (json.JSONDecodeError, ValueError):
        return False, "Response was not exactly one JSON value with unique keys"
    if not _same_json(parsed, expected):
        return False, "JSON differs from the expected value or types"
    return True, "Exact JSON match"


def _check_tool(message: dict) -> tuple[bool, str, dict | None]:
    calls = message.get("tool_calls") or []
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        return False, "Expected exactly one tool call", None
    call = calls[0]
    function = call.get("function")
    if not isinstance(function, dict) or function.get("name") != "lookup_inventory":
        return False, "Wrong tool name", call
    args = function.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return False, "Invalid tool arguments JSON", call
    if not _same_json(args, TOOL_ARGS):
        return False, "Wrong tool arguments", call
    return True, "Exact tool name and arguments match", call


def _gpu_used_mb() -> int | None:
    """Read current GPU 0 memory use; includes desktop and other processes."""
    try:
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        raw = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True, timeout=3, **options,
        ).stdout
        return int(raw.splitlines()[0].strip())
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


class _MemorySampler:
    """Estimate observed GPU usage around requests; this is not model-only peak VRAM."""
    def __init__(self) -> None:
        self.samples: list[int] = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._poll, daemon=True)

    def _sample(self) -> None:
        value = _gpu_used_mb()
        if value is not None:
            self.samples.append(value)

    def _poll(self) -> None:
        while not self.stop.wait(1.0):
            self._sample()

    def __enter__(self) -> _MemorySampler:
        self._sample()
        self.thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.stop.set()
        self.thread.join(timeout=4)
        self._sample()

    def data(self) -> dict:
        return {
            "samples": len(self.samples),
            "initial_mb": self.samples[0] if self.samples else None,
            "final_mb": self.samples[-1] if self.samples else None,
            "observed_peak_mb": max(self.samples) if self.samples else None,
            "scope": "All GPU 0 allocations sampled about once per second; not model-only or exact peak",
        }


def _safe_stats(result: Any) -> dict:
    stats = getattr(result, "stats", {})
    if not isinstance(stats, dict):
        return {}
    clean = {str(k): v for k, v in stats.items() if
             (isinstance(v, (str, bool, int)) or v is None or
              (isinstance(v, float) and math.isfinite(v)))}
    tokens, seconds = clean.get("prompt_tokens"), clean.get("prefill_seconds")
    if (isinstance(tokens, (int, float)) and not isinstance(tokens, bool)
            and isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0):
        clean.setdefault("prompt_tokens_per_second", tokens / seconds)
    return clean


def _run_request(rt: Any, route: Any, messages: list[dict], *, tools: list[dict] | None,
                 max_tokens: int, thinking: bool) -> tuple[Any, dict]:
    with _MemorySampler() as memory:
        start = time.perf_counter()
        result = rt.chat(route, messages, tools=tools, max_tokens=max_tokens,
                         temperature=0.0, think=thinking)
        elapsed = time.perf_counter() - start
    return result, {"wall_seconds": elapsed, "server": _safe_stats(result), "gpu_memory": memory.data()}


def _model_id(model: Any) -> str:
    return f"{model.backend}/{model.name}"


def _as_dict(value: Any) -> dict:
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    if isinstance(value, dict):
        return value
    return {"value": str(value)}


def _pick_route(rt: Any, model: str, category: str, prompt: str, context: int,
                force: bool, tools: bool = False) -> Any:
    routes = rt.route(task=category, prompt=prompt, tools=tools, context=context,
                      force=force, model=model)
    if not routes:
        raise RuntimeError("No eligible route for the selected model and context")
    route = routes[0]
    # Never benchmark a silent fallback: results must identify the model actually requested.
    if model not in {route.model, f"{route.backend}/{route.model}"}:
        raise RuntimeError(f"Runtime routed to another model ({route.backend}/{route.model}); declined benchmark")
    return route


def _case_result(rt: Any, model: str, case: dict, context: int, max_tokens: int,
                 thinking: bool, force: bool) -> dict:
    row = {"id": case["id"], "category": case["category"], "passed": False, "requests": []}
    try:
        rt.refresh()
        route = _pick_route(rt, model, case["category"], case["prompt"], context, force)
        row["route"] = _as_dict(route)
        result, request = _run_request(rt, route, [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": case["prompt"]},
        ], tools=None, max_tokens=max_tokens, thinking=thinking)
        row["requests"].append(request)
        content = result.message.get("content")
        row["response"] = content[:1000] if isinstance(content, str) else None
        row["passed"], row["detail"] = _check_json(content, case["expected"])
        if result.message.get("tool_calls"):
            row["passed"], row["detail"] = False, "Model attempted an unexpected tool call"
        row["status"] = "complete"
    except Exception as exc:  # The per-case report keeps working after a runtime failure.
        row.update(status="error", detail=str(exc))
    return row


def _tool_case(rt: Any, model: str, context: int, max_tokens: int,
               thinking: bool, force: bool) -> list[dict]:
    call_row = {"id": "tool_call", "category": "tools", "passed": False, "requests": []}
    result_row = {"id": "tool_result", "category": "tools", "passed": False, "requests": []}
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": TOOL_PROMPT}]
    try:
        rt.refresh()
        route = _pick_route(rt, model, "reasoning", TOOL_PROMPT, context, force, tools=True)
        call_row["route"] = _as_dict(route)
        first, request = _run_request(rt, route, messages, tools=[BENCH_TOOL],
                                      max_tokens=max_tokens, thinking=thinking)
        call_row["requests"].append(request)
        passed, detail, call = _check_tool(first.message)
        call_row.update(status="complete", passed=passed, detail=detail)
        if not passed or call is None:
            result_row.update(status="skipped", detail="Correct tool call was not produced")
            return [call_row, result_row]
        # Simulate the response in memory. The declared function does not exist and is never run.
        messages = messages + [first.message, {
            "role": "tool", "tool_call_id": call.get("id", "benchmark-call"),
            "tool_name": "lookup_inventory", "content": json.dumps(TOOL_RESULT),
        }]
        result_row["route"] = _as_dict(route)
        second, request = _run_request(rt, route, messages, tools=[BENCH_TOOL],
                                       max_tokens=max_tokens, thinking=thinking)
        result_row["requests"].append(request)
        content = second.message.get("content")
        result_row["response"] = content[:1000] if isinstance(content, str) else None
        passed, detail = _check_json(content, TOOL_RESULT)
        if second.message.get("tool_calls"):
            passed, detail = False, "Unexpected extra tool call instead of consuming the result"
        result_row.update(status="complete", passed=passed, detail=detail)
    except Exception as exc:
        if call_row.get("status") == "complete":
            result_row.update(status="error", detail=str(exc))
        else:
            call_row.update(status="error", detail=str(exc))
            result_row.update(status="skipped", detail="Tool call did not complete")
    return [call_row, result_row]


def _numbers(rows: list[dict], *keys: str) -> list[float]:
    values = []
    for row in rows:
        value: Any = row
        for key in keys:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            values.append(float(value))
    return values


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 3) if values else None


def _summary(cases: list[dict]) -> dict:
    # Only evaluate one request per step; a skipped or failed case still counts in the slate.
    requests = [request for case in cases for request in case.get("requests", [])]
    by_category = {}
    for case in cases:
        bucket = by_category.setdefault(case["category"], {"passed": 0, "total": 0})
        bucket["total"] += 1
        bucket["passed"] += int(case["passed"])
    passing = sum(int(case["passed"]) for case in cases)
    peaks = _numbers(requests, "gpu_memory", "observed_peak_mb")
    return {
        "passed": passing,
        "total": len(cases),
        "quality_rate": round(passing / len(cases), 4) if cases else None,
        "category_scores": by_category,
        "completed_requests": len(requests),
        "median_wall_seconds": _median(_numbers(requests, "wall_seconds")),
        "median_generation_tokens_per_second": _median(_numbers(requests, "server", "tokens_per_second")),
        "median_prompt_tokens_per_second": _median(_numbers(requests, "server", "prompt_tokens_per_second")),
        "max_observed_gpu_used_mb": int(max(peaks)) if peaks else None,
    }


def run_benchmark(runtime: Any, models: list[str] | None = None, *, context: int = 4096,
                  max_tokens: int = 320, thinking: bool = False, force: bool = False,
                  max_models: int = 4, verbose: bool = True) -> dict:
    """Benchmark installed candidates sequentially, pinning each request to its candidate.

    The caller supplies a Runtime. This function performs real local inference. It does not
    install models, use external services, execute model-provided code, or call real tools.
    """
    report: dict[str, Any] = {
        "schema_version": 1,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "config": {"context": context, "max_tokens": max_tokens, "thinking": thinking,
                   "temperature": 0.0, "force": force, "max_models": max_models},
        "note": "Small exact-answer smoke suite. Results do not establish broad model quality. Model load/cache state can affect wall time. GPU memory is sampled system-wide.",
        "models": [],
    }
    try:
        runtime.refresh()
        report["initial_runtime"] = runtime.status()
        available = list(runtime.models)
    except Exception as exc:
        report.update(status="error", error=str(exc))
        return report
    # Use the runtime's installed inventory order if the caller did not specify a shortlist;
    # report entries beyond the configured cap for transparency.
    candidates = list(dict.fromkeys(models or [_model_id(m) for m in available]))
    if not candidates:
        report.update(status="no_models", error="No installed local models are visible. Start a local backend and install a model first.")
        return report
    report["candidates_omitted"] = candidates[max_models:]
    for candidate in candidates[:max_models]:
        if verbose:
            print(f"Benchmarking {candidate} ({context} context tokens; one request at a time)", file=sys.stderr, flush=True)
        model_row: dict[str, Any] = {"model": candidate, "cases": []}
        try:
            runtime.refresh()
            # The normal route gate checks VRAM and availability. Before any inference, skip
            # the candidate if it cannot serve a small fast request at the selected context.
            probe = _pick_route(runtime, candidate, "fast", CASES[0]["prompt"], context, force)
            model_row["initial_route"] = _as_dict(probe)
        except Exception as exc:
            model_row.update(status="skipped", error=str(exc), summary=_summary([]))
            report["models"].append(model_row)
            continue
        for case in CASES:
            row = _case_result(runtime, candidate, case, context, max_tokens, thinking, force)
            model_row["cases"].append(row)
            if verbose:
                print(f"  {case['id']}: {'PASS' if row['passed'] else 'FAIL'} ({row.get('detail')})", file=sys.stderr, flush=True)
        for row in _tool_case(runtime, candidate, context, max_tokens, thinking, force):
            model_row["cases"].append(row)
            if verbose:
                print(f"  {row['id']}: {'PASS' if row['passed'] else 'FAIL'} ({row.get('detail')})", file=sys.stderr, flush=True)
        summary = _summary(model_row["cases"])
        model_row.update(status="complete" if summary["completed_requests"] else "error", summary=summary)
        report["models"].append(model_row)
    completed = [m for m in report["models"] if m["status"] == "complete"]
    # No recommendation from arbitrary quality/speed weighting; quality then wall time is an
    # explicit ordering of this small suite, with a complete table for the caller to choose from.
    if completed:
        ranked = sorted(completed, key=lambda m: (
            -m["summary"]["passed"],
            m["summary"]["median_wall_seconds"] if m["summary"]["median_wall_seconds"] is not None else math.inf,
        ))
        report["ranking_on_smoke_suite"] = [m["model"] for m in ranked]
        report["status"] = "complete" if len(completed) == len(report["models"]) else "partial"
    else:
        report.update(status="no_eligible_models", error="No candidate completed a local inference request. See route and runtime errors.")
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    return report


def save_report(report: dict, destination: str | Path = DEFAULT_OUTPUT) -> Path:
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as file:
            temp_path = Path(file.name)
            json.dump(report, file, indent=2, ensure_ascii=False, default=str, allow_nan=False)
            file.write("\n")
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark actual local models sequentially, without executing model code or real tools.")
    parser.add_argument("--config", type=Path, default=ROOT / "models.json")
    parser.add_argument("--model", action="append", help="Exact model name or backend/model. Repeat to compare.")
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--max-tokens", type=int, default=320)
    parser.add_argument("--max-models", type=int, default=4)
    parser.add_argument("--thinking", action="store_true", help="Enable model reasoning where supported (may use more time/tokens).")
    parser.add_argument("--force", action="store_true", help="Explicitly bypass normal model memory-fit checks; may fail or offload.")
    parser.add_argument("--timeout", type=int, default=120, help="Per-request timeout in seconds")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    if args.context < 512 or args.max_tokens < 32 or args.max_models < 1 or args.timeout < 1:
        parser.error("context must be >= 512; max-tokens >= 32; max-models and timeout must be positive")
    try:
        from local_ai_runtime import Runtime
        rt = Runtime(config_path=args.config, timeout=args.timeout)
        report = run_benchmark(rt, args.model, context=args.context, max_tokens=args.max_tokens,
                               thinking=args.thinking, force=args.force, max_models=args.max_models)
        path = save_report(report, args.output)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(f"Benchmark could not start or write its report: {exc}", file=sys.stderr)
        return 2
    print(f"Benchmark status: {report['status']}")
    for row in report["models"]:
        summary = row["summary"]
        if not summary["total"]:
            print(f"  {row['model']}: {row['status']} ({row.get('error', 'No request completed')})")
            continue
        print(f"  {row['model']}: {summary['passed']}/{summary['total']} checks passed; "
              f"median request {summary['median_wall_seconds']} s; "
              f"median generation {summary['median_generation_tokens_per_second']} tok/s; "
              f"observed system GPU peak {summary['max_observed_gpu_used_mb']} MiB")
    if report.get("error"):
        print(report["error"], file=sys.stderr)
    print(f"JSON report: {path}")
    return 0 if report["status"] in {"complete", "partial"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
