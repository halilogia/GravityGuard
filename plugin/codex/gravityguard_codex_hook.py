#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GravityGuard — OpenAI Codex CLI adapter.

Translates Codex hook events into the engine's (Antigravity) dialect and runs the UNCHANGED engine
(`engine/gravity-validator.py`) as a subprocess, so rules, state files and the audit log behave as under Antigravity.

    PreToolUse (write_file | apply_diff | edit_file | read_file) -> engine PreToolUse payload -> deny / context / allow
    PreToolUse (Bash, separate `"matcher": "Bash"` entry)        -> shell rules + token guard -> deny / context / allow
    Stop (`--stop`)                                              -> engine `--stop` payload  -> block or allow

Fail-open by design: when the engine cannot be started or gives no answer, the tool call proceeds and the reason goes
to stderr. Bash commands get shell rules and token-guard warnings, but files written through a shell are only
backstopped by the Stop hook.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
_DEFAULT_ENGINE = _HERE.parent.parent / "engine" / "gravity-validator.py"
ENGINE_TIMEOUT_SECONDS = 20

# Shared schema classifier is shipped alongside the engine.
sys.path.insert(0, str(_HERE.parent.parent / "engine"))
sys.path.insert(0, str(_HERE.parent))
from gravityguard_hook_safety import failure_response, emit_failure
try:
    from gravityguard_engine.operations import provider_tool_call
except (ImportError, SyntaxError):
    def provider_tool_call(name, args, cwd):
        return {"name": name, "args": args}
try:
    from gravityguard_engine.token_guard import evaluate_read_guard
except (ImportError, SyntaxError):
    def evaluate_read_guard(*_args, **_kwargs):
        return None


