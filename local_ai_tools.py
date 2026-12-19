"""Bounded, workspace-scoped tools for the local agent.

The filesystem checks protect ordinary local use from accidental traversal and
secret exposure.  They are not an OS security sandbox against a hostile local
process.  Project commands are disabled by default because tests/build scripts
execute project code with the permissions of the calling user.
"""
from __future__ import annotations

import codecs
import ast
import hashlib
import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable


_MAX_TEXT_BYTES = 2 * 1024 * 1024
_MAX_WRITE_BYTES = 256 * 1024
_MAX_SEARCH_BYTES = 128 * 1024
_MAX_SEARCH_FILES = 1000
_MAX_OUTPUT = 16_000
_MAX_ENTRIES = 200
_MAX_EVENTS = 1000
_DEVICE = re.compile(r"^(?:con|prn|aux|nul|clock\$|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)", re.I)
_BLOCKED_DIRS = {
    ".git", ".hg", ".svn", ".aws", ".ssh", ".gnupg", ".azure", ".secrets",
    ".codex", ".cache", ".venv", "venv", "node_modules", "__pycache__",
    "credentials", "secrets", "private_keys", "private-keys",
}
_BLOCKED_FILES = {
    ".npmrc", ".pypirc", ".netrc", "_netrc", ".git-credentials", "id_rsa",
    "id_dsa", "id_ed25519", "id_ecdsa", "auth.json", "credentials.json",
    "token.json", "tokens.json", "personal_access_token", "kubeconfig",
}
_SECRET_EXT = (".pem", ".p12", ".pfx", ".key", ".jks", ".keystore", ".kdbx")


class ToolError(RuntimeError):
    """An expected tool error that can be returned to the model."""


def _schema(name: str, description: str, props: dict, required: list[str] | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props,
                           "required": required or [], "additionalProperties": False}}}


_PATH = {"type": "string", "description": "Workspace-relative path. Absolute paths and parent traversal are blocked."}
_BASE_SCHEMAS = [
    _schema("calculate", "Evaluate a bounded numeric arithmetic expression exactly for integers. Supports +, -, *, /, //, %, ** and parentheses. No names, functions or code execution.",
            {"expression": {"type": "string"}}, ["expression"]),
    _schema("list_workspace", "List visible files and folders in a workspace-relative folder.",
            {"path": _PATH}),
    _schema("search_workspace", "Search workspace text files for a literal string. Binary, sensitive, large and generated files may be skipped.",
            {"query": {"type": "string", "description": "Nonempty literal text to find."},
             "path": _PATH, "case_sensitive": {"type": "boolean"}}, ["query"]),
    _schema("read_file", "Read UTF-8 text with line numbers. Use start_line/end_line to select a range; results are bounded.",
            {"path": _PATH, "start_line": {"type": "integer", "minimum": 1},
             "end_line": {"type": "integer", "minimum": 1}}, ["path"]),
    _schema("file_info", "Inspect exact file byte count, SHA-256 and whether a UTF-8 text file ends with a newline. Use after writes when exact content or line endings matter.",
            {"path": _PATH}, ["path"]),
    _schema("write_file", "Create a UTF-8 text file; content is written exactly as supplied, so include a final newline explicitly when requested. Replacing an existing file requires explicit overwrite permission.",
            {"path": _PATH, "content": {"type": "string"}}, ["path", "content"]),
    _schema("edit_file", "Replace an exact text fragment in an existing file. Inspect the original first. Requires explicit overwrite permission; ambiguous matches are rejected unless replace_all is explicitly true.",
            {"path": _PATH, "old_text": {"type": "string"}, "new_text": {"type": "string"},
             "replace_all": {"type": "boolean"}}, ["path", "old_text", "new_text"]),
    _schema("ensure_final_newline", "Append exactly one final LF or CRLF newline to a text file when it is missing. Useful when a model cannot encode a trailing newline in a write_file call. Requires overwrite permission.",
            {"path": _PATH, "style": {"type": "string", "enum": ["LF", "CRLF"]}}, ["path"]),
]
_CHECKS = ("python_unittest", "python_pytest", "node_test", "npm_test", "npm_build")
_COMMAND_SCHEMA = _schema("run_project_check", "Run a predefined project test/build command in the workspace. This is executable project code, enabled only on explicit user opt-in for a trusted project. No arbitrary commands, arguments, or direct shell access.",
                          {"check": {"type": "string", "enum": list(_CHECKS)}}, ["check"])


