# Changelog

## Refinement · 2026-12-19

- Added `--fail-on-tolerance` for release gates that must reject even tolerated drift.
- Kept report semantics unchanged: rows remain `within_tolerance`; only the process
  exit status and stderr diagnostic change.

## 1.0.0 — 2026-12-19

- Initial release: tuple-key, cross-dialect reconciliation with explicit schema alignment and duplicate queues.
- Exact decimal tolerances, per-column net change, private counts, deterministic review order and no-clobber publication.
- English and Chinese text and standalone HTML, stable JSON, CSV review sheets and bundled bilingual fixtures.