def read_bloat_deny(event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Plain reads never reach the engine, so the token guard runs here, in-process."""
    if (event.get("tool_name") or event.get("toolName") or "") not in _READ_TOOLS:
        return None
    tool_input = event.get("tool_input", event.get("toolInput")) or {}
    finding = evaluate_read_guard("read", tool_input, cwd=str(event.get("cwd") or ""))
    if not finding or finding.level != "deny":
        return None
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"[{finding.rule_id}]: {finding.reason}",
    }}

# Codex tool name -> the engine's (Antigravity) tool name.
TOOL_MAP = {
    "write_file": "write_to_file",
    "Write": "write_to_file",
    "apply_diff": "replace_file_content",
    "edit_file": "replace_file_content",
    "Edit": "replace_file_content",
    "read_file": "read_file",
    "Read": "read_file",
}
_READ_TOOLS = {"read_file", "Read"}
_WRITE_TOOLS = {"write_file", "Write"}


def engine_path() -> Path:
    override = os.environ.get("GRAVITYGUARD_ENGINE")
    return Path(override) if override else _DEFAULT_ENGINE


def conversation_id(event: Dict[str, Any]) -> str:
    """Provider-prefixed so a Codex session can never collide with an Antigravity or Claude Code conversation."""
    session = event.get("session_id") or event.get("sessionId")
    return "codex:" + str(session or "default")


def workspace_paths(event: Dict[str, Any]) -> List[str]:
    return [str(event.get("cwd") or os.getcwd())]


def _first(mapping: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if mapping.get(key) is not None:
            return mapping[key]
    return ""


def to_engine_pretool(event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Normalize file schemas; preserve unsupported calls for an explicit deny."""
    name = event.get("tool_name") or event.get("toolName") or ""
    tool_input = event.get("tool_input", event.get("toolInput", {}))
    # A missing path on a bare read conveys no file access to check.
    if name in ("Read", "read_file") and tool_input == {}:
        return None
    call = provider_tool_call(name, tool_input, str(event.get("cwd") or os.getcwd()))
    if call is None:
        return None
    return {
        "toolCall": call,
        "conversationId": conversation_id(event),
        "workspacePaths": workspace_paths(event),
        "cwd": str(event.get("cwd") or os.getcwd()),
    }


def to_engine_stop(event: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "terminationReason": "completed",
        "conversationId": conversation_id(event),
        "workspacePaths": workspace_paths(event),
    }


def from_engine_pretool(answer: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """deny -> Codex deny; an allow that carries a warning -> context for the model only (never an auto-approve)."""
    reason = str(answer.get("reason") or "")
    if answer.get("decision") == "deny":
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}
    if reason:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": reason}}
    return None


def from_engine_stop(answer: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if answer.get("decision") == "continue":
        return {"decision": "block", "reason": str(answer.get("reason") or "")}
    return None


def run_engine(payload: Dict[str, Any], extra_args: Sequence[str] = ()) -> Optional[Dict[str, Any]]:
    """Run the engine; None (with a note on stderr) when it cannot be started or answers with something unreadable."""
    engine = engine_path()
    if not engine.is_file():
        print(f"[GravityGuard Codex adapter] engine not found: {engine} (set GRAVITYGUARD_ENGINE)", file=sys.stderr)
        return None
    try:
        proc = subprocess.run(
            [sys.executable, str(engine), *extra_args],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=ENGINE_TIMEOUT_SECONDS,
            env=dict(os.environ),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[GravityGuard Codex adapter] engine did not run: {exc}", file=sys.stderr)
        return None
    lines = proc.stdout.strip().splitlines()
    try:
        answer = json.loads(lines[-1]) if lines else None
    except ValueError:
        answer = None
    if proc.returncode != 0 or not isinstance(answer, dict) or answer.get("decision") not in ("allow", "deny", "continue"):
        print(f"[GravityGuard Codex adapter] engine gave no readable answer: {proc.stderr.strip()[:300]}", file=sys.stderr)
        return None
    return answer


def handle(event: Dict[str, Any], stop: bool) -> Optional[Dict[str, Any]]:
    """Codex event in, Codex answer out (None = say nothing, let it proceed)."""
    if stop:
        answer = run_engine(to_engine_stop(event), ["--stop"])
        return from_engine_stop(answer) if answer else failure_response(stop=True)
    bloat = read_bloat_deny(event)
    if bloat:
        return bloat
    payload = to_engine_pretool(event)
    if payload is None:
        return None
    answer = run_engine(payload)
    return from_engine_pretool(answer) if answer else failure_response()


def session_start_conversation() -> str:
    """The SessionStart event's session id, or "" when stdin carries no event."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return ""
        event = json.load(sys.stdin)
    except (ValueError, OSError, RecursionError):
        return ""
    ok = isinstance(event, dict) and (event.get("session_id") or event.get("sessionId"))
    return conversation_id(event) if ok else ""


def session_briefing(conversation: str = "") -> Optional[Dict[str, Any]]:
    """SessionStart: the rules Codex tripped most lately, as additionalContext. Silent when there is nothing to say."""
    try:
        from gravityguard_engine.briefing import build_briefing, record_briefing
        text = build_briefing("Codex")
        if text and conversation:  # marks the session so Insights can compare briefed and unbriefed ones
            record_briefing(conversation, text)
    except Exception as err:  # a failure only costs the briefing
        print(f"[GravityGuard Codex adapter] briefing unavailable: {err}", file=sys.stderr)
        return None
    if not text:
        return None
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}


def main(argv: Sequence[str]) -> int:
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    # Fast-exit: if GravityGuard is disabled in Antigravity or paused globally, allow immediately
    try:
        from gravityguard_engine.pause_switch import is_fully_disabled
        disabled, _ = is_fully_disabled()
    except Exception:
        disabled = False
        if os.environ.get("GRAVITYGUARD_DISABLED") in ("1", "true", "TRUE"):
            disabled = True
        else:
            cfg_path = Path.home() / ".gemini" / "config" / "config.json"
            if cfg_path.is_file():
                try:
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        c = json.load(f)
                    disabled = c.get("plugins", {}).get("gravityguard", {}).get("enabled") is False
                except Exception:
                    pass

    if disabled:
        if "--stop" in argv:
            print('{"decision": "allow"}')
        elif not ("--session-start" in argv):
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}))
        return 0

    if "--session-start" in argv:
        result = session_briefing(session_start_conversation())
        if result is not None:
            print(json.dumps(result, ensure_ascii=False))
        return 0
    try:
        event = json.load(sys.stdin)
    except ValueError:
        emit_failure(stop="--stop" in argv)
        return 0
    except RecursionError:
        emit_failure(stop="--stop" in argv)
        print("[GravityGuard Codex adapter] hook payload nested too deeply to parse; letting the call proceed", file=sys.stderr)
        return 0
    if not isinstance(event, dict):
        emit_failure(stop="--stop" in argv)
        return 0
    try:
        result = handle(event, stop="--stop" in argv)
    except Exception as exc:  # fail-open: never wedge the agent on an adapter bug
        print(f"[GravityGuard Codex adapter] unexpected error: {exc}", file=sys.stderr)
        emit_failure(stop="--stop" in argv)
        return 0
    if result is not None:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
