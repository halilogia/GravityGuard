"""Independent Git added-text secret gate for Stop and pre-commit boundaries."""
import subprocess
import re
from pathlib import Path
from .security_rules import check_g0_secret_leak, is_protected_env_file

MAX_SCAN_BYTES = 16 * 1024 * 1024
_PRIVATE_KEY_FILE = re.compile(r"(?:^|[/\\])(?:id_(?:rsa|dsa|ecdsa|ed25519)|\.aws[/\\]credentials)$", re.I)


def _is_binary_chunk(data: bytes) -> bool:
    """True when the leading chunk contains NUL bytes (actual binary asset/media/model)."""
    return b"\x00" in data[:8192]


def _is_protected_path(path: str) -> bool:
    """Live .env files and private key / cloud credential files must never be published, whatever their content."""
    return is_protected_env_file(path) or bool(_PRIVATE_KEY_FILE.search(path))


def _add_unique(findings: list, finding: str) -> None:
    if finding not in findings:
        findings.append(finding)


def _scan_commit_range(git, base: str, target: str) -> list:
    """Scan every commit patch in base..target, not just the net diff.

    A secret added in one commit and removed in a later one leaves base..target clean while it is
    still in the pushed history, so each commit is diffed against its first parent.
    """
    findings = []
    revs = git("rev-list", f"{base}..{target}")
    if revs.returncode:
        return ["[SECURITY_SCAN_UNAVAILABLE]: Could not enumerate commits in the pushed range"]
    scanned = 0
    for sha in revs.stdout.decode("utf-8", "replace").split():
        parent = git("rev-parse", "--verify", "--quiet", f"{sha}^1")
        parent_sha = parent.stdout.decode("utf-8", "replace").strip() if parent.returncode == 0 else ""
        if parent_sha:
            patch_args = ("diff", "--no-ext-diff", "--no-textconv", "--unified=0", parent_sha, sha, "--")
            name_args = ("diff", "--name-only", "-z", parent_sha, sha, "--")
        else:  # root commit: no first parent to diff against
            patch_args = ("diff-tree", "--root", "--no-commit-id", "-p", "--no-ext-diff", "--no-textconv",
                          "--unified=0", sha, "--")
            name_args = ("diff-tree", "--root", "--no-commit-id", "-r", "--name-only", "-z", sha, "--")
        proc = git(*patch_args)
        scanned += len(proc.stdout)
        if proc.returncode or scanned > MAX_SCAN_BYTES:
            return ["[SECURITY_SCAN_UNAVAILABLE]: Git diff failed or exceeded the scan limit"]
        added = "\n".join(line[1:] for line in proc.stdout.decode("utf-8", "replace").splitlines()
                          if line.startswith("+") and not line.startswith("+++"))
        blocked, reason, _ = check_g0_secret_leak(added)
        if blocked:
            _add_unique(findings, f"[G0_SECRET_LEAK]: Git added-text scan: {reason}")
        names = git(*name_args)
        if names.returncode:
            return ["[SECURITY_SCAN_UNAVAILABLE]: Could not list changed files"]
        if any(raw and _is_protected_path(raw.decode("utf-8", "surrogateescape")) for raw in names.stdout.split(b"\0")):
            _add_unique(findings, "[G0_ENV_PROTECTION]: Git change set includes a protected credential file (.env / private key)")
    return findings


def scan_git_secrets(root: Path, staged_only: bool = False, require_repo: bool = False, base: str = "",
                     head: str = "") -> list:
    """Return redacted findings; never place diff/file contents in diagnostics."""
    # Hooks pass a plain string ('.'); joining untracked names onto it crashed and read as a leak.
    root = Path(root)
    def git(*args):
        return subprocess.run(["git", *args], cwd=str(root), capture_output=True, timeout=10)

    try:
        probe = git("rev-parse", "--is-inside-work-tree")
        if probe.returncode != 0:
            return ["[SECURITY_SCAN_UNAVAILABLE]: Not a Git worktree"] if require_repo else []
        findings = []
        if base and not re.fullmatch(r"(?:[a-fA-F0-9]{40}|HEAD\^)", base):
            return ["[SECURITY_SCAN_UNAVAILABLE]: Invalid base revision"]
        if base:
            target = head or "HEAD"
            if not re.fullmatch(r"(?:[a-fA-F0-9]{40}|HEAD)", target):
                return ["[SECURITY_SCAN_UNAVAILABLE]: Invalid target revision"]
            findings.extend(_scan_commit_range(git, base, target))
            return findings
        switches = [("--cached",)] if staged_only else [("--cached",), ()]
        for extra in switches:
            proc = git("diff", *extra, "--no-ext-diff", "--no-textconv", "--unified=0", "--")
            if proc.returncode or len(proc.stdout) > MAX_SCAN_BYTES:
                return ["[SECURITY_SCAN_UNAVAILABLE]: Git diff failed or exceeded the scan limit"]
            added = "\n".join(line[1:] for line in proc.stdout.decode("utf-8", "replace").splitlines()
                              if line.startswith("+") and not line.startswith("+++"))
            blocked, reason, _ = check_g0_secret_leak(added)
            if blocked:
                findings.append(f"[G0_SECRET_LEAK]: Git added-text scan: {reason}")
            names = git("diff", *extra, "--name-only", "-z", "--")
            if names.returncode:
                return ["[SECURITY_SCAN_UNAVAILABLE]: Could not list changed files"]
            if any(raw and _is_protected_path(raw.decode("utf-8", "surrogateescape")) for raw in names.stdout.split(b"\0")):
                findings.append("[G0_ENV_PROTECTION]: Git change set includes a protected credential file (.env / private key)")
        if not staged_only and not base:
            proc = git("ls-files", "--others", "--exclude-standard", "-z")
            if proc.returncode:
                return ["[SECURITY_SCAN_UNAVAILABLE]: Could not enumerate untracked files"]
            for raw in proc.stdout.split(b"\0"):
                if not raw:
                    continue
                file = root / raw.decode("utf-8", "surrogateescape")
                if _is_protected_path(raw.decode("utf-8", "surrogateescape")):
                    findings.append("[G0_ENV_PROTECTION]: Untracked file is a protected credential file (.env / private key)")
                    continue
                if file.is_symlink() or not file.is_file():
                    continue
                with file.open("rb") as fh:
                    head = fh.read(8192)
                    # Even if a file has NUL bytes (e.g. attempted null-byte prefix bypass),
                    # check if the leading chunk with NULs stripped contains a secret!
                    head_clean = head.decode("utf-8", "replace").replace("\x00", "")
                    blocked, reason, _ = check_g0_secret_leak(head_clean)
                    if blocked:
                        findings.append(f"[G0_SECRET_LEAK]: Untracked-file scan: {reason}")
                        continue
                    if _is_binary_chunk(head):
                        continue
                    if file.stat().st_size > MAX_SCAN_BYTES:
                        return ["[SECURITY_SCAN_UNAVAILABLE]: Untracked file exceeds the scan limit"]
                    raw_bytes = head + fh.read()
                text_content = raw_bytes.decode("utf-8", "replace").replace("\x00", "")
                blocked, reason, _ = check_g0_secret_leak(text_content)
                if blocked:
                    findings.append(f"[G0_SECRET_LEAK]: Untracked-file scan: {reason}")
        return findings
    except (OSError, subprocess.SubprocessError):
        return ["[SECURITY_SCAN_UNAVAILABLE]: Git security scan could not complete"]
