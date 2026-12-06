#!/usr/bin/env python3
"""
Cortex 2.0 Shared Runtime Primitives (Pure Python 3.9+ stdlib, Cross-Platform).

Provides:
- Non-blocking incremental JSON stdin reader (avoids Windows hook EOF hangs)
- Atomic file writes with Windows PermissionError retry backoff
- Cross-process O_EXCL file locks with dead-PID + stale-age recovery
- Git-root, linked-worktree (--git-common-dir), and remote-normalized workspace identity
- Subagent detection (parentConversationId + unlabeled empty-lastUserInput transcript head check)
- 3-tier layered settings (defaults < ~/.gemini/cortex/settings.json < <repo>/.agents/cortex.json < env)
- Zero-token user-only notice step builder & per-conversation/last-session state helpers
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

CORTEX_DIR_DEFAULT = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))

GENERIC_WORKSPACE_NAMES = {
    "",
    "users",
    "projects",
    "home",
    "desktop",
    "documents",
    "downloads",
    "tmp",
    "temp",
    "var",
    "opt",
    "c:",
    "d:",
    "e:",
    "v:",
}

DEFAULT_SIGNAL_KEYWORDS: List[str] = [
    "remember",
    "architecture",
    "decision",
    "decided",
    "tradeoff",
    "convention",
    "root cause",
    "bug",
    "fix",
    "regression",
    "invariant",
    "mandate",
    "directive",
    "never",
    "always",
    "workaround",
    "gotcha",
]

DEFAULT_SETTINGS: Dict[str, Any] = {
    "inject_soul_chars": 1800,
    "inject_user_chars": 2500,
    "min_soul_chars": 600,
    "min_user_chars": 800,
    "tier0_cap": 5,
    "ws_memories_cap": 4,
    "ws_artifacts_cap": 2,
    "recall_memories_cap": 3,
    "recall_artifacts_cap": 1,
    "recall_edges_cap": 3,
    "recall_mode": "direct",  # "direct" | "off"
    "stop_capture": True,
    "emit_notices": True,
    "notice_format": "render_info",  # "render_info" (verified on agy 1.5.25)
    "inject_last_session": True,
    "show_recent_repos": True,
    "recent_repos_cap": 5,
    "welcome_back_hours": 6.0,
    "isolate_worktrees": False,
    "signal_keywords": list(DEFAULT_SIGNAL_KEYWORDS),
    "workspace_entity_hints": {},
    "workspace_aliases": {},
    "debug": False,
}

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def configure_utf8_stdio() -> None:
    try:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def get_cortex_dir(explicit: Optional[str] = None) -> Path:
    if explicit:
        return Path(os.path.expanduser(explicit))
    return Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))


def read_hook_stdin(timeout_sec: float = 2.5, raise_on_invalid: bool = False) -> Dict[str, Any]:
    """
    Non-blocking JSON stdin reader for Antigravity hooks.
    On Windows, hook subprocesses may not receive stdin EOF immediately; reading chunks in a
    daemon thread and resolving as soon as one valid JSON object parses prevents full-timeout hangs.
    """
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
    except Exception:
        pass

    result_box: Dict[str, Any] = {"parsed": None, "raw": "", "eof": False, "error": None}
    done = threading.Event()
    decoder = json.JSONDecoder()

    def _reader() -> None:
        buf = bytearray()
        stream = getattr(sys.stdin, "buffer", None)
        fd: Optional[int] = None
        try:
            if stream is not None:
                fd = stream.fileno()
        except Exception:
            fd = None

        try:
            while True:
                chunk: bytes = b""
                if fd is not None:
                    try:
                        chunk = os.read(fd, 65536)
                    except Exception:
                        chunk = stream.read() if stream is not None else b""
                elif stream is not None:
                    chunk = stream.read()
                else:
                    txt = sys.stdin.read()
                    chunk = txt.encode("utf-8", errors="replace") if txt else b""

                if not chunk:
                    result_box["eof"] = True
                    break
                buf.extend(chunk)
                text = buf.decode("utf-8", errors="replace").strip()
                result_box["raw"] = text
                if text:
                    try:
                        obj, idx = decoder.raw_decode(text)
                        if not text[idx:].strip():
                            result_box["parsed"] = obj
                            done.set()
                            return
                    except json.JSONDecodeError:
                        pass
                if fd is None:
                    result_box["eof"] = True
                    break
        except Exception as exc:
            result_box["error"] = exc
        finally:
            text = buf.decode("utf-8", errors="replace").strip()
            result_box["raw"] = text
            if result_box["parsed"] is None and text:
                try:
                    result_box["parsed"] = json.loads(text)
                except Exception as exc:
                    result_box["error"] = exc
            done.set()

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    done.wait(timeout=max(0.05, timeout_sec))

    if result_box["parsed"] is not None:
        if isinstance(result_box["parsed"], dict):
            return result_box["parsed"]
        if raise_on_invalid:
            raise ValueError("Hook stdin JSON payload must be an object")
        return {}

    raw = str(result_box.get("raw") or "").strip()
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
            if raise_on_invalid:
                raise ValueError("Hook stdin JSON payload must be an object")
            return {}
        except Exception as exc:
            if raise_on_invalid:
                raise ValueError(f"Malformed hook stdin JSON: {exc}") from exc
            return {}

    if raise_on_invalid and result_box.get("error") is not None:
        raise ValueError(f"Hook stdin read error: {result_box['error']}")
    return {}


def write_hook_json(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8", retries: int = 5) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    fd = os.open(str(tmp), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(text)
        last_err: Optional[Exception] = None
        for attempt in range(max(1, retries)):
            try:
                os.replace(str(tmp), str(path))
                return
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        try:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        except Exception:
            pass


def atomic_write_json(path: Path, obj: Any, indent: Optional[int] = None) -> None:
    if indent is None:
        payload = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    else:
        payload = json.dumps(obj, indent=indent, ensure_ascii=False) + "\n"
    atomic_write_text(path, payload)


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _lock_is_stale(lock_path: Path, stale_sec: float) -> bool:
    try:
        raw = lock_path.read_text(encoding="utf-8", errors="replace").strip()
        st = lock_path.stat()
    except FileNotFoundError:
        return False
    except Exception:
        return False
    age = time.time() - st.st_mtime
    if age > stale_sec:
        return True
    parts = raw.split(":")
    if parts and parts[0].isdigit():
        if not _pid_is_alive(int(parts[0])):
            return True
    return False


@contextlib.contextmanager
def file_lock(lock_path: Path, wait_sec: float = 25.0, stale_sec: float = 60.0) -> Iterator[bool]:
    """
    Cross-process O_EXCL lockfile with dead-PID + stale-age recovery.
    Closes fd immediately after writing owner token (required on Windows) and verifies
    owner token before unlink.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    owner = f"{os.getpid()}:{time.time():.3f}:{uuid.uuid4().hex[:8]}"
    deadline = time.monotonic() + max(0.05, wait_sec)
    acquired = False

    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, owner.encode("utf-8"))
            finally:
                os.close(fd)
            acquired = True
            break
        except FileExistsError:
            if _lock_is_stale(lock_path, stale_sec):
                try:
                    lock_path.unlink(missing_ok=True)
                except Exception:
                    pass
                continue
            if time.monotonic() >= deadline:
                break
            time.sleep(0.025)
        except Exception:
            break

    try:
        yield acquired
    finally:
        if acquired:
            try:
                cur = lock_path.read_text(encoding="utf-8", errors="replace").strip()
                if cur == owner:
                    lock_path.unlink(missing_ok=True)
            except Exception:
                pass


