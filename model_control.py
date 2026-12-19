"""Local-only start/stop and residency status for the three G.W.E.N models."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, build_opener, ProxyHandler

import psutil

ROOT = Path(__file__).resolve().parent
ORIGIN = "http://127.0.0.1:3000"
OLLAMA = "http://127.0.0.1:11438"
FABLE = "http://127.0.0.1:8091"
FABLE_FILE = ROOT / "models" / "qwen4-fable" / "Qwen4-35B-A3B-Fable-5-Coding-Distilled-GGUF-IQ2_XXS.gguf"
MODELS = {"9b": "local-qwen3.5-9b:latest", "4b": "qwen3.5:4b", "fable": "qwen4-fable"}
HTTP = build_opener(ProxyHandler({}))


def api(url: str, body: dict | None = None, timeout: int = 4) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    with HTTP.open(Request(url, data=data, headers={"Content-Type": "application/json"}), timeout=timeout) as response:
        return json.load(response)


def fable_process() -> psutil.Process | None:
    for conn in psutil.net_connections(kind="inet"):
        if conn.status != psutil.CONN_LISTEN or not conn.laddr or conn.laddr.port != 8091 or not conn.pid:
            continue
        proc = psutil.Process(conn.pid)
        try:
            argv = proc.cmdline()
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            return None
        if any(str(FABLE_FILE).casefold() == arg.strip('"').casefold() for arg in argv) and "llama-server" in proc.name().casefold():
            return proc
        raise RuntimeError("Port 8091 belongs to another process")
    return None


def status() -> dict:
    try:
        loaded = {m["name"] for m in api(OLLAMA + "/api/ps", timeout=2).get("models", [])}
        installed = {m["name"] for m in api(OLLAMA + "/api/tags", timeout=2).get("models", [])}
        ollama_online = True
    except Exception:
        loaded, installed, ollama_online = set(), set(), False
    result = {}
    for key in ("4b", "9b"):
        name = MODELS[key]
        result[key] = {"name": name, "state": "running" if name in loaded else "idle" if ollama_online and name in installed else "offline"}
    try:
        proc = fable_process()
        healthy = proc is not None and api(FABLE + "/health", timeout=2).get("status") == "ok"
    except Exception:
        healthy = False
    result["fable"] = {"name": MODELS["fable"], "state": "running" if healthy else "offline"}
    return {"models": result, "states": {"running": "loaded and ready", "idle": "installed but unloaded", "offline": "server or model unavailable"}}


def change(key: str, action: str) -> dict:
    if key not in MODELS or action not in {"start", "stop"}:
        raise ValueError("Unknown model or action")
    if key != "fable":
        name = MODELS[key]
        installed = {m["name"] for m in api(OLLAMA + "/api/tags").get("models", [])}
        if name not in installed:
            raise RuntimeError("Model is not installed locally")
        api(OLLAMA + "/api/generate", {"model": name, "keep_alive": "10m" if action == "start" else 0}, timeout=90)
    elif action == "stop":
        proc = fable_process()
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except psutil.TimeoutExpired:
                proc.kill()
    else:
        if not FABLE_FILE.is_file():
            raise RuntimeError("Fable model file is missing")
        if fable_process() is None:
            logs = ROOT / "outputs"
            logs.mkdir(exist_ok=True)
            with (logs / "qwen4-fable.out.log").open("wb") as out, (logs / "qwen4-fable.err.log").open("wb") as err:
                subprocess.Popen(["pwsh.exe", "-NoProfile", "-File", str(ROOT / "start_qwen4_fable.ps1")],
                                 cwd=ROOT, stdout=out, stderr=err,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                if api(FABLE + "/health", timeout=2).get("status") == "ok":
                    break
            except Exception:
                time.sleep(1)
        else:
            raise RuntimeError("Fable did not become ready; check outputs/qwen4-fable.err.log")
    return status()


class Handler(BaseHTTPRequestHandler):
    def respond(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", ORIGIN)
        self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        if self.headers.get("Origin") != ORIGIN:
            self.send_error(403)
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", ORIGIN)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        if self.path not in {"/health", "/models"}:
            self.send_error(404)
        elif self.headers.get("Origin") not in {None, ORIGIN}:
            self.send_error(403)
        else:
            self.respond(200, {"ok": True, "version": 1} if self.path == "/health" else status())

    def do_POST(self) -> None:
        if self.headers.get("Origin") != ORIGIN or self.headers.get("Content-Length") not in {None, "0"}:
            self.send_error(403)
            return
        parts = self.path.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "models":
            self.send_error(404)
            return
        try:
            self.respond(200, change(parts[1], parts[2]))
        except (ValueError, RuntimeError, OSError, psutil.Error) as exc:
            self.respond(400, {"error": str(exc)[:200]})

    def log_message(self, *_: object) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8768), Handler).serve_forever()
