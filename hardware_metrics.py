"""Local-only, read-only hardware telemetry for the Local AI WebUI."""
from __future__ import annotations

import ctypes
import json
import sys
import os
import shutil
import sqlite3
import struct
import subprocess
import threading
import time
import urllib.request
import urllib.error
from math import ceil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

HOST = "127.0.0.1"
PORT = 8766
_ORIGIN = "http://127.0.0.1:3000"
_ALLOWED_ORIGINS = {_ORIGIN, "http://localhost:3000"}
SAMPLE_INTERVAL_SECONDS = 5
HISTORY_RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_HISTORY_POINTS = 1200
DB_PATH = Path(__file__).resolve().parent / "outputs" / "resource_history.sqlite3"
_last_cpu: tuple[int, int, int] | None = None
_last_net: tuple[int, int, float] | None = None
_last_disk_io: tuple[int, int, float] | None = None
_latest: dict[str, Any] | None = None
_latest_lock = threading.Lock()


def _connect_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=5)
    db.execute("""CREATE TABLE IF NOT EXISTS metrics (
        id INTEGER PRIMARY KEY, ts REAL NOT NULL, gpu REAL, temp REAL, vram REAL,
        cpu REAL, ram REAL, disk REAL)""")
    db.execute("CREATE INDEX IF NOT EXISTS metrics_ts ON metrics(ts)")
    db.execute("""CREATE TABLE IF NOT EXISTS inference (
        id INTEGER PRIMARY KEY, ts REAL NOT NULL, decode REAL NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS inference_ts ON inference(ts)")
    return db


def _sample_values(data: dict[str, Any]) -> tuple[Any, ...]:
    gpu, cpu = data.get("gpu") or {}, data.get("cpu") or {}
    memory, disk = data.get("memory") or {}, data.get("disk") or {}
    used, total = gpu.get("vram_used_mib"), gpu.get("vram_total_mib")
    vram = round(used * 100 / total, 1) if isinstance(used, (int, float)) and isinstance(total, (int, float)) and total > 0 else None
    disk_pct = round(disk["used_gib"] * 100 / disk["total_gib"], 1) if disk.get("total_gib") else None
    return (gpu.get("percent"), gpu.get("temp_c"), vram, cpu.get("percent"), memory.get("percent"), disk_pct)


def _save_sample(data: dict[str, Any]) -> None:
    values = _sample_values(data)
    with _connect_db() as db:
        db.execute("INSERT INTO metrics(ts,gpu,temp,vram,cpu,ram,disk) VALUES(?,?,?,?,?,?,?)",
                   (time.time(), *values))
        cutoff = time.time() - HISTORY_RETENTION_SECONDS
        db.execute("DELETE FROM metrics WHERE ts < ?", (cutoff,))
        db.execute("DELETE FROM inference WHERE ts < ?", (cutoff,))


def _save_inference(data: dict[str, Any]) -> bool:
    value = data.get("decode_tps")
    if not isinstance(value, (int, float)) or not 0 < value <= 10000:
        return False
    with _connect_db() as db:
        db.execute("INSERT INTO inference(ts,decode) VALUES(?,?)", (time.time(), float(value)))
        db.execute("DELETE FROM inference WHERE ts < ?", (time.time() - HISTORY_RETENTION_SECONDS,))
    return True


def _range_seconds(value: str) -> int:
    return {"1h":3600, "6h":21600, "24h":86400, "7d":604800}.get(value, 3600)


def _history(range_name: str) -> dict[str, Any]:
    cutoff = time.time() - _range_seconds(range_name)
    try:
        with _connect_db() as db:
            count = db.execute("SELECT COUNT(*) FROM metrics WHERE ts >= ?", (cutoff,)).fetchone()[0]
            stride = max(1, ceil(count / MAX_HISTORY_POINTS))
            rows = db.execute("SELECT ts,gpu,temp,vram,cpu,ram,disk FROM metrics WHERE ts >= ? AND (id % ?) = 0 ORDER BY ts", (cutoff, stride)).fetchall()
            first = db.execute("SELECT ts,gpu,temp,vram,cpu,ram,disk FROM metrics WHERE ts >= ? ORDER BY ts LIMIT 1", (cutoff,)).fetchone()
            last = db.execute("SELECT ts,gpu,temp,vram,cpu,ram,disk FROM metrics WHERE ts >= ? ORDER BY ts DESC LIMIT 1", (cutoff,)).fetchone()
            if first and (not rows or rows[0][0] != first[0]): rows.insert(0, first)
            if last and (not rows or rows[-1][0] != last[0]): rows.append(last)
            inference_count = db.execute("SELECT COUNT(*) FROM inference WHERE ts >= ?", (cutoff,)).fetchone()[0]
            inference_stride = max(1, ceil(inference_count / MAX_HISTORY_POINTS))
            inference = db.execute("SELECT ts,decode FROM inference WHERE ts >= ? AND (id % ?) = 0 ORDER BY ts", (cutoff, inference_stride)).fetchall()
            first_inference = db.execute("SELECT ts,decode FROM inference WHERE ts >= ? ORDER BY ts LIMIT 1", (cutoff,)).fetchone()
            last_inference = db.execute("SELECT ts,decode FROM inference WHERE ts >= ? ORDER BY ts DESC LIMIT 1", (cutoff,)).fetchone()
            if first_inference and (not inference or inference[0][0] != first_inference[0]): inference.insert(0, first_inference)
            if last_inference and (not inference or inference[-1][0] != last_inference[0]): inference.append(last_inference)
        return {"range":range_name,
                "samples":[{"ts":row[0],"gpu":row[1],"temp":row[2],"vram":row[3],"cpu":row[4],"ram":row[5],"disk":row[6]} for row in rows],
                "inference":[{"ts":row[0],"decode":row[1]} for row in inference[-MAX_HISTORY_POINTS:]]}
    except (OSError, sqlite3.Error):
        return {"range":range_name,"samples":[],"inference":[]}


def _sampler() -> None:
    global _latest
    next_sample = time.monotonic()
    while True:
        try:
            sample = collect()
            _save_sample(sample)
            with _latest_lock:
                _latest = sample
        except Exception as exc:
            print(f"Hardware sample failed: {exc}", file=sys.stderr, flush=True)
        next_sample += SAMPLE_INTERVAL_SECONDS
        time.sleep(max(0.1, next_sample - time.monotonic()))


def _system_cpu_percent() -> float | None:
    """Calculate whole-system CPU busy time with the Windows kernel API."""
    global _last_cpu
    if os.name != "nt":
        return None
    idle = ctypes.c_ulonglong()
    kernel = ctypes.c_ulonglong()
    user = ctypes.c_ulonglong()
    try:
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        now = (idle.value, kernel.value, user.value)
        previous = _last_cpu
        _last_cpu = now
        if previous is None:
            return None
        di, dk, du = (now[i] - previous[i] for i in range(3))
        total = dk + du
        return round(max(0.0, min(100.0, (total - di) * 100.0 / total)), 1) if total else None
    except (AttributeError, OSError, ZeroDivisionError):
        return None


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _cpu_frequency_mhz() -> float | None:
    if os.name != "nt":
        return None
    class ProcessorPowerInformation(ctypes.Structure):
        _fields_ = [("number", ctypes.c_ulong), ("max_mhz", ctypes.c_ulong),
                    ("current_mhz", ctypes.c_ulong), ("limit_mhz", ctypes.c_ulong),
                    ("max_idle_state", ctypes.c_ulong), ("current_idle_state", ctypes.c_ulong)]
    try:
        count = max(1, os.cpu_count() or 1)
        values = (ProcessorPowerInformation * count)()
        status = ctypes.windll.powrprof.CallNtPowerInformation(11, None, 0, values, ctypes.sizeof(values))
        readings = [item.current_mhz for item in values if item.current_mhz > 0]
        return round(sum(readings) / len(readings), 0) if status == 0 and readings else None
    except (AttributeError, OSError, TypeError):
        return None


def _network() -> dict[str, Any]:
    global _last_net
    try:
        import psutil
        counters = psutil.net_io_counters(pernic=False)
        now = time.monotonic()
        current = (counters.bytes_recv, counters.bytes_sent, now)
        previous = _last_net
        _last_net = current
        if previous is None:
            return {}
        elapsed = max(0.01, now - previous[2])
        return {"down_mbps": round(max(0, current[0] - previous[0]) * 8 / elapsed / 1e6, 1),
                "up_mbps": round(max(0, current[1] - previous[1]) * 8 / elapsed / 1e6, 1)}
    except (ImportError, OSError, AttributeError):
        return {}


def _disk_io() -> dict[str, Any]:
    global _last_disk_io
    try:
        import psutil
        counters = psutil.disk_io_counters(perdisk=False)
        if counters is None:
            return {}
        now = time.monotonic()
        current = (counters.read_bytes, counters.write_bytes, now)
        previous = _last_disk_io
        _last_disk_io = current
        if previous is None:
            return {}
        elapsed = max(0.01, now - previous[2])
        return {"read_mbps": round(max(0, current[0] - previous[0]) / elapsed / (1024**2), 1),
                "write_mbps": round(max(0, current[1] - previous[1]) / elapsed / (1024**2), 1)}
    except (ImportError, OSError, AttributeError):
        return {}


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def _battery() -> dict[str, Any]:
    if os.name != "nt":
        return {}
    try:
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(_PowerStatus)]
        kernel32.GetSystemPowerStatus.restype = wintypes.BOOL
        status = _PowerStatus()
        if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return {}
        if status.BatteryFlag in (128, 255) and status.BatteryLifePercent == 255:
            return {}
        result: dict[str, Any] = {}
        if status.BatteryLifePercent != 255:
            result["percent"] = int(status.BatteryLifePercent)
        if status.ACLineStatus in (0, 1):
            result["ac_online"] = status.ACLineStatus == 1
        if status.BatteryLifeTime != 0xFFFFFFFF:
            result["seconds_remaining"] = int(status.BatteryLifeTime)
        if status.BatteryFlag != 255:
            result["charging"] = bool(status.BatteryFlag & 8)
        return result
    except (AttributeError, OSError, TypeError):
        return {}


def _memory() -> dict[str, Any]:
    if os.name != "nt":
        return {}
    try:
        status = _MemoryStatus()
        status.dwLength = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return {}
        total = status.ullTotalPhys / (1024**3)
        used = (status.ullTotalPhys - status.ullAvailPhys) / (1024**3)
        return {"used_gib": round(used, 1), "total_gib": round(total, 1), "percent": status.dwMemoryLoad}
    except (AttributeError, OSError):
        return {}


def _asus_get(device_id: int) -> int | None:
    """Read one ASUS ATKACPI status endpoint (DSTS only; never sends set commands)."""
    if os.name != "nt":
        return None
    handle = None
    try:
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID,
                                              wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        kernel32.DeviceIoControl.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        # Generic read only access. No writes, mode changes, fan controls or curve operations.
        handle = kernel32.CreateFileW(r"\\.\ATKACPI", 0x80000000, 0x3, None, 3, 0x80, None)
        invalid = ctypes.c_void_p(-1).value
        if handle in (None, invalid):
            return None
        # ATKACPI method DSTS = "get status"; argument is sensor/device ID + status zero.
        args = struct.pack("<II", device_id, 0)
        packet = struct.pack("<II", 0x53545344, len(args)) + args
        in_buffer = ctypes.create_string_buffer(packet)
        out_buffer = ctypes.create_string_buffer(16)
        returned = wintypes.DWORD()
        ok = kernel32.DeviceIoControl(handle, 0x0022240C, in_buffer, len(packet), out_buffer,
                                      16, ctypes.byref(returned), None)
        if not ok or returned.value < 4:
            return None
        return struct.unpack_from("<i", out_buffer.raw)[0] - 65536
    except (AttributeError, OSError, ValueError, struct.error):
        return None
    finally:
        if handle not in (None, ctypes.c_void_p(-1).value):
            try:
                ctypes.windll.kernel32.CloseHandle(handle)
            except (AttributeError, OSError):
                pass


def _asus_metrics() -> dict[str, Any]:
    # IDs are read-only DSTS telemetry endpoints used by ASUS-compatible utilities.
    cpu_temp = _asus_get(0x00120094)
    gpu_temp = _asus_get(0x00120097)
    cpu_fan = _asus_get(0x00110013)
    gpu_fan = _asus_get(0x00110014)
    mode = _asus_get(0x00120075)
    fans = {}
    for name, raw in (("cpu_rpm", cpu_fan), ("gpu_rpm", gpu_fan)):
        # The TUF/ROG endpoint returns fan percent; the ASUS overlay convention is percent * 100 RPM.
        if raw is not None and 0 <= raw <= 120:
            fans[name] = raw * 100
    modes = {0: "Balanced", 1: "Turbo", 2: "Silent", 3: "Full Speed", 4: "Manual"}
    result: dict[str, Any] = {"fans": fans}
    if cpu_temp is not None and 0 <= cpu_temp <= 125:
        result["cpu_temp_c"] = cpu_temp
    if gpu_temp is not None and 0 <= gpu_temp <= 125:
        result["gpu_temp_c_asus"] = gpu_temp
    if mode in modes:
        result["mode"] = modes[mode]
    return result


def _gpu_metrics() -> dict[str, Any]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        fallback = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe"
        exe = str(fallback) if fallback.is_file() else None
    if not exe:
        return {}
    fields = "name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw,power.limit,clocks.current.graphics,clocks.current.memory"
    try:
        result = subprocess.run([exe, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=2, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        parts = [x.strip() for x in result.stdout.strip().splitlines()[0].split(",")]
        if len(parts) != 9:
            return {}
        def number(value: str) -> float | None:
            try:
                return float(value) if value.lower() != "n/a" else None
            except ValueError:
                return None
        used = number(parts[3]); total = number(parts[4])
        return {"name": parts[0], "percent": number(parts[1]), "temp_c": number(parts[2]),
                "vram_used_mib": used, "vram_total_mib": total,
                "power_w": number(parts[5]), "power_limit_w": number(parts[6]),
                "clock_mhz": number(parts[7]), "memory_clock_mhz": number(parts[8]),
                "vram_used_gib": round(used / 1024, 1) if used is not None else None,
                "vram_total_gib": round(total / 1024, 1) if total is not None else None}
    except (OSError, subprocess.SubprocessError, IndexError):
        return {}


def _ollama_metrics() -> dict[str, Any]:
    """Read active Ollama model metadata from its local, read-only process endpoint."""
    try:
        request = urllib.request.Request("http://127.0.0.1:11438/api/ps", headers={"Accept": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=0.6) as response:
            payload = json.loads(response.read(256_000).decode("utf-8"))
        models = payload.get("models", []) if isinstance(payload, dict) else []
        active = []
        for model in models:
            if not isinstance(model, dict):
                continue
            item: dict[str, Any] = {"name": model.get("name") or model.get("model")}
            for source, target in (("size", "size_gib"), ("size_vram", "size_vram_gib")):
                value = model.get(source)
                if isinstance(value, (int, float)):
                    item[target] = round(value / (1024**3), 1)
            for source, target in (("context_length", "context_length"), ("expires_at", "expires_at")):
                if model.get(source) is not None:
                    item[target] = model[source]
            active.append(item)
        return {"active_models": active}
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        return {"active_models": []}


def collect() -> dict[str, Any]:
    now = time.time()
    asus = _asus_metrics()
    gpu = _gpu_metrics()
    memory = _memory()
    disk = {}
    try:
        usage = shutil.disk_usage("C:\\")
        disk = {"used_gib": round((usage.total - usage.free) / (1024**3), 1),
                "total_gib": round(usage.total / (1024**3), 1)}
    except OSError:
        pass
    result: dict[str, Any] = {
        "updated": int(now * 1000), "cpu": {"percent": _system_cpu_percent(), "clock_mhz": _cpu_frequency_mhz(), **asus},
        "gpu": gpu, "memory": memory, "disk": disk, "disk_io": _disk_io(), "battery": _battery(),
        "ollama": _ollama_metrics(),
        "fps": None, "fps_source": "No game frame-rate source connected", "network": _network(),
    }
    if "gpu_temp_c_asus" in result["cpu"]:
        result["gpu"]["temp_c"] = result["cpu"].pop("gpu_temp_c_asus")
    return result


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path not in ("/", "/health", "/metrics", "/history"):
            self.send_error(404)
            return
        if parsed.path in ("/", "/health"):
            data = {"ok": True, "history_version":1, "sampling_seconds":SAMPLE_INTERVAL_SECONDS, "retention_days":7}
        elif parsed.path == "/history":
            range_name = parse_qs(parsed.query).get("range", ["1h"])[0]
            if range_name not in ("1h", "6h", "24h", "7d"):
                range_name = "1h"
            data = _history(range_name)
        else:
            with _latest_lock:
                data = dict(_latest) if _latest is not None else None
            if data is None:
                data = collect()
                try: _save_sample(data)
                except (OSError, sqlite3.Error): pass
        self._send_json(200, data)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/inference":
            self.send_error(404)
            return
        origin = self.headers.get("Origin")
        if origin not in _ALLOWED_ORIGINS:
            self.send_error(403)
            return
        try:
            length = min(int(self.headers.get("Content-Length", "0")), 4096)
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict) or not _save_inference(payload):
                self._send_json(400, {"error":"invalid inference sample"})
                return
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError, sqlite3.Error, OSError):
            self._send_json(400, {"error":"could not record inference sample"})
            return
        self._send_json(204, {})

    def _cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin in _ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        if status == 204:
            self.send_response(status)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        encoded = json.dumps(data, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self._cors_headers()
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *_: Any) -> None:
        pass


def main() -> None:
    try:
        db = _connect_db()
        db.execute("PRAGMA journal_mode=WAL")
        db.close()
    except sqlite3.Error as exc:
        print(f"History database unavailable: {exc}", file=sys.stderr, flush=True)
    sampler = threading.Thread(target=_sampler, name="hardware-history-sampler", daemon=True)
    sampler.start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print(f"Read-only hardware metrics listening on http://{HOST}:{PORT}/metrics", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    if "--once" in sys.argv:
        print(json.dumps(collect(), indent=2))
    else:
        main()
