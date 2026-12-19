#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GravityGuard — Lightweight Deterministic Airbag & Architecture Guard.
Zero external dependencies. Sub-10ms in-memory fast path.

This file serves as the official CLI entrypoint for Antigravity hooks (hooks.json).
The implementation is modularized under the `gravityguard_engine` package.
"""
from __future__ import annotations

import os
import sys

_ENGINE_DIR = os.path.dirname(os.path.abspath(__file__))
if _ENGINE_DIR not in sys.path:
    sys.path.insert(0, _ENGINE_DIR)

def _fast_disabled_check() -> None:
    """Instant exit if GravityGuard is disabled in Antigravity or paused globally.
    Prevents any filesystem operations, imports, or local .gravityguard folder creation."""
    # 1. Environment variable
    if os.environ.get("GRAVITYGUARD_DISABLED") in ("1", "true", "TRUE"):
        print('{"decision": "allow", "reason": "[GG_DISABLED] GravityGuard disabled via environment variable"}')
        sys.exit(0)

    # 2. Antigravity plugin configuration (~/.gemini/config/config.json)
    try:
        cfg_path = os.environ.get("GRAVITYGUARD_ANTIGRAVITY_CONFIG") or os.path.expanduser("~/.gemini/config/config.json")
        if os.path.isfile(cfg_path):
            import json
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            plugins = cfg.get("plugins", {})
            gg = plugins.get("gravityguard", {})
            if isinstance(gg, dict) and gg.get("enabled") is False:
                print('{"decision": "allow", "reason": "[GG_DISABLED] GravityGuard disabled in Antigravity config"}')
                sys.exit(0)
    except Exception:
        pass

    # 3. Global pause file (~/.gravityguard/pause.json)
    try:
        pause_file = os.environ.get("GRAVITYGUARD_PAUSE_FILE") or os.path.expanduser("~/.gravityguard/pause.json")
        if os.path.isfile(pause_file):
            import json
            with open(pause_file, "r", encoding="utf-8") as f:
                state = json.load(f)
            until = float(state.get("until", 0))
            import time
            if until > time.time():
                print('{"decision": "allow", "reason": "[GG_PAUSED] GravityGuard is paused globally"}')
                sys.exit(0)
    except Exception:
        pass

    # 4. Explicit disabled marker
    disabled_file = os.environ.get("GRAVITYGUARD_DISABLED_FILE") or os.path.expanduser("~/.gravityguard/disabled")
    if os.path.isfile(disabled_file):
        print('{"decision": "allow", "reason": "[GG_DISABLED] GravityGuard disabled marker present"}')
        sys.exit(0)

if __name__ == "__main__":
    _fast_disabled_check()

def _log_fatal(exc_text: str) -> None:
    """Last-resort crash log; only writes to central logs, NEVER to local directories."""
    from datetime import datetime
    argv = list(sys.argv)
    event = next((a for a in argv[1:] if a.startswith("--")), "unknown")
    entry = f"[{datetime.now().isoformat()}] hook_event={event} argv={argv!r}\n{exc_text}\n"
    for path in (
        os.path.expanduser("~/.gemini/config/plugins/gravityguard/logs/gravityguard_errors.log"),
        os.path.expanduser("~/.gravityguard/runtime/gravityguard_errors.log"),
    ):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(entry)
        except Exception:
            pass


_FAST_READ_NAMES = frozenset(("view_file", "read_file", "read_file_content", "view", "read"))
_SENSITIVE_HINTS = ("env", "secret", "token", "credential", "passw", "key", "pem", ".ssh", ".aws", "id_rsa", "gravityguard", "hooks", "settings")


def _fast_read_allow() -> None:
    """A plain read of a non-sensitive path is allowed without importing the engine (about 0.12 s of the hook's cost)."""
    if __name__ != "__main__" or "--stop" in sys.argv or sys.stdin.isatty():
        return
    import io
    data = sys.stdin.buffer.read()
    raw = data.decode("utf-8", errors="replace")
    # The full engine re-reads the same bytes when this path declines (UTF-8 intact, no console code page).
    sys.stdin = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")
    try:
        import json
        call = json.loads(raw).get("toolCall")
        name = str(call.get("name", "")).lower() if isinstance(call, dict) else ""
    except (ValueError, AttributeError, RecursionError):
        return
    if name in _FAST_READ_NAMES and not any(hint in raw.lower() for hint in _SENSITIVE_HINTS):
        print('{"decision": "allow"}')
        sys.exit(0)


_fast_read_allow()

try:

    # Re-export public API symbols for backwards compatibility
    from gravityguard_engine import __version__  # noqa: F401
    from gravityguard_engine.project_context import (  # noqa: F401
        DEFAULT_COMPLEXITY_THRESHOLDS,
        _COMPLEXITY_THRESHOLD_FLOORS,
        extract_project_info,
        harden_streams_to_utf8,
        is_doc_governed_target,
        load_gravityguard_config,
        resolve_complexity_thresholds,
        resolve_project_root,
        should_enforce_doc_obligations,
    )
    from gravityguard_engine.audit import (  # noqa: F401
        _resolve_log_dir,
        log_event,
    )
    from gravityguard_engine.diffing import (  # noqa: F401
        extract_diff_and_projected,
        get_diff_analysis,
        get_projected_and_old_content,
    )
    from gravityguard_engine.security_rules import (  # noqa: F401
        PLACEHOLDER_KEYWORDS,
        _PEM_BODY_RE,
        check_escape_hatch_tampering,
        check_g0_secret_leak,
        check_g1_silent_exception,
        check_g2_test_integrity,
        is_elided_pem_fixture,
        is_placeholder,
        redact_token,
    )
    from gravityguard_engine.architecture_rules import (  # noqa: F401
        COHESIVE_MODULE_PATTERNS,
        _get_base_name,
        _has_declared_cohesion_marker,
        _is_exempt_class_ast,
        analyze_python_srp,
        analyze_python_srp_regex_fallback,
        check_arch_file_growth,
        check_g3_compiler_bypass,
        is_cohesive_module_by_filename,
        is_py_cohesive_monolith,
        is_ts_cohesive_monolith,
        record_and_check_cumulative_growth,
    )
    from gravityguard_engine.diagnostics import (  # noqa: F401
        _CREATE_NO_WINDOW,
        _hidden_console_kwargs,
        read_recent_diagnostics,
        trigger_background_validation,
    )
    from gravityguard_engine.test_evidence import (  # noqa: F401
        DEFAULT_EXEMPT_PATTERNS,
        _TEST_FILE_PATTERNS,
        check_t1_missing_test,
        check_t2_observable_assertion,
        check_t3_symbol_to_test_link,
        detect_test_runner,
        evaluate_lcov_coverage,
        evaluate_t0_gate,
        evaluate_test_evidence,
        is_exempt_from_test_evidence,
        parse_lcov,
        project_has_test_infrastructure,
        resolve_candidate_test_file,
        run_dynamic_tests,
    )
    from gravityguard_engine.state_lock import (  # noqa: F401
        StateLock,
        StateLockTimeout,
    )
    from gravityguard_engine.governance import (  # noqa: F401
        clear_doc_obligations,
        clear_governance_state,
        clear_test_evidence_state,
        get_governance_file_path,
        get_session_stop_retries,
        get_test_evidence_file_path,
        get_unresolved_doc_obligations,
        get_unresolved_test_evidence,
        governance_transaction,
        increment_session_stop_retries,
        load_governance_state,
        load_test_evidence_state,
        reconcile_obligations_on_disk,
        record_pending_doc_obligation,
        record_pending_test_evidence,
        reset_session_stop_retries,
        resolve_pending_doc_obligations,
        resolve_pending_test_evidence,
        save_governance_state,
        save_test_evidence_state,
    )
    from gravityguard_engine.dispatcher import (  # noqa: F401
        run_cli,
        validate_gravityguard,
    )

except BaseException:  # ImportError/SyntaxError in any engine module must not fail silently
    import traceback
    _log_fatal(traceback.format_exc())
    if __name__ != "__main__":
        raise
    import json
    print("[GravityGuard] engine failed to load; see gravityguard_errors.log", file=sys.stderr)
    _recovered = None
    try:
        # Self-protection helpers are stdlib-only and live in a module the broken file does not import.
        from gravityguard_engine import engine_integrity as _integrity
        _raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        _recovered = _integrity.run_lkg(_raw, sys.argv)  # same payload, validated by the last committed engine
        if _recovered is None:
            _repair = _integrity.repair_reason(_raw)
            _recovered = {"decision": "allow", "reason": _repair} if _repair else None
    except BaseException:
        import traceback
        _log_fatal(traceback.format_exc())
    if _recovered is not None:
        print(json.dumps(_recovered))
        sys.exit(0)
    print(json.dumps({"decision": "continue" if "--stop" in sys.argv else "deny",
                      "reason": "[GUARD_UNAVAILABLE]: Engine failed to load"}))
    sys.exit(0)

# Compatibility alias for private function
_harden_streams_to_utf8 = harden_streams_to_utf8

# Stream hardening on import
_harden_streams_to_utf8()

if __name__ == "__main__":
    try:
        run_cli()
    except Exception:
        import traceback
        _log_fatal(traceback.format_exc())
        raise
