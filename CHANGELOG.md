# Changelog

## 1.1.0 — 2026-12-12
- Automated Excel workbook (`n8n-handover-checklist.xlsx`): Dashboard with KPI
  tiles, completion % and a status chart, Handover Checklist with
  category/priority/owner/status dropdowns, conditional formatting and formula
  flags for blocked, unowned and overdue items, Instructions sheet, fictional
  Lead Sync worked example matching `examples/lead-sync-workflow.json`.
- Hero visual, troubleshooting table, cross-links, issue templates,
  CONTRIBUTING, CI. Quickstart no longer mentions `chmod` — `python3` is the
  documented path.

## 1.0.0 — 2026-12-11
- Offline CLI: exported n8n workflow JSON to `handover.md` runbook plus
  `manifest.json` delivery freeze; `check` names drift (exit 0/1/2), `--json`,
  secret-looking values never printed. 34 tests, stdlib only.
