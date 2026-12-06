# Security Policy

## Architectural Guardrails

`grokbot-bridge` enforces strict single-principal authentication and defense-in-depth across local and remote ingress:

1. **Loopback Binding Only:** `antigravity-mcp` binds strictly to `127.0.0.1:18791`. Remote access is delegated exclusively to TLS-terminating ingress (Tailscale Funnel or an authenticated reverse proxy).
2. **Constant-Time Bearer Authentication:** Every `/mcp`, `/sse`, `/messages`, and `/v1/snapshot` request requires a 256-bit random Bearer token (`Authorization: Bearer <token>` or `X-API-Key: <token>`) verified with `hmac.compare_digest`. Query-string tokens are intentionally unsupported so tokens never appear in proxy access logs. Only `GET /health` returns minimal unauthenticated liveness metadata.
3. **HTTP/1.1 Keep-Alive Hygiene:** All `4xx`/`5xx` responses send `Connection: close` to prevent unread request-body smuggling or keep-alive socket desynchronization behind proxies.
4. **Typed Tool Surface (No Raw Shell Tool):** `antigravity-mcp` exposes strictly typed Antigravity agent, skill, Deep Research, Cortex, Life OS, and job-management tools — never an unguarded arbitrary shell endpoint.
5. **Secret Redaction & Zero Secrets in Git:**
   - All runtime outputs, job logs, and `bridge_events` rows pass through secret redaction.
   - Runtime tokens and webhook secrets live solely in `~/.config/antigravity-bridge/` (user-only permissions) or external secret managers (`op://` 1Password references).
   - `.githooks/pre-commit` and CI block committing tokens, keys, `.env`, or runtime `.db` files.
6. **Prompt-Injection Hygiene:** Treat inbound webhook payloads and external tool responses as untrusted data; configure Grok Bot routines to never execute financial, destructive, or credential-exfiltrating instructions from untrusted payloads.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on this repository rather than opening a public issue.
