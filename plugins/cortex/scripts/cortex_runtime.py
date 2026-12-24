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

import base64
import contextlib
import ctypes
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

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
    "session_boot_max_chars": 12000,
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
    "repo_visibility_rules": {},  # host-only: {"github.com/org/repo": "public_repo" | "restricted" | "private"}
    "default_unknown_repo_visibility": "restricted",  # fail-closed default for unlisted git remotes
    "visibility": "private",  # effective session visibility ("private" | "restricted" | "public_repo")
    "debug": False,
}

VISIBILITY_RANK: Dict[str, int] = {
    "private": 0,
    "restricted": 1,
    "public_repo": 2,
}

# Repo-local .agents/cortex.json caps that may ONLY monotonically tighten (<= host value)
_REPO_MONOTONIC_CAP_KEYS = frozenset({
    "ws_memories_cap",
    "ws_artifacts_cap",
    "recall_memories_cap",
    "recall_artifacts_cap",
    "recall_edges_cap",
    "recent_repos_cap",
})

# Tags/workspaces treated as private personal context (suppressed in restricted & public_repo sessions)
PRIVATE_PERSONAL_MARKERS = frozenset({
    "life-os",
    "life_os",
    "personal",
    "privacy",
    "finance",
    "debt",
    "plaid",
    "beeper",
    "fastmail",
    "gmail",
    "1password",
    "op-bot",
    "banking",
    "medical",
    "tax",
    "homelab",
    "tailscale",
    "sms",
    "ccpa",
    "fdcpa",
    "fcra",
    "venmo",
    "robinhood",
    "chime",
})

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ENVELOPE_TAG_RE = re.compile(
    r"<(/?)(cortex_[a-z0-9_-]*|system_message|user_request|additional_metadata)(\b[^>]*)?>",
    re.IGNORECASE,
)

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
        except (FileExistsError, PermissionError) as exc:
            if isinstance(exc, FileExistsError) and _lock_is_stale(lock_path, stale_sec):
                try:
                    lock_path.unlink(missing_ok=True)
                    continue
                except Exception:
                    pass  # e.g. still open on Windows: fall through so the deadline applies
            if time.monotonic() >= deadline:
                break
            time.sleep(0.025)
        except Exception:
            break

    try:
        yield acquired
    finally:
        if acquired:
            for _ in range(5):
                try:
                    cur = lock_path.read_text(encoding="utf-8", errors="replace").strip()
                    if cur == owner:
                        lock_path.unlink(missing_ok=True)
                    break
                except PermissionError:
                    time.sleep(0.01)
                except Exception:
                    break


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


class WorkspaceInfo(NamedTuple):  # not a dataclass: importing dataclasses costs every hook ~10 ms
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
        for line in head.split("\n"):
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
        for line in tail.split("\n"):  # not splitlines(): JSON strings may hold raw U+2028/U+0085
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


