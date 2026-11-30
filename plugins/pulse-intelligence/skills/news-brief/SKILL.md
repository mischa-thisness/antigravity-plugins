---
name: news-brief
description: >-
  Generate a real-time, spin-stripped multi-source intelligence briefing using Pulse Live Wire,
  Watchlist Deltas, Hacker News builder sentiment, ArXiv preprints, and web search triangulation.
  Use when the user asks for breaking news, daily briefings, X/tech pulse, or watchlist updates.
---

# Pulse Live Intelligence Briefing (`/news-brief`)

Deliver an executive intelligence briefing that surpasses Grok News, ChatGPT Pulse, and Perplexity Discover:

1. **Gather Live Multi-Source Signal in Parallel**:
   - Call `pulse_live_wire` on the requested channel(s) (`ai`, `tech`, `markets`, `world`, `science`, `security`) AND `pulse_delta_brief` if checking watchlists.
   - Pair with `pulse_search_topic` and `search_web` to triangulate breaking claims and capture X/social & Hacker News technical commentary.
2. **Triangulate & Strip Spin**:
   - Separate **Verified Primary Facts** (what shipped, benchmarks, filings, code commits) from **Market/Community Sentiment** (what builders/analysts are debating) and **Unverified Rumors**.
   - Read primary URLs with `pulse_read_url` whenever headlines look sensationalized.
3. **Structured Output**:
   - **Top 3-5 High-Signal Developments** (each with What Happened, Why It Matters, Builder/Social Sentiment, and Primary Links).
   - **Watchlist Delta** (net-new shifts since last briefing).
   - Offer `open_pulse_newsroom` when interactive browsing in the side panel helps.
