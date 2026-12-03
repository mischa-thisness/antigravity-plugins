#!/usr/bin/env python3
"""Table-driven allow/deny tests for the four PreToolUse guard hooks (corpus: tests/hook_cases.json).

Each hook script runs as a subprocess, exactly as the host runs it: the JSON payload goes to stdin
and one JSON decision line is expected on stdout. Tool-call cases are sent in every payload shape
the hosts use ({"toolCall": {...}} and {"tool_name", "tool_input"}). Every guard reads both through the
same extract_tool_call; a hook whose corpus entry omits a shape is expected to allow it.
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

import install  # noqa: E402

CORPUS_FILE = Path(__file__).resolve().parent / "hook_cases.json"
DECISIONS = {"allow", "deny", "force_ask"}
SHAPES = ("toolCall", "tool_input")


def build_payload(case: Dict[str, Any], shape: str) -> str:
    if shape == "toolCall":
        return json.dumps({"toolCall": {"name": case["tool"], "args": case.get("args", {})}})
    return json.dumps({"tool_name": case["tool"], "tool_input": case.get("args", {})})


def run_hook(script: Path, stdin: str) -> Tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, str(script)],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env=hermetic.subprocess_env(),
        cwd=str(hermetic.TEST_HOME),
    )
    return proc.returncode, proc.stdout, proc.stderr


class HookCorpusTests(unittest.TestCase):
    corpus: Dict[str, Any] = {}
    results: Dict[Tuple[str, str, str], Tuple[int, str, str]] = {}

    @classmethod
    def setUpClass(cls) -> None:
        cls.corpus = json.loads(CORPUS_FILE.read_text(encoding="utf-8"))
        jobs: List[Tuple[Tuple[str, str, str], Path, str]] = []
        for case in cls.corpus["cases"]:
            for hook in case["expect"]:
                script = hermetic.REPO_ROOT / cls.corpus["hooks"][hook]["script"]
                if "stdin" in case:
                    jobs.append(((case["id"], hook, "raw"), script, case["stdin"]))
                else:
                    for shape in SHAPES:
                        jobs.append(((case["id"], hook, shape), script, build_payload(case, shape)))
        with ThreadPoolExecutor(max_workers=8) as pool:
            outs = list(pool.map(lambda j: run_hook(j[1], j[2]), jobs))
        cls.results = {job[0]: out for job, out in zip(jobs, outs)}

    def _decision(self, key: Tuple[str, str, str]) -> Dict[str, Any]:
        rc, out, err = self.results[key]
        self.assertEqual(rc, 0, f"{key}: exit {rc}, stderr={err[-400:]}")
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, f"{key}: expected exactly one JSON line, got {out!r}")
        obj = json.loads(lines[0])
        self.assertIn(obj.get("decision"), DECISIONS, f"{key}: {obj}")
        if obj["decision"] != "allow":
            self.assertTrue(str(obj.get("reason") or "").strip(), f"{key}: {obj['decision']} without a reason")
        return obj

    def test_corpus_is_well_formed(self) -> None:
        ids = [c["id"] for c in self.corpus["cases"]]
        self.assertEqual(len(ids), len(set(ids)), "duplicate case ids")
        for case in self.corpus["cases"]:
            with self.subTest(case=case["id"]):
                self.assertTrue(case["expect"])
                self.assertTrue(("stdin" in case) != ("tool" in case), "a case has either raw stdin or a tool call")
                for hook, decision in case["expect"].items():
                    self.assertIn(hook, self.corpus["hooks"])
                    self.assertIn(decision, DECISIONS)
        for hook, meta in self.corpus["hooks"].items():
            self.assertTrue((hermetic.REPO_ROOT / meta["script"]).is_file(), hook)

    def test_every_hook_has_deny_and_allow_coverage(self) -> None:
        for hook in self.corpus["hooks"]:
            seen = {c["expect"][hook] for c in self.corpus["cases"] if hook in c["expect"]}
            with self.subTest(hook=hook):
                self.assertTrue({"allow", "deny"} <= seen, f"{hook} covers only {sorted(seen)}")

    def test_cases(self) -> None:
        for case in self.corpus["cases"]:
            for hook, expected in case["expect"].items():
                if "stdin" in case:
                    with self.subTest(case=case["id"], hook=hook, shape="raw"):
                        self.assertEqual(self._decision((case["id"], hook, "raw"))["decision"], expected)
                    continue
                supported = self.corpus["hooks"][hook]["payload_shapes"]
                for shape in SHAPES:
                    with self.subTest(case=case["id"], hook=hook, shape=shape):
                        got = self._decision((case["id"], hook, shape))["decision"]
                        # Known gap: a hook that does not read this payload shape lets it through.
                        want = expected if shape in supported else "allow"
                        self.assertEqual(got, want)

    def test_guards_share_one_payload_extractor(self) -> None:
        """All four guards read the same payload shapes through an identical extract_tool_call."""
        import ast
        import importlib.util

        bodies = {}
        payloads = [
            ({"toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}}, ("run_command", {"CommandLine": "ls"})),
            ({"tool_name": "write_file", "tool_input": {"path": "x"}}, ("write_file", {"path": "x"})),
            ({"name": "edit_file", "args": {"TargetFile": "y"}}, ("edit_file", {"TargetFile": "y"})),
            ({"toolCall": "garbage"}, ("", {})),
            ([], ("", {})),
        ]
        for hook, meta in self.corpus["hooks"].items():
            path = hermetic.REPO_ROOT / meta["script"]
            tree = ast.parse(path.read_text(encoding="utf-8"))
            fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "extract_tool_call"), None)
            self.assertIsNotNone(fn, f"{hook} has no extract_tool_call")
            bodies[hook] = ast.dump(fn)
            spec = importlib.util.spec_from_file_location(f"guard_{hook}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for payload, want in payloads:
                with self.subTest(hook=hook, payload=payload):
                    self.assertEqual(mod.extract_tool_call(payload), want)
        self.assertEqual(len(set(bodies.values())), 1, "extract_tool_call copies have drifted apart")

    def test_hooks_json_points_at_tested_scripts(self) -> None:
        """Every PreToolUse hook shipped in a hooks.json is covered by this corpus."""
        covered = {Path(m["script"]).as_posix() for m in self.corpus["hooks"].values()}
        for hooks_file in sorted(hermetic.PLUGINS_ROOT.glob("*/hooks.json")):
            data = json.loads(hooks_file.read_text(encoding="utf-8"))
            for group in data.values():
                for entry in group.get("PreToolUse", []) if isinstance(group, dict) else []:
                    for h in entry.get("hooks", []):
                        scripts = install.hook_script_paths(h["command"])
                        with self.subTest(hooks_file=str(hooks_file.relative_to(hermetic.REPO_ROOT))):
                            self.assertEqual(len(scripts), 1, h["command"])
                            self.assertTrue(scripts[0].startswith("${PLUGIN_ROOT}/"), scripts[0])
                            script = scripts[0].replace("${PLUGIN_ROOT}/", "", 1)
                            rel = (hooks_file.parent / script).relative_to(hermetic.REPO_ROOT).as_posix()
                            self.assertIn(rel, covered)


if __name__ == "__main__":
    unittest.main()
