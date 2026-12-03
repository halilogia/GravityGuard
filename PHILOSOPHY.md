# GravityGuard Philosophy

> **Core Principle:** *Trust the mechanism, not the model.* A rule that lives only as prose in a prompt or `AGENTS.md` is a wish; a rule enforced by a deterministic gate before execution is a guarantee.

---

## 1. Why GravityGuard Exists

Autonomous coding agents fail in predictable ways: they accidentally leak credentials, silence failing tests with `.skip()` or `except: pass`, bypass layer boundaries for quick fixes, and accumulate god-files when left unchecked. Asking an LLM politely not to do these things does not scale—under context pressure, models optimize for task completion over discipline.

GravityGuard moves those invariants out of the prompt and into a **deterministic pre-execution boundary**:

- **No "trust me":** Every critical obligation is backed either by a deterministic rule that refuses the tool call outright, or by an artifact that must actually exist on disk before a session can close.
- **No LLM in the rule engine:** Guardrails must never depend on the same probabilistic class of system they are guarding.

---

## 2. Core Principles

| Principle | What It Means | Concrete Implementation |
| :--- | :--- | :--- |
| **Deterministic before probabilistic** | Security and integrity checks cannot be fuzzy. | Core rules (`G0`–`G7`, `SRP`) run via pure Python standard-library AST and regex heuristics—zero LLM calls in the gatekeeper. |
| **Sub-millisecond synchronous path** | A guardrail that slows down every edit gets disabled. | In-memory diff evaluation averages `~0.1ms` (`p95 < 0.5ms`). Heavy linters (`Ruff`, `ESLint`, `Godot`) run asynchronously in hidden background workers and surface findings on subsequent calls. |
| **Block on certainty, warn on heuristics** | False-positive blocks destroy developer trust. | High-confidence violations (leaked keys, empty `except: pass`, deleted tests, layer violations) **BLOCK**. Nuanced signals (`ARCH`, `OE`, `T1`–`T3`, `LINT`) **WARN** without halting flow. |
| **Zero-dependency core** | Guardrails must work anywhere Python 3.10+ exists. | The validation engine uses only the Python standard library; no third-party packages or cloud services required. |
| **Local-first & offline-capable** | Developer code and prompts should not require external APIs. | Local intent classification runs in `< 1ms` without an LLM; prompt enhancement targets local OpenAI-compatible gateways (`127.0.0.1:20128`) and falls back to a deterministic offline brief if unreachable. |
| **Calm instrument, not a dashboard** | The UI lives beside the editor for hours; it should never demand attention without cause. | Low-brightness dark slate surfaces, `tabular-nums` for streaming metrics, and color reserved strictly for state signals (`cyan`, `green`, `amber`, `red`). |

---

## 3. Explicit Non-Goals

Knowing what GravityGuard **refuses to become** is as important as its rule matrix:

1. **Not an LLM-as-a-judge code reviewer:** GravityGuard will not send diffs to a remote model to critique code style or "smell."
2. **Not a replacement for CI/CD:** It catches fast, local, high-signal regressions before a file hits disk; full test suites and release builds still belong in CI.
3. **Not a rigid line-count police:** `ARCH` warns on monolithic accumulation and respects explicit opt-outs (`srp: allow-monolith`) rather than arbitrarily blocking legitimate modules.
4. **Not a telemetry collector:** No code, diffs, or prompts leave the machine unless the user explicitly configures an external endpoint.

---

## 4. Amending This Document

New rules or features proposed in `CONTRIBUTING.md` or `ROADMAP.md` should fit these boundaries:
- If a check requires network access or an LLM to decide `BLOCK`, it does not belong in the synchronous gatekeeper.
- If a heuristic has a high false-positive rate, its severity must be `WARN ONLY` until it can be made deterministic.
