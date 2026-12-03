# Grok Bot <-> Antigravity Bridge — Setup Guide

Follow these quick steps after running `python3 install.py install --plugins grokbot-bridge` to connect Grok Bot to your Antigravity workstation.

---

## 1. Start `antigravity-mcp` & Reach It Over Your Tailnet (Tailscale Serve)

`antigravity-mcp` can start a full Antigravity agent on your workstation. Keep it off the open internet: a bearer token stored in a third-party cloud is not enough protection for that.

1. Start the local HTTP MCP server (`127.0.0.1:18791`):
   ```bash
   antigravity-mcp --http --host 127.0.0.1 --port 18791
   ```
   On first run two 256-bit Bearer tokens are generated in `~/.config/antigravity-bridge/` (0600 permissions):
   - `read_token` — **read-only scope**: Cortex / Life OS search, capability list and job status. Cannot start agents or write memory.
   - `token` — **agent scope**: everything, including `agy_ask`, `agy_run_skill`, `agy_deep_research`, `agy_open_conversation`, `agy_job_cancel` and `cortex_store`.
2. Publish it **inside your tailnet only** with Tailscale Serve (HTTPS, reachable only from devices signed in to your tailnet):
   ```bash
   tailscale serve --bg --https=443 http://127.0.0.1:18791
   ```
3. *(Optional)* Configure `~/.config/antigravity-bridge/config.json` (see `config.example.json`) with your ingress URL and bot list so the **Grok Bot Bridge Monitor** sidebar displays live RTTs and quick-send targets. (The key is still called `primary_funnel_url` for compatibility; put your Serve URL there.) The monitor only sends the bridge token to an `https://` URL on a `*.ts.net` name or Tailscale address, and `plugins_configure` will not change this field; edit the file by hand.

### If Grok Bot runs somewhere that is not on your tailnet (cloud VM)

- Preferred: put an **identity-aware proxy** in front (for example Cloudflare Access with a service token or OAuth on the optional Worker domain), and give that client the **read-only token** only.
- **Do not use `tailscale funnel` for this server.** Funnel publishes the port to the whole internet. If you already ran the old instructions, turn it off with `tailscale funnel --https=443 off`, switch to `tailscale serve`, and rotate the tokens (delete `token` and `read_token`, restart `antigravity-mcp`, update Grok Bot). As a safety net, requests that arrive through a Funnel are limited to the read-only scope even with the agent token, unless you set `"allow_agent_over_funnel": true` in `config.json`.

### What happens when Grok Bot asks for an agent run

- Runs requested through `antigravity-mcp` never use `--dangerously-skip-permissions`: the agent keeps your workstation's normal permission checks, on the local node and on any peer.
- Over HTTP, `agy_ask`, `agy_run_skill` and `agy_deep_research` are parked as `pending_approval` until you approve them **on the workstation**:
  ```bash
  agy-bridge pending            # list requests waiting for you
  agy-bridge approve <job_id>   # start it
  agy-bridge deny <job_id>      # reject it
  ```
  Requests expire after 24 hours. To skip this step set `"remote_agent_approval": "off"` in `config.json` (only do that on a tailnet-only or identity-protected endpoint).
- Agent launches are rate limited (`"agent_rate_limit_per_hour"`, default 20).

---

## 2. Connect Remote MCP in Grok Bot

Add a Custom MCP Server in Grok Bot:
- **Name**: `antigravity`
- **Transport**: Streamable HTTP (or SSE fallback at `/sse`)
- **Primary URL (Tailscale Serve, tailnet-only)**: `https://your-host.your-tailnet.ts.net/mcp`
- **Secondary URL (optional identity-protected custom domain)**: `https://agy-mcp.example.com/mcp`
- **Header**: `Authorization: Bearer <TOKEN>`
  - Use the value of `~/.config/antigravity-bridge/read_token` for any Grok Bot that runs in the cloud or reads untrusted web content on its own.
  - Use `~/.config/antigravity-bridge/token` only for a client on your tailnet that you want to be able to request agent runs.

---

## 3. Add the Grok Bot Routing Skill

Create a Skill in Grok Bot (or paste into your primary bot's instructions) using:
- `plugins/grokbot-bridge/templates/grokbot-antigravity-skill.md`

---

## 4. Optional: Auto-Review Allow-Rule for Local `agy-bridge` Fallback

In Grok Bot Desktop → **Settings → General → Bot → Auto-review**:
- Enable **Auto-review** and add an allow-rule for the read-only commands only:
  > `Allow running agy-bridge commands (jobs, job-status, catalog, cortex search, cortex artifacts, life, status) on the local computer.`
- Leave `ask`, `skill`, `deep-research`, `open`, `approve` and `cortex store` on manual review: they start agents or write memory, and an auto-allowed command can be triggered by text Grok Bot read on the web.
- `agy-bridge` runs agents with permission checks on. If you type `agy-bridge ask` yourself and want the old unattended behaviour for those runs, set `AGY_BRIDGE_SKIP_PERMISSIONS=cli` (or `"cli_skip_permissions": true` in `config.json`). This never applies to runs requested through `antigravity-mcp`.

---

## 5. Enable Autonomous Antigravity -> Grok Bot Webhook Pushes

So finished async Deep Research & heavy jobs automatically ping your Grok Bot Desktop & Mobile:
1. In Grok Bot, create a Routine named **`Antigravity Inbox`** with a **Webhook Trigger**.
2. Copy its Webhook URL and auth key (`crsr_...` Bearer key or `whsec_...` signing secret).
3. Register it locally (or via a 1Password `op://` reference so no secret touches disk):
   ```bash
   agy-bridge webhook-set inbox "<WEBHOOK_URL>" --op-ref "op://<Vault>/<Item>/credential" --default
   # Or store locally with 0600 permissions:
   agy-bridge webhook-set inbox "<WEBHOOK_URL>" --bearer "<crsr_...>" --default
   ```
   Run this yourself: `webhook-set` also adds the URL's host to the webhook allowlist. Agents using
   `grokbot_configure_webhook` can only point routines at hosts already on it (or listed in
   `AGY_WEBHOOK_ALLOWED_HOSTS`), and the URL must be `https://`.
4. Test live delivery:
   ```bash
   agy-bridge notify-grokbot "Bridge Test" "Webhook connected!"
   ```

---

## 6. Enable Antigravity Remote Control

So Grok Bot-initiated CLI conversations open cleanly in the Antigravity web/app UI (`https://antigravity.google.com`):
```bash
agy remote-control start --name <your-machine-name>
```