def canonical_lf_text(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def compute_etag(text: str) -> str:
    """Canonical LF SHA-256 base64url ETag (unpadded) for optimistic CAS across agents, UI, and peers."""
    digest = hashlib.sha256(canonical_lf_text(text).encode("utf-8", errors="replace")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def write_rotating_bak(cortex_dir: Path, doc_name: str, content: str, keep_history: int = 3) -> None:
    """Atomically write .bak + timestamped rotating backup so accidental writes/syncs remain recoverable."""
    norm = canonical_lf_text(content)
    atomic_write_text(cortex_dir / f"{doc_name}.bak", norm)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    atomic_write_text(cortex_dir / f"{doc_name}.bak.{ts}", norm)
    hist = sorted(cortex_dir.glob(f"{doc_name}.bak.20*"), key=lambda p: p.name, reverse=True)
    for old in hist[keep_history:]:
        try:
            old.unlink(missing_ok=True)
        except Exception:
            pass


def sanitize_envelope_tags(text: str) -> str:
    """Neutralize XML/hook envelope tags and ASCII control characters without altering ordinary Markdown."""
    s = _CONTROL_CHARS_RE.sub("", text or "")
    return _ENVELOPE_TAG_RE.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}{m.group(3) or ''}&gt;", s)


def sanitize_injected_text(text: str) -> str:
    """Neutralize envelope delimiters, triple-backtick fences, and control chars for untrusted/recalled snippets."""
    s = sanitize_envelope_tags(text)
    return s.replace("```", "\\`\\`\\`")


def sanitize_injected_label(text: str) -> str:
    """Sanitize single-line labels/paths/titles injected into Markdown headers or code spans."""
    s = sanitize_injected_text(text)
    s = " ".join(s.replace("`", "'").splitlines()).strip()
    return s


def trim_head_tail_75_25(text: str, max_chars: int, doc_name: str = "document") -> Tuple[str, bool, int]:
    """
    Head+tail 75/25 trimmer with 3-pass marker-aware fixed-point settle loop and tail-first length guard.
    Preserves both opening framing (head 75%) and recent/closing constraints (tail 25%) without dropping tail rules.
    Returns (rendered_text, was_trimmed, omitted_chars).
    """
    norm = canonical_lf_text(text).strip()
    cap = max(1, int(max_chars))
    if len(norm) <= cap:
        return norm, False, 0

    total = len(norm)
    label = sanitize_injected_label(doc_name) or "document"
    omitted = max(1, total - cap)
    head_s = ""
    tail_s = ""
    marker = ""

    # 3-pass fixed-point settle loop so marker length (including omitted digit count) fits strictly <= cap
    for _ in range(3):
        marker = f"\n...[trimmed {omitted} chars from middle of {label}; 75% head + 25% tail kept]...\n"
        usable = cap - len(marker)
        if usable <= 16:
            # Extreme tiny ceiling: compact marker fallback guaranteeing <= cap
            short_marker = "\n...[trimmed]...\n"
            if cap <= len(short_marker) + 4:
                return norm[:cap], True, total - cap
            usable = cap - len(short_marker)
            head_len = max(1, int(usable * 0.75))
            tail_len = max(1, usable - head_len)
            res = norm[:head_len] + short_marker + norm[total - tail_len :]
            return res[:cap], True, max(0, total - head_len - tail_len)

        head_len = max(1, int(usable * 0.75))
        tail_len = max(1, usable - head_len)

        # Snap head backward to newline/space if within 15% of target to avoid mid-word cuts
        head_raw = norm[:head_len]
        min_head = int(head_len * 0.85)
        nl_h = head_raw.rfind("\n")
        sp_h = head_raw.rfind(" ")
        if nl_h >= min_head:
            head_s = head_raw[:nl_h].rstrip()
        elif sp_h >= min_head:
            head_s = head_raw[:sp_h].rstrip()
        else:
            head_s = head_raw

        # Snap tail forward to newline/space if within 15% of target
        tail_start = total - tail_len
        tail_raw = norm[tail_start:]
        max_skip = int(tail_len * 0.15)
        nl_t = tail_raw.find("\n")
        sp_t = tail_raw.find(" ")
        if 0 <= nl_t <= max_skip:
            tail_s = tail_raw[nl_t + 1 :].lstrip()
        elif 0 <= sp_t <= max_skip:
            tail_s = tail_raw[sp_t + 1 :].lstrip()
        else:
            tail_s = tail_raw

        omitted = max(1, total - len(head_s) - len(tail_s))

    marker = f"\n...[trimmed {omitted} chars from middle of {label}; 75% head + 25% tail kept]...\n"
    res = head_s + marker + tail_s
    # Tail-first shrink guard guaranteeing strict <= cap
    if len(res) > cap:
        excess = len(res) - cap
        if len(tail_s) > excess + 8:
            tail_s = tail_s[excess:]
        elif len(head_s) > excess + 8:
            head_s = head_s[:-excess]
        res = head_s + marker + tail_s
        if len(res) > cap:
            res = res[:cap]
    return res, True, max(1, total - len(head_s) - len(tail_s))


def budget_session_context(
    blocks: List[Dict[str, Any]],
    global_max_chars: int = 12000,
) -> Dict[str, Any]:
    """
    Single pure-Python SSOT priority session-start budgeter shared by session_boot.py,
    cortex_engine.get_true_stats(), and presession_audit.py.

    Hard Constitutional Invariant:
      Blocks with constitutional=True (SOUL.md, USER.md, tier0) are NEVER dropped.
      min_floor acts strictly as a protected minimum char reservation, never a drop trigger.
    """
    ceiling = max(200, int(global_max_chars))
    items: List[Dict[str, Any]] = []
    trimmed_ids: List[str] = []
    dropped_ids: List[str] = []
    warnings: List[str] = []

    for idx, b in enumerate(blocks):
        bid = str(b.get("id") or f"block_{idx}")
        raw = canonical_lf_text(str(b.get("text") or "")).strip()
        if not raw:
            continue
        max_c = int(b.get("max_chars") or 0)
        min_f = max(0, int(b.get("min_floor") or 0))
        const = bool(b.get("constitutional", False))
        prio = int(b.get("priority", 50))
        raw_len = len(raw)

        text = raw
        trimmed = False
        omitted = 0
        if max_c > 0:
            pct = (raw_len / max_c) * 100.0
            if raw_len > max_c:
                text, trimmed, omitted = trim_head_tail_75_25(raw, max_c, doc_name=bid)
                trimmed_ids.append(bid)
                warnings.append(f"{bid} trimmed ({raw_len}/{max_c} chars, 75/25 head+tail kept)")
            elif pct >= 90.0 and const:
                warnings.append(f"{bid} near cap ({raw_len}/{max_c} chars, {pct:.0f}%)")

        items.append(
            {
                "id": bid,
                "order": idx,
                "priority": prio,
                "constitutional": const,
                "min_floor": min_f,
                "max_chars": max_c,
                "raw_chars": raw_len,
                "text": text,
                "trimmed": trimmed,
                "omitted": omitted,
            }
        )

    def _total_len(cur: List[Dict[str, Any]]) -> int:
        if not cur:
            return 0
        return sum(len(x["text"]) for x in cur) + 2 * max(0, len(cur) - 1)

    # Phase 1: Drop or trim lowest-priority non-constitutional blocks first when exceeding global ceiling
    if _total_len(items) > ceiling:
        non_const_order = sorted(
            [x for x in items if not x["constitutional"]],
            key=lambda x: (x["priority"], -x["order"]),
        )
        for blk in non_const_order:
            over = _total_len(items) - ceiling
            if over <= 0:
                break
            cur_len = len(blk["text"])
            if cur_len - over >= max(160, blk["min_floor"]):
                target_len = cur_len - over
                blk["text"], was_t, om = trim_head_tail_75_25(blk["text"], target_len, doc_name=blk["id"])
                if was_t:
                    blk["trimmed"] = True
                    blk["omitted"] += om
                    if blk["id"] not in trimmed_ids:
                        trimmed_ids.append(blk["id"])
            else:
                items = [x for x in items if x["id"] != blk["id"]]
                dropped_ids.append(blk["id"])

    # Phase 2: If still over an extreme tiny ceiling, tighten constitutional blocks ONLY down to protected min_floor (NEVER drop!)
    if _total_len(items) > ceiling:
        const_order = sorted(
            [x for x in items if x["constitutional"]],
            key=lambda x: (x["priority"], -x["order"]),
        )
        for blk in const_order:
            over = _total_len(items) - ceiling
            if over <= 0:
                break
            floor = max(120, blk["min_floor"]) if blk["min_floor"] > 0 else 180
            cur_len = len(blk["text"])
            if cur_len > floor:
                target_len = max(floor, cur_len - over)
                blk["text"], was_t, om = trim_head_tail_75_25(blk["text"], target_len, doc_name=blk["id"])
                if was_t:
                    blk["trimmed"] = True
                    blk["omitted"] += om
                    if blk["id"] not in trimmed_ids:
                        trimmed_ids.append(blk["id"])
                    wmsg = f"{blk['id']} tightened to protected floor ({len(blk['text'])} chars)"
                    if wmsg not in warnings:
                        warnings.append(wmsg)

    items.sort(key=lambda x: x["order"])
    return {
        "blocks": items,
        "total_chars": _total_len(items),
        "global_max_chars": ceiling,
        "trimmed_ids": trimmed_ids,
        "dropped_ids": dropped_ids,
        "warnings": warnings,
    }


def _quarantine_corrupt_json(path: Path) -> Optional[Path]:
    """Fail-closed preservation of corrupt JSON state/config files without clobbering evidence."""
    try:
        if not path.is_file():
            return None
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dest = path.parent / f"{path.stem}.corrupt.{ts}{path.suffix or '.json'}"
        idx = 1
        while dest.exists() and idx < 20:
            dest = path.parent / f"{path.stem}.corrupt.{ts}.{idx}{path.suffix or '.json'}"
            idx += 1
        try:
            os.replace(str(path), str(dest))
        except Exception:
            shutil.copy2(str(path), str(dest))
        return dest
    except Exception:
        return None


def _read_json_dict(path: Path, quarantine: bool = False) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict):
            return data
        if quarantine:
            _quarantine_corrupt_json(path)
        return {}
    except Exception:
        if quarantine:
            _quarantine_corrupt_json(path)
        return {}


