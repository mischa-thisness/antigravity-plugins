#!/usr/bin/env python3
"""Omni Studio & OmniNotes backend for Antigravity Command Deck (pure stdlib).

Provides live Omni runtime status, full session transcript streaming, private
local-only OmniNotes (`~/.config/omni/notes.json` + `~/.config/omni/notes.md`),
interactive CRUD, Gemini Helium (`agy`) self-improvement training, Omni desktop
controls, and private Tailscale peer sync across your Omarchy hosts.

NEVER writes user notes into any public repository.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import deck_files


def _runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base:
        getuid = getattr(os, "getuid", None)  # not on Windows
        base = f"/tmp/omni-{getuid()}" if getuid else tempfile.gettempdir()
    return Path(base) / "omni"


def _config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else (Path.home() / ".config")) / "omni"


def _state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else (Path.home() / ".local" / "state")) / "omni"


def notes_json_path() -> Path:
    env_p = os.environ.get("OMNI_NOTES_JSON", "").strip()
    return Path(env_p).expanduser() if env_p else (_config_dir() / "notes.json")


def notes_md_path(json_p: Optional[Path] = None) -> Path:
    env_p = os.environ.get("OMNI_NOTES_MD", "").strip()
    if env_p:
        return Path(env_p).expanduser()
    base = json_p.parent if json_p is not None else _config_dir()
    return base / "notes.md"


def transcripts_dir() -> Path:
    env_p = os.environ.get("OMNI_TRANSCRIPTS_DIR", "").strip()
    return Path(env_p).expanduser() if env_p else (_state_dir() / "transcripts")


def review_queue_path() -> Path:
    env_p = os.environ.get("OMNI_REVIEW_QUEUE", "").strip()
    return Path(env_p).expanduser() if env_p else (_config_dir() / "review-queue.json")


def glossary_txt_path() -> Path:
    env_p = os.environ.get("OMNI_GLOSSARY_TXT", "").strip()
    return Path(env_p).expanduser() if env_p else (_config_dir() / "glossary.txt")


def audit_job_path() -> Path:
    env_p = os.environ.get("OMNI_AUDIT_JOB", "").strip()
    return Path(env_p).expanduser() if env_p else (_state_dir() / "audit-job.json")


def analytics_cache_path() -> Path:
    return _state_dir() / "analytics-cache.json"


def rule_audit_job_path() -> Path:
    return _state_dir() / "rule-audit-job.json"


def bench_job_path() -> Path:
    return _state_dir() / "bench-job.json"


def drills_dir() -> Path:
    return _state_dir() / "drills"


def cluster_trace_job_path() -> Path:
    return _state_dir() / "cluster-trace-job.json"


def _atomic_write_json(path: Path, data: Dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, path)


MAX_JOB_AGE_S = 3600


def read_audit_job(jpath: Optional[Path] = None) -> Dict[str, Any]:
    jp = jpath or audit_job_path()
    if not jp.is_file():
        return {"status": "idle"}
    try:
        data = json.loads(jp.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"status": "idle"}
    except Exception:
        return {"status": "idle"}
    if data.get("status") == "running":
        pid = int(data.get("pid") or 0)
        started = float(data.get("started_epoch") or 0.0)
        if started > 0:
            data["elapsed_s"] = round(max(0.0, time.time() - started), 1)
        # A recycled process id can look alive forever, so also stop believing a job after MAX_JOB_AGE_S.
        if (pid > 1 and not _pid_alive(pid)) or (started > 0 and time.time() - started > MAX_JOB_AGE_S):
            data["status"] = "error"
            data["error"] = data.get("error") or "Background auditor process exited before writing a receipt."
            data["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            try:
                _atomic_write_json(jp, data)
            except Exception:
                pass
    return data


def _default_hex_settings_path() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "hex" / "settings.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "hex" / "settings.json"
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return base / "hex" / "settings.json"


def _iter_hex_vocab_entries(raw: Any) -> List[Tuple[str, List[str]]]:
    """Parse either live Hex `settings.json` list entries or `seed.json` dict entries."""
    out: List[Tuple[str, List[str]]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append((item.strip(), []))
            elif isinstance(item, dict):
                term = str(item.get("term") or "").strip()
                sounds = item.get("sounds_like") or item.get("soundsLike") or []
                if term:
                    out.append((term, sounds if isinstance(sounds, list) else []))
    elif isinstance(raw, dict):
        for term, sounds in raw.items():
            if str(term).strip():
                out.append((str(term).strip(), sounds if isinstance(sounds, list) else []))
    return out


def _cap_aliases(aliases: List[str], *, limit: int = 4) -> List[str]:
    dedup: List[str] = []
    seen_al: set[str] = set()
    for a in aliases:
        lo = a.lower()
        if lo not in seen_al:
            seen_al.add(lo)
            dedup.append(a)
    if len(dedup) <= limit:
        return dedup
    head = limit // 2
    tail = limit - head
    return dedup[:head] + dedup[-tail:]


def load_glossary_details(
    *,
    gtxt_path: Optional[Path] = None,
    cfg_path: Optional[Path] = None,
    hex_seed_path: Optional[Path] = None,
    hex_settings_path: Optional[Path] = None,
    max_terms: int = 120,
) -> Dict[str, Any]:
    """Load full phonetic glossary entries with source attribution and active top-N flags."""
    cdir = _config_dir()
    gtxt = gtxt_path or glossary_txt_path()
    cfg_p = cfg_path or (cdir / "config.json")
    hpath = hex_seed_path or (Path.home() / ".config" / "hex" / "seed.json")
    if hex_settings_path is not None:
        hsettings = hex_settings_path
    elif hex_seed_path is not None:
        # Keep isolated tests passing an explicit temp hex_seed_path hermetic unless settings.json sits beside it
        hsettings = hex_seed_path.with_name("settings.json")
    else:
        hsettings = _default_hex_settings_path()

    by_key: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []

    def _add(term: str, aliases: Optional[List[str]], source: str, removable: bool) -> None:
        t = " ".join(str(term or "").split()).strip()
        if not t or len(t) > 48:
            return
        key = t.lower()
        clean_aliases = _cap_aliases(
            [
                " ".join(str(a).split()).strip()[:32]
                for a in (aliases or [])
                if str(a).strip() and str(a).strip().lower() != key
            ],
            limit=4,
        )
        if key not in by_key:
            order.append(key)
            by_key[key] = {
                "term": t,
                "aliases": clean_aliases,
                "source": source,
                "removable": removable,
            }
        else:
            existing = by_key[key]
            if clean_aliases and len(existing["aliases"]) < 4:
                have = {a.lower() for a in existing["aliases"]}
                for a in clean_aliases:
                    if a.lower() not in have and len(existing["aliases"]) < 4:
                        existing["aliases"].append(a)
                        have.add(a.lower())
            if removable:
                existing["removable"] = True
                if existing["source"] != source:
                    existing["source"] = f"{source} + {existing['source']}"

    if gtxt.is_file():
        try:
            for raw in gtxt.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = raw.strip()
                if not ln or ln.startswith("#"):
                    continue
                if ":" in ln:
                    term, rhs = ln.split(":", 1)
                    _add(term, [p.strip() for p in rhs.split(",") if p.strip()], "omni/glossary.txt", True)
                else:
                    _add(ln, [], "omni/glossary.txt", True)
        except OSError:
            pass

    if cfg_p.is_file():
        try:
            raw_cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            gl = raw_cfg.get("glossary") if isinstance(raw_cfg, dict) else None
            if isinstance(gl, dict):
                for k, v in gl.items():
                    _add(k, v if isinstance(v, list) else [], "omni/config.json", False)
            elif isinstance(gl, list):
                for item in gl:
                    if isinstance(item, str):
                        _add(item, [], "omni/config.json", False)
        except Exception:
            pass

    if hsettings.is_file():
        try:
            hsdata = json.loads(hsettings.read_text(encoding="utf-8"))
            vocab = hsdata.get("vocabulary") if isinstance(hsdata, dict) else None
            for term, sounds in _iter_hex_vocab_entries(vocab):
                _add(term, sounds, "Hex live", False)
        except Exception:
            pass

    if hpath.is_file():
        try:
            hdata = json.loads(hpath.read_text(encoding="utf-8"))
            vocab = hdata.get("vocabulary") if isinstance(hdata, dict) else None
            for term, sounds in _iter_hex_vocab_entries(vocab):
                _add(term, sounds, "Hex seed.json", False)
        except Exception:
            pass

    # Frequency-rank entries against recent Omni transcripts (custom glossary.txt entries kept prioritized)
    term_freq: Dict[str, int] = {}
    try:
        troot = transcripts_dir()
        if troot.is_dir():
            corpus_chunks: List[str] = []
            for fp in sorted(troot.glob("session-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]:
                try:
                    corpus_chunks.append(fp.read_text(encoding="utf-8", errors="replace").lower())
                except OSError:
                    continue
            corpus = "\n".join(corpus_chunks)
            if corpus:
                for k in order:
                    rec = by_key[k]
                    hits = corpus.count(k)
                    for al in rec.get("aliases") or []:
                        hits += corpus.count(al.lower())
                    term_freq[k] = hits
    except Exception:
        pass

    if term_freq:
        order.sort(key=lambda k: (0 if by_key[k].get("removable") else 1, -term_freq.get(k, 0)))

    entries: List[Dict[str, Any]] = []
    prompt_parts: List[str] = []
    for idx, k in enumerate(order):
        rec = dict(by_key[k])
        is_active = idx < max_terms
        rec["active"] = is_active
        rec["rank"] = idx + 1
        rec["mentions"] = term_freq.get(k, 0)
        entries.append(rec)
        if is_active:
            al = rec["aliases"][:4]
            prompt_parts.append(f"{rec['term']} (heard as: {' / '.join(al)})" if al else rec["term"])

    prompt_block = (
        "CUSTOM PHONETIC VOCABULARY (recognize & spell accurately when heard):\n" + "; ".join(prompt_parts)
        if prompt_parts
        else ""
    )
    active_count = min(len(entries), max_terms)
    return {
        "activeCount": active_count,
        "totalCount": len(entries),
        "maxTerms": max_terms,
        "entries": entries,
        "promptBlock": prompt_block,
        "glossaryTxtPath": str(gtxt),
        "hexSettingsPath": str(hsettings),
        "hexSettingsPresent": hsettings.is_file(),
        "hexSeedPath": str(hpath),
        "hexSeedPresent": hpath.is_file(),
    }


def load_review_queue_items(qpath: Optional[Path] = None) -> List[Dict[str, Any]]:
    qp = qpath or review_queue_path()
    if not qp.is_file():
        return []
    try:
        raw = json.loads(qp.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            return list(raw["items"])
    except Exception:
        pass
    return []


def _save_review_queue_items(items: List[Dict[str, Any]], qpath: Optional[Path] = None) -> None:
    qp = qpath or review_queue_path()
    data: Dict[str, Any] = {"version": 1, "next_seq": len(items) + 1, "reviewed_sessions": [], "items": items}
    if qp.is_file():
        try:
            old = json.loads(qp.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                data = old
                data["items"] = items
        except ValueError:
            deck_files.set_aside_unreadable(qp)
        except Exception:
            pass
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    qp.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = qp.with_name(f".queue.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, qp)


def _file_uri(p: Path) -> str:
    try:
        return p.resolve().as_uri()
    except Exception:
        return "file://" + str(p)


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    if os.name == "nt":  # os.kill(pid, 0) would send CTRL_C_EVENT there
        import jit_plugins  # noqa: E402
        return jit_plugins._pid_alive(pid)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _load_local_script(mod_name: str, bin_name: str):
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    candidates = [
        Path.home() / ".local" / "bin" / bin_name,
        Path.home() / "Projects" / "omni" / "bin" / bin_name,
    ]
    found_path = shutil.which(bin_name)
    if found_path:
        candidates.insert(0, Path(found_path))
    for path in candidates:
        if path.is_file():
            try:
                loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
                spec = importlib.util.spec_from_loader(loader.name, loader)
                if spec is None:
                    continue
                mod = importlib.util.module_from_spec(spec)
                sys.modules[loader.name] = mod
                loader.exec_module(mod)
                return mod
            except Exception:
                sys.modules.pop(mod_name, None)
    return None


# ---------------------------------------------------------------------------
# Pure-Stdlib Fallback Notebook (identical schema to bin/omni TrainingNotebook)
# ---------------------------------------------------------------------------

class _FallbackNotebook:
    VALID_KINDS = ("rule", "todo", "bug")
    VALID_STATUSES = ("active", "paused", "done")
    VALID_PRIORITIES = ("P0", "P1", "P2", "P3")

    def __init__(self, json_p: Optional[Path] = None, md_p: Optional[Path] = None) -> None:
        self.json_path = json_p or notes_json_path()
        self.md_path = md_p or notes_md_path(self.json_path)

    def _load(self) -> Dict[str, Any]:
        if not self.json_path.is_file():
            return {"version": 1, "next_seq": 1, "updated_at": "", "notes": []}
        try:
            raw = json.loads(self.json_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("notes"), list):
                raw.setdefault("version", 1)
                raw.setdefault("next_seq", len(raw["notes"]) + 1)
                return raw
        except ValueError:
            deck_files.set_aside_unreadable(self.json_path)
        except Exception:
            pass
        return {"version": 1, "next_seq": 1, "updated_at": "", "notes": []}

    def _save(self, data: Dict[str, Any]) -> None:
        data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.json_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.json_path.with_name(f".notes.{os.getpid()}.tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, self.json_path)

        notes = list(data.get("notes") or [])
        active_rules = [n for n in notes if n.get("kind") == "rule" and n.get("status") == "active"]
        open_items = [n for n in notes if n.get("kind") in ("todo", "bug") and n.get("status") == "active"]
        done_items = [n for n in notes if n.get("status") == "done"]
        lines = [
            "# Omni Training Notes & Improvement Tally",
            "",
            f"_Auto-synced from `{self.json_path.name}` · Updated: {data['updated_at']}_",
            "",
            "## Active Training Rules (Live in Both Brains)",
            "",
        ]
        for n in active_rules:
            lines.append(f"- **`{n['id']}`** `[{n.get('area', 'general')}]` **{n['title']}**")
            if n.get("bad_behavior"):
                lines.append(f"  - Avoid: {n['bad_behavior']}")
            if n.get("good_behavior"):
                lines.append(f"  - Always: {n['good_behavior']}")
        lines.extend(["", "## Open Improvement Tally (`[ ]` To-Dos & Bugs)", ""])
        for n in open_items:
            tag = "BUG" if n.get("kind") == "bug" else "TODO"
            lines.append(f"- [ ] **`{n['id']}`** `[{n.get('priority', 'P2')}][{tag}][{n.get('area', 'general')}]` **{n['title']}**")
            if n.get("bad_behavior"):
                lines.append(f"  - Observed: {n['bad_behavior']}")
            if n.get("good_behavior"):
                lines.append(f"  - Target: {n['good_behavior']}")
        lines.extend(["", "## Resolved Fixes (`[x]`)", ""])
        for n in done_items:
            res = f" — _{n['resolution']}_" if n.get("resolution") else ""
            lines.append(f"- [x] **`{n['id']}`** `[{n.get('area', 'general')}]` {n['title']}{res}")
        lines.append("")
        md_tmp = self.md_path.with_name(f".notes_md.{os.getpid()}.tmp")
        md_tmp.write_text("\n".join(lines), encoding="utf-8")
        os.replace(md_tmp, self.md_path)

    def list_notes(self, *, kind: str = "all", status: str = "all") -> List[Dict[str, Any]]:
        out = []
        for n in self._load().get("notes") or []:
            if kind != "all" and n.get("kind") != kind:
                continue
            if status != "all" and n.get("status") != status:
                continue
            out.append(dict(n))
        return out

    def counts(self) -> Dict[str, int]:
        notes = self.list_notes()
        return {
            "rules_active": sum(1 for n in notes if n.get("kind") == "rule" and n.get("status") == "active"),
            "todos_open": sum(1 for n in notes if n.get("kind") in ("todo", "bug") and n.get("status") == "active"),
            "resolved": sum(1 for n in notes if n.get("status") == "done"),
            "total": len(notes),
        }

    def add_note(
        self,
        *,
        kind: str = "rule",
        title: str,
        good_behavior: str,
        bad_behavior: str = "",
        area: str = "general",
        priority: str = "P2",
        source: str = "command-deck",
    ) -> Dict[str, Any]:
        k = kind.strip().lower() if kind in self.VALID_KINDS else "rule"
        p = priority.strip().upper() if priority.strip().upper() in self.VALID_PRIORITIES else "P2"
        clean_title = " ".join((title or "").split())[:140] or "Training note"
        clean_good = " ".join((good_behavior or "").split())[:360]
        clean_bad = " ".join((bad_behavior or "").split())[:260]
        clean_area = re.sub(r"[^a-z0-9_-]", "", (area or "general").strip().lower())[:24] or "general"
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%S")
        data = self._load()
        notes = data["notes"]
        for ex in notes:
            if ex.get("kind") == k and ex.get("status") == "active" and str(ex.get("title") or "").strip().lower() == clean_title.lower():
                ex["good_behavior"] = clean_good or ex.get("good_behavior", "")
                if clean_bad:
                    ex["bad_behavior"] = clean_bad
                ex["priority"] = p
                ex["area"] = clean_area
                ex["updated_at"] = now_iso
                self._save(data)
                return dict(ex)
        seq = int(data.get("next_seq") or (len(notes) + 1))
        ids = {str(n.get("id") or "") for n in notes}
        while f"N-{seq:03d}" in ids:
            seq += 1
        entry = {
            "id": f"N-{seq:03d}",
            "kind": k,
            "status": "active",
            "priority": p,
            "area": clean_area,
            "title": clean_title,
            "bad_behavior": clean_bad,
            "good_behavior": clean_good,
            "source": source[:48],
            "created_at": now_iso,
            "updated_at": now_iso,
            "resolution": "",
        }
        notes.append(entry)
        data["next_seq"] = seq + 1
        self._save(data)
        return dict(entry)

    def update_note(
        self,
        note_id: str,
        *,
        status: Optional[str] = None,
        resolution: Optional[str] = None,
        good_behavior: Optional[str] = None,
        bad_behavior: Optional[str] = None,
        priority: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        nid = (note_id or "").strip().upper()
        data = self._load()
        notes = data["notes"]
        for idx, n in enumerate(notes):
            if str(n.get("id") or "").upper() != nid:
                continue
            if status and status.strip().lower() == "delete":
                rem = dict(notes.pop(idx))
                rem["status"] = "deleted"
                self._save(data)
                return rem
            if status and status.strip().lower() in self.VALID_STATUSES:
                n["status"] = status.strip().lower()
            if resolution is not None:
                n["resolution"] = " ".join(resolution.split())[:260]
            if good_behavior is not None and good_behavior.strip():
                n["good_behavior"] = " ".join(good_behavior.split())[:360]
            if bad_behavior is not None:
                n["bad_behavior"] = " ".join(bad_behavior.split())[:260]
            if priority and priority.strip().upper() in self.VALID_PRIORITIES:
                n["priority"] = priority.strip().upper()
            n["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._save(data)
            return dict(n)
        return None

    def render_prompt_block(self, *, max_rules: int = 24) -> str:
        rules = self.list_notes(kind="rule", status="active")
        if not rules:
            return ""
        prio_rank = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
        ordered = sorted(
            rules,
            key=lambda r: (prio_rank.get(str(r.get("priority") or "P2").upper(), 2), str(r.get("updated_at") or "")),
        )
        # Keep highest-priority rules first, breaking ties by newest updated_at
        ordered = sorted(
            rules,
            key=lambda r: (prio_rank.get(str(r.get("priority") or "P2").upper(), 2), -len(str(r.get("updated_at") or "")), str(r.get("id") or "")),
        )
        selected = ordered[:max_rules]
        lines = ["LEARNED USER TRAINING RULES & CORRECTIONS (MANDATORY — ALWAYS FOLLOW):"]
        for r in selected:
            avoid = f" Avoid: {r['bad_behavior']}." if r.get("bad_behavior") else ""
            always = f" Always: {r['good_behavior']}" if r.get("good_behavior") else ""
            lines.append(f"- [{r['id']}][{r.get('priority', 'P2')}][{r.get('area', 'general')}] {r['title']}:{avoid}{always}")
        return "\n".join(lines)


def get_notebook(json_p: Optional[Path] = None, md_p: Optional[Path] = None):
    jp = json_p or notes_json_path()
    mp = md_p or notes_md_path(jp)
    omni_mod = _load_local_script("omni_cd_runtime", "omni")
    if omni_mod is not None and hasattr(omni_mod, "TrainingNotebook"):
        return omni_mod.TrainingNotebook(json_path=jp, md_path=mp)
    return _FallbackNotebook(json_p=jp, md_p=mp)


# ---------------------------------------------------------------------------
# Live Runtime & Transcript Inspection
# ---------------------------------------------------------------------------

def read_live_runtime() -> Dict[str, Any]:
    rdir = _runtime_dir()
    sp = rdir / "status.json"
    pp = rdir / "omni.pid"
    hold_p = rdir / "external-voice-hold"
    data: Dict[str, Any] = {}
    if sp.is_file():
        try:
            raw = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}

    pid = int(data.get("pid") or 0)
    if pid <= 1 and pp.is_file():
        try:
            pid = int(pp.read_text(encoding="utf-8").strip())
        except Exception:
            pid = 0

    active = pid > 1 and _pid_alive(pid)
    if not active:
        return {
            "active": False,
            "pid": 0,
            "version": "1.1.0",
            "state": "idle",
            "activeBrain": "Idle",
            "brainTier": "default",
            "statusText": "",
            "lastHeard": "",
            "muted": False,
            "externalVoicePaused": hold_p.exists(),
            "canvasShapes": 0,
            "watchingCondition": "",
            "bgJobs": [],
            "activityLog": [],
            "mode": "foreground",
            "captureBackend": "",
            "captureMs": 0.0,
            "creditUsd": 0.0,
            "omniInstalled": bool(shutil.which("omni") or (Path.home() / ".local" / "bin" / "omni").is_file()),
        }

    return {
        "active": True,
        "pid": pid,
        "version": str(data.get("version") or "1.1.0"),
        "state": str(data.get("state") or "listening"),
        "activeBrain": str(data.get("active_brain") or "3.8 Live"),
        "brainTier": str(data.get("brain_tier") or "default"),
        "statusText": str(data.get("status_text") or ""),
        "lastHeard": str(data.get("last_heard") or ""),
        "muted": bool(data.get("muted", False)),
        "externalVoicePaused": bool(data.get("external_voice_paused", False)) or hold_p.exists(),
        "canvasShapes": int(data.get("canvas_shapes") or 0),
        "watchingCondition": str(data.get("watching_condition") or ""),
        "bgJobs": list(data.get("bg_jobs") or [])[:4],
        "activityLog": list(data.get("activity_log") or [])[-5:],
        "mode": str(data.get("mode") or "foreground"),
        "captureBackend": str(data.get("capture_backend") or ""),
        "captureMs": float(data.get("capture_ms") or 0.0),
        "creditUsd": float(data.get("credit_usd") or 0.0),
        "omniInstalled": True,
    }


def list_transcript_sessions(tdir: Optional[Path] = None) -> List[Dict[str, Any]]:
    root = tdir or transcripts_dir()
    if not root.is_dir():
        return []
    latest_target = ""
    latest_link = root / "latest.jsonl"
    if latest_link.is_symlink() or latest_link.is_file():
        try:
            latest_target = latest_link.resolve().name
        except Exception:
            latest_target = ""
    sessions: List[Dict[str, Any]] = []
    for fp in sorted(root.glob("session-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:25]:
        try:
            st = fp.stat()
            lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
            ev_count = 0
            fric_count = 0
            for ln in lines:
                ln = ln.strip()
                if not ln:
                    continue
                ev_count += 1
                if '"friction":true' in ln or '"friction": true' in ln:
                    fric_count += 1
            md_p = fp.with_suffix(".md")
            sessions.append(
                {
                    "sessionId": fp.stem,
                    "filename": fp.name,
                    "path": str(fp),
                    "mdPath": str(md_p) if md_p.is_file() else "",
                    "mdUri": _file_uri(md_p) if md_p.is_file() else "",
                    "eventCount": ev_count,
                    "frictionCount": fric_count,
                    "mtime": round(st.st_mtime, 1),
                    "mtimeIso": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                    "isLatest": fp.name == latest_target,
                }
            )
        except OSError:
            continue
    return sessions


def read_session_events(
    *,
    session_id: str = "",
    limit: int = 180,
    friction_only: bool = False,
    tdir: Optional[Path] = None,
) -> Tuple[str, List[Dict[str, Any]], Dict[str, int]]:
    root = tdir or transcripts_dir()
    target: Optional[Path] = None
    if session_id:
        safe_id = re.sub(r"[^a-zA-Z0-9_.-]", "", session_id)
        cand = root / (safe_id if safe_id.endswith(".jsonl") else f"{safe_id}.jsonl")
        if cand.is_file():
            target = cand
    if target is None:
        latest = root / "latest.jsonl"
        if latest.is_file():
            target = latest.resolve()
        elif root.is_dir():
            files = sorted(root.glob("session-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
            if files:
                target = files[0]

    stats = {"totalEvents": 0, "frictionEvents": 0, "toolErrors": 0, "spinLoops": 0, "preemptions": 0, "heliumRuns": 0, "userTurns": 0, "omniTurns": 0}
    if target is None or not target.is_file():
        return "", [], stats

    all_events: List[Dict[str, Any]] = []
    for raw in target.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        all_events.append(obj)
        stats["totalEvents"] += 1
        tag = str(obj.get("tag") or "")
        meta = obj.get("meta") if isinstance(obj.get("meta"), dict) else {}
        if obj.get("friction"):
            stats["frictionEvents"] += 1
        if tag == "TOOL_RESULT" and meta.get("ok") is False:
            stats["toolErrors"] += 1
        if meta.get("spin_loop"):
            stats["spinLoops"] += 1
        if tag == "PREEMPT":
            stats["preemptions"] += 1
        if tag == "HELIUM-DONE":
            stats["heliumRuns"] += 1
        if tag == "YOU":
            stats["userTurns"] += 1
        if tag == "OMNI":
            stats["omniTurns"] += 1

    filtered = [e for e in all_events if (not friction_only or e.get("friction"))]
    return target.stem, filtered[-max(1, limit) :], stats


# ---------------------------------------------------------------------------
# Wave 4: 25-Session Quality, 7-Bucket Friction Taxonomy, Rule Health & Drills
# ---------------------------------------------------------------------------

_CORRECTION_RE = re.compile(
    r"\b(?:no[,\s]+(?:wait|stop|don't|that's wrong)|actually[,\s]+|stop\s+(?:clicking|doing|that)|wrong\s+(?:window|button|tab|app))\b",
    re.IGNORECASE,
)
_BG_TASK_ID_RE = re.compile(r"\b(bg-\d+)\b", re.IGNORECASE)
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "then", "than",
    "have", "been", "were", "what", "your", "must", "never", "always", "avoid", "omni",
    "rule", "tool", "user", "after", "before", "only", "just", "over", "under", "should",
}


def _event_epoch_s(ev: Dict[str, Any]) -> Optional[float]:
    meta = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
    imp = str(meta.get("imported_time") or "").strip()
    if imp and re.match(r"^\d{2}:\d{2}:\d{2}$", imp):
        hh, mm, ss = (int(x) for x in imp.split(":"))
        return float(hh * 3600 + mm * 60 + ss)
    ts = ev.get("ts")
    if isinstance(ts, (int, float)) and ts > 0:
        return float(ts)
    tstr = str(ev.get("time") or "").strip()
    if re.match(r"^\d{2}:\d{2}:\d{2}$", tstr):
        hh, mm, ss = (int(x) for x in tstr.split(":"))
        return float(hh * 3600 + mm * 60 + ss)
    return None


def _rule_keywords(rule: Dict[str, Any]) -> set:
    raw = f"{rule.get('title') or ''} {rule.get('bad_behavior') or ''} {rule.get('area') or ''}".lower()
    toks = {t for t in re.findall(r"[a-z0-9_-]{4,}", raw) if t not in _STOPWORDS}
    return toks


def _normalize_cluster_stem(text: str) -> str:
    s = re.sub(r"\(\d+,\s*\d+\)", "(x,y)", str(text or ""))
    s = re.sub(r"\b\d+(?:\.\d+)?\s*(?:ms|s|px|%)\b", "<N>", s, flags=re.IGNORECASE)
    s = re.sub(r"\b[0-9a-f]{8,}\b", "<id>", s, flags=re.IGNORECASE)
    s = " ".join(s.split())
    return s[:96]


def compute_omni_analytics(
    tdir: Optional[Path] = None,
    notes: Optional[List[Dict[str, Any]]] = None,
    *,
    force: bool = False,
) -> Dict[str, Any]:
    """Compute 25-session Quality Score, 7-bucket Friction Taxonomy, Brain Handoff Latency & Recurring Clusters."""
    root = tdir or transcripts_dir()
    files = sorted(root.glob("session-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:25] if root.is_dir() else []
    sig = "|".join(f"{p.name}:{int(p.stat().st_mtime_ns)}:{p.stat().st_size}" for p in files)
    rule_sig = str(len(notes or [])) + ":" + ",".join(str(n.get("id") or "") for n in (notes or []) if n.get("kind") == "rule")
    cache_key = f"{sig}#{rule_sig}"

    cpath = analytics_cache_path()
    use_cache = (tdir is None) and not force
    if use_cache and cpath.is_file():
        try:
            cached = json.loads(cpath.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("cacheKey") == cache_key and isinstance(cached.get("analytics"), dict):
                return cached["analytics"]
        except Exception:
            pass

    active_rules = [n for n in (notes or []) if n.get("kind") == "rule" and n.get("status") == "active"]
    rule_kw_map = [(str(r.get("id") or ""), str(r.get("area") or "general").lower(), _rule_keywords(r)) for r in active_rules]

    taxonomy: Dict[str, int] = {
        "pre_click_veto": 0,
        "spin_loop": 0,
        "tool_timeout_error": 0,
        "stt_barge_or_correction": 0,
        "brain_handoff_latency": 0,
        "capture_ws_stall": 0,
        "repeat_rule_violation": 0,
    }
    handoff_ms: List[float] = []
    quality_series: List[Dict[str, Any]] = []
    session_scores: Dict[str, int] = {}
    clusters: Dict[str, Dict[str, Any]] = {}
    rule_violations: Dict[str, int] = {}
    area_events: Dict[str, int] = {}

    for fp in reversed(files):  # oldest -> newest for sparkline
        evs: List[Dict[str, Any]] = []
        try:
            for raw in fp.read_text(encoding="utf-8", errors="replace").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict):
                        evs.append(obj)
                except json.JSONDecodeError:
                    continue
        except OSError:
            continue

        sess_penalties = 0.0
        sess_fric = 0
        pending_delegates: Dict[str, float] = {}
        pending_fifo: List[float] = []

        for ev in evs:
            tag = str(ev.get("tag") or "")
            txt = str(ev.get("text") or "")
            low = txt.lower()
            meta = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
            is_fric = bool(ev.get("friction"))
            tool_name = str(meta.get("tool") or "")
            ev_t = _event_epoch_s(ev)

            if tag in ("TOOL_CALL", "TOOL_RESULT") and ("delegate" in tool_name.lower() or "delegate_task" in low or "helium" in tool_name.lower()):
                tid = str(meta.get("task_id") or "")
                if not tid:
                    m = _BG_TASK_ID_RE.search(txt)
                    tid = m.group(1).lower() if m else ""
                if ev_t is not None:
                    if tid:
                        pending_delegates.setdefault(tid, ev_t)
                    elif tag == "TOOL_CALL":
                        pending_fifo.append(ev_t)
            elif tag == "HELIUM-DONE":
                tid = str(meta.get("task_id") or "")
                if not tid:
                    m = _BG_TASK_ID_RE.search(txt)
                    tid = m.group(1).lower() if m else ""
                t0 = pending_delegates.pop(tid, None) if tid else None
                if t0 is None and pending_fifo:
                    t0 = pending_fifo.pop(0)
                if t0 is not None and ev_t is not None and ev_t >= t0:
                    dt_ms = (ev_t - t0) * 1000.0
                    if dt_ms <= 600_000:
                        handoff_ms.append(dt_ms)
                        if dt_ms > 20_000:
                            taxonomy["brain_handoff_latency"] += 1
                            sess_penalties += 3.0
                if "timed out" in low:
                    taxonomy["brain_handoff_latency"] += 1
                    sess_penalties += 6.0

            if tool_name:
                area_events[tool_name.lower()] = area_events.get(tool_name.lower(), 0) + 1

            bucket = ""
            if tag == "PREEMPT" or "mouse moved" in low or "preempt" in low or "veto" in low:
                bucket = "pre_click_veto"
                sess_penalties += 6.0
            elif meta.get("spin_loop") or "spin-loop" in low or "spin_loop" in low:
                bucket = "spin_loop"
                sess_penalties += 10.0
            elif (tag == "TOOL_RESULT" and meta.get("ok") is False) or tag == "ERROR" or (is_fric and ("timed out" in low or "failed" in low)):
                if tag in ("FRAME", "WS"):
                    bucket = "capture_ws_stall"
                    sess_penalties += 4.0
                else:
                    bucket = "tool_timeout_error"
                    sess_penalties += 7.0
            elif tag == "BARGE-IN" or (tag == "YOU" and _CORRECTION_RE.search(txt)):
                bucket = "stt_barge_or_correction"
                sess_penalties += 3.0
            elif tag in ("FRAME", "WS") and (is_fric or "disconnected" in low or "skipped" in low or "timed out" in low):
                bucket = "capture_ws_stall"
                sess_penalties += 3.5

            if bucket:
                taxonomy[bucket] += 1
            if is_fric:
                sess_fric += 1
                # Check active-rule violation correlation
                ev_tokens = set(re.findall(r"[a-z0-9_-]{4,}", f"{tag} {tool_name} {txt}".lower()))
                for rid, rarea, rkws in rule_kw_map:
                    if not rkws:
                        continue
                    overlap = len(ev_tokens & rkws)
                    if overlap >= 2 or (rarea != "general" and rarea in ev_tokens and overlap >= 1):
                        rule_violations[rid] = rule_violations.get(rid, 0) + 1
                        taxonomy["repeat_rule_violation"] += 1
                        break
                stem = _normalize_cluster_stem(txt or tag)
                ckey = f"{bucket or 'friction'}:{tool_name or tag}:{stem[:48]}"
                cl = clusters.get(ckey)
                if cl is None:
                    cl = {
                        "key": ckey,
                        "area": bucket or "general",
                        "tool": tool_name or tag,
                        "stem": stem,
                        "count": 0,
                        "sessionIds": set(),
                        "sample": f"[{tag}] {txt[:180]}",
                    }
                    clusters[ckey] = cl
                cl["count"] += 1
                cl["sessionIds"].add(fp.stem)

        q_score = max(0, min(100, int(round(100.0 - min(95.0, sess_penalties)))))
        session_scores[fp.stem] = q_score
        quality_series.append({"sessionId": fp.stem, "quality": q_score, "friction": sess_fric})

    handoff_ms.sort()
    p50_ms = round(handoff_ms[len(handoff_ms) // 2], 1) if handoff_ms else 0.0
    p90_ms = round(handoff_ms[int(len(handoff_ms) * 0.9)], 1) if handoff_ms else 0.0
    avg_q = round(sum(x["quality"] for x in quality_series) / len(quality_series), 1) if quality_series else 100.0

    rec_clusters = [
        {
            "key": c["key"],
            "area": c["area"],
            "tool": c["tool"],
            "stem": c["stem"],
            "count": c["count"],
            "sessions": len(c["sessionIds"]),
            "sample": c["sample"],
        }
        for c in sorted(clusters.values(), key=lambda x: (-x["count"], -len(x["sessionIds"])))[:10]
    ]

    result = {
        "sessionsAnalyzed": len(quality_series),
        "avgQualityScore": avg_q,
        "qualitySeries": quality_series,
        "sessionScores": session_scores,
        "frictionTaxonomy": taxonomy,
        "brainHandoff": {
            "samples": len(handoff_ms),
            "p50Ms": p50_ms,
            "p90Ms": p90_ms,
            "slowCount": sum(1 for x in handoff_ms if x > 20_000),
        },
        "recurringClusters": rec_clusters,
        "ruleViolations": rule_violations,
        "areaEvents": area_events,
    }
    if use_cache:
        try:
            _atomic_write_json(cpath, {"cacheKey": cache_key, "analytics": result})
        except Exception:
            pass
    return result


def audit_rules_health(notes: List[Dict[str, Any]], analytics: Dict[str, Any], *, max_rules: int = 24, soft_token_cap: int = 1200) -> Dict[str, Any]:
    """Attach estTokens, evictedByCap, and effectivenessState to rule notes and return budget summary."""
    prio_rank = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    active_rules = [n for n in notes if n.get("kind") == "rule" and n.get("status") == "active"]
    ordered_active = sorted(
        active_rules,
        key=lambda r: (prio_rank.get(str(r.get("priority") or "P2").upper(), 2), str(r.get("id") or "")),
    )
    active_rank = {str(r.get("id") or ""): idx for idx, r in enumerate(ordered_active)}
    violations = analytics.get("ruleViolations") or {}
    sessions_analyzed = int(analytics.get("sessionsAnalyzed") or 0)

    active_tokens = 0
    evicted_count = 0
    violated_count = 0
    dormant_count = 0

    for n in notes:
        if n.get("kind") != "rule":
            continue
        blob = f"- [{n.get('id')}][{n.get('area', 'general')}] {n.get('title', '')}: {n.get('bad_behavior', '')} {n.get('good_behavior', '')}"
        est_tok = max(8, round(len(blob) / 4))
        n["estTokens"] = est_tok
        rid = str(n.get("id") or "")
        if n.get("status") == "active":
            rank = active_rank.get(rid, 999)
            evicted = rank >= max_rules
            n["evictedByCap"] = evicted
            if evicted:
                evicted_count += 1
            else:
                active_tokens += est_tok
            v_cnt = int(violations.get(rid) or 0)
            if v_cnt > 0:
                n["effectivenessState"] = "violated"
                violated_count += 1
            elif sessions_analyzed >= 3:
                n["effectivenessState"] = "effective"
            elif sessions_analyzed > 0:
                n["effectivenessState"] = "untested"
            else:
                n["effectivenessState"] = "untested"
        else:
            n["evictedByCap"] = False
            n["effectivenessState"] = "dormant"
            dormant_count += 1

    return {
        "activeCount": len(active_rules),
        "maxRules": max_rules,
        "activeTokens": active_tokens,
        "softTokenCap": soft_token_cap,
        "evictedCount": evicted_count,
        "violatedCount": violated_count,
        "dormantCount": dormant_count,
    }


def list_drills(ddir: Optional[Path] = None) -> List[Dict[str, Any]]:
    root = ddir or drills_dir()
    if not root.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for fp in sorted(root.glob("drill-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                out.append(d)
        except Exception:
            continue
    return out


def save_drill_action(args: Dict[str, Any], *, ddir: Optional[Path] = None, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    root = ddir or drills_dir()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    did = f"drill-{int(time.time())}"
    drill = {
        "id": did,
        "title": " ".join(str(args.get("title") or "Replay Drill").split())[:120],
        "area": re.sub(r"[^a-z0-9_-]", "", str(args.get("area") or "general").lower())[:24] or "general",
        "bad_behavior": " ".join(str(args.get("bad_behavior") or "").split())[:260],
        "good_behavior": " ".join(str(args.get("good_behavior") or "").split())[:320],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _atomic_write_json(root / f"{did}.json", drill)
    return {"ok": True, "drill": drill, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def audit_rules_bloat_action(args: Optional[Dict[str, Any]] = None, *, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    """Launch detached $0 Gemini Rule Bloat & Conflict Auditor via agy_worker.py."""
    script_dir = Path(__file__).resolve().parent
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    import agy_worker  # noqa: E402

    nb = get_notebook(json_p=json_p)
    notes = [n for n in nb.list_notes() if n.get("kind") == "rule"]
    analytics = compute_omni_analytics(tdir=tdir, notes=notes)
    health = audit_rules_health(notes, analytics)
    payload = {
        "ruleHealth": health,
        "rules": [
            {
                "id": r.get("id"),
                "priority": r.get("priority"),
                "area": r.get("area"),
                "status": r.get("status"),
                "estTokens": r.get("estTokens"),
                "effectiveness": r.get("effectivenessState"),
                "title": r.get("title"),
                "avoid": str(r.get("bad_behavior") or "")[:140],
                "always": str(r.get("good_behavior") or "")[:180],
            }
            for r in notes[:35]
        ],
    }
    schema = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "conflicts": {"type": "array", "items": {"type": "string"}},
            "merges": {"type": "array", "items": {"type": "string"}},
            "tightenings": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["summary", "conflicts", "merges", "tightenings"],
    }
    prompt = (
        "You are Omni's Prompt Budget & Rule Hygiene Auditor.\n"
        "Inspect the active Omni training rules below (soft cap: 1200 tok / 24 active slots).\n"
        "Identify (1) contradictory rules, (2) redundant rules that can be merged into one tighter rule, "
        "and (3) verbose rules to compress to save per-turn tokens. Return strict JSON matching the schema.\n\n"
        f"RULES_PAYLOAD:\n{json.dumps(payload, ensure_ascii=False)}"
    )
    job = agy_worker.start_job(
        "omni-rule-audit",
        prompt=prompt,
        schema=schema,
        job_path=rule_audit_job_path(),
        model=str((args or {}).get("model") or "gemini-helium-high"),
        effort="high",
        timeout_s=180,
        force=bool((args or {}).get("force", False)),
    )
    return {"ok": bool(job.get("ok", True)), "ruleAuditJob": job, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def trace_cluster_root_cause_action(
    args: Dict[str, Any],
    *,
    omni_src_path: Optional[Path] = None,
    job_path: Optional[Path] = None,
    json_p: Optional[Path] = None,
    tdir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Wave v3.1 (#5): Locate failing symbol in `~/.local/bin/omni` and launch read-only root-cause diff & test synthesizer."""
    script_dir = Path(__file__).resolve().parent
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    import agy_worker  # noqa: E402

    tool = str(args.get("tool") or "").strip()
    area = str(args.get("area") or "general").strip()
    sample = agy_worker.scrub_pii(str(args.get("sample") or args.get("title") or ""))[:260]
    if not tool and not sample:
        return {"ok": False, "error": "tool or sample is required to trace cluster root cause."}

    # Search Omni source for matching tool/error symbol to pin exact file:line context
    src_candidates = [omni_src_path] if omni_src_path else [
        Path.home() / "Projects" / "m-om" / "common" / "bin" / "omni",
        Path.home() / ".local" / "bin" / "omni",
    ]
    src_file = next((p for p in src_candidates if p and p.is_file()), None)
    matched_snippets: List[Dict[str, Any]] = []
    if src_file is not None:
        try:
            lines = src_file.read_text(encoding="utf-8", errors="replace").splitlines()
            # Build search needles from tool name and quoted error codes in sample
            needles = []
            if tool and len(tool) >= 3:
                needles.append(tool)
            for m in re.finditer(r"['\"]([A-Za-z0-9_:-]{4,36})['\"]", sample):
                tok = m.group(1)
                if tok not in ("code", "message", "retryable", "True", "False") and tok not in needles:
                    needles.append(tok)
            for needle in needles[:3]:
                for idx, ln in enumerate(lines):
                    if needle in ln:
                        lo = max(0, idx - 8)
                        hi = min(len(lines), idx + 18)
                        matched_snippets.append({
                            "file": str(src_file),
                            "needle": needle,
                            "line": idx + 1,
                            "excerpt": "\n".join(f"{j + 1}: {lines[j]}" for j in range(lo, hi))[:1800],
                        })
                        break
        except OSError:
            pass

    schema = {
        "type": "object",
        "properties": {
            "rootCause": {"type": "string"},
            "fileLine": {"type": "string"},
            "minimalDiff": {"type": "string"},
            "regressionTestSnippet": {"type": "string"},
            "fixInChatPrompt": {"type": "string"},
        },
        "required": ["rootCause", "fileLine", "minimalDiff", "regressionTestSnippet", "fixInChatPrompt"],
    }
    prompt = (
        "You are Omni's Principal Root-Cause Engineer.\n"
        "A recurring friction cluster occurred in Omni 3.8 Live. Using ONLY the read-only source excerpts below, "
        "pinpoint the exact file:line root cause, draft a minimal unified diff (do NOT edit files), draft a 1-check "
        "deterministic test snippet for `omni-bench --suite regressions`, and write a concise `fixInChatPrompt`.\n"
        "Return strict JSON matching the schema.\n\n"
        f"CLUSTER: tool={tool!r} area={area!r} sample={sample!r}\n"
        f"SOURCE_EXCERPTS:\n{json.dumps(matched_snippets, ensure_ascii=False)}"
    )
    jp = job_path or cluster_trace_job_path()
    if bool(args.get("dry_run", False)):
        return {"ok": True, "dryRun": True, "matchedSnippets": matched_snippets, "sourceFile": str(src_file) if src_file else ""}

    job = agy_worker.start_job(
        f"omni-cluster-trace-{tool or area}",
        prompt=prompt,
        schema=schema,
        job_path=jp,
        model=str(args.get("model") or "gemini-helium-high"),
        effort="high",
        timeout_s=180,
        force=bool(args.get("force", False)),
    )
    return {
        "ok": bool(job.get("ok", True)),
        "matchedSnippets": [{"file": s["file"], "line": s["line"], "needle": s["needle"]} for s in matched_snippets],
        "clusterTraceJob": job,
        "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir),
    }


