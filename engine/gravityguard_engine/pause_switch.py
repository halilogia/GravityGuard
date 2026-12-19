"""User-owned pause switch: while active, rejections other than the mandatory security floor become allow + note.

The flag lives in the user's home (outside every project and outside the agent-writable plugin tree), so only the
human CLI/UI turns it on. It always expires (default 2 h, max 8 h) so it cannot be forgotten.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

DEFAULT_MINUTES = 120
MAX_MINUTES = 480
# Never relaxed by a pause, on top of policy_integrity.MANDATORY_RULES.
ALWAYS_ON = frozenset(("FINAL_SECURITY_SCAN",))
_RULE_IN_REASON = re.compile(r"\[([A-Z][A-Z0-9_]+)\]")


def flag_path() -> Path:
    override = os.environ.get("GRAVITYGUARD_PAUSE_FILE")
    return Path(override) if override else Path.home() / ".gravityguard" / "pause.json"


def pause(minutes: int = DEFAULT_MINUTES, reason: str = "", now: float | None = None) -> dict:
    minutes = max(1, min(int(minutes), MAX_MINUTES))
    start = time.time() if now is None else now
    state = {"until": start + minutes * 60, "minutes": minutes, "reason": reason[:200], "since": start}
    path = flag_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    return state


def resume() -> bool:
    try:
        flag_path().unlink()
        return True
    except OSError:
        return False


def status(now: float | None = None) -> dict | None:
    """The active pause state with `remaining` seconds, or None (missing, unreadable or expired)."""
    try:
        state = json.loads(flag_path().read_text(encoding="utf-8"))
        until = float(state["until"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    left = until - (time.time() if now is None else now)
    if left <= 0:
        return None
    state["remaining"] = int(left)
    return state


def relax_output(out: str, floor: frozenset) -> str:
    """Turn a non-mandatory rejection into an allow that still states what the rule would have said."""
    try:
        data = json.loads(out)
    except ValueError:
        return out
    if not isinstance(data, dict) or data.get("decision") not in ("deny", "block", "continue"):
        return out
    reason = str(data.get("reason", ""))
    match = _RULE_IN_REASON.search(reason)
    rule = match.group(1) if match else ""
    if rule in floor or rule in ALWAYS_ON or rule == "GUARD_UNAVAILABLE":
        return out
    return json.dumps({"decision": "allow", "reason": f"[GG_PAUSED] {reason}"})


def disabled_flag_path() -> Path:
    override = os.environ.get("GRAVITYGUARD_DISABLED_FILE")
    return Path(override) if override else Path.home() / ".gravityguard" / "disabled"


def antigravity_config_path() -> Path:
    override = os.environ.get("GRAVITYGUARD_ANTIGRAVITY_CONFIG")
    return Path(override) if override else Path.home() / ".gemini" / "config" / "config.json"


def set_antigravity_plugin_enabled(enabled: bool) -> bool:
    try:
        cfg_path = antigravity_config_path()
        cfg = {}
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                cfg = {}
        if not isinstance(cfg, dict):
            cfg = {}
        plugins = cfg.setdefault("plugins", {})
        if not isinstance(plugins, dict):
            plugins = {}
            cfg["plugins"] = plugins
        gg = plugins.setdefault("gravityguard", {})
        if not isinstance(gg, dict):
            gg = {}
            plugins["gravityguard"] = gg
        gg["enabled"] = enabled
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception as err:
        sys.stderr.write(f"[GravityGuard] Failed to update Antigravity config: {err}\n")
        return False


def disable_master() -> None:
    p = disabled_flag_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("", encoding="utf-8")
    set_antigravity_plugin_enabled(False)


def enable_master() -> None:
    try:
        disabled_flag_path().unlink()
    except OSError:
        pass
    resume()  # remove pause.json
    set_antigravity_plugin_enabled(True)


def is_master_disabled() -> bool:
    if disabled_flag_path().is_file():
        return True
    try:
        cfg_path = antigravity_config_path()
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if cfg.get("plugins", {}).get("gravityguard", {}).get("enabled") is False:
                return True
    except Exception:
        pass
    if status() is not None:
        return True
    return False


def is_fully_disabled() -> tuple[bool, str]:
    """Returns (True, reason) if GravityGuard is disabled or paused system-wide."""
    # 1. Environment variable
    if os.environ.get("GRAVITYGUARD_DISABLED") in ("1", "true", "TRUE"):
        return True, "GRAVITYGUARD_DISABLED environment variable is set"

    # 2. Antigravity configuration (~/.gemini/config/config.json)
    try:
        cfg_path = antigravity_config_path()
        if cfg_path.is_file():
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            plugins = cfg.get("plugins", {})
            gg = plugins.get("gravityguard", {})
            if isinstance(gg, dict) and gg.get("enabled") is False:
                return True, "GravityGuard is disabled in Antigravity configuration"
    except Exception:
        pass

    # 3. Global pause state (~/.gravityguard/pause.json)
    try:
        st = status()
        if st is not None:
            return True, f"GravityGuard is paused ({st.get('reason', '')})"
    except Exception:
        pass

    # 4. Explicit disabled marker file (~/.gravityguard/disabled)
    if disabled_flag_path().is_file():
        return True, "GravityGuard disabled marker file present"

    return False, ""