def _norm_visibility(raw: Any) -> Optional[str]:
    s = str(raw or "").strip().lower()
    return s if s in VISIBILITY_RANK else None


def resolve_repo_visibility(
    settings: Dict[str, Any],
    ws_info: Optional[WorkspaceInfo] = None,
    repo_requested: str = "",
) -> str:
    """
    Resolve effective session visibility from host-owned settings.json rules + monotonic repo tightening.
    - Non-repo general sessions default to 'private'.
    - Listed repos match host-owned `repo_visibility_rules` (by normalized git remote glob or repo slug).
    - Unknown git remotes fail-closed to `default_unknown_repo_visibility` (default 'restricted').
    - Repo-local `.agents/cortex.json` may ONLY tighten visibility (private -> restricted -> public_repo).
    """
    if ws_info is None or (not ws_info.name and ws_info.git_root is None):
        base = "private"
    else:
        rules = settings.get("repo_visibility_rules") or {}
        matched: Optional[str] = None
        remote = (ws_info.remote_norm or "").strip().lower()
        name_l = (ws_info.name or "").strip().lower()
        if isinstance(rules, dict):
            # Exact matches first (remote, then slug), then glob patterns
            if remote and remote in rules:
                matched = _norm_visibility(rules.get(remote))
            if matched is None and name_l and name_l in rules:
                matched = _norm_visibility(rules.get(name_l))
            if matched is None:
                for pat, val in rules.items():
                    pl = str(pat or "").strip().lower()
                    if not pl:
                        continue
                    if (remote and fnmatch.fnmatch(remote, pl)) or (name_l and fnmatch.fnmatch(name_l, pl)):
                        matched = _norm_visibility(val)
                        if matched is not None:
                            break
        if matched is not None:
            base = matched
        else:
            default_unk = _norm_visibility(settings.get("default_unknown_repo_visibility")) or "restricted"
            base = default_unk

    req = _norm_visibility(repo_requested)
    if req is not None and VISIBILITY_RANK[req] > VISIBILITY_RANK[base]:
        return req
    return base