def _protected(part: str) -> bool:
    low = part.casefold()
    return (low in _BLOCKED_DIRS or low in _BLOCKED_FILES or
            low.startswith(".env") or low.endswith(_SECRET_EXT) or
            "credential" in low or "secret" in low or "password" in low or
            bool(re.search(r"(?:^|[-_.])(?:api[-_]?keys?|access[-_]?tokens?|refresh[-_]?tokens?)(?:[-_.]|$)", low)))


def _parts(relative: str) -> list[str]:
    if not isinstance(relative, str) or not relative or len(relative) > 4096:
        raise ToolError("Provide a valid, nonempty workspace-relative path")
    if relative.startswith(("/", "\\")) or ":" in relative or "\x00" in relative:
        raise ToolError("Absolute, UNC, device and alternate-stream paths are blocked")
    parts: list[str] = []
    for part in relative.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ToolError("Parent traversal is blocked")
        if (part.endswith((".", " ")) or _DEVICE.match(part) or
                any(ord(c) < 32 or c in '<>"|?*' for c in part)):
            raise ToolError("Special or device paths are blocked")
        if _protected(part):
            raise ToolError("Protected path (credential, metadata, or generated directory)")
        parts.append(part)
    return parts


def _inspect(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        raise ToolError("Symbolic links and Windows reparse points are blocked")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ToolError("Special files are blocked")
    if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        raise ToolError("Hard-linked files are blocked")
    return info


def _bounded_output(text: str, limit: int = _MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    marker = "\n[Output truncated; request a smaller range or narrower search.]"
    return text[:max(0, limit - len(marker))] + marker


def _calculate(expression: str) -> str:
    if not expression or len(expression) > 200:
        raise ToolError("Arithmetic expression must be 1–200 characters")
    tree = ast.parse(expression, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 60:
        raise ToolError("Arithmetic expression is too complex")
    def bounded(value):
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 10**18:
            raise ToolError("Arithmetic value is outside supported bounds")
        return value
    def visit(node):
        if isinstance(node, ast.Constant):
            return bounded(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = visit(node.operand)
            return bounded(-val if isinstance(node.op, ast.USub) else val)
        if not isinstance(node, ast.BinOp):
            raise ToolError("Only numeric arithmetic is allowed")
        left,right = visit(node.left),visit(node.right)
        op=node.op
        if isinstance(op,ast.Add): result=left+right
        elif isinstance(op,ast.Sub): result=left-right
        elif isinstance(op,ast.Mult): result=left*right
        elif isinstance(op,(ast.Div,ast.FloorDiv,ast.Mod)):
            if right==0: raise ToolError("Division by zero")
            result=left/right if isinstance(op,ast.Div) else left//right if isinstance(op,ast.FloorDiv) else left%right
        elif isinstance(op,ast.Pow):
            if abs(right)>12 or (left<0 and not isinstance(right,int)): raise ToolError("Exponent outside supported bounds")
            if left==0 and right<0: raise ToolError("Division by zero")
            result=left**right
        else: raise ToolError("Unsupported arithmetic operator")
        return bounded(result)
    try:
        return str(visit(tree.body))
    except (OverflowError, ZeroDivisionError) as exc:
        raise ToolError("Arithmetic exceeds supported bounds") from exc


class WorkspaceTools:
    """An opt-in set of tools confined to an explicitly selected directory."""

    def __init__(self, workspace: str | os.PathLike[str], *, allow_overwrite: bool = False,
                 allow_write: bool = True,
                 allow_commands: bool = False,
                 event_callback: Callable[[dict[str, Any]], None] | None = None):
        supplied = Path(workspace).absolute()
        info = _inspect(supplied)
        if info is None or not stat.S_ISDIR(info.st_mode):
            raise ToolError("Workspace must be an existing, ordinary directory")
        self.root = supplied.resolve(strict=True)
        self.allow_write = bool(allow_write)
        self.allow_overwrite = bool(allow_overwrite)
        self.allow_commands = bool(allow_commands)
        self.event_callback = event_callback
        self.events: list[dict[str, Any]] = []

    @property
    def schemas(self) -> list[dict]:
        # Copy so integrations cannot accidentally mutate the shared tool policy.
        base = _BASE_SCHEMAS if self.allow_write else _BASE_SCHEMAS[:5]
        return json.loads(json.dumps(base + ([_COMMAND_SCHEMA] if self.allow_commands else [])))

    def _target(self, relative: str, *, create_parents: bool = False) -> Path:
        parts = _parts(relative)
        # Check every component with lstat before resolving it. This prevents
        # following directory junctions, symlinks, or other reparse points.
        root_info = _inspect(self.root)
        if root_info is None or not stat.S_ISDIR(root_info.st_mode):
            raise ToolError("Workspace no longer exists")
        current = self.root
        for index, part in enumerate(parts):
            current = current / part
            info = _inspect(current)
            if index < len(parts) - 1:
                if info is None:
                    if create_parents:
                        current.mkdir(exist_ok=False)
                        info = _inspect(current)
                    else:
                        raise ToolError("Parent directory does not exist")
                if not stat.S_ISDIR(info.st_mode):
                    raise ToolError("Parent component is not a directory")
        try:
            if os.path.normcase(os.path.commonpath((self.root, current.resolve(strict=False)))) != os.path.normcase(str(self.root)):
                raise ToolError("Path escapes the workspace")
        except ValueError as exc:
            raise ToolError("Path escapes the workspace") from exc
        return current

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix() or "."

    def _children(self, directory: Path):
        for child in directory.iterdir():
            try:
                _parts(self._rel(child))
                info = _inspect(child)
            except (OSError, ToolError):
                continue
            if info is not None:
                yield child, info

    def _list(self, path: str = ".") -> str:
        target = self._target(path)
        info = _inspect(target)
        if info is None or not stat.S_ISDIR(info.st_mode):
            raise ToolError("Folder does not exist")
        # Avoid materializing huge directories. Ordering is stable within the
        # bounded set but very large folders may require a narrower path.
        entries = []
        skipped = False
        deadline = time.monotonic() + 3.0
        for child, child_info in self._children(target):
            if len(entries) >= _MAX_ENTRIES or time.monotonic() >= deadline:
                skipped = True
                break
            is_dir = stat.S_ISDIR(child_info.st_mode)
            entries.append((not is_dir, self._rel(child), child_info.st_size))
        lines = [f"{'FILE' if file else 'DIR '} {name}" + (f" ({size} bytes)" if file else "")
                 for file, name, size in sorted(entries, key=lambda item: (item[0], item[1].casefold()))]
        if skipped:
            lines.append("[Listing capped at 200 entries or 3 seconds.]")
        return "\n".join(lines) or "(No visible entries.)"

    def _regular(self, path: str) -> Path:
        target = self._target(path)
        info = _inspect(target)
        if info is None or not stat.S_ISREG(info.st_mode):
            raise ToolError("File does not exist or is not an ordinary file")
        return target

    @staticmethod
    def _read_text(path: Path, limit: int) -> tuple[str, bool]:
        # Ordinary UTF-8 text only; binary files and malformed text are not
        # sent to the model. Use a bounded prefix rather than unbounded read.
        _inspect(path)
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        truncated = len(raw) > limit
        data = raw[:limit]
        if b"\x00" in data:
            raise ToolError("Binary files cannot be read by this tool")
        try:
            # A truncated prefix may end in the middle of one UTF-8 sequence.
            decoder = codecs.getincrementaldecoder("utf-8")("strict")
            return decoder.decode(data, final=not truncated), truncated
        except UnicodeDecodeError as exc:
            raise ToolError("File is not valid UTF-8 text") from exc

    def _read(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        if start_line < 1 or (end_line is not None and end_line < start_line):
            raise ToolError("Invalid line range")
        target = self._regular(path)
        content, truncated = self._read_text(target, _MAX_TEXT_BYTES)
        lines = content.splitlines()
        stop = min(end_line if end_line is not None else start_line + 199, start_line + 399, len(lines))
        selected = [f"{i + 1}: {lines[i]}" for i in range(start_line - 1, stop)]
        header_range = f"lines {start_line}-{stop}" if selected else "empty range"
        header = f"{self._rel(target)} | {header_range} of {'at least ' if truncated else ''}{len(lines)} lines"
        if not selected:
            selected = ["(No lines in this range.)"]
        if stop < len(lines) or truncated:
            selected.append(f"[More content may be available. Request a later line range; scan limited to {_MAX_TEXT_BYTES} bytes.]")
        return "\n".join([header, *selected])

    def _file_info(self, path: str) -> str:
        target = self._regular(path)
        size = target.stat().st_size
        if size > _MAX_TEXT_BYTES:
            raise ToolError("File is too large for exact inspection")
        raw = target.read_bytes()
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ToolError("File is not valid UTF-8 text") from exc
        return json.dumps({"path": self._rel(target), "size_bytes": len(raw),
                           "sha256": hashlib.sha256(raw).hexdigest(),
                           "ends_with_newline": raw.endswith(b"\n"),
                           "newline_style": "CRLF" if b"\r\n" in raw else "LF" if b"\n" in raw else "none"})

    def _walk_files(self, root: Path, deadline: float):
        remaining = [root]
        scanned_dirs = 0
        while remaining and time.monotonic() < deadline and scanned_dirs < _MAX_SEARCH_FILES:
            directory = remaining.pop()
            try:
                scanned_dirs += 1
                for child, info in self._children(directory):
                    if time.monotonic() >= deadline:
                        break
                    if stat.S_ISDIR(info.st_mode):
                        if len(remaining) < _MAX_SEARCH_FILES:
                            remaining.append(child)
                    else:
                        yield child
            except (OSError, ToolError):
                continue

    def _search(self, query: str, path: str = ".", case_sensitive: bool = False) -> str:
        if not query or len(query) > 500 or "\x00" in query or "\n" in query or "\r" in query:
            raise ToolError("Provide a single-line literal query, at most 500 characters")
        target = self._target(path)
        info = _inspect(target)
        if info is None:
            raise ToolError("Search path does not exist")
        needle = query if case_sensitive else query.casefold()
        deadline = time.monotonic() + 3.0
        files = self._walk_files(target, deadline) if stat.S_ISDIR(info.st_mode) else iter([target])
        matches: list[str] = []
        scanned = 0
        for item in files:
            if scanned >= _MAX_SEARCH_FILES or time.monotonic() >= deadline or len(matches) >= 100:
                break
            scanned += 1
            try:
                # Revalidate from the root immediately before opening.
                checked = self._regular(self._rel(item))
                content, _ = self._read_text(checked, _MAX_SEARCH_BYTES)
                for i, line in enumerate(content.splitlines(), 1):
                    if needle in (line if case_sensitive else line.casefold()):
                        matches.append(f"{self._rel(item)}:{i}: {line[:500]}")
                        if len(matches) >= 100:
                            break
            except (OSError, ToolError):
                continue
        matches.append(f"[Searched {scanned} files (max {_MAX_SEARCH_FILES}, {_MAX_SEARCH_BYTES} bytes/file, 3s); {len(matches)} matches returned (max 100). Results may be incomplete.]")
        return "\n".join(matches)

    def _write(self, path: str, content: str) -> str:
        raw = content.encode("utf-8")
        if len(raw) > _MAX_WRITE_BYTES:
            raise ToolError(f"Writes are limited to {_MAX_WRITE_BYTES} bytes")
        if b"\x00" in raw:
            raise ToolError("Text writes cannot include NUL bytes")
        if not _parts(path):
            raise ToolError("A file path is required")
        target = self._target(path, create_parents=True)
        exists = _inspect(target)
        if exists is not None:
            if not stat.S_ISREG(exists.st_mode):
                raise ToolError("Target is not an ordinary file")
            if not self.allow_overwrite:
                raise ToolError("Existing files are protected. Ask the user to enable overwrite permission.")
            # Atomic replacement avoids partial overwrites and does not modify
            # a hard-linked target in place. Revalidate just before replacement.
            tmp_name = None
            try:
                with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".local-ai-", delete=False) as tmp:
                    tmp_name = tmp.name
                    tmp.write(raw)
                self._target(path)
                if _inspect(target) is None:
                    raise ToolError("Target changed while editing; retry")
                os.chmod(tmp_name, stat.S_IMODE(exists.st_mode))
                os.replace(tmp_name, target)
                tmp_name = None
            finally:
                if tmp_name is not None:
                    Path(tmp_name).unlink(missing_ok=True)
        else:
            # Exclusive creation prevents silently replacing a file that
            # appeared after the existence check.
            with target.open("xb") as stream:
                stream.write(raw)
        return f"Wrote {self._rel(target)} ({len(raw)} bytes)"

    def _edit(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
        if not self.allow_overwrite:
            raise ToolError("Editing existing files requires explicit overwrite permission")
        if not old_text:
            raise ToolError("old_text cannot be empty")
        target = self._regular(path)
        original, truncated = self._read_text(target, _MAX_TEXT_BYTES)
        if truncated:
            raise ToolError("File is too large to edit safely")
        # File listings are normalized to line breaks; tolerate model-provided
        # LF text when editing a CRLF file, preserving the existing convention.
        if "\r\n" in original and original.count("\r\n") == original.count("\n"):
            old_text = old_text.replace("\r\n", "\n").replace("\n", "\r\n")
            new_text = new_text.replace("\r\n", "\n").replace("\n", "\r\n")
        count = original.count(old_text)
        if count == 0:
            raise ToolError("Exact old_text not found; read the file and retry")
        if count > 1 and not replace_all:
            raise ToolError(f"old_text matches {count} times; choose a unique fragment or request replace_all")
        result = original.replace(old_text, new_text, -1 if replace_all else 1)
        self._write(path, result)
        return f"Edited {self._rel(target)} ({count if replace_all else 1} replacement(s))"

    def _ensure_final_newline(self, path: str, style: str = "LF") -> str:
        if not self.allow_overwrite:
            raise ToolError("Adding a final newline requires overwrite permission")
        if style not in {"LF", "CRLF"}:
            raise ToolError("style must be LF or CRLF")
        target = self._regular(path)
        content, truncated = self._read_text(target, _MAX_TEXT_BYTES)
        if truncated:
            raise ToolError("File is too large to edit safely")
        if content.endswith("\n"):
            return f"Final newline already present in {self._rel(target)}"
        suffix = "\n" if style == "LF" else "\r\n"
        self._write(path, content + suffix)
        return f"Added {style} final newline to {self._rel(target)}"

    def _run_check(self, check: str) -> str:
        if not self.allow_commands or check not in _CHECKS:
            raise ToolError("Project checks are disabled or not allowlisted")
        # There is no model-supplied argv, executable, environment, or cwd.
        # Invoke npm through node + its installed JS entrypoint instead of
        # passing model text to a Windows .cmd file or shell. Its *project*
        # scripts still execute code, which requires the explicit opt-in.
        executable = str(Path(sys.executable).resolve(strict=True))
        if check == "python_unittest":
            argv = [executable, "-m", "unittest", "discover"]
        elif check == "python_pytest":
            argv = [executable, "-m", "pytest", "-q"]
        else:
            # Search only absolute PATH entries outside the selected project.
            # Windows shutil.which can search the working directory first;
            # accepting a project-local executable would undermine this policy.
            node = None
            for entry in (os.environ.get("PATH", "") + os.pathsep + os.defpath).split(os.pathsep):
                directory = Path(entry.strip('"'))
                if not directory.is_absolute():
                    continue
                try:
                    resolved = directory.resolve(strict=True)
                    resolved.relative_to(self.root)
                    continue
                except (OSError, RuntimeError):
                    continue
                except ValueError:
                    pass
                candidate = resolved / ("node.exe" if os.name == "nt" else "node")
                if candidate.is_file():
                    actual = candidate.resolve(strict=True)
                    try:
                        actual.relative_to(self.root)
                    except ValueError:
                        node = actual
                        break
            if not node:
                raise ToolError("A native Node.js executable was not found")
            node_path = node
            if check == "node_test":
                argv = [str(node_path), "--test"]
            else:
                manifest = self._regular("package.json")
                text, truncated = self._read_text(manifest, _MAX_WRITE_BYTES)
                if truncated:
                    raise ToolError("package.json is too large to inspect")
                try:
                    script = "test" if check == "npm_test" else "build"
                    if not isinstance(json.loads(text).get("scripts", {}).get(script), str):
                        raise ToolError(f"package.json has no {script!r} script")
                except (json.JSONDecodeError, AttributeError) as exc:
                    raise ToolError("Invalid package.json") from exc
                cli_candidates = [node_path.parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
                                  node_path.parent.parent / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js",
                                  node_path.parent.parent / "share" / "nodejs" / "npm" / "bin" / "npm-cli.js"]
                cli = next((p for p in cli_candidates if p.is_file()), None)
                if cli is None:
                    raise ToolError("Installed npm CLI entrypoint was not found")
                argv = [str(node_path), str(cli.resolve(strict=True)), "--offline", "--ignore-scripts", "run", script]
        return self._run_argv(argv, timeout=45)

    def _run_argv(self, argv: list[str], timeout: int) -> str:
        # Supply a minimal environment; project code can still access what the
        # invoking user can, so this is explicitly not an execution sandbox.
        allowed_env = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
                       "TMPDIR", "LANG", "LC_ALL", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                       "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "NUMBER_OF_PROCESSORS"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed_env}
        env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                    "CI": "1", "NPM_CONFIG_OFFLINE": "true", "NPM_CONFIG_AUDIT": "false", "NPM_CONFIG_FUND": "false"})
        opts = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {"start_new_session": True}
        proc = subprocess.Popen(argv, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False, **opts)
        output = bytearray()
        seen = 0

        def collect():
            nonlocal seen
            try:
                assert proc.stdout is not None
                while chunk := proc.stdout.read(4096):
                    seen += len(chunk)
                    output.extend(chunk[:max(0, _MAX_OUTPUT - len(output))])
            except OSError:
                pass

        thread = threading.Thread(target=collect, daemon=True)
        thread.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            # Terminate the process tree on timeout where supported.
            if os.name == "nt":
                taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                try:
                    subprocess.run([str(taskkill), "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5, check=False, **opts)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                if proc.poll() is None:
                    proc.kill()
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        thread.join(timeout=2)
        decoded = output.decode("utf-8", errors="replace")
        note = "[Process timed out; termination attempted.]" if timed_out else f"[Exit code: {proc.returncode}]"
        if seen > len(output) or thread.is_alive():
            note += " [Process output capped or incomplete.]"
        return note + "\n" + decoded

    def dispatch(self, name: str, arguments: dict[str, Any] | str | None) -> str:
        """Return a bounded tool result and record metadata (never file contents)."""
        before = time.monotonic()
        ok = False
        safe_name = name if isinstance(name, str) and len(name) <= 80 else "unknown"
        try:
            if arguments is None:
                arguments = {}
            if isinstance(arguments, str):
                if len(arguments) > _MAX_WRITE_BYTES * 6:
                    raise ToolError("Arguments are too large")
                arguments = json.loads(arguments)
            if not isinstance(arguments, dict):
                raise ToolError("Tool arguments must be a JSON object")
            available = {s["function"]["name"]: s["function"]["parameters"] for s in self.schemas}
            if safe_name not in available:
                raise ToolError("Unknown or disabled tool")
            schema = available[safe_name]
            if set(arguments) - set(schema["properties"]):
                raise ToolError("Unexpected tool argument")
            if set(schema["required"]) - set(arguments):
                raise ToolError("Missing required tool argument")
            types = {"string": str, "integer": int, "boolean": bool}
            for key, value in arguments.items():
                expected = types[schema["properties"][key]["type"]]
                if type(value) is not expected:
                    raise ToolError(f"Invalid type for {key}")
                if isinstance(value, str) and len(value) > _MAX_WRITE_BYTES:
                    raise ToolError("Argument is too large")
            handlers = {"calculate": _calculate, "list_workspace": self._list, "search_workspace": self._search,
                        "read_file": self._read, "file_info": self._file_info, "write_file": self._write, "edit_file": self._edit,
                        "ensure_final_newline": self._ensure_final_newline,
                        "run_project_check": self._run_check}
            result = _bounded_output(str(handlers[safe_name](**arguments)))
            ok = safe_name != "run_project_check" or result.startswith("[Exit code: 0]")
        except (ToolError, OSError, ValueError, TypeError, SyntaxError, subprocess.SubprocessError) as exc:
            # Do not return an OS exception's absolute path; it may be outside
            # the selected workspace or contain sensitive user information.
            if isinstance(exc, OSError):
                detail = f"Filesystem or process error ({exc.__class__.__name__})"
            elif isinstance(exc, ToolError):
                detail = str(exc)
            else:
                detail = f"Invalid tool input or action ({exc.__class__.__name__})"
            result = _bounded_output(f"Tool error: {detail}")
        event = {"tool": safe_name, "ok": ok, "elapsed_ms": round((time.monotonic() - before) * 1000, 1),
                 "output_chars": len(result)}
        if len(self.events) < _MAX_EVENTS:
            self.events.append(event)
        if self.event_callback is not None:
            try:
                self.event_callback(event.copy())
            except Exception:
                pass
        return result
