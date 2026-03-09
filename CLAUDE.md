# CLAUDE.md

Instructions and context for Claude Code when working in this repository.

## Project Purpose

This repository is a sandbox for building and experimenting with **self-contained single page applications** while also exploring the Claude Code development workflow.

## Single Page Application Rules

Every application in this repo must follow these constraints:

- **Single `.html` file** — one file per app, placed in the `apps/` directory
- **No external resources** — do not load anything from the network at runtime (no CDN scripts, no external stylesheets, no web fonts, no API calls to third-party services)
- **All-in-one** — HTML, CSS, and JavaScript must all live inside the single file, using `<style>` and `<script>` tags
- **Works offline** — opening the file directly in a browser (via `file://`) should be fully functional

## File Naming

Name app files descriptively in kebab-case, e.g. `todo-list.html`, `color-picker.html`, `markdown-preview.html`.

## Code Style

- Prefer clean, readable code over clever one-liners
- Vanilla JavaScript only — no frameworks, no libraries
- CSS custom properties (variables) are encouraged for theming
- Keep the file small enough that a human can read it top to bottom in one sitting