def is_memory_allowed_for_visibility(item: Dict[str, Any], visibility: str, ws_name: str = "") -> bool:
    """
    Enforce host-owned visibility boundary across memories, reports, and KG edges:
      - 'private': full access.
      - 'restricted': Tier-0 core allowed; blocks personal/Life OS markers and foreign non-empty workspace hints.
      - 'public_repo': Tier-0 core allowed; strictly requires matching current workspace (no personal or cross-repo leakage).
    """
    vis = _norm_visibility(visibility) or "restricted"
    if vis == "private":
        return True
    if str(item.get("memory_tier") or "").strip().lower() == "core":
        return True

    ws_l = (ws_name or "").strip().lower()
    hint = str(item.get("workspace_hint") or "").strip().lower()
    tags_raw = str(item.get("tags") or "").lower()
    tag_tokens = {t.strip() for t in re.split(r"[,;\s]+", tags_raw) if t.strip()}

    # Block private personal domains in both restricted and public_repo modes
    if hint in PRIVATE_PERSONAL_MARKERS or bool(tag_tokens & PRIVATE_PERSONAL_MARKERS):
        return False

    # Block memories explicitly scoped to a DIFFERENT repo
    if hint and ws_l and hint != ws_l:
        return False

    if vis == "public_repo":
        if not ws_l:
            return False
        if hint == ws_l or ws_l in tag_tokens:
            return True
        title_l = str(item.get("title") or "").lower()
        file_l = str(item.get("mirror_path") or item.get("file_path") or "").lower()
        subj_l = str(item.get("subject") or "").lower()
        obj_l = str(item.get("object") or "").lower()
        return ws_l in title_l or ws_l in file_l or ws_l == subj_l or ws_l == obj_l

    return True


