# Changelog

All notable changes to **Antigravity Plugins** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [v2.1.0] — 2026-12-04

### Changed
- **Consolidated 11-Plugin Sovereign Suite (`cc87d61`):** Consolidated the public plugin roster to 11 focused plugins by merging `agency-engine` into `cortex-memory` (`v2.1`), merging OS-control skills/hooks into `macos-bridge` and `windows-bridge` (`v2.1`), unifying `life-os` storage into `life_os.db`, and retiring redundant standalone wrappers (`peer-mesh` and `tailscale-admin` absorbed into `homelab-hub`).
- **Life OS v3.0, Pixel Bridge v1.2 & Visual Refresh (`9e5cb05`, `a2814f6`):** Synced Life OS v3.0 (unified Money Manager, Privacy Command Center, and monthly Calendar), bundled `desk-presence` MCP & skill with Wireless ADB self-heal into `pixel-bridge` (`v1.2.0`), hardened Cortex and Grok Bot bridges, and refreshed README visuals.
- **Command Deck v2.1, Life OS v2.4.2 & Cortex Hardening (`55c57aa`, `e656635`):** Synced Command Deck `v2.1` live usage analytics and JIT auto-router, Life OS `v2.4.2`, Grok Bot, and Fastmail updates, plus idempotent Cortex tombstone hashing and upload verification.
- **Mobile Edge Peer & Dual-Theme Icons (`a839769`, `208df57`, `c95a628`, `0565984`):** Added generic Android Mobile Edge Peer support (`v2.2.0`), dual-theme vector SVG icons, Sovereign Studio hero art/schematics/screenshots, and an evergreen README hero banner.

### Removed
- **Retired Standalone Plugins (`05fad12`, `b1db9c7`, `cc87d61`):** Removed retired `shortcut-coach` and `pulse-intelligence` plugins, and consolidated `agency-engine`, `macos-control`, `windows-control`, `peer-mesh`, `privacy-counsel`, and `tailscale-admin` into their parent plugins.

## [v2.0.0] — 2026-11-29

### Added
- **Initial MIT Public Release (`59b8a8d`, `7d1da00`, `18f4df7`):**
  - Cross-platform suite of 19 Antigravity plugins spanning memory, messaging, hardware bridges, cloud telemetry, and desktop automation.
  - AI-native MCP (stdio + Streamable HTTP), REST API v1, OpenAPI 3.1, and SSE plugin manager (`mcp/`), portable skill (`skills/antigravity-plugins/SKILL.md`), `llms.txt`, `AGENTS.md`, `SECURITY.md`, and `CONTRIBUTING.md`.
