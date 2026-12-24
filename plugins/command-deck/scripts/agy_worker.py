#!/usr/bin/env python3
"""
Shared Subscription-Only Detached Gemini Worker Engine (`agy_worker.py`) for Command Deck v3.0.

Enforces hard systems & cost invariants across all 6 Gemini intelligence workers:
  1. 100% Subscription-Only (`$0` API burn): invokes local `agy -p` CLI and strips
     GEMINI_API_KEY / GOOGLE_API_KEY from the child environment.
  2. Global Single-Flight `fcntl.flock` Mutex (`~/.local/state/command-deck/agy-worker.lock`, 0600):
     at most ONE detached `agy` worker may execute at any moment across Command Deck
     (protecting linux-arm-host's 7 GiB RAM cap and preventing 554 MB worker pileups).
  3. One-Hop Isolation (`AGENT_BRIDGE_DEPTH=1`): workers never recursively invoke
     claude-peer, subagents, or tool loops.
  4. Zero-Tool Schema-Enforced Single-Turn Execution: uses
     `--mode plan --disable-slash-commands --output-format json --json-schema <schema_path> --print-timeout <Ns>`.
  5. SHA-256 Input-Digest Cache (`~/.local/state/command-deck/ai-cache.json`, 0600):
     unchanged inputs return cached structured results in <2 ms at 0 token cost.
  6. Payload Compaction & PII Redaction: enforces `< 15,000` token payloads (<= 15 KB default)
     and scrubs emails, private IPs, tokens, and <private> blocks before handing off to `agy`.

Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    import fcntl
except ImportError:  # Windows fallback
    fcntl = None  # type: ignore[assignment]
try:
    import msvcrt  # Windows
except ImportError:
    msvcrt = None  # type: ignore[assignment]


def _state_dir() -> Path:
    env = os.environ.get("COMMAND_DECK_STATE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "state")
    return base / "command-deck"


NO_WIN = 0x08000000 if sys.platform == "win32" else 0

LOCK_FILE = _state_dir() / "agy-worker.lock"
CACHE_FILE = _state_dir() / "ai-cache.json"

DEFAULT_MODEL = "gemini-helium-high"
DEFAULT_EFFORT = "high"
DEFAULT_TIMEOUT_S = 120
DEFAULT_CACHE_TTL_S = 6 * 3600
MAX_PAYLOAD_CHARS = 15_000  # ~3.9k tokens; strictly below 15K-token ceiling

_PII_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"<private>[\s\S]*?</private>", re.IGNORECASE), "[REDACTED_PRIVATE]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[EMAIL]"),
    (re.compile(r"\b(?:ops_eyJ|gh[opusr]_|fmu1-|tskey-|sk-(?:proj-|ant-)?|AIza|crsr_|whsec_|agy_mcp_|tvly-|xox[abeoprs]-)[A-Za-z0-9_+=/.-]{10,}\b"), "[SECRET]"),
    (re.compile(r"(?<![\w.-])(?:\+?\d{1,3}[ .-])?(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w-])"), "[PHONE]"),
    (re.compile(r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b"), "[PRIVATE_IP]"),
    (re.compile(r"\b[a-z0-9-]+\.[a-z0-9-]+\.ts\.net\b", re.IGNORECASE), "[TAILNET_HOST]"),
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def scrub_pii(text: str) -> str:
    out = str(text or "")
    for pat, repl in _PII_PATTERNS:
        out = pat.sub(repl, out)
    return out


def atomic_write_json(path: Path, data: Dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{int(time.time() * 1000)}.tmp")
    raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if os.name == "nt":
        tmp.write_bytes(raw)
        os.replace(tmp, path)
        return
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 1:
        return False
    if os.name == "nt":
        import jit_plugins  # noqa: E402
        return jit_plugins._pid_alive(pid)
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def estimate_tokens(text: str) -> int:
    return max(1, (len(text or "") + 3) // 4)


def compact_json_payload(payload: Any, max_chars: int = MAX_PAYLOAD_CHARS) -> str:
    """Serialize, scrub PII, and bound a payload strictly below max_chars."""
    raw = scrub_pii(json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str))
    if len(raw) <= max_chars:
        return raw
    # Progressive truncation if a dict has large lists
    if isinstance(payload, dict):
        trimmed: Dict[str, Any] = {}
        for k, v in payload.items():
            if isinstance(v, list) and len(v) > 20:
                trimmed[k] = v[:20]
            else:
                trimmed[k] = v
        raw2 = scrub_pii(json.dumps(trimmed, separators=(",", ":"), ensure_ascii=False, default=str))
        if len(raw2) <= max_chars:
            return raw2
        raw = raw2
    return raw[: max(256, max_chars - 32)] + "... [TRUNCATED]"


def compute_digest(task_kind: str, payload_str: str, model: str, effort: str) -> str:
    h = hashlib.sha256()
    h.update(f"{task_kind}|{model}|{effort}|".encode("utf-8"))
    h.update(payload_str.encode("utf-8", errors="replace"))
    return h.hexdigest()


def load_cache(cache_path: Optional[Path] = None) -> Dict[str, Any]:
    cp = cache_path or (_state_dir() / "ai-cache.json")
    if not cp.is_file():
        return {"version": 1, "entries": {}}
    try:
        data = json.loads(cp.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return data
    except Exception:
        pass
    return {"version": 1, "entries": {}}


def get_cached_result(
    digest: str,
    *,
    ttl_s: int = DEFAULT_CACHE_TTL_S,
    cache_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    data = load_cache(cache_path=cache_path)
    entry = data.get("entries", {}).get(digest)
    if not isinstance(entry, dict):
        return None
    ts = float(entry.get("stored_epoch") or 0.0)
    if ttl_s > 0 and (time.time() - ts) > ttl_s:
        return None
    return entry


def store_cached_result(
    digest: str,
    task_kind: str,
    result: Any,
    *,
    model: str = DEFAULT_MODEL,
    meta: Optional[Dict[str, Any]] = None,
    cache_path: Optional[Path] = None,
) -> None:
    cp = cache_path or (_state_dir() / "ai-cache.json")
    data = load_cache(cache_path=cp)
    entries = data.setdefault("entries", {})
    entries[digest] = {
        "task_kind": task_kind,
        "model": model,
        "stored_at": _utc_now_iso(),
        "stored_epoch": time.time(),
        "result": result,
        "meta": meta or {},
    }
    # Cap cache at 60 newest entries so file remains tiny
    if len(entries) > 60:
        ordered = sorted(entries.items(), key=lambda kv: float((kv[1] or {}).get("stored_epoch") or 0.0), reverse=True)
        data["entries"] = dict(ordered[:60])
    atomic_write_json(cp, data, mode=0o600)


class SingleFlightLock:
    """Non-blocking global file mutex (flock, or msvcrt on Windows) protecting host RAM across all Gemini workers."""

    def __init__(self, lock_path: Optional[Path] = None) -> None:
        self.lock_path = lock_path or (_state_dir() / "agy-worker.lock")
        self._fd: Optional[int] = None

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if fcntl is None and msvcrt is None:
            return True
        fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.ftruncate(fd, 0)
                os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            else:
                # Locks byte 0; Windows drops it when the process ends.
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            self._fd = fd
            return True
        except BlockingIOError:
            os.close(fd)
            return False
        except Exception:
            os.close(fd)
            return False

    def release(self) -> None:
        if self._fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                elif msvcrt is not None:
                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
            try:
                os.close(self._fd)
            except Exception:
                pass
            self._fd = None


def _extract_json_from_agy_output(raw_stdout: str) -> Tuple[Optional[Any], Dict[str, Any]]:
    """Parse `agy -p --output-format json` wrapper or raw fenced JSON into structured result + usage."""
    text = (raw_stdout or "").strip()
    usage: Dict[str, Any] = {}
    if not text:
        return None, usage

    # 1. Try top-level agy JSON envelope
    try:
        outer = json.loads(text)
        if isinstance(outer, dict):
            if isinstance(outer.get("usage"), dict):
                usage = outer["usage"]
            elif isinstance(outer.get("stats"), dict):
                usage = outer["stats"]
            # agy --output-format json may place response under 'result', 'response', 'text', or 'output'
            for k in ("structured_output", "structuredOutput", "result", "response", "text", "output"):
                if k in outer and outer[k] is not None:
                    val = outer[k]
                    if isinstance(val, (dict, list)):
                        return val, usage
                    if isinstance(val, str):
                        inner_parsed = _parse_json_blob(val)
                        if inner_parsed is not None:
                            return inner_parsed, usage
            # If the outer dict itself looks like the schema result (no agy envelope keys)
            if not any(k in outer for k in ("session_id", "is_error", "subtype", "result")):
                return outer, usage
        elif isinstance(outer, list):
            return outer, usage
    except Exception:
        pass

    # 2. Fallback: extract fenced JSON or brace slice
    return _parse_json_blob(text), usage


def _parse_json_blob(text: str) -> Optional[Any]:
    s = (text or "").strip()
    if not s:
        return None
    candidates = []
    for m in re.finditer(r"```(?:json)?\s*([\s\S]*?)\s*```", s):
        candidates.append(m.group(1).strip())
    candidates.append(s)
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        i = s.find(open_ch)
        j = s.rfind(close_ch)
        if i != -1 and j > i:
            candidates.append(s[i : j + 1])
    for cand in candidates:
        try:
            return json.loads(cand)
        except Exception:
            continue
    return None


def build_worker_env() -> Dict[str, str]:
    """Construct clean subscription-only environment with AGENT_BRIDGE_DEPTH=1 and zero paid API keys."""
    env = dict(os.environ)
    env["AGENT_BRIDGE_DEPTH"] = "1"
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "OPENAI_API_KEY", "TAVILY_API_KEY"):
        env.pop(k, None)
    return env


def run_structured_worker(
    *,
    task_kind: str,
    instructions: str,
    payload: Any,
    json_schema: Dict[str, Any],
    model: str = DEFAULT_MODEL,
    effort: str = DEFAULT_EFFORT,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    cache_ttl_s: int = DEFAULT_CACHE_TTL_S,
    force: bool = False,
    agy_bin: Optional[str] = None,
    lock_path: Optional[Path] = None,
    cache_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run a single-turn, schema-enforced, flock-guarded, SHA-256-cached subscription agy worker."""
    payload_str = compact_json_payload(payload, max_chars=MAX_PAYLOAD_CHARS)
    digest = compute_digest(task_kind, payload_str, model, effort)
    est_tok = estimate_tokens(instructions) + estimate_tokens(payload_str)

    if not force:
        cached = get_cached_result(digest, ttl_s=cache_ttl_s, cache_path=cache_path)
        if cached is not None:
            return {
                "ok": True,
                "status": "done",
                "cached": True,
                "digest": digest,
                "task_kind": task_kind,
                "model": cached.get("model", model),
                "stored_at": cached.get("stored_at", ""),
                "est_prompt_tokens": est_tok,
                "result": cached.get("result"),
                "usage": (cached.get("meta") or {}).get("usage") or {},
                "duration_s": 0.0,
            }

    agy = agy_bin or shutil.which("agy")
    if not agy:
        return {
            "ok": False,
            "status": "error",
            "error": "`agy` CLI is not installed on PATH.",
            "task_kind": task_kind,
            "digest": digest,
        }

    lock = SingleFlightLock(lock_path=lock_path)
    if not lock.acquire():
        return {
            "ok": False,
            "status": "busy",
            "error": "Another Command Deck Gemini worker is currently running (single-flight RAM guard active). Retry in a few seconds.",
            "task_kind": task_kind,
            "digest": digest,
        }

    schema_tmp: Optional[Path] = None
    t0 = time.monotonic()
    try:
        full_prompt = (
            f"{instructions.strip()}\n\n"
            "HARD CONSTRAINTS:\n"
            "- Analyze ONLY the inline JSON payload below in a single turn.\n"
            "- Do NOT invoke any tools, read files, browse the web, or run shell commands.\n"
            "- Return ONLY valid JSON matching the provided JSON Schema.\n\n"
            f"INPUT_PAYLOAD_JSON:\n{payload_str}\n"
        )
        sd = _state_dir()
        sd.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, spath = tempfile.mkstemp(prefix=f"schema-{task_kind}-", suffix=".json", dir=str(sd))
        os.close(fd)
        schema_tmp = Path(spath)
        atomic_write_json(schema_tmp, json_schema, mode=0o600)

        cmd = [
            agy,
            "-p",
            full_prompt,
            "--model",
            model,
            "--effort",
            effort,
            "--mode",
            "plan",
            "--disable-slash-commands",
            "--output-format",
            "json",
            "--json-schema",
            str(schema_tmp),
            "--print-timeout",
            f"{int(timeout_s)}s",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=NO_WIN,
            env=build_worker_env(),
            timeout=int(timeout_s) + 25,
        )
        dur = round(time.monotonic() - t0, 1)
        parsed, usage = _extract_json_from_agy_output(proc.stdout)
        if proc.returncode != 0 and parsed is None:
            err_msg = (proc.stderr or proc.stdout or f"agy exited {proc.returncode}").strip()[:400]
            return {
                "ok": False,
                "status": "error",
                "task_kind": task_kind,
                "model": model,
                "digest": digest,
                "duration_s": dur,
                "est_prompt_tokens": est_tok,
                "error": scrub_pii(err_msg),
            }
        if parsed is None:
            return {
                "ok": False,
                "status": "error",
                "task_kind": task_kind,
                "model": model,
                "digest": digest,
                "duration_s": dur,
                "est_prompt_tokens": est_tok,
                "error": "Could not parse structured JSON output from agy worker.",
            }
        store_cached_result(
            digest,
            task_kind,
            parsed,
            model=model,
            meta={"usage": usage, "duration_s": dur, "est_prompt_tokens": est_tok},
            cache_path=cache_path,
        )
        return {
            "ok": True,
            "status": "done",
            "cached": False,
            "task_kind": task_kind,
            "model": model,
            "digest": digest,
            "duration_s": dur,
            "est_prompt_tokens": est_tok,
            "finished_at": _utc_now_iso(),
            "usage": usage,
            "result": parsed,
        }
    except subprocess.TimeoutExpired:
        dur = round(time.monotonic() - t0, 1)
        return {
            "ok": False,
            "status": "error",
            "task_kind": task_kind,
            "model": model,
            "digest": digest,
            "duration_s": dur,
            "est_prompt_tokens": est_tok,
            "error": f"Worker timed out after {dur}s ({model}).",
        }
    finally:
        lock.release()
        if schema_tmp is not None:
            try:
                schema_tmp.unlink(missing_ok=True)
            except Exception:
                pass


