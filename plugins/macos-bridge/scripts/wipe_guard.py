#!/usr/bin/env python3
"""Structural wipe detection shared by the PreToolUse guards.

The guards' regex rules read a command as flat text, so a wrapper such as `bash -c '...'`, a
preceding `cd ~` or a full path (`/usr/bin/rm`) hid a wipe from them. This module splits the
command into clauses the way a shell would, unwraps nested interpreters and prefix commands, follows
`cd`, and reports only two things: a recursive delete of a root, system or home directory, and a raw
write to a whole block device. A delete further down (`rm -rf ~/projects/app/build`) is allowed.

It never asks a question: callers get a deny reason or None. It is a guardrail against accidents,
not a sandbox; code run by another language (`python -c`, a script file) is not inspected.

Plugins install as standalone folders, so this file is copied byte for byte into cortex,
macos-bridge, windows-bridge and omarchy-bridge. cortex/tests/test_wipe_guard.py fails if the
copies differ.
"""
from __future__ import annotations

import base64
import binascii
import os
import re
from typing import Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

WIPE_REASON = "Blocked catastrophic recursive deletion of a root, system or home directory."
DEVICE_REASON = "Blocked raw block-device overwrite."

_MAX_DEPTH = 6

# ---- What counts as a protected target -------------------------------------------------------
# Matched against one whole argument, so only the directory itself, or everything in it, matches.

_TAIL = r"(?:[\\/]+(?:\.?\*|\.{1,2})?)?"


def _home_pattern() -> List[str]:
    home = os.path.expanduser("~").rstrip("\\/")
    parts = [re.escape(p) for p in re.split(r"[\\/]+", home) if p]
    if not parts or home == "~":
        return []
    return [(r"[\\/]+" if home.startswith(("/", "\\")) else "") + r"[\\/]+".join(parts) + _TAIL]


_WIN_VARS = r"(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|HOMEPATH|SystemDrive|ProgramFiles|ProgramData|ALLUSERSPROFILE|HOME)"
_WIN_DIRS = (
    r"(?:Windows(?:[\\/]+(?:System32|SysWOW64))?|Users(?:[\\/]+[^\\/\s]+)?|Program Files(?: \(x86\))?"
    r"|ProgramData|Recovery|Boot|System Volume Information)"
)
_PROTECTED_RE = re.compile(
    "|".join(
        [
            r"[\\/]+(?:\.?\*|\.{1,2})?",
            r"[\\/]+(?:Users|home)(?:[\\/]+[^\\/\s]+)?" + _TAIL,
            r"[\\/]+(?:Applications|System|Library|Volumes|private|bin|boot|dev|efi|etc|lib|lib64|opt|proc|root|sbin|srv|sys|usr|var)"
            + _TAIL,
            r"(?:~[a-z0-9_.-]*|\$(?:HOME|USERPROFILE)|\$\{(?:HOME|USERPROFILE)(?::?[-=?+][^}]*)?\})" + _TAIL,
            r"[a-z]:" + _TAIL,
            r"(?:[a-z]:|(?:/mnt)?/[a-z])[\\/]+" + _WIN_DIRS + _TAIL,
            r"(?:/mnt)?/[a-z]" + _TAIL,  # drive roots in Git Bash (/c) and WSL (/mnt/c)
            r"(?:\$env:" + _WIN_VARS + r"|\$\{env:" + _WIN_VARS + r"\}|%" + _WIN_VARS + r"%)" + _TAIL,
        ]
        + _home_pattern()
    ),
    re.IGNORECASE,
)
_HERE_RE = re.compile(r"\.[\\/]*|(?:\.[\\/]+)?\.?\*")  # `.`, `*`, `./*`, `.*`: all of the current directory
_DEVICE = r"/dev/(?:r?disk\d|sd[a-z]|hd[a-z]|vd[a-z]|nvme\d|mmcblk\d|mapper/)[\w/.-]*"
_REDIRECT_RE = re.compile(r">[>|]?\s*[\"']?" + _DEVICE, re.IGNORECASE)
_DEVICE_RE = re.compile(_DEVICE, re.IGNORECASE)

# ---- Command words ---------------------------------------------------------------------------