def run_bench_action(args: Optional[Dict[str, Any]] = None, *, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    a = args or {}
    suite = str(a.get("suite") or "regressions").strip().lower()
    if suite not in ("regressions", "precision", "chaos", "drill"):
        return {"ok": False, "error": f"Unsupported omni-bench suite '{suite}'."}
    jp = bench_job_path()
    if suite == "regressions":
        res = run_regressions_action(a)
        reg = res.get("regressions") or {}
        receipt = {
            "suite": "regressions",
            "status": "done" if res.get("ok") else "error",
            "summary": f"{reg.get('passed', 0)}/{reg.get('total', 0)} PASS ({reg.get('duration_ms', 0)} ms)" if reg else str(res.get("error") or ""),
            "duration_s": round(float(reg.get("duration_ms") or 0) / 1000.0, 2),
            "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            _atomic_write_json(jp, receipt)
        except Exception:
            pass
        res["benchJob"] = receipt
        res["omniStudio"] = build_omni_studio(json_p=json_p, tdir=tdir)
        return res

    bench_bin = shutil.which("omni-bench") or str(Path.home() / ".local" / "bin" / "omni-bench")
    if not Path(bench_bin).is_file():
        return {"ok": False, "error": "omni-bench not found (~/.local/bin/omni-bench)."}
    cur = read_audit_job(jp)
    if cur.get("status") == "running":
        return {"ok": True, "alreadyRunning": True, "benchJob": cur, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}
    job = {
        "suite": suite,
        "status": "running",
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "started_epoch": time.time(),
        "pid": 0,
        "summary": f"Running omni-bench --suite {suite} in isolated nested desktop...",
        "error": "",
    }
    _atomic_write_json(jp, job)
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--run-bench-worker", str(jp), suite],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    job["pid"] = proc.pid
    _atomic_write_json(jp, job)
    return {"ok": True, "started": True, "benchJob": job, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def _execute_bench_worker(job_file: Path, suite: str) -> int:
    try:
        job = json.loads(job_file.read_text(encoding="utf-8"))
    except Exception:
        return 1
    bench_bin = shutil.which("omni-bench") or str(Path.home() / ".local" / "bin" / "omni-bench")
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [bench_bin, "--suite", suite, "--json"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=300,
        )
        dur = round(time.monotonic() - t0, 1)
        job["duration_s"] = dur
        job["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        raw = (proc.stdout or "").strip()
        if proc.returncode == 0:
            job["status"] = "done"
            job["summary"] = raw[-300:] if raw else f"omni-bench --suite {suite} passed in {dur}s"
        else:
            job["status"] = "error"
            job["error"] = (proc.stderr or raw or f"rc={proc.returncode}")[:300]
    except Exception as exc:
        job["status"] = "error"
        job["error"] = f"{type(exc).__name__}: {exc}"
        job["duration_s"] = round(time.monotonic() - t0, 1)
        job["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _atomic_write_json(job_file, job)
    return 0 if job.get("status") == "done" else 1


DEFAULT_AUDIT_MODEL = "gemini-4-neon-xhigh"
DEFAULT_AUDIT_EFFORT = "xhigh"


def discover_fleet_hosts() -> Dict[str, Any]:
    """Return local host plus discovered sibling Omarchy/Linux peers (zero hardcoded private hosts)."""
    local_host = socket.gethostname()
    omni_mod = _load_local_script("omni_cd_runtime", "omni")
    peers: List[Dict[str, Any]] = []
    if omni_mod and hasattr(omni_mod, "discover_configured_peers"):
        try:
            for p in omni_mod.discover_configured_peers():
                peers.append(
                    {
                        "name": str(p.get("name") or ""),
                        "online": bool(p.get("online", False)),
                        "os": str(p.get("os") or "linux"),
                        "aliases": list(p.get("aliases") or []),
                    }
                )
        except Exception:
            peers = []
    return {"localHost": local_host, "peers": peers}


def _is_remote_target(target_host: str) -> bool:
    th = (target_host or "").strip().lower()
    if not th or th in ("local", "this", "self"):
        return False
    return th != socket.gethostname().strip().lower()


def _call_remote_studio(target_host: str, op_req: Dict[str, Any], *, timeout_s: float = 25.0) -> Dict[str, Any]:
    omni_mod = _load_local_script("omni_cd_runtime", "omni")
    if omni_mod is None or not hasattr(omni_mod, "call_peer_rpc"):
        return {"ok": False, "error": "Omni v1.3+ (~/.local/bin/omni) with --remote-rpc is required for remote host control."}
    return omni_mod.call_peer_rpc(target_host, op_req, timeout_s=timeout_s)


def build_omni_studio(
    *,
    session_id: str = "",
    limit: int = 180,
    friction_only: bool = False,
    target_host: str = "local",
    json_p: Optional[Path] = None,
    tdir: Optional[Path] = None,
    qpath: Optional[Path] = None,
) -> Dict[str, Any]:
    local_host = socket.gethostname()
    fleet = discover_fleet_hosts()
    if _is_remote_target(target_host):
        res = _call_remote_studio(
            target_host,
            {
                "op": "studio_action",
                "action": "status",
                "args": {"session_id": session_id, "limit": limit, "friction_only": friction_only},
            },
            timeout_s=18.0,
        )
        if res.get("ok") and isinstance(res.get("omniStudio"), dict):
            st = dict(res["omniStudio"])
            st["localHost"] = local_host
            st["targetHost"] = str(st.get("host") or target_host)
            st["isRemote"] = True
            st["fleet"] = fleet
            st.setdefault("defaultAuditModel", DEFAULT_AUDIT_MODEL)
            st.setdefault("defaultAuditModelLabel", "Gemini Neon (XHigh)")
            return st
        return {
            "ok": False,
            "error": str(res.get("error") or f"Unable to reach peer '{target_host}'."),
            "host": target_host,
            "localHost": local_host,
            "targetHost": target_host,
            "isRemote": True,
            "fleet": fleet,
            "runtime": {"active": False, "state": "offline"},
            "counts": {},
            "notes": [],
            "reviewQueue": [],
            "sessions": [],
            "events": [],
            "transcriptStats": {},
            "defaultAuditModel": DEFAULT_AUDIT_MODEL,
            "defaultAuditModelLabel": "Gemini Neon (XHigh)",
        }

    nb = get_notebook(json_p=json_p)
    notes = nb.list_notes()
    raw_counts = nb.counts()
    queue_items = load_review_queue_items(qpath=qpath)
    glossary_info = load_glossary_details()
    glossary_count = int(glossary_info.get("activeCount") or 0)
    audit_job = read_audit_job()
    counts = {
        "rulesActive": raw_counts.get("rules_active", 0),
        "rulesPaused": sum(1 for n in notes if n.get("kind") == "rule" and n.get("status") == "paused"),
        "todosOpen": sum(1 for n in notes if n.get("kind") == "todo" and n.get("status") == "active"),
        "bugsOpen": sum(1 for n in notes if n.get("kind") == "bug" and n.get("status") == "active"),
        "openTotal": raw_counts.get("todos_open", 0),
        "resolved": raw_counts.get("resolved", 0),
        "total": raw_counts.get("total", len(notes)),
        "reviewQueue": len(queue_items),
        "glossaryTerms": glossary_count,
        "glossaryTotal": int(glossary_info.get("totalCount") or 0),
    }
    sessions = list_transcript_sessions(tdir=tdir)
    analytics = compute_omni_analytics(tdir=tdir, notes=notes)
    rule_health = audit_rules_health(notes, analytics)
    sess_scores = analytics.get("sessionScores") or {}
    for s in sessions:
        if s["sessionId"] in sess_scores:
            s["qualityScore"] = sess_scores[s["sessionId"]]
    sel_id, events, tr_stats = read_session_events(
        session_id=session_id,
        limit=limit,
        friction_only=friction_only,
        tdir=tdir,
    )
    runtime = read_live_runtime()
    return {
        "ok": True,
        "host": local_host,
        "localHost": local_host,
        "targetHost": local_host,
        "isRemote": False,
        "fleet": fleet,
        "defaultAuditModel": DEFAULT_AUDIT_MODEL,
        "defaultAuditModelLabel": "Gemini Neon (XHigh)",
        "runtime": runtime,
        "counts": counts,
        "notes": notes,
        "reviewQueue": queue_items,
        "glossary": glossary_info,
        "auditJob": audit_job,
        "ruleAuditJob": read_audit_job(rule_audit_job_path()),
        "clusterTraceJob": read_audit_job(cluster_trace_job_path()),
        "benchJob": read_audit_job(bench_job_path()),
        "analytics": analytics,
        "ruleHealth": rule_health,
        "drills": list_drills(),
        "promptBlock": nb.render_prompt_block().strip(),
        "notesMdPath": str(nb.md_path),
        "notesMdUri": _file_uri(nb.md_path),
        "notesJsonPath": str(nb.json_path),
        "transcriptsDir": str(tdir or transcripts_dir()),
        "sessions": sessions,
        "selectedSessionId": sel_id,
        "transcriptStats": tr_stats,
        "events": events,
        "privacy": {
            "localOnly": True,
            "excludedFromPublicRepo": True,
            "permissions": "0600",
            "storagePath": str(nb.json_path),
        },
        "agyAvailable": bool(shutil.which("agy")),
    }


def _enrich_remote_studio(res: Dict[str, Any], target_host: str) -> Dict[str, Any]:
    if isinstance(res.get("omniStudio"), dict):
        res["omniStudio"]["localHost"] = socket.gethostname()
        res["omniStudio"]["targetHost"] = str(res["omniStudio"].get("host") or target_host)
        res["omniStudio"]["isRemote"] = True
        res["omniStudio"]["fleet"] = discover_fleet_hosts()
    return res


# ---------------------------------------------------------------------------
# Interactive Actions (Notes CRUD, Neon XHigh Audit, Remote Display & Controls)
# ---------------------------------------------------------------------------

def add_note_action(args: Dict[str, Any], *, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "add_note", "args": args})
        return _enrich_remote_studio(res, th)
    nb = get_notebook(json_p=json_p)
    saved = nb.add_note(
        kind=str(args.get("kind") or "rule"),
        title=str(args.get("title") or "").strip(),
        good_behavior=str(args.get("good_behavior") or "").strip(),
        bad_behavior=str(args.get("bad_behavior") or "").strip(),
        area=str(args.get("area") or "general").strip(),
        priority=str(args.get("priority") or "P2").strip(),
        source=str(args.get("source") or "command-deck").strip(),
    )
    studio = build_omni_studio(
        session_id=str(args.get("session_id") or ""),
        json_p=json_p,
        tdir=tdir,
    )
    return {"ok": True, "saved": saved, "omniStudio": studio}


def update_note_action(args: Dict[str, Any], *, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "update_note", "args": args})
        return _enrich_remote_studio(res, th)
    nb = get_notebook(json_p=json_p)
    updated = nb.update_note(
        str(args.get("note_id") or ""),
        status=str(args.get("status")) if args.get("status") else None,
        resolution=str(args.get("resolution")) if args.get("resolution") is not None else None,
        good_behavior=str(args.get("good_behavior")) if args.get("good_behavior") is not None else None,
        bad_behavior=str(args.get("bad_behavior")) if args.get("bad_behavior") is not None else None,
        priority=str(args.get("priority")) if args.get("priority") else None,
    )
    if updated is None:
        return {"ok": False, "error": f"Note '{args.get('note_id')}' not found."}
    studio = build_omni_studio(
        session_id=str(args.get("session_id") or ""),
        json_p=json_p,
        tdir=tdir,
    )
    return {"ok": True, "updated": updated, "omniStudio": studio}


def train_helium_action(args: Dict[str, Any], *, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "train_helium", "args": args}, timeout_s=25.0)
        return _enrich_remote_studio(res, th)
    omni_mod = _load_local_script("omni_cd_runtime", "omni")
    notes_mod = _load_local_script("omni_notes_cd_runtime", "omni-notes")
    if omni_mod is None or notes_mod is None:
        return {"ok": False, "error": "Omni binaries (~/.local/bin/omni and omni-notes) not installed on this host."}
    model = str(args.get("model") or DEFAULT_AUDIT_MODEL).strip() or DEFAULT_AUDIT_MODEL
    effort = str(args.get("effort") or DEFAULT_AUDIT_EFFORT).strip().lower() or DEFAULT_AUDIT_EFFORT
    apply_notes = bool(args.get("apply", False))
    sid = str(args.get("session_id") or "").strip()
    run_async = bool(args.get("async_job", True))

    root = tdir or transcripts_dir()
    tpath: Optional[Path] = None
    if sid:
        safe_id = re.sub(r"[^a-zA-Z0-9_.-]", "", sid)
        cand = root / (safe_id if safe_id.endswith(".jsonl") else f"{safe_id}.jsonl")
        if cand.is_file():
            tpath = cand
    if tpath is None:
        tpath = notes_mod.latest_transcript_jsonl(omni_mod)
    if tpath is None or not tpath.is_file():
        return {"ok": False, "error": "No Omni session transcript found yet. Run an Omni session first."}

    resolve_fn = getattr(notes_mod, "resolve_audit_model", None)
    if resolve_fn:
        model_id, eff_flag, model_label = resolve_fn(model=model, effort=effort)
    else:
        model_id, eff_flag, model_label = model, effort, model

    jp = audit_job_path()
    if run_async:
        cur = read_audit_job(jp)
        if cur.get("status") == "running":
            studio = build_omni_studio(session_id=sid or tpath.stem, json_p=json_p, tdir=tdir)
            return {"ok": True, "alreadyRunning": True, "auditJob": cur, "omniStudio": studio}
        job_id = f"audit-{int(time.time())}"
        job_data: Dict[str, Any] = {
            "id": job_id,
            "status": "running",
            "host": socket.gethostname(),
            "model": model_id,
            "model_label": model_label,
            "effort": eff_flag,
            "apply": apply_notes,
            "session_id": tpath.stem,
            "transcript": str(tpath),
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "started_epoch": time.time(),
            "elapsed_s": 0.0,
            "pid": 0,
            "proposals": [],
            "applied": [],
            "error": "",
        }
        _atomic_write_json(jp, job_data)
        worker_cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--run-audit-worker",
            str(jp),
        ]
        proc = subprocess.Popen(
            worker_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        job_data["pid"] = proc.pid
        _atomic_write_json(jp, job_data)
        studio = build_omni_studio(session_id=sid or tpath.stem, json_p=json_p, tdir=tdir)
        return {"ok": True, "started": True, "auditJob": job_data, "omniStudio": studio}

    review_fn = getattr(notes_mod, "run_self_review", notes_mod.run_helium_self_review)
    res = review_fn(
        omni_mod,
        transcript_path=tpath,
        model=model_id,
        effort=eff_flag,
        apply_notes=apply_notes,
    )
    job_receipt: Dict[str, Any] = {
        "id": f"audit-{int(time.time())}",
        "status": "done" if res.get("ok") else "error",
        "host": socket.gethostname(),
        "model": res.get("model") or model_id,
        "model_label": res.get("model_label") or model_label,
        "effort": res.get("effort") or eff_flag,
        "apply": apply_notes,
        "session_id": res.get("session_id") or tpath.stem,
        "transcript": str(tpath),
        "events_audited": res.get("events_audited", 0),
        "friction_events": res.get("friction_events", 0),
        "duration_s": res.get("duration_s", 0.0),
        "usage": res.get("usage") or {},
        "raw_excerpt": res.get("raw_excerpt") or "",
        "proposals": [] if apply_notes else (res.get("proposals") or []),
        "applied": res.get("applied") or [],
        "error": res.get("error") or "",
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _atomic_write_json(jp, job_receipt)
    studio = build_omni_studio(session_id=sid or tpath.stem, json_p=json_p, tdir=tdir)
    return {"ok": bool(res.get("ok")), "trainResult": res, "auditJob": job_receipt, "omniStudio": studio}


def _execute_audit_worker(job_file: Path) -> int:
    try:
        job = json.loads(job_file.read_text(encoding="utf-8"))
    except Exception:
        return 1
    omni_mod = _load_local_script("omni_cd_runtime", "omni")
    notes_mod = _load_local_script("omni_notes_cd_runtime", "omni-notes")
    if omni_mod is None or notes_mod is None:
        job["status"] = "error"
        job["error"] = "Omni binaries missing on host."
        job["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _atomic_write_json(job_file, job)
        return 1
    tpath = Path(str(job.get("transcript") or ""))
    apply_notes = bool(job.get("apply", False))
    try:
        review_fn = getattr(notes_mod, "run_self_review", notes_mod.run_helium_self_review)
        res = review_fn(
            omni_mod,
            transcript_path=tpath if tpath.is_file() else None,
            model=str(job.get("model") or DEFAULT_AUDIT_MODEL),
            effort=str(job.get("effort") or DEFAULT_AUDIT_EFFORT),
            apply_notes=apply_notes,
        )
        job["status"] = "done" if res.get("ok") else "error"
        job["model"] = res.get("model") or job.get("model")
        job["model_label"] = res.get("model_label") or job.get("model_label")
        job["events_audited"] = res.get("events_audited", 0)
        job["friction_events"] = res.get("friction_events", 0)
        job["duration_s"] = res.get("duration_s", round(time.time() - float(job.get("started_epoch") or time.time()), 1))
        job["elapsed_s"] = job["duration_s"]
        job["usage"] = res.get("usage") or {}
        job["raw_excerpt"] = res.get("raw_excerpt") or ""
        job["proposals"] = [] if apply_notes else (res.get("proposals") or [])
        job["applied"] = res.get("applied") or []
        job["error"] = res.get("error") or ""
        job["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    except Exception as exc:
        job["status"] = "error"
        job["error"] = f"{type(exc).__name__}: {exc}"
        job["duration_s"] = round(time.time() - float(job.get("started_epoch") or time.time()), 1)
        job["elapsed_s"] = job["duration_s"]
        job["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _atomic_write_json(job_file, job)
    return 0 if job.get("status") == "done" else 1


def accept_audit_proposal_action(args: Dict[str, Any], *, json_p: Optional[Path] = None, tdir: Optional[Path] = None, jpath: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "accept_audit_proposal", "args": args})
        return _enrich_remote_studio(res, th)
    idx = int(args.get("proposal_index", -1))
    jp = jpath or audit_job_path()
    job = read_audit_job(jp)
    props = list(job.get("proposals") or [])
    if idx < 0 or idx >= len(props):
        return {"ok": False, "error": "Audit proposal index out of range."}
    prop = props.pop(idx)
    nb = get_notebook(json_p=json_p)
    saved = nb.add_note(
        kind=str(prop.get("kind") or "rule"),
        title=str(prop.get("title") or ""),
        good_behavior=str(prop.get("good_behavior") or ""),
        bad_behavior=str(prop.get("bad_behavior") or ""),
        area=str(prop.get("area") or "general"),
        priority=str(prop.get("priority") or "P2"),
        source=f"audit:{job.get('session_id') or 'neon'}",
    )
    job["proposals"] = props
    applied = list(job.get("applied") or [])
    applied.append(saved)
    job["applied"] = applied
    _atomic_write_json(jp, job)
    return {"ok": True, "saved": saved, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def dismiss_audit_proposal_action(args: Dict[str, Any], *, json_p: Optional[Path] = None, tdir: Optional[Path] = None, jpath: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "dismiss_audit_proposal", "args": args})
        return _enrich_remote_studio(res, th)
    idx = int(args.get("proposal_index", -1))
    jp = jpath or audit_job_path()
    job = read_audit_job(jp)
    props = list(job.get("proposals") or [])
    if idx < 0 or idx >= len(props):
        return {"ok": False, "error": "Audit proposal index out of range."}
    props.pop(idx)
    job["proposals"] = props
    _atomic_write_json(jp, job)
    return {"ok": True, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def clear_audit_job_action(args: Optional[Dict[str, Any]] = None, *, json_p: Optional[Path] = None, tdir: Optional[Path] = None, jpath: Optional[Path] = None) -> Dict[str, Any]:
    th = str((args or {}).get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "clear_audit_job", "args": args or {}})
        return _enrich_remote_studio(res, th)
    jp = jpath or audit_job_path()
    if jp.is_file():
        try:
            jp.unlink()
        except OSError:
            pass
    return {"ok": True, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def add_glossary_term_action(args: Dict[str, Any], *, gtxt_path: Optional[Path] = None, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "add_glossary", "args": args})
        return _enrich_remote_studio(res, th)
    term = " ".join(str(args.get("term") or "").split()).strip()[:48]
    if not term:
        return {"ok": False, "error": "Glossary term is required."}
    raw_al = args.get("aliases") or ""
    if isinstance(raw_al, list):
        aliases = [" ".join(str(a).split()).strip()[:32] for a in raw_al if str(a).strip()]
    else:
        aliases = [" ".join(p.split()).strip()[:32] for p in str(raw_al).split(",") if p.strip()]
    aliases = [a for a in aliases if a.lower() != term.lower()][:4]

    gp = gtxt_path or glossary_txt_path()
    gp.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lines: List[str] = []
    if gp.is_file():
        lines = gp.read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        lines = ["# Private local Omni phonetic glossary (term: alias1, alias2)"]
    new_line = f"{term}: {', '.join(aliases)}" if aliases else term
    replaced = False
    out_lines: List[str] = []
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#"):
            existing_term = (s.split(":", 1)[0] if ":" in s else s).strip()
            if existing_term.lower() == term.lower():
                out_lines.append(new_line)
                replaced = True
                continue
        out_lines.append(ln)
    if not replaced:
        out_lines.append(new_line)
    tmp = gp.with_name(f".glossary.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, ("\n".join(out_lines) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, gp)
    return {"ok": True, "savedTerm": term, "aliases": aliases, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def delete_glossary_term_action(args: Dict[str, Any], *, gtxt_path: Optional[Path] = None, json_p: Optional[Path] = None, tdir: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "delete_glossary", "args": args})
        return _enrich_remote_studio(res, th)
    term = " ".join(str(args.get("term") or "").split()).strip()
    gp = gtxt_path or glossary_txt_path()
    if not term or not gp.is_file():
        return {"ok": False, "error": f"Custom glossary term '{term}' not found in ~/.config/omni/glossary.txt."}
    lines = gp.read_text(encoding="utf-8", errors="replace").splitlines()
    out_lines: List[str] = []
    removed = False
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#"):
            existing_term = (s.split(":", 1)[0] if ":" in s else s).strip()
            if existing_term.lower() == term.lower():
                removed = True
                continue
        out_lines.append(ln)
    if not removed:
        return {"ok": False, "error": f"'{term}' is not a custom entry in glossary.txt (Hex live / seed.json entries are edited in Hex Dictation)."}
    tmp = gp.with_name(f".glossary.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, ("\n".join(out_lines) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, gp)
    return {"ok": True, "deletedTerm": term, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir)}


def control_omni_action(args: Dict[str, Any]) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "control", "args": args}, timeout_s=18.0)
        return _enrich_remote_studio(res, th)
    cmd_name = str(args.get("command") or "").strip().lower()
    allowed = {"live", "sandbox", "stop", "abort", "mute", "clear-canvas"}
    if cmd_name not in allowed:
        return {"ok": False, "error": f"Unsupported control command '{cmd_name}'. Allowed: {sorted(allowed)}"}
    toggle_bin = shutil.which("omni-toggle") or str(Path.home() / ".local" / "bin" / "omni-toggle")
    if not Path(toggle_bin).is_file():
        return {"ok": False, "error": "omni-toggle not found (~/.local/bin/omni-toggle)."}
    try:
        subprocess.run(
            [toggle_bin, cmd_name],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        time.sleep(0.25)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "command": cmd_name, "omniStudio": build_omni_studio()}


def sync_notes_peer_action() -> Dict[str, Any]:
    """Privately mirror local ~/.config/omni/notes.{json,md} to sibling Omarchy peer over Tailscale."""
    nb = get_notebook()
    if not nb.json_path.is_file():
        return {"ok": False, "error": "No local notes.json found to sync."}
    local_host = socket.gethostname().lower()
    peer_host = "linux-arm-host" if "legion" in local_host else "linux-x86-host"
    ts_bin = shutil.which("tailscale")
    if not ts_bin:
        return {"ok": False, "error": "tailscale CLI not available."}
    try:
        raw = subprocess.check_output([ts_bin, "status", "--json"], text=True, timeout=6)
        st = json.loads(raw)
        peer_ip = ""
        for p in (st.get("Peer") or {}).values():
            if str(p.get("HostName") or "").lower() == peer_host and p.get("Online"):
                ips = p.get("TailscaleIPs") or []
                if ips:
                    peer_ip = str(ips[0])
                    break
        if not peer_ip:
            return {"ok": False, "error": f"Peer '{peer_host}' is not online on Tailscale."}
        subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", f"{peer_ip}", "mkdir -p ~/.config/omni"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        files = [str(nb.json_path)]
        if nb.md_path.is_file():
            files.append(str(nb.md_path))
        rq_p = review_queue_path()
        if rq_p.is_file():
            files.append(str(rq_p))
        gl_p = glossary_txt_path()
        if gl_p.is_file():
            files.append(str(gl_p))
        subprocess.run(
            ["scp", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-q", *files, f"{peer_ip}:~/.config/omni/"],
            capture_output=True,
            text=True,
            timeout=12,
            check=True,
        )
        return {"ok": True, "peer": peer_host, "syncedFiles": [Path(f).name for f in files], "omniStudio": build_omni_studio()}
    except Exception as exc:
        return {"ok": False, "error": f"Private peer sync failed: {exc}"}


def accept_queue_action(args: Dict[str, Any], *, json_p: Optional[Path] = None, tdir: Optional[Path] = None, qpath: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "accept_queue", "args": args})
        return _enrich_remote_studio(res, th)
    qid = str(args.get("queue_id") or "").strip().upper()
    items = load_review_queue_items(qpath=qpath)
    picked = next((i for i in items if str(i.get("id") or "").upper() == qid), None)
    if picked is None:
        return {"ok": False, "error": f"Queued proposal '{qid}' not found."}
    nb = get_notebook(json_p=json_p)
    saved = nb.add_note(
        kind=str(picked.get("kind") or "rule"),
        title=str(picked.get("title") or ""),
        good_behavior=str(picked.get("good_behavior") or ""),
        bad_behavior=str(picked.get("bad_behavior") or ""),
        area=str(picked.get("area") or "general"),
        priority=str(picked.get("priority") or "P2"),
        source=f"queue:{picked.get('source_session') or qid}",
    )
    remaining = [i for i in items if str(i.get("id") or "").upper() != qid]
    _save_review_queue_items(remaining, qpath=qpath)
    return {"ok": True, "saved": saved, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir, qpath=qpath)}


def dismiss_queue_action(args: Dict[str, Any], *, json_p: Optional[Path] = None, tdir: Optional[Path] = None, qpath: Optional[Path] = None) -> Dict[str, Any]:
    th = str(args.get("target_host") or "local").strip()
    if _is_remote_target(th):
        res = _call_remote_studio(th, {"op": "studio_action", "action": "dismiss_queue", "args": args})
        return _enrich_remote_studio(res, th)
    qid = str(args.get("queue_id") or "").strip().upper()
    items = load_review_queue_items(qpath=qpath)
    remaining = [i for i in items if str(i.get("id") or "").upper() != qid]
    if len(remaining) == len(items):
        return {"ok": False, "error": f"Queued proposal '{qid}' not found."}
    _save_review_queue_items(remaining, qpath=qpath)
    return {"ok": True, "dismissed": qid, "omniStudio": build_omni_studio(json_p=json_p, tdir=tdir, qpath=qpath)}


def run_regressions_action(args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    th = str((args or {}).get("target_host") or "local").strip()
    if _is_remote_target(th):
        return _call_remote_studio(th, {"op": "regressions"}, timeout_s=30.0)
    bench_bin = shutil.which("omni-bench") or str(Path.home() / ".local" / "bin" / "omni-bench")
    if not Path(bench_bin).is_file():
        return {"ok": False, "error": "omni-bench not found (~/.local/bin/omni-bench)."}
    try:
        proc = subprocess.run(
            [bench_bin, "--suite", "regressions", "--json"],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        raw = (proc.stdout or "").strip()
        start = raw.find("{")
        if start != -1:
            reg = json.loads(raw[start:])
            reg.setdefault("host", socket.gethostname())
            return {"ok": bool(reg.get("ok")), "regressions": reg}
        return {"ok": False, "error": (proc.stderr or raw or f"rc={proc.returncode}")[:240]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def capture_screen_action(args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Capture a live JPEG preview of either the local display or a sibling peer's display."""
    a = args or {}
    th = str(a.get("target_host") or "local").strip()
    req = {
        "op": "screen",
        "max_edge": max(320, min(1600, int(a.get("max_edge") or 1200))),
        "quality": max(40, min(85, int(a.get("quality") or 66))),
    }
    if _is_remote_target(th):
        res = _call_remote_studio(th, req, timeout_s=15.0)
    else:
        omni_mod = _load_local_script("omni_cd_runtime", "omni")
        if omni_mod is None or not hasattr(omni_mod, "handle_remote_rpc"):
            return {"ok": False, "error": "Omni v1.3+ (~/.local/bin/omni) required for live display capture."}
        res = omni_mod.handle_remote_rpc(req)
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "Display capture failed."), "host": th}
    jb64 = str(res.pop("jpeg_b64", "") or "")
    res["dataUrl"] = f"data:image/jpeg;base64,{jb64}" if jb64 else ""
    res["capturedAt"] = time.strftime("%H:%M:%S")
    return {"ok": True, "screen": res}


def interact_screen_action(args: Dict[str, Any]) -> Dict[str, Any]:
    """Send click/type/key/draw/panel/launch directly to the local or remote peer display."""
    th = str(args.get("target_host") or "local").strip()
    op = str(args.get("interact_op") or args.get("op") or "").strip().lower()
    if op not in ("click", "type", "key", "draw", "panel", "launch"):
        return {"ok": False, "error": f"Unsupported interact_op '{op}'."}
    req: Dict[str, Any] = {"op": op}
    for k in ("x", "y", "button", "double", "text", "combos", "label", "shape", "panel", "command"):
        if k in args and args[k] is not None:
            req[k] = args[k]
    if _is_remote_target(th):
        res = _call_remote_studio(th, req, timeout_s=15.0)
    else:
        omni_mod = _load_local_script("omni_cd_runtime", "omni")
        if omni_mod is None or not hasattr(omni_mod, "handle_remote_rpc"):
            return {"ok": False, "error": "Omni v1.3+ (~/.local/bin/omni) required for display interaction."}
        res = omni_mod.handle_remote_rpc(req)
    out: Dict[str, Any] = {"ok": bool(res.get("ok")), "result": res, "error": res.get("error")}
    if res.get("ok") and bool(args.get("refresh_screen", True)):
        time.sleep(0.22)
        cap = capture_screen_action({"target_host": th, "max_edge": 1200, "quality": 66})
        if cap.get("ok"):
            out["screen"] = cap["screen"]
    return out


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--run-audit-worker":
        raise SystemExit(_execute_audit_worker(Path(sys.argv[2])))
    if len(sys.argv) >= 4 and sys.argv[1] == "--run-bench-worker":
        raise SystemExit(_execute_bench_worker(Path(sys.argv[2]), sys.argv[3]))
