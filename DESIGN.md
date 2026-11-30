---
name: Sentinel
description: Jet-black workspace for reviewing transaction risk and evidence.
colors:
  canvas: "#000000"
  panel: "#0d0d10"
  raised: "#141417"
  border: "#28282e"
  text: "#f5f3f8"
  secondary: "#bdbac5"
  muted: "#a19eab"
  accent: "#cdbdff"
  allow: "#88dbb2"
  review: "#edbc75"
  block: "#ff8592"
typography:
  display:
    fontFamily: "Benifas, Baskervville Variable, Georgia, serif"
    fontWeight: 400
    letterSpacing: "0.025em"
  body:
    fontFamily: "Oktah Neue, Instrument Sans Variable, sans-serif"
    fontSize: "14px"
rounded:
  control: "8px"
  panel: "12px"
---

## Overview

The dashboard is a risk ledger. It leads with recent decisions and keeps transaction scoring and model health close to the activity it summarizes.

## Colors

Use lavender for primary actions, focus, and the selected navigation item. Risk colors reinforce labeled decisions. Keep text legible against the jet-black canvas and raised panels.

## Typography

Use the display face for page and panel headings. Use the UI face for labels, prose, and tabular KPI values. Reserve monospace for transaction IDs, payloads, and technical values.

For local development, Vite loads personal-use or licensed files from `frontend/preview-fonts/`. It prefers `oktah-neue.woff2` (variable), then `oktah-neue.otf` (regular), then `oktah-neue-ultralight.otf` (trial). The optional `oktah-neue-black-italic.otf` serves italic text. Use `benifas.woff2` or `benifas.otf` for headings. Production builds use the bundled fallback families until licensed webfonts are integrated. [Oktah Neue trial](https://groteskly.xyz/trials) · [Benifas personal-use demo](https://befonts.com/benifas-elegant-serif-font.html)

## Layout

The desktop workspace pairs a wide transaction ledger with a narrower stack for scoring and system health. The layout stacks at narrower widths, and the sidebar becomes a labeled horizontal navigation bar on phones. The transaction table scrolls horizontally when necessary and leads with decision and amount.

## Elevation & Depth

KPI cards use translucent graphite, a soft reflection, and background blur. Tables, forms, and navigation use solid surfaces with thin borders. Reserve shadows for overlays and transient feedback.

## Components

- Use the shared KPI card for dashboard, queue, and model metrics.
- Use Hugeicons Stroke Rounded for navigation and controls. Pair a risk icon with its decision label, and give icon-only controls accessible names.
- Use one primary action per work area. Keep secondary actions neutral and preserve visible keyboard focus.
- Show a loading indicator while data is pending and explicit unavailable text when a request fails. Show zero only when the loaded data supports it.