_POWERSHELL_DELETES = frozenset({"remove-item", "ri"})
_CMD_DELETES = frozenset({"rmdir", "rd", "del", "erase"})
_DELETES = _POWERSHELL_DELETES | _CMD_DELETES | {"rm"}
_CD_VERBS = frozenset({"cd", "chdir", "pushd", "popd", "set-location", "sl", "push-location", "pop-location"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "su"})
_POWERSHELLS = frozenset({"powershell", "pwsh"})
_EVALS = frozenset({"eval", "iex", "invoke-expression"})
_LISTERS = frozenset({"ls", "dir", "echo", "printf", "get-childitem", "gci"})
# Prefix commands that run the rest of the clause, with the options that take a separate value.
_WRAPPERS: Dict[str, frozenset] = {
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-r", "-t", "-U", "-D", "-C", "-T"}),
    "doas": frozenset({"-u", "-C"}),
    "run0": frozenset({"-u", "--user", "-D"}),
    "pkexec": frozenset({"--user"}),
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "nice": frozenset({"-n"}),
    "ionice": frozenset({"-c", "-n", "-p"}),
    "xargs": frozenset({"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "wsl": frozenset({"-d", "-u", "--distribution", "--user", "--cd"}),
}
_WRAPPERS.update(
    (word, frozenset())
    for word in ("command", "builtin", "exec", "nohup", "setsid", "time", "caffeinate", "busybox", "call",
                 "then", "do", "else", "elif", "if", "while", "until", "!", "{")
)
_SSH_OPTS_WITH_ARG = re.compile(r"-[a-zA-Z]*[bcDEeFIiJLlmOoPpQRSWw]")
_PS_OPTS_WITH_ARG = re.compile(
    r"[-/](?:ExecutionPolicy|ep|ex|WindowStyle|w|InputFormat|OutputFormat|ConfigurationName|WorkingDirectory|wd|Version|v)",
    re.IGNORECASE,
)
_PS_COMMAND_RE = re.compile(r"[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?", re.IGNORECASE)
_PS_ENCODED_RE = re.compile(r"[-/]e(?:c|n(?:c\w*)?)?", re.IGNORECASE)
_PS_RECURSE_RE = re.compile(r"-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?(?::\$?true)?", re.IGNORECASE)
_ASSIGN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.DOTALL)
_TOKEN_RE = re.compile(r"(?:\"[^\"]*\"?|'[^']*'?|[^\s\"'])+")
# find tests that narrow the match, so `find ~ -name .DS_Store -delete` stays usable.
_FIND_FILTER_RE = re.compile(
    r"-(?:i?name|i?path|i?wholename|i?regex|i?lname|empty|size|[acm]time|[acm]min|newer\w*|user|group|perm|inum|links|samefile|nouser|nogroup)"
)


class _Clause(NamedTuple):
    text: str
    sep: str  # the separator in front of it


class _Tok(NamedTuple):
    text: str
    start: int


def _bare(token: str) -> str:
    return token.replace('"', "").replace("'", "")


def _strip_quotes(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1].replace('\\"', '"') if text[0] == '"' else text[1:-1]
    return text


def _clauses(cmd: str) -> List[_Clause]:
    """Split on unquoted ; & | ( ) and newlines. Quoted text stays part of its clause."""
    out: List[_Clause] = []
    cur: List[str] = []
    quote = sep = prev = ""
    for ch in cmd:
        if quote:
            cur.append(ch)
            if ch == quote and not (quote == '"' and prev == "\\"):
                quote = ""
        elif ch in "\"'" and prev != "\\":
            quote = ch
            cur.append(ch)
        elif ch in ";|&\r\n" or (ch in "()" and prev != "\\"):
            text = "".join(cur).strip()
            if text:
                out.append(_Clause(text, sep))
                sep = ch
            else:
                sep += ch
            cur = []
        else:
            cur.append(ch)
        prev = ch
    text = "".join(cur).strip()
    if text:
        out.append(_Clause(text, sep))
    return out


def _quoted_substitutions(cmd: str) -> List[str]:
    """Bodies of `...` and of $(...) inside double quotes. Unquoted $(...) is split by _clauses."""
    out: List[str] = []
    i, n, quote = 0, len(cmd), ""
    while i < n:
        ch = cmd[i]
        if quote == "'":
            quote = "" if ch == "'" else quote
        elif ch == "\\":
            i += 1
        elif ch == "'" and not quote:
            quote = "'"
        elif ch == '"':
            quote = "" if quote else '"'
        elif ch == "`":
            end = cmd.find("`", i + 1)
            if end < 0:
                break
            out.append(cmd[i + 1:end])
            i = end
        elif quote == '"' and cmd.startswith("$(", i):
            depth, j = 1, i + 2
            while j < n and depth:
                depth += {"(": 1, ")": -1}.get(cmd[j], 0)
                j += 1
            out.append(cmd[i + 2:j - 1] if not depth else cmd[i + 2:])
            i = j - 1
        i += 1
    return [s for s in out if s.strip()]


def _verb(token: str) -> str:
    """rm for /bin/rm, \\rm, r''m, C:\\...\\rm.exe and cmd's r^m."""
    bare = _bare(token).replace("^", "")
    name = re.split(r"[\\/]", bare)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _command(clause: str) -> Tuple[str, List[_Tok]]:
    """The command word a clause really runs, and its arguments, past sudo, env, xargs and friends."""
    toks = [_Tok(m.group(0), m.start()) for m in _TOKEN_RE.finditer(clause)]
    i, wrapper = 0, ""
    while i < len(toks):
        text = toks[i].text
        verb = _verb(text)
        if _ASSIGN_RE.fullmatch(text) or (wrapper == "timeout" and re.fullmatch(r"[\d.]+[smhd]?", text)):
            i += 1
            continue
        if verb not in _WRAPPERS:
            return verb, toks[i + 1:]
        wrapper = verb
        i += 1
        while i < len(toks) and toks[i].text.startswith("-"):
            if wrapper == "env" and toks[i].text in ("-S", "--split-string"):
                return "eval", toks[i + 1:]
            i += 2 if toks[i].text in _WRAPPERS[wrapper] else 1
    return "", []


def _nested(clause: str, verb: str, args: Sequence[_Tok], piped: str) -> List[str]:
    """Command lines this clause hands to another interpreter or host."""

    def rest(index: int) -> str:
        return _strip_quotes(clause[args[index].start:]) if index < len(args) else ""

    if verb in _EVALS:
        return [rest(0) or piped]
    if verb in _SHELLS:
        for i, tok in enumerate(args):
            if re.fullmatch(r"-[a-z]*c", tok.text):
                return [_strip_quotes(args[i + 1].text)] if i + 1 < len(args) else []
        return [piped]
    if verb == "cmd":
        for i, tok in enumerate(args):
            m = re.match(r"/[ck](.*)", tok.text, re.IGNORECASE | re.DOTALL)
            if m:
                return [_strip_quotes((m.group(1) + " " + rest(i + 1)).strip())]
        return [piped]
    if verb == "ssh":
        i = 0
        while i < len(args) and args[i].text.startswith("-"):
            i += 2 if _SSH_OPTS_WITH_ARG.fullmatch(args[i].text) else 1
        return [rest(i + 1)]
    if verb in _POWERSHELLS:
        i = 0
        while i < len(args):
            text = _bare(args[i].text)
            if _PS_ENCODED_RE.fullmatch(text):
                try:
                    raw = base64.b64decode(_bare(args[i + 1].text), validate=True)
                    return [raw.decode("utf-16-le")]
                except (IndexError, binascii.Error, ValueError):
                    return []
            if _PS_COMMAND_RE.fullmatch(text):
                return [rest(i + 1)]
            if not text.startswith(("-", "/")):
                return [rest(i)]
            if re.fullmatch(r"[-/]f(?:ile)?", text, re.IGNORECASE):
                return []
            i += 2 if _PS_OPTS_WITH_ARG.fullmatch(text) else 1
        return [piped]
    return []


def _is_target(token: str, here: bool) -> bool:
    bare = _bare(token)
    return bool(_PROTECTED_RE.fullmatch(bare)) or (here and bool(_HERE_RE.fullmatch(bare)))


def _delete_args(verb: str, args: Sequence[str]) -> Tuple[bool, List[str]]:
    recursive, targets, options = False, [], True
    for raw in args:
        arg = _bare(raw)
        if verb in _CMD_DELETES and re.fullmatch(r"/[a-z](?::\S*)?", arg, re.IGNORECASE):
            recursive = recursive or arg.lower() == "/s"
        elif options and arg == "--":
            options = False
        elif options and arg.startswith("-"):
            if verb in _POWERSHELL_DELETES or verb in _CMD_DELETES:
                recursive = recursive or bool(_PS_RECURSE_RE.fullmatch(arg))
            else:
                recursive = recursive or arg == "--recursive" or bool(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*", arg))
            m = re.match(r"-[a-z]+[:=](.+)", arg, re.IGNORECASE)
            if m:
                targets.append(m.group(1))
        else:
            targets.extend(arg.split(",") if verb in _POWERSHELL_DELETES else [arg])
    return recursive, targets


def _clause_reason(verb: str, args: List[str], text: str, before: Tuple[str, List[str]], here: bool) -> Optional[str]:
    bare = [_bare(a) for a in args]
    # Blank out quoted text first, except a quoted device path: `echo "x > /dev/sda"` writes nothing.
    if _REDIRECT_RE.search(re.sub(r"(['\"])(?!/dev/).*?\1", "''", text)):
        return DEVICE_REASON
    if verb == "dd" and any(a.startswith("of=") and _DEVICE_RE.fullmatch(a[3:]) for a in bare):
        return DEVICE_REASON
    if verb in ("tee", "shred") and any(_DEVICE_RE.fullmatch(a) for a in bare):
        return DEVICE_REASON
    if verb in _DELETES:
        recursive, targets = _delete_args(verb, args)
        if recursive and any(_is_target(t, here) for t in targets):
            return WIPE_REASON
        prev_verb, prev_args = before
        filtered = any(re.match(r"-(?:Filter|Include|Exclude)", a, re.IGNORECASE) for a in prev_args)
        if recursive and not targets and prev_verb in _LISTERS and not filtered and any(_is_target(a, here) for a in prev_args):
            return WIPE_REASON  # `ls ~ | xargs rm -rf`, `gci C:\ | Remove-Item -Recurse`
    elif verb == "find":
        starts: List[str] = []
        for a in bare:
            if a.startswith(("-", "!")):
                break
            starts.append(a)
        deletes = "-delete" in bare or any(
            a in ("-exec", "-execdir") and _verb(b) in _DELETES for a, b in zip(bare, bare[1:])
        )
        if deletes and not any(_FIND_FILTER_RE.fullmatch(a) for a in bare):
            if any(_is_target(s, here) for s in starts) or (here and not starts):
                return WIPE_REASON
    elif verb == "rsync":
        plain = [a for a in bare if not a.startswith("-")]
        if any(a.startswith("--del") for a in bare) and len(plain) > 1 and _is_target(plain[-1], here):
            return WIPE_REASON
    return None


def _cd_target(args: Sequence[str]) -> str:
    for a in args:
        bare = _bare(a)
        if bare.lower() == "/d" or (bare.startswith("-") and len(bare) > 1):
            continue
        return bare
    return "~"


def _expand(text: str, names: Dict[str, str]) -> str:
    """Fill in variables assigned earlier in the same command line (D=~; rm -rf $D)."""
    for name, value in names.items():
        text = re.sub(r"\$\{%s\}|\$%s\b" % (name, name), lambda _m: value, text)
    return text


def _walk(cmd: str, here: bool, depth: int) -> Iterator[Tuple[str, str]]:
    """Yield ("nested", command line) for everything unwrapped and ("deny", reason) for each wipe."""
    cmd = re.sub(r"\$\{IFS\}|\$IFS\b", " ", cmd.replace("\\\r\n", " ").replace("\\\n", " "))
    inner = [(s, here) for s in _quoted_substitutions(cmd)]
    names: Dict[str, str] = {}
    before: Tuple[str, List[str]] = ("", [])
    for clause in _clauses(cmd):
        text = _expand(clause.text, names) if names else clause.text
        assigned = _ASSIGN_RE.fullmatch(text)
        if assigned and len(_TOKEN_RE.findall(text)) == 1:
            names[assigned.group(1)] = _bare(assigned.group(2))
            continue
        verb, toks = _command(text)
        args = [t.text for t in toks]
        after_pipe = clause.sep == "|"
        reason = _clause_reason(verb, args, text, before if after_pipe else ("", []), here)
        if reason:
            yield ("deny", reason)
        piped = " ".join(_bare(a) for a in before[1]) if after_pipe and before[0] in ("echo", "printf", "write-output") else ""
        inner.extend((s, here and verb != "ssh") for s in _nested(text, verb, toks, piped) if s.strip())
        if verb in _CD_VERBS:
            here = not verb.startswith("pop") and _is_target(_cd_target(args), here)
        before = (verb, args)
    if depth < _MAX_DEPTH:
        for text, inner_here in inner:
            yield ("nested", text)
            yield from _walk(text, inner_here, depth + 1)


def nested_commands(cmd: str) -> List[str]:
    """Every command line hidden inside cmd (bash -c, powershell -EncodedCommand, ssh, eval, ...)."""
    return [text for kind, text in _walk(cmd, False, 0) if kind == "nested"]


def find_wipe(cmd: str, cwd: str = "") -> Optional[str]:
    """A deny reason when cmd, started in cwd, would wipe a protected directory or a disk."""
    here = bool(cwd) and bool(_PROTECTED_RE.fullmatch(cwd.strip()))
    return next((reason for kind, reason in _walk(cmd, here, 0) if kind == "deny"), None)
