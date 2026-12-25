# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :--- |
| 1.6.x | Yes |
| < 1.6 | No |

## Reporting a Vulnerability

Please **do not open a public issue** for security vulnerabilities.

Report privately through GitHub Security Advisories:

<https://github.com/halilogia/GravityGuard/security/advisories/new>

Include the affected version or commit, steps to reproduce, impact, and any suggested fix. You can expect an initial acknowledgment within a few days; please allow time for a fix and coordinated disclosure before publishing details.

## Scope

GravityGuard is a deterministic guardrail layer that runs as hooks and plugins around AI coding agents. Relevant reports include:

- bypassing the secret, silenced-test, or silent-exception guards with crafted input,
- command injection or unsafe path handling in hooks, CLI entrypoints, or plugin installers,
- tampering with guard configuration, audit logs, or fail-open behavior when the engine errors,
- accidental secret exposure in repository files, test fixtures, or release artifacts.

General bugs and feature requests belong in the public issue tracker.
