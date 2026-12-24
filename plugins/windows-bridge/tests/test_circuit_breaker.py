"""Windows circuit breaker: a wipe of any user's profile folder is denied, work inside it is not."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import circuit_breaker as cb  # noqa: E402


class ProfileWipeTests(unittest.TestCase):
    def decide(self, cmd):
        return cb.evaluate_tool_call("run_command", {"CommandLine": cmd})[0]

    def test_any_profile_root_is_protected(self):
        for user in ("username", "example.user"):
            for cmd in (rf"Remove-Item -Recurse -Force C:\Users\{user}", rf'rd /s /q "C:\Users\{user}\"', f"rm -rf C:/Users/{user}/*"):
                self.assertEqual(self.decide(cmd), "deny", cmd)

    def test_folders_inside_a_profile_stay_deletable(self):
        for cmd in (r"Remove-Item -Recurse -Force C:\Users\username\Projects\app\dist", r"rd /s /q C:\Users\username\AppData\Local\Temp\x"):
            self.assertEqual(self.decide(cmd), "allow", cmd)


if __name__ == "__main__":
    unittest.main()