def read_job_status(job_path: Path) -> Dict[str, Any]:
    if not job_path.is_file():
        return {"status": "idle"}
    try:
        data = json.loads(job_path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            return {"status": "idle"}
    except Exception:
        return {"status": "idle"}
    if data.get("status") == "running":
        pid = int(data.get("pid") or 0)
        started = float(data.get("started_epoch") or 0.0)
        if started > 0:
            data["elapsed_s"] = round(max(0.0, time.time() - started), 1)
        # A recycled or zombie process id can look alive forever, so the time limit counts too.
        limit = float(data.get("timeout_s") or 600) + 90
        if (pid > 1 and not _pid_alive(pid)) or (started > 0 and time.time() - started > limit):
            data["status"] = "error"
            data["error"] = data.get("error") or "Detached worker exited before writing receipt."
            data["finished_at"] = _utc_now_iso()
            try:
                atomic_write_json(job_path, data)
            except Exception:
                pass
    return data


def start_detached_worker(
    *,
    job_path: Path,
    task_kind: str,
    instructions: str,
    payload: Any,
    json_schema: Dict[str, Any],
    model: str = DEFAULT_MODEL,
    effort: str = DEFAULT_EFFORT,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    cache_ttl_s: int = DEFAULT_CACHE_TTL_S,
    force: bool = False,
    cache_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Return instant cache hit or spawn a detached background agy_worker.py process (never blocks MCP stdio)."""
    payload_str = compact_json_payload(payload, max_chars=MAX_PAYLOAD_CHARS)
    digest = compute_digest(task_kind, payload_str, model, effort)

    if not force:
        cached = get_cached_result(digest, ttl_s=cache_ttl_s, cache_path=cache_path)
        if cached is not None:
            receipt = {
                "ok": True,
                "status": "done",
                "cached": True,
                "task_kind": task_kind,
                "model": cached.get("model", model),
                "digest": digest,
                "finished_at": cached.get("stored_at", _utc_now_iso()),
                "duration_s": 0.0,
                "result": cached.get("result"),
                "usage": (cached.get("meta") or {}).get("usage") or {},
            }
            atomic_write_json(job_path, receipt, mode=0o600)
            return receipt

    cur = read_job_status(job_path)
    if cur.get("status") == "running":
        return {"ok": True, "alreadyRunning": True, **cur}

    spec_path = job_path.with_suffix(".spec.json")
    spec = {
        "job_path": str(job_path),
        "task_kind": task_kind,
        "instructions": instructions,
        "payload": payload,
        "json_schema": json_schema,
        "model": model,
        "effort": effort,
        "timeout_s": timeout_s,
        "cache_ttl_s": cache_ttl_s,
        "force": force,
        "cache_path": str(cache_path) if cache_path else "",
    }
    atomic_write_json(spec_path, spec, mode=0o600)

    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--run-spec", str(spec_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        creationflags=NO_WIN,
        env=build_worker_env(),
    )
    receipt = {
        "ok": True,
        "status": "running",
        "started": True,
        "pid": proc.pid,
        "task_kind": task_kind,
        "model": model,
        "effort": effort,
        "digest": digest,
        "started_at": _utc_now_iso(),
        "started_epoch": time.time(),
        "timeout_s": timeout_s,
        "elapsed_s": 0.0,
    }
    atomic_write_json(job_path, receipt, mode=0o600)
    return receipt


# Ergonomic compatibility wrappers used by Wave 4/5 & v3.1 intelligence workers
read_job = read_job_status


def start_job(
    task_kind: str,
    *,
    prompt: str,
    schema: Dict[str, Any],
    job_path: Path,
    model: str = DEFAULT_MODEL,
    effort: str = DEFAULT_EFFORT,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    cache_ttl_s: int = DEFAULT_CACHE_TTL_S,
    force: bool = False,
    cache_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Convenience wrapper around `start_detached_worker` accepting a single combined prompt."""
    prompt = scrub_pii(prompt)
    payload = {"prompt": prompt}
    if len(prompt) > 1400:
        # The cache key covers only the payload, so it must also identify the part sent as instructions.
        head_id = hashlib.sha256(prompt[:1400].encode("utf-8", errors="replace")).hexdigest()[:16]
        payload = {"promptId": head_id, "promptBody": prompt[1400:]}
    return start_detached_worker(
        job_path=job_path,
        task_kind=task_kind,
        instructions=prompt[:1400],
        payload=payload,
        json_schema=schema,
        model=model,
        effort=effort,
        timeout_s=timeout_s,
        cache_ttl_s=cache_ttl_s,
        force=force,
        cache_path=cache_path,
    )


def _run_spec_file(spec_path: Path) -> int:
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        job_path = Path(spec["job_path"])
        cache_p = Path(spec["cache_path"]) if spec.get("cache_path") else None
        res = run_structured_worker(
            task_kind=spec["task_kind"],
            instructions=spec["instructions"],
            payload=spec["payload"],
            json_schema=spec["json_schema"],
            model=spec.get("model", DEFAULT_MODEL),
            effort=spec.get("effort", DEFAULT_EFFORT),
            timeout_s=int(spec.get("timeout_s", DEFAULT_TIMEOUT_S)),
            cache_ttl_s=int(spec.get("cache_ttl_s", DEFAULT_CACHE_TTL_S)),
            force=bool(spec.get("force", False)),
            cache_path=cache_p,
        )
        atomic_write_json(job_path, res, mode=0o600)
    except Exception as exc:
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            atomic_write_json(
                Path(spec["job_path"]),
                {"ok": False, "status": "error", "error": scrub_pii(str(exc)), "finished_at": _utc_now_iso()},
                mode=0o600,
            )
        except Exception:
            pass
    finally:
        try:
            spec_path.unlink(missing_ok=True)
        except Exception:
            pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Command Deck shared detached agy worker")
    ap.add_argument("--run-spec", type=str, help="Run a detached worker spec JSON file")
    ns = ap.parse_args()
    if ns.run_spec:
        return _run_spec_file(Path(ns.run_spec))
    print(json.dumps({"ok": True, "agyAvailable": bool(shutil.which("agy")), "stateDir": str(_state_dir())}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
