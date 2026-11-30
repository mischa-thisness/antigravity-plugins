# Grok Bot <-> Antigravity Bridge — Setup Guide

Follow these quick steps after running `python3 install.py install --plugins grokbot-bridge` to connect Grok Bot to your Antigravity workstation.

---

## 1. Start `antigravity-mcp` & Expose via Tailscale Funnel (Recommended Primary)

1. Start the local HTTP MCP server (`127.0.0.1:18791`):
   ```bash
   antigravity-mcp --http --host 127.0.0.1 --port 18791
   ```
   On first run, a 256-bit Bearer token is generated at `~/.config/antigravity-bridge/token` (0600 permissions).
2. Enable Tailscale Funnel on port `443` (works even alongside a Mullvad exit node!):
   ```bash
   tailscale funnel --bg --https=443 http://127.0.0.1:18791
   ```
3. *(Optional)* Configure `~/.config/antigravity-bridge/config.json` (see `config.example.json`) with your Funnel URL and bot list so the **Grok Bot Bridge Monitor** sidebar displays live RTTs and quick-send targets.

---

## 2. Connect Remote MCP in Grok Bot (Works on Desktop, Mobile & Cloud 24/7)

Add a Custom MCP Server in Grok Bot:
- **Name**: `antigravity-funnel`
- **Transport**: Streamable HTTP (or SSE fallback at `/sse`)
- **Primary URL (Direct Tailscale Funnel — lowest latency)**: `https://your-host.your-tailnet.ts.net/mcp`
- **Secondary URL (Optional Cloudflare Worker custom domain)**: `https://agy-mcp.example.com/mcp`
- **Header**: `Authorization: Bearer <TOKEN>` (from `~/.config/antigravity-bridge/token`)

---

## 3. Add the Grok Bot Routing Skill

Create a Skill in Grok Bot (or paste into your primary bot's instructions) using:
- `plugins/grokbot-bridge/templates/grokbot-antigravity-skill.md`

---

## 4. Optional: Auto-Review Allow-Rule for Local `agy-bridge` Fallback

In Grok Bot Desktop → **Settings → General → Bot → Auto-review**:
- Enable **Auto-review** and add:
  > `Allow running agy-bridge commands (ask, skill, deep-research, open, jobs, job-status, catalog, cortex, life, status) on the local computer.`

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
