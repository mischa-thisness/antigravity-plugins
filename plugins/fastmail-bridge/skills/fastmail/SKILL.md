---
name: fastmail
description: >-
  Search, triage, read threads, and stage drafts in your Fastmail account (you@example.com)
  via JMAP, or unify inbox sweeps across both Fastmail and Gmail. Use whenever checking Fastmail,
  example.com emails, or running unified multi-inbox triage.
---

# Unified Fastmail + Gmail Triage (`/fastmail`)

1. **Fastmail JMAP (`fastmail-bridge_jmap` MCP — macOS / Windows / Linux)**:
   - **Status & Discovery**: `fastmail_status`, `fastmail_list_mailboxes`, `fastmail_search` (`text`, `from`, `to`, `subject`, `mailbox_id`, `unread_only`, `limit` 1-50).
   - **Read Threads**: `fastmail_read_thread` (`email_id` or `thread_id`) — returns `from`, `to`, `cc`, `keywords`, and full text (automatically strips HTML cleanly for HTML-only emails).
   - **Inbox Triage**: `fastmail_triage` (`email_ids`, `action`: `read` | `unread` | `flag` | `unflag` | `archive` | `trash` | `move`, plus optional `mailbox_id` or `mailbox_name` for `move`).
   - **First-Time Auth**: If `jmap_token` (`fmu1-...`) has not been saved to `op://Bot/Fastmail/jmap_token` yet, ask the user to create a Mail-scoped API token in Fastmail (`Settings -> Privacy & Security -> Integrations -> API tokens -> New API token`) and pass it to `fastmail_configure_token` (verifies live JMAP connectivity first, then creates/updates `Bot/Fastmail` in 1Password without echoing the secret).
2. **Unified Dual-Inbox Sweep**:
   - When the user asks to "check my email" broadly, check **both** Gmail (`gmail` CLI skill) and Fastmail (`fastmail_search`) in parallel.
3. **Draft-First Safety**:
   - Always stage outbound messages via `fastmail_create_draft` (supports `to`, `subject`, `body_text`, optional `from`, `cc`, `bcc`, `in_reply_to`, `references`, using Fastmail `Identity/get`) and `gmail mutate create-draft` unless the user explicitly confirms sending.
