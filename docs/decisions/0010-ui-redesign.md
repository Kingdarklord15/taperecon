# ADR 0010: Product-grade UI redesign

**Status:** accepted (2026-12-08)

## Context
Keshav asked for a professional-level website. The first UI (ADR 0009) was readable but looked like a
prototype: a row of tabs, identical cards and a lot of explanatory boxes.

## Decision
Keep the same stack (static HTML/CSS/vanilla JS served by FastAPI, no build step) and the same API,
and redesign the presentation:
- A fixed sidebar listing the seven workflow steps. They are numbered because they really are a sequence.
- The overview opens with a **tie-out grid**: one row per servicer figure, one column per month,
  coloured by status (ties, cause confirmed, cause mostly confirmed, open). It is built from the API's
  reconciliation and investigation results; the page does no arithmetic of its own.
- Every page has the same head: a title, a one-paragraph lede and a "How to read this page" note.
- Breaks that have no tested cause are grouped into one table instead of repeated cards.
- Type: IBM Plex Serif (titles) and IBM Plex Sans with tabular figures (everything else), loaded
  from Google Fonts with system-font fallbacks.

## Consequences
- The pages depend on fonts.googleapis.com for the typefaces. If it is unreachable, they fall back
  to system fonts and still work.
- Screenshots in `docs/img/` were regenerated from the new UI.
