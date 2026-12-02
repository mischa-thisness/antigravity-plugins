<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Tailscale Admin icon" /></td>
  <td><strong>Tailscale Admin</strong> &nbsp;·&nbsp; <code>Networking</code><br/><sub>Full tailnet Control Plane v2 API, DNS, ACL validation & local status</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Tailscale Sovereign Control (`tailscale-admin`)

Zero-dependency Node MCP server unifying:
- **Tailscale Control Plane API v2** authenticated with a non-expiring OAuth Client stored in 1Password `Bot` vault (`op://Bot/Tailscale OAuth/client_id` & `client_secret`) — zero plaintext secrets on disk, automatic 1-hour Bearer token refresh.
- **Local Tailscale Node CLI** (`/Applications/Tailscale.app/Contents/MacOS/Tailscale` on macOS, `C:\Program Files\Tailscale\tailscale.exe` on Windows) for `status`, `up`/`down`, Mullvad & custom exit nodes, `ping`, `netcheck`, and Taildrop file transfers.
