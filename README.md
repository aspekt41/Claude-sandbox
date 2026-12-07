# Claude Sandbox

This repository serves two purposes simultaneously:

1. **Exploring Claude Code** — A hands-on testing ground for experiencing what it feels like to develop software collaboratively with Claude Code, the AI-powered CLI from Anthropic.

2. **Building Single Page Applications** — A collection of self-contained web applications, each living in a single `.html` file.

## What "Single Page Application" Means Here

Each app in this repository follows a strict constraint:

- **One file** — the entire application is a single `.html` file
- **Self-contained** — all HTML structure, CSS styling, and JavaScript logic live inside that one file
- **No external dependencies** — no CDN links, no `<script src="https://...">`, no fetching resources from the outside world at runtime

This constraint keeps each app portable, auditable, and simple. Open the file in a browser and it works — no build step, no package manager, no server required.

## Repository Structure

```
Claude-sandbox/
├── README.md         # This file
├── CLAUDE.md         # Instructions and context for Claude Code
├── apps/             # Single page applications (each a standalone .html file)
└── printable-backup/ # paper-encode / paper-decode: back up a file on paper and restore it from OCR
```

## Getting Started

Browse any `.html` file in `apps/` and open it directly in your browser.
