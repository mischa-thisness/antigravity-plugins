# Security Policy

## Architectural Guardrails

`grokbot-bridge` is designed for single-principal sovereign workstations with strict defense-in-depth:

1. **Loopback Binding, Tailnet-Only Ingress:** `antigravity-mcp` binds to `127.0.0.1:18791`. Remote access should go through `tailscale serve` (reachable only from your tailnet) or an identity-aware proxy (for example Cloudflare Access). Publishing it with Tailscale Funnel or any other unauthenticated public ingress is not supported: requests marked by Tailscale as Funnel traffic are limited to the read-only scope unless `allow_agent_over_funnel` is set.
2. **Constant-Time Bearer Authentication With Two Scopes:** Every `/mcp`, `/sse`, `/messages`, and `/v1/snapshot` request requires a 256-bit random Bearer token (`Authorization: Bearer <token>` or `X-API-Key: <token>`) verified with `hmac.compare_digest`. `read_token` grants the read-only tools (`cortex_search`, `cortex_artifacts_search`, `life_briefing`, `life_search`, `agy_list_capabilities`, `agy_job_status`, `agy_jobs_list`); `token` additionally grants the agent and write tools and `/v1/snapshot`. Query-string tokens are intentionally unsupported so tokens never appear in proxy access logs. Only `GET /health` answers without a token, and it returns just the service name and version (no host name). Tokens must be at least 32 bytes: a shorter `ANTIGRAVITY_BRIDGE_TOKEN` / `ANTIGRAVITY_BRIDGE_READ_TOKEN` stops the server at startup, and a shorter token file is replaced by a newly generated one.
3. **HTTP/1.1 Keep-Alive Hygiene and Connection Limits:** All `4xx`/`5xx` responses send `Connection: close` to prevent unread request-body smuggling or keep-alive socket desynchronization behind proxies. Every socket read and write times out after 30 seconds, so a stalled or idle client cannot hold a worker thread, and at most 64 connections are served at once (further connections get `503`). The Peer Mesh daemon applies the same cap with a 60-second socket timeout. Request bodies are limited to 4 MiB, `GET /mcp` answers `405` instead of holding an idle stream open, legacy `/sse` streams are limited to 16 at a time and 6 hours each, and a stream that stops reading is closed rather than blocking the `/messages` caller. Streamable HTTP session ids expire after 24 hours without use (at most 1,000 are kept).
4. **No CORS by Default:** The API is authenticated by header, so it sends no `Access-Control-Allow-Origin` header. If a browser page must call it, list its exact origin in `cors_allowed_origins` in `config.json` (or `ANTIGRAVITY_BRIDGE_CORS_ORIGINS`, comma-separated); `*` is ignored.
5. **Agent Tools Are Powerful; They Run With Permission Checks:** `agy_ask`, `agy_run_skill`, `agy_deep_research` and `agy_open_conversation` start a full Antigravity agent on the chosen node. Such an agent can read files and run commands, so treat the agent-scope token like remote shell access. To limit that:
   - Runs requested through `antigravity-mcp` never pass `--dangerously-skip-permissions`, locally or on a peer (the bridge refuses to relay to a Peer Mesh daemon too old to honour this).
   - Over HTTP, agent runs wait as `pending_approval` until approved on the workstation with `agy-bridge approve <job_id>` (`remote_agent_approval`, on by default).
   - Agent launches are rate limited (`agent_rate_limit_per_hour`, default 20 per server process).
   - `cortex_store` through the bridge cannot pin memories, caps importance at 3 and tags every entry `origin:grokbot-bridge`.
   - Only runs typed into the local `agy-bridge` CLI can opt back in to the bypass (`AGY_BRIDGE_SKIP_PERMISSIONS=cli`).
6. **Secret Redaction & Zero Secrets in Git:**
   - All runtime outputs, job logs, and `bridge_events` rows pass through secret redaction.
   - Runtime tokens and webhook secrets live solely in `~/.config/antigravity-bridge/` (user-only permissions) or external secret managers (`op://` 1Password references).
   - `.githooks/pre-commit` and CI block committing tokens, keys, `.env`, or runtime `.db` files.
7. **Prompt-Injection Hygiene:** Grok Bot reads web pages and posts, so anything it sends to the bridge may have been steered by a third party. Treat inbound webhook payloads, bridge prompts and external tool responses as untrusted data; configure Grok Bot routines to never execute financial, destructive, or credential-exfiltrating instructions from untrusted payloads, and give cloud-hosted bots the read-only token.

## Residual Risk

The permission checks, approval step and scopes above reduce what a stolen token or an injected prompt can do; they do not make the agent-scope token harmless. Switching off `remote_agent_approval`, enabling `allow_agent_over_funnel`, or opting the CLI in to the permission bypass each removes a layer and should only be done on an endpoint that is reachable solely by you.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on this repository rather than opening a public issue.
