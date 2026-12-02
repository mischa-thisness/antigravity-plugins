<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Fastmail Bridge icon" /></td>
  <td><strong>Fastmail Bridge</strong> &nbsp;·&nbsp; <code>Messaging</code><br/><sub>RFC 8620/8621 JMAP email search, thread read & draft staging</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Fastmail JMAP Mail (`fastmail-bridge`)

Cross-platform RFC 8620/8621 Fastmail JMAP MCP server (`fastmail-bridge_jmap`) for `you@example.com` across **macOS**, **Windows**, and **Linux**, backed zero-touch by 1Password CLI (`op://Bot/Fastmail/jmap_token`) with in-memory token/session caching and automatic 401 refresh.

## Setup (macOS / Windows / Linux)

1. Ensure Node.js 22+ and 1Password CLI (`op`) are installed with `~/.config/op/bot-service-token` (or `OP_SERVICE_ACCOUNT_TOKEN`) configured.
2. In Fastmail (`Settings -> Privacy & Security -> Integrations -> API tokens -> New API token`), generate a Mail-scoped API token (`fmu1-...`).
3. Call `fastmail_configure_token` — verifies the token against `https://api.fastmail.com/jmap/session` **before** saving (creating or updating `op://Bot/Fastmail/jmap_token`) without echoing secrets.

## Complete Tool Reference (7 Tools)

| Tool | Purpose |
|---|---|
| `fastmail_status` | Verify JMAP connection, primary `accountId`, `username`, and active JMAP capabilities |
| `fastmail_configure_token` | Verify a `fmu1-...` API token live and persist it into `op://Bot/Fastmail/jmap_token` (creates or edits item safely) |
| `fastmail_list_mailboxes` | List all folders/mailboxes with `role`, `unreadEmails`, and `totalEmails` counts |
| `fastmail_search` | Search via `Email/query` (`text`, `from`, `to`, `subject`, `mailbox_id`, `unread_only`, `limit` 1-50) |
| `fastmail_read_thread` | Read full email or thread bodies (`email_id` or `thread_id`), including `cc` and automatic clean HTML-to-text conversion for HTML-only emails |
| `fastmail_create_draft` | Stage a draft in Drafts using your Fastmail `Identity/get` profile (supports `to`, `subject`, `body_text`, optional `from`, `cc`, `bcc`, `in_reply_to`, `references`; never sends externally) |
| `fastmail_triage` | Batch triage `email_ids`: `read`, `unread`, `flag`, `unflag`, `archive`, `trash`, or `move` (by `mailbox_id` or `mailbox_name`) |
