"""Regression tests for the pre-push hook's secret range and engine-test gates."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_HOOK_SOURCE = _REPO_ROOT / ".githooks" / "pre-push"
_ENGINE_SOURCE = _REPO_ROOT / "engine" / "gravityguard_engine"
_SECRET = "ghp_" + "A" * 36
_ZERO = "0" * 40


def _find_bash():
    if os.name == "nt":
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        for candidate in (
            program_files / "Git" / "bin" / "bash.exe",
            program_files / "Git" / "usr" / "bin" / "bash.exe",
        ):
            if candidate.exists():
                return str(candidate)
    return shutil.which("bash")


_BASH = _find_bash()


@unittest.skipUnless(_BASH, "Git Bash / bash is required for pre-push hook tests")
class PrePushHookTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="gg_prepush_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["USERPROFILE"] = str(self.home)
        self.env["GG_TEST_PYTHON"] = sys.executable
        self.git("init", "-q")
        self.git("config", "user.email", "prepush-test@example.com")
        self.git("config", "user.name", "Pre-Push Test")
        self.git("config", "commit.gpgsign", "false")
        hook = self.repo / ".githooks" / "pre-push"
        hook.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(_HOOK_SOURCE, hook)
        self.hook = hook

    def git(self, *args):
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def write(self, relative, content):
        target = self.repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def commit(self, message, files):
        for relative, content in files.items():
            self.write(relative, content)
        self.git("add", "--", *files.keys())
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD").stdout.strip()

    def install_engine(self):
        target = self.repo / "engine" / "gravityguard_engine"
        shutil.copytree(
            _ENGINE_SOURCE,
            target,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

    def run_hook(self, stdin_text=""):
        proc = subprocess.run(
            [_BASH, str(self.hook)],
            cwd=self.repo,
            env=self.env,
            input=stdin_text.encode("utf-8"),
            capture_output=True,
        )
        proc.stdout = proc.stdout.decode("utf-8", "replace")
        proc.stderr = proc.stderr.decode("utf-8", "replace")
        return proc

    def push_line(self, local_sha, remote_sha, ref="refs/heads/main"):
        return f"{ref} {local_sha} {ref} {remote_sha}\n"

    def test_multicommit_push_blocks_secret_committed_before_head(self):
        self.install_engine()
        base = self.commit("base", {"README.md": "clean base\n"})
        self.commit("add secret", {"leak.txt": _SECRET + "\n"})
        head = self.commit("follow-up", {"notes.txt": "unrelated change\n"})

        proc = self.run_hook(self.push_line(head, base))

        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("Gizli API anahtari", proc.stdout)

    def test_secret_added_then_removed_mid_push_blocks(self):
        self.install_engine()
        base = self.commit("base", {"README.md": "clean base\n"})
        self.commit("add secret", {"leak.txt": _SECRET + "\n"})
        head = self.commit("scrub secret", {"leak.txt": "removed\n"})

        proc = self.run_hook(self.push_line(head, base))

        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("Gizli API anahtari", proc.stdout)

    def test_non_head_branch_push_scans_the_pushed_branch(self):
        self.install_engine()
        base = self.commit("base", {"README.md": "clean base\n"})
        self.git("checkout", "-q", "-b", "feature")
        feature = self.commit("feature secret", {"leak.txt": _SECRET + "\n"})
        self.git("checkout", "-q", "-")
        clean_head = self.git("rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(feature, clean_head)

        proc = self.run_hook(self.push_line(feature, base, ref="refs/heads/feature"))

        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("Gizli API anahtari", proc.stdout)

    def test_python3_only_environment_still_scans_secrets(self):
        self.install_engine()
        shim = self.root / "py3only-bin"
        shim.mkdir()
        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin, "git must be on PATH")
        for name, target in (("git", git_bin), ("python3", sys.executable)):
            wrapper = shim / name
            wrapper.write_text(f'#!/bin/sh\nexec "{Path(target).as_posix()}" "$@"\n', encoding="utf-8")
            wrapper.chmod(0o755)
        env = self.env.copy()
        env["PATH"] = str(shim)
        base = self.commit("base", {"README.md": "clean base\n"})
        self.commit("secret", {"leak.txt": _SECRET + "\n"})
        # HEAD is clean again, so only the python3-driven history scan can catch this push.
        head = self.commit("scrub", {"leak.txt": "removed\n"})

        proc = subprocess.run(
            [_BASH, str(self.hook)],
            cwd=self.repo,
            env=env,
            input=self.push_line(head, base).encode("utf-8"),
            capture_output=True,
        )
        out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")

        self.assertEqual(proc.returncode, 1, out)
        self.assertIn("Gizli API anahtari", out)

    def test_broken_python_alias_falls_back_to_python3(self):
        self.install_engine()
        shim = self.root / "py3broken-bin"
        shim.mkdir()
        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin, "git must be on PATH")
        for name, target in (("git", git_bin), ("python3", sys.executable)):
            wrapper = shim / name
            wrapper.write_text(f'#!/bin/sh\nexec "{Path(target).as_posix()}" "$@"\n', encoding="utf-8")
            wrapper.chmod(0o755)
        broken = shim / "python"
        broken.write_text("#!/bin/sh\necho 'Python was not found' >&2\nexit 9009\n", encoding="utf-8")
        broken.chmod(0o755)
        env = self.env.copy()
        env["PATH"] = str(shim)
        base = self.commit("base", {"README.md": "clean base\n"})
        head = self.commit("clean", {"notes.txt": "clean change\n"})

        proc = subprocess.run(
            [_BASH, str(self.hook)],
            cwd=self.repo,
            env=env,
            input=self.push_line(head, base).encode("utf-8"),
            capture_output=True,
        )
        out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")

        self.assertEqual(proc.returncode, 0, out)

    def test_clean_multicommit_push_passes(self):
        self.install_engine()
        base = self.commit("base", {"README.md": "clean base\n"})
        self.commit("feature one", {"app.py": "VALUE = 1\n"})
        head = self.commit("feature two", {"notes.txt": "clean\n"})

        proc = self.run_hook(self.push_line(head, base))

        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_new_branch_zero_remote_sha_scans_from_merge_base(self):
        self.install_engine()
        # A secret in the already-published base must not be rescanned for a new branch.
        base = self.commit("published base", {"legacy.txt": _SECRET + "\n"})
        self.git("update-ref", "refs/remotes/origin/main", base)
        head = self.commit("new branch work", {"feature.py": "VALUE = 2\n"})

        proc = self.run_hook(self.push_line(head, _ZERO))

        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_new_branch_zero_remote_sha_blocks_new_secret(self):
        self.install_engine()
        base = self.commit("base", {"README.md": "clean base\n"})
        self.git("update-ref", "refs/remotes/origin/main", base)
        head = self.commit("new branch secret", {"leak.txt": _SECRET + "\n"})

        proc = self.run_hook(self.push_line(head, _ZERO))

        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("Gizli API anahtari", proc.stdout)

    def test_new_branch_without_origin_refs_scans_full_history(self):
        self.install_engine()
        self.commit("base", {"README.md": "clean base\n"})
        self.commit("secret", {"leak.txt": _SECRET + "\n"})
        head = self.commit("scrub", {"leak.txt": "removed\n"})

        proc = self.run_hook(self.push_line(head, _ZERO))

        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("Gizli API anahtari", proc.stdout)

    def _node_repo(self, engine_test):
        package = {
            "name": "prepush-engine-gate-test",
            "version": "1.0.0",
            "scripts": {
                "test": "node -e \"console.log('node tests ok')\"",
                "test:engine": "node engine_runner.js",
            },
        }
        runner = (
            "const { spawnSync } = require('child_process');\n"
            "const r = spawnSync(process.env.GG_TEST_PYTHON,\n"
            "  ['-m', 'unittest', 'discover', '-s', 'engine', '-t', 'engine', '-p', 'test_*.py'],\n"
            "  { stdio: 'inherit' });\n"
            "process.exit(r.status === null ? 1 : r.status);\n"
        )
        self.commit(
            "node project",
            {
                "package.json": json.dumps(package, indent=2) + "\n",
                "engine_runner.js": runner,
                "engine/test_engine_health.py": engine_test,
            },
        )

    def test_broken_engine_test_blocks_push(self):
        self._node_repo(
            "import unittest\n"
            "class EngineHealth(unittest.TestCase):\n"
            "    def test_regression(self):\n"
            "        self.fail('intentional engine regression')\n"
        )

        proc = self.run_hook()

        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("test:engine", proc.stdout)

    def test_healthy_engine_test_passes_push(self):
        self._node_repo(
            "import unittest\n"
            "class EngineHealth(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertTrue(True)\n"
        )

        proc = self.run_hook()

        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("test:engine", proc.stdout)


if __name__ == "__main__":
    unittest.main()