def decode_path_candidate(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(s)
        path = urllib.parse.unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            # UNC file://server/share or file://c:/...
            if len(parsed.netloc) == 2 and parsed.netloc[1] == ":":
                path = f"{parsed.netloc}{path}"
            else:
                path = f"//{parsed.netloc}{path}"
        # Strip leading slash before Windows drive letter: /C:/Users/... -> C:/Users/...
        if re.match(r"^/[A-Za-z]:/", path):
            path = path[1:]
        s = path
    return s


def _is_generic_ws_name(name: str) -> bool:
    low = (name or "").strip().lower()
    if low in GENERIC_WORKSPACE_NAMES:
        return True
    try:
        home_name = Path.home().name.strip().lower()
        if home_name and low == home_name:
            return True
    except Exception:
        pass
    return False


def _find_dot_git(start: Path) -> Optional[Path]:
    """Walk parent directories in pure Python (<1ms, zero git.exe spawns) to locate .git."""
    cur = start
    for _ in range(32):
        cand = cur / ".git"
        if cand.exists():
            return cand
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return None


def _resolve_git_dirs(path: Path, isolate_worktrees: bool = False) -> tuple[Optional[Path], Optional[Path]]:
    """
    Pure-Python git root + common .git dir resolver (zero subprocess overhead).
    Returns (workspace_root, common_git_dir).
    """
    if not path.is_dir():
        return None, None
    dot_git = _find_dot_git(path)
    if dot_git is None:
        return None, None

    if dot_git.is_dir():
        return dot_git.parent, dot_git

    # Linked worktree or submodule: `.git` is a file containing `gitdir: <path>`
    try:
        raw = dot_git.read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return dot_git.parent, None
    m = re.match(r"^gitdir:\s*(.+)$", raw, re.IGNORECASE)
    if not m:
        return dot_git.parent, None
    gdir = Path(m.group(1).strip())
    if not gdir.is_absolute():
        gdir = (dot_git.parent / gdir).resolve()
    else:
        gdir = gdir.resolve()

    common_dir = gdir
    cfile = gdir / "commondir"
    if cfile.is_file():
        try:
            rel = cfile.read_text(encoding="utf-8", errors="replace").strip()
            if rel:
                cpath = Path(rel)
                common_dir = cpath.resolve() if cpath.is_absolute() else (gdir / cpath).resolve()
        except Exception:
            pass

    if not isolate_worktrees and common_dir.name == ".git" and common_dir.is_dir():
        return common_dir.parent, common_dir
    return dot_git.parent, common_dir


def _read_git_origin_url(git_dir: Optional[Path]) -> str:
    if git_dir is None:
        return ""
    cfg = git_dir / "config"
    if not cfg.is_file():
        return ""
    try:
        in_origin = False
        for raw_line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                in_origin = line.lower() == '[remote "origin"]'
                continue
            if in_origin:
                m = re.match(r"^url\s*=\s*(.+)$", line, re.IGNORECASE)
                if m:
                    return m.group(1).strip()
    except Exception:
        pass
    return ""


def resolve_git_root(path: Path, isolate_worktrees: bool = False) -> Optional[Path]:
    root, _ = _resolve_git_dirs(path, isolate_worktrees=isolate_worktrees)
    return root


def normalize_git_remote(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    # SCP syntax: git@github.com:org/repo.git
    m = re.match(r"^(?:[^@/\s]+@)?([A-Za-z0-9._-]+):([^/].*)$", raw)
    if m and "://" not in raw:
        host = m.group(1).lower()
        p = m.group(2)
    else:
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme.lower() == "file":
            p = urllib.parse.unquote(parsed.path or "")
            if re.match(r"^/[A-Za-z]:/", p):
                p = p[1:]
            host = "file"
        else:
            host = (parsed.hostname or "").lower()
            if parsed.port:
                host = f"{host}:{parsed.port}"
            p = parsed.path or ""
    p = re.sub(r"/+", "/", p.replace("\\", "/")).strip("/")
    if p.lower().endswith(".git"):
        p = p[:-4]
    if not p:
        return ""
    return f"{host}/{p.lower()}" if host else p.lower()


@dataclass
class WorkspaceInfo:
    path: Optional[Path]
    git_root: Optional[Path]
    name: str
    repo_id: str
    remote_norm: str = ""


def resolve_repo_identity(ws_path: Optional[Path], isolate_worktrees: bool = False, plugin_dir: Optional[Path] = None) -> WorkspaceInfo:
    if ws_path is None:
        return WorkspaceInfo(path=None, git_root=None, name="", repo_id="", remote_norm="")
    try:
        resolved = ws_path.resolve()
    except Exception:
        resolved = ws_path
    if not resolved.is_dir():
        return WorkspaceInfo(path=None, git_root=None, name="", repo_id="", remote_norm="")
    if plugin_dir is not None:
        try:
            if resolved == plugin_dir.resolve():
                return WorkspaceInfo(path=None, git_root=None, name="", repo_id="", remote_norm="")
        except Exception:
            pass

    git_root, common_git_dir = _resolve_git_dirs(resolved, isolate_worktrees=isolate_worktrees)
    anchor = git_root or resolved
    name = anchor.name.strip()
    if _is_generic_ws_name(name):
        return WorkspaceInfo(path=resolved, git_root=git_root, name="", repo_id="", remote_norm="")

    remote_norm = ""
    if git_root is not None and not isolate_worktrees:
        origin = _read_git_origin_url(common_git_dir)
        if origin:
            remote_norm = normalize_git_remote(origin)

    seed = remote_norm if remote_norm else f"path:{str(anchor).replace(os.sep, '/')}"
    h = hashlib.sha256(seed.encode("utf-8", errors="ignore")).hexdigest()[:12]
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_")[:64] or "workspace"
    repo_id = f"repo_{safe.lower()}__{h}"
    return WorkspaceInfo(path=resolved, git_root=git_root, name=name, repo_id=repo_id, remote_norm=remote_norm)


def resolve_workspace(
    payload: Dict[str, Any],
    isolate_worktrees: bool = False,
    plugin_dir: Optional[Path] = None,
) -> WorkspaceInfo:
    """Resolve primary workspace from Antigravity hook payload (decodes file:// URIs, resolves git root)."""
    cands: List[str] = []
    ws_paths = payload.get("workspacePaths") or payload.get("workspace_paths") or []
    if isinstance(ws_paths, list):
        cands.extend(str(p) for p in ws_paths if p)
    cwd = str(payload.get("cwd") or "").strip()
    if cwd:
        cands.append(cwd)

    fallback_name = ""
    for raw in cands:
        decoded = decode_path_candidate(raw)
        if not decoded:
            continue
        p = Path(decoded)
        if p.is_dir():
            info = resolve_repo_identity(p, isolate_worktrees=isolate_worktrees, plugin_dir=plugin_dir)
            if info.name:
                return info
        else:
            # Non-existent synthetic path (e.g. unit test payloads without real dir)
            norm = decoded.replace("\\", "/").rstrip("/")
            if norm and not norm.endswith(":"):
                nm = Path(norm).name.strip()
                if nm and not _is_generic_ws_name(nm) and not fallback_name:
                    fallback_name = nm

    if fallback_name:
        safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", fallback_name).strip("_")[:64] or "workspace"
        h = hashlib.sha256(f"name:{fallback_name.lower()}".encode("utf-8")).hexdigest()[:12]
        return WorkspaceInfo(path=None, git_root=None, name=fallback_name, repo_id=f"repo_{safe.lower()}__{h}")
    return WorkspaceInfo(path=None, git_root=None, name="", repo_id="", remote_norm="")


def has_user_explicit_input(transcript_path: str) -> bool:
    tp = decode_path_candidate(transcript_path)
    if not tp:
        return False
    p = Path(tp)
    if not p.is_file():
        return False
    try:
        with p.open("rb") as fh:
            head = fh.read(65536).decode("utf-8", errors="ignore")
        for line in head.splitlines():
            if '"USER_INPUT"' in line and '"USER_EXPLICIT"' in line:
                return True
    except Exception:
        return False
    return False


def is_subagent(payload: Dict[str, Any]) -> bool:
    """
    Detect Antigravity subagent conversations so hooks don't duplicate Turn-0 boot or capture child turns.
    Checks parentConversationId first, then falls back to empty lastUserInput + no USER_EXPLICIT in transcript head.
    Only triggers the fallback when lastUserInput is explicitly present as a string (never suppresses probes/SessionStart
    payloads that omit lastUserInput altogether).
    """
    parent_id = payload.get("parentConversationId") or payload.get("parent_conversation_id")
    if isinstance(parent_id, str) and parent_id.strip():
        return True
    for key in ("lastUserInput", "last_user_input"):
        if key in payload and isinstance(payload[key], str):
            if not payload[key].strip():
                tpath = str(payload.get("transcriptPath") or payload.get("transcript_path") or "")
                return not has_user_explicit_input(tpath)
    return False


def extract_latest_user_prompt_from_transcript(transcript_path: str) -> str:
    tp = decode_path_candidate(transcript_path)
    if not tp:
        return ""
    p = Path(tp)
    if not p.is_file():
        return ""
    try:
        size = p.stat().st_size
        read_len = min(size, 512 * 1024)
        with p.open("rb") as fh:
            if size > read_len:
                fh.seek(size - read_len)
            tail = fh.read(read_len).decode("utf-8", errors="ignore")
        latest = ""
        for line in tail.splitlines():
            line = line.strip()
            if not line or '"USER_INPUT"' not in line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            t = str(obj.get("type") or "").replace("CORTEX_STEP_TYPE_", "")
            src = str(obj.get("source") or "").replace("CORTEX_STEP_SOURCE_", "")
            if t == "USER_INPUT" and (not src or src == "USER_EXPLICIT"):
                c = str(obj.get("content") or "").strip()
                if c:
                    latest = c
        return latest
    except Exception:
        return ""


def _read_json_dict(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_settings(cortex_dir: Path, workspace_anchor: Optional[Path] = None) -> Dict[str, Any]:
    """
    3-tier config layering:
      defaults < ~/.gemini/cortex/settings.json < <gitRoot|workspace>/.agents/cortex.json < env vars
    """
    cfg = dict(DEFAULT_SETTINGS)
    cfg["signal_keywords"] = list(DEFAULT_SIGNAL_KEYWORDS)
    cfg["workspace_entity_hints"] = {}
    cfg["workspace_aliases"] = {}

    global_cfg = _read_json_dict(cortex_dir / "settings.json")
    proj_cfg: Dict[str, Any] = {}
    if workspace_anchor is not None and workspace_anchor.is_dir():
        proj_cfg = _read_json_dict(workspace_anchor / ".agents" / "cortex.json")

    for layer in (global_cfg, proj_cfg):
        for k, v in layer.items():
            if k == "signal_keywords" and isinstance(v, list):
                merged = list(cfg["signal_keywords"])
                for item in v:
                    s = str(item).strip().lower()
                    if s and s not in merged:
                        merged.append(s)
                cfg["signal_keywords"] = merged
            elif k == "workspace_entity_hints" and isinstance(v, dict):
                hints = dict(cfg["workspace_entity_hints"])
                for hk, hv in v.items():
                    if isinstance(hv, list):
                        hints[str(hk).lower()] = [str(x) for x in hv if str(x).strip()]
                cfg["workspace_entity_hints"] = hints
            elif k == "workspace_aliases" and isinstance(v, dict):
                aliases = dict(cfg["workspace_aliases"])
                for ak, av in v.items():
                    ks, vs = str(ak).strip().lower(), str(av).strip().lower()
                    if ks and vs:
                        aliases[ks] = vs
                cfg["workspace_aliases"] = aliases
            elif v is not None:
                cfg[k] = v

    # Environment overrides
    def _env_bool(name: str) -> Optional[bool]:
        v = os.environ.get(name)
        if v is None:
            return None
        return v.strip().lower() in ("1", "true", "yes", "on")

    if (b := _env_bool("CORTEX_DEBUG")) is not None:
        cfg["debug"] = b
    if (b := _env_bool("CORTEX_STOP_CAPTURE")) is not None:
        cfg["stop_capture"] = b
    if (b := _env_bool("CORTEX_EMIT_NOTICES")) is not None:
        cfg["emit_notices"] = b
    if (b := _env_bool("CORTEX_ISOLATE_WORKTREES")) is not None:
        cfg["isolate_worktrees"] = b
    rm = (os.environ.get("CORTEX_RECALL_MODE") or "").strip().lower()
    if rm in ("direct", "off"):
        cfg["recall_mode"] = rm
    nf = (os.environ.get("CORTEX_NOTICE_FORMAT") or "").strip().lower()
    if nf in ("render_info",):
        cfg["notice_format"] = nf
    return cfg


def debug_log(settings: Dict[str, Any], cortex_dir: Path, message: str, data: Optional[Dict[str, Any]] = None) -> None:
    if not settings.get("debug"):
        return
    try:
        cortex_dir.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "msg": message,
        }
        if data:
            rec["data"] = data
        line = json.dumps(rec, ensure_ascii=False)
        with (cortex_dir / "debug.log").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def notice_step(markdown: str, title: str = "◈ cortex", fmt: str = "render_info") -> Optional[Dict[str, Any]]:
    text = (markdown or "").strip()
    if not text:
        return None
    # Verified empirically on agy 1.5.25: renderInfo renders user-only markdown with zero model tokens;
    # sending unknown keys like `metadata` causes agy's strict protobuf JSON parser to reject the hook output.
    return {
        "systemMessage": {
            "systemMessage": "",
            "renderInfo": {"title": title, "markdown": text},
        }
    }


def conv_state_path(cortex_dir: Path, conv_id: str) -> Path:
    h = hashlib.sha256(conv_id.encode("utf-8", errors="ignore")).hexdigest()[:20]
    return cortex_dir / ".recall_state" / f"{h}.json"


def load_conv_state(cortex_dir: Path, conv_id: str) -> Dict[str, Any]:
    if not conv_id:
        return {}
    return _read_json_dict(conv_state_path(cortex_dir, conv_id))


def save_conv_state(cortex_dir: Path, conv_id: str, entry: Dict[str, Any], prune: bool = False) -> None:
    if not conv_id:
        return
    try:
        target = conv_state_path(cortex_dir, conv_id)
        entry["updated_at"] = time.time()
        atomic_write_json(target, entry)
        if prune:
            cutoff = time.time() - 7 * 86400
            for old in list(target.parent.glob("*.json"))[:80]:
                try:
                    if old != target and old.stat().st_mtime < cutoff:
                        old.unlink(missing_ok=True)
                except Exception:
                    pass
    except Exception:
        pass


def last_session_path(cortex_dir: Path, repo_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", repo_id)[:96]
    return cortex_dir / "last_sessions" / f"{safe}.json"


def read_last_session(cortex_dir: Path, repo_id: str) -> Dict[str, Any]:
    if not repo_id:
        return {}
    return _read_json_dict(last_session_path(cortex_dir, repo_id))


def write_last_session(cortex_dir: Path, repo_id: str, data: Dict[str, Any]) -> None:
    if not repo_id:
        return
    try:
        atomic_write_json(last_session_path(cortex_dir, repo_id), data, indent=2)
    except Exception:
        pass


def normalize_workspace_name(name: str, aliases: Optional[Dict[str, str]] = None) -> str:
    raw = (name or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if aliases and low in aliases:
        return str(aliases[low]).strip().lower()
    return low


def list_recent_sessions(cortex_dir: Path, limit: int = 5, exclude_conv_id: str = "") -> List[Dict[str, Any]]:
    """Return newest repo last_sessions entries (fast read-only scan for parent Projects/ root sessions)."""
    ldir = cortex_dir / "last_sessions"
    if not ldir.is_dir() or limit <= 0:
        return []
    rows: List[Dict[str, Any]] = []
    seen_ws: set[str] = set()
    try:
        files = sorted(ldir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception:
        return []
    for p in files[: max(limit * 3, 12)]:
        data = _read_json_dict(p)
        ws = str(data.get("workspace") or "").strip()
        ended = float(data.get("ended_at") or 0)
        cid = str(data.get("conversation_id") or "").strip()
        if not ws or ended <= 0 or (exclude_conv_id and cid == exclude_conv_id):
            continue
        wkey = ws.lower()
        if wkey in seen_ws:
            continue
        seen_ws.add(wkey)
        rows.append(data)
        if len(rows) >= limit:
            break
    rows.sort(key=lambda r: float(r.get("ended_at") or 0), reverse=True)
    return rows[:limit]


def format_relative_age(epoch_sec: float) -> str:
    delta = max(0.0, time.time() - float(epoch_sec))
    if delta < 3600:
        mins = max(1, int(delta // 60))
        return f"{mins}m ago"
    if delta < 86400:
        hrs = int(delta // 3600)
        return f"{hrs}h ago"
    days = int(delta // 86400)
    return f"{days}d ago"


def worker_notice_path(cortex_dir: Path) -> Path:
    return cortex_dir / "last_worker_notice.json"


def read_worker_notice(cortex_dir: Path, consume: bool = False) -> Optional[str]:
    p = worker_notice_path(cortex_dir)
    data = _read_json_dict(p)
    msg = str(data.get("message") or "").strip()
    if consume and p.is_file():
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass
    return msg or None


def write_worker_notice(cortex_dir: Path, message: str, source: str = "capture") -> None:
    try:
        atomic_write_json(
            worker_notice_path(cortex_dir),
            {
                "source": source,
                "message": (message or "")[:300],
                "ts": time.time(),
            },
            indent=2,
        )
    except Exception:
        pass


def clear_worker_notice(cortex_dir: Path) -> None:
    try:
        worker_notice_path(cortex_dir).unlink(missing_ok=True)
    except Exception:
        pass


def detect_agent_surface(transcript_path: str) -> str:
    norm = (transcript_path or "").replace("\\", "/").lower()
    if "/.gemini/antigravity-cli/" in norm:
        return "cli"
    if "/.gemini/antigravity-ide/" in norm:
        return "ide"
    if "/.gemini/antigravity/" in norm:
        return "app"
    return "unknown"


def spawn_detached_python(script_path: Path, args: List[str], env: Optional[Dict[str, str]] = None) -> None:
    cmd = [sys.executable, "-X", "utf8", str(script_path), *args]
    kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if env is not None:
        kwargs["env"] = env
    if os.name == "nt":
        kwargs["creationflags"] = _CREATE_NO_WINDOW | _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)
