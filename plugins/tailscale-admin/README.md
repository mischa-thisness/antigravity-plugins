<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Tailscale Admin icon" /></td>
  <td><strong>Tailscale Admin</strong> &nbsp;·&nbsp; <code>Networking</code><br/><sub>Full tailnet Control Plane v2 API, DNS, ACL validation & local status</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Tailscale Sovereign Control (`tailscale-admin`)

Zero-dependency Node MCP server unifying:
- **Tailscale Control Plane API v2** authenticated via environment variables first — either OAuth Client (`TAILSCALE_OAUTH_CLIENT_ID` + `TAILSCALE_OAUTH_CLIENT_SECRET`, auto-refreshing 1-hour Bearer tokens) or static API key (`TAILSCALE_API_KEY`), plus optional `TAILSCALE_TAILNET` (defaults to `-`) — with optional 1Password CLI fallback (`op://${OP_VAULT}/Tailscale OAuth/{client_id,client_secret,tailnet}`, `OP_VAULT` defaults to `Bot`).
- **Local Tailscale Node CLI** (`/Applications/Tailscale.app/Contents/MacOS/Tailscale` / `tailscale` on macOS & Linux, `C:\Program Files\Tailscale\tailscale.exe` on Windows) for `status`, `up`/`down`, Mullvad & custom exit nodes, `ping`, `netcheck`, and Taildrop file transfers.