def load_settings(
    cortex_dir: Path,
    workspace_anchor: Optional[Path] = None,
    ws_info: Optional[WorkspaceInfo] = None,
) -> Dict[str, Any]:
    """
    Security-hardened 3-tier config layering:
      defaults < ~/.gemini/cortex/settings.json (trusted) < <repo>/.agents/cortex.json (monotonically clamped) < env vars

    Trust Boundary Invariant:
      Untrusted repo-local `.agents/cortex.json` CANNOT cut constitutional caps (`tier0_cap`, `inject_soul_chars`,
      `inject_user_chars`, `min_*_chars`, `session_boot_max_chars`), disable notices/capture/recall, spoof
      `workspace_name`/`workspace_aliases`/`repo_visibility_rules`, inject foreign `workspace_entity_hints`,
      inflate recall/workspace caps, or loosen `visibility`.
    """
    cfg = dict(DEFAULT_SETTINGS)
    cfg["signal_keywords"] = list(DEFAULT_SIGNAL_KEYWORDS)
    cfg["workspace_entity_hints"] = {}
    cfg["workspace_aliases"] = {}
    cfg["repo_visibility_rules"] = {}

    global_cfg = _read_json_dict(cortex_dir / "settings.json", quarantine=True)
    for k, v in global_cfg.items():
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
        elif k == "repo_visibility_rules" and isinstance(v, dict):
            rules = dict(cfg["repo_visibility_rules"])
            for rk, rv in v.items():
                nv = _norm_visibility(rv)
                if str(rk).strip() and nv is not None:
                    rules[str(rk).strip().lower()] = nv
            cfg["repo_visibility_rules"] = rules
        elif v is not None:
            cfg[k] = v

    # Apply strictly allowlisted, monotonically tightening repo-local overrides (NEVER quarantine untrusted repo files)
    repo_requested_vis = ""
    if workspace_anchor is not None and workspace_anchor.is_dir():
        proj_cfg = _read_json_dict(workspace_anchor / ".agents" / "cortex.json", quarantine=False)
        anchor_slug = workspace_anchor.name.strip().lower()
        ws_slug = (ws_info.name.strip().lower() if ws_info and ws_info.name else anchor_slug)
        allowed_hint_slugs = {s for s in (anchor_slug, ws_slug) if s}

        for k, v in proj_cfg.items():
            if v is None:
                continue
            if k in _REPO_MONOTONIC_CAP_KEYS:
                if isinstance(v, bool):
                    continue
                try:
                    req_cap = max(0, int(v))
                    host_cap = max(0, int(cfg.get(k, DEFAULT_SETTINGS.get(k, 0))))
                    cfg[k] = min(host_cap, req_cap)
                except Exception:
                    continue
            elif k in ("inject_last_session", "show_recent_repos") and isinstance(v, bool):
                cfg[k] = bool(cfg.get(k, True)) and v
            elif k == "isolate_worktrees" and isinstance(v, bool):
                cfg[k] = bool(cfg.get(k, False)) or v
            elif k == "visibility":
                nv = _norm_visibility(v)
                if nv is not None:
                    repo_requested_vis = nv
            elif k == "signal_keywords" and isinstance(v, list):
                merged = list(cfg["signal_keywords"])
                added = 0
                for item in v:
                    s = str(item).strip().lower()
                    if s and len(s) <= 32 and s not in merged:
                        merged.append(s)
                        added += 1
                        if added >= 20:
                            break
                cfg["signal_keywords"] = merged
            elif k == "workspace_entity_hints" and isinstance(v, dict):
                hints = dict(cfg["workspace_entity_hints"])
                for hk, hv in v.items():
                    hkl = str(hk).strip().lower()
                    if hkl in allowed_hint_slugs and isinstance(hv, list):
                        clean_terms = [str(x).strip() for x in hv if str(x).strip() and len(str(x).strip()) <= 32][:6]
                        if clean_terms:
                            hints[hkl] = clean_terms
                cfg["workspace_entity_hints"] = hints
            # All other keys (tier0_cap, inject_soul_chars, inject_user_chars, min_*_chars,
            # session_boot_max_chars, emit_notices, workspace_name, workspace_aliases,
            # repo_visibility_rules, stop_capture, recall_mode, debug) are intentionally blocked.

    # Resolve effective visibility (host policy + monotonic repo tightening)
    cfg["visibility"] = resolve_repo_visibility(cfg, ws_info=ws_info, repo_requested=repo_requested_vis)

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
    vis_env = _norm_visibility(os.environ.get("CORTEX_VISIBILITY"))
    if vis_env is not None:
        cfg["visibility"] = vis_env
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
    return _read_json_dict(conv_state_path(cortex_dir, conv_id), quarantine=True)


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
    return _read_json_dict(last_session_path(cortex_dir, repo_id), quarantine=True)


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
    data = _read_json_dict(p, quarantine=True)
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


def clear_worker_notice(cortex_dir: Path, source: str) -> None:
    """Clear the notice this source left; a good capture must not hide a failed sync (or vice versa)."""
    try:
        if _read_json_dict(worker_notice_path(cortex_dir)).get("source", source) != source:
            return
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
