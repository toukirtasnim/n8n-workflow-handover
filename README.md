# Hand over n8n workflows to clients — n8n workflow handover runbook and delivery manifest

Hand over an n8n workflow to a client with proof of what you delivered: this offline CLI turns an exported workflow JSON into a client-ready `handover.md` runbook plus a `manifest.json` delivery freeze, then later checks a fresh export against that manifest and names exactly what changed. For freelancers and delivery teams handing automation to clients. It also ships an automated Excel handover checklist, so owners and warnings are tracked to sign-off. Python 3 standard library only — nothing to install, no live n8n connection, no account.

[![tests](https://github.com/toukirtasnim/n8n-workflow-handover/actions/workflows/test.yml/badge.svg)](https://github.com/toukirtasnim/n8n-workflow-handover/actions/workflows/test.yml)

![n8n handover: Lead Sync trigger, 4 steps in order, 2 credentials by name only, and 2 warnings to clear before delivery](assets/n8n-handover.svg)

**Before:** a workflow JSON in an email, credential owners in someone's head, pinned sample data still inside.
**After:** a runbook, a frozen manifest, and an Excel checklist showing 2 blocked warnings and 4 unowned items until they are cleared.

## Excel workbook — track the handover to sign-off

Open `n8n-handover-checklist.xlsx`. It has three sheets:

| Sheet | What it does |
|---|---|
| **Dashboard** | Live KPI tiles (total, done, blocked, completion %, not started, in progress, no owner, N/A), a status chart, and done/total per category — all formulas over the checklist |
| **Handover Checklist** | One row per handover check, pre-filled with the fictional Lead Sync example and formatted for 30 items. Category, Priority, Owner, and Status are dropdowns; the Flag column calculates itself |
| **Instructions** | Two-minute guide: generate first, never paste secrets, clear warnings before delivery |

The example starts honestly: 4 of 13 items done, 2 blocked (pinned data on
Lead Webhook; the secret-looking `Authorization` header on Create CRM Lead),
4 with no owner. Blocked turns red, unowned turns red, done turns green.
Completion % excludes N/A items. Filters are on, the check item is frozen,
and both sheets print landscape fit-to-width. Never paste credential values
into the workbook — names and types only, the same allowlist the CLI uses.

Handover guides can be checklists you fill in by hand, and the exported JSON itself can carry credential names and ids, pinned sample data, and auth headers typed into node parameters. This tool reads the export so you don't have to: it writes the trigger, the steps in connection order, the failure behaviour of every node, and the credential inventory — while copying only allowlisted trigger details (webhook path/method/response mode or cron/schedule fields, copied as-is) and never copying other parameter values, a full URL, or a secret-looking value into anything it writes.

The example is fictional — Lead Sync, a webhook → IF → HTTP → Slack-style flow — so you can see a finished handover, its warnings, and a deliberately changed variant before you touch a real client workflow.

## Quickstart — value in 5 minutes

```sh
git clone https://github.com/toukirtasnim/n8n-workflow-handover.git
cd n8n-workflow-handover
python3 n8n-workflow-handover generate examples/lead-sync-workflow.json --out handover
```

Output:

```text
Workflow: Lead Sync (fictional example)
Nodes: 4 (triggers: Lead Webhook)
Credentials: 2, external hostnames: 1, secret-looking keys flagged: 1
Manifest SHA-256: 54c1d9cf0b3cbc0d511982162f06c3699c2605185c26c55541d45783441396c0
Wrote handover/handover.md
Wrote handover/manifest.json
```

Open `handover/handover.md` to see the trigger, steps in order, and failure behaviour.

Fill in the blank Owner column in the credential table. External services appear as hostnames only.

Warnings flag pinned data and the secret-looking `Authorization` key; its value is never printed.

Now prove nothing changed since delivery:

```sh
python3 n8n-workflow-handover check examples/lead-sync-workflow.json --manifest handover/manifest.json
```

```text
UNCHANGED: Lead Sync (fictional example) matches the delivery manifest (54c1d9cf0b3cbc0d511982162f06c3699c2605185c26c55541d45783441396c0)
```

Exit code 0. And the deliberately changed variant (retry count raised, a node added, timezone changed):

```sh
python3 n8n-workflow-handover check examples/lead-sync-workflow-changed.json --manifest handover/manifest.json
```

```text
CHANGED: Lead Sync (fictional example) differs from the delivery manifest
Added nodes: Archive Lead
Changed nodes: Create CRM Lead
Trigger changes: trigger Lead Webhook: timezone 'Europe/London' -> 'UTC'
Settings changes: timezone: 'Europe/London' -> 'UTC'
Other changes: connections changed
```

Exit code 1. Or run all three steps: `sh examples/demo.sh`.

## Hand over your own workflow

1. In n8n, export the workflow as JSON (single workflow object; a one-item list or a `data` wrapper is also accepted).
2. Generate the handover and freeze the manifest:

   ```sh
   python3 n8n-workflow-handover generate workflow.json --out handover
   ```

3. Fill in the Owner column in `handover/handover.md`, deal with any pinned-data or secret-looking-key warnings, and send the runbook plus `manifest.json` to the client. Treat the raw export itself as sensitive — it can carry credential names and ids and possibly auth headers.
4. Weeks later, export again and check for drift:

   ```sh
   python3 n8n-workflow-handover check workflow.json --manifest handover/manifest.json
   ```

Re-exporting the same workflow still reports UNCHANGED even though ids, node positions, and timestamps differ: the manifest hash covers semantic fields only and excludes workflow/version ids, timestamps, node positions and ids, credential ids, webhook ids, and pinned data. Most semantic edits report CHANGED and name the added, removed, and changed nodes, plus trigger and allowlisted-settings changes; changes to active state, tags, or static data are detected by hash but may be reported generically, and non-allowlisted settings are ignored.

## Commands and exit codes

| Command | What it does |
|---|---|
| `generate WORKFLOW.json --out DIR [--json]` | Writes `DIR/handover.md` and `DIR/manifest.json` |
| `check WORKFLOW.json --manifest DIR/manifest.json [--json]` | Compares a workflow with a delivery manifest |
| `--help` / `--version` | Usage / version (also `generate --help`, `check --help`) |

| Exit code | Meaning |
|---|---|
| 0 | Success, or `check` found the workflow UNCHANGED |
| 1 | `check` found the workflow CHANGED (differences are named) |
| 2 | Bad input: missing, empty, or invalid JSON; not a workflow export; not a manifest; bad arguments |

`--json` prints a machine-readable summary or report for scripts and CI, with the same exit codes.

## What goes into the handover

- **What starts it** — each trigger's name and type, webhook path and method or cron expression, and the workflow timezone.
- **Steps in order** — nodes in connection (topological) order; disconnected nodes are listed separately, not hidden.
- **If something fails** — per node: retry on failure with max tries and wait, continue-on-fail / error output, and whether an error workflow is set. If none is set, the runbook says plainly that the run stops at the failing step and nobody is notified.
- **Credentials to hand over** — type and name only, which nodes use them, and a blank Owner column. Never a value, never an id.
- **External services** — hostnames only, never a full URL, path, or query string.
- **Warnings** — pinned data (by node), secret-looking keys (by key and node, values in node parameters never printed), and the raw-export warning above.
- **Editable vs do-not-touch** and an **acceptance block** with checkboxes and signature lines.

The manifest holds the same inventories plus a canonical SHA-256 of the workflow and a per-node hash for every node, which is how `check` names changed nodes without storing parameter values beyond the allowlisted trigger details.

## Secret safety

Parameter values are never dumped wholesale. Only an allowlist reaches any output: workflow and node names/types, trigger path/method/response mode/cron/schedule fields, hostnames, credential type and name, failure settings, pinned-data and secret-looking-key node/key names, and a few workflow settings (timezone, error workflow, execution-data and timeout settings). Secret-looking keys in node parameters are flagged by key and node, and their values are never printed. Allowlisted fields such as webhook path, cron, credential/node names, and hostnames are copied, so do not put secrets there. The planted fake secret in the example (`demo-secret-value-not-real`) is asserted absent from the handover, the manifest, stdout, and `--json` output by the test suite.

## How this differs from the alternatives

Recent handover guides (below) describe what a good delivery includes; this tool automates the freeze-and-verify part they leave manual.

| Alternative | What it gives you | What's missing |
|---|---|---|
| `mjmirza/AI-Workflow-Delivery-Framework` | Manual delivery templates | No generator, no change check |
| `waseemnasir2k26/n8n-handover-docs` | A docs generator | No delivery freeze or drift check |
| `devtechedge/handoffkit` | A hosted handoff service | Not offline, not a plain file you can commit |

This repo is the offline middle: one command to freeze what you delivered, one command to prove later whether it changed.

## What it does NOT do

- No live n8n connection: it reads exported JSON files only, never your instance, API, or credentials store.
- No restore, replay, import, or execution of workflows.
- No credential values — it cannot hand over a secret, and values under secret-looking keys in node parameters are flagged by key and node and never printed. Do not put secrets in allowlisted fields (webhook path, cron, names, hostnames).
- No judgement of whether the workflow is *correct* — only what it contains and whether it changed since delivery.
- One workflow at a time: a list of several workflows is rejected with a clear error.

## FAQ

**How do I document an n8n workflow for a client?**
Export it, run `generate`, fill in the credential owners, and send `handover.md`. The trigger, steps, failure behaviour, and acceptance block are written for you.

**Will re-exporting the same workflow look like a change?**
No. Ids, positions, timestamps, credential ids, and pinned data are excluded from the hash, so a re-export of the unchanged workflow reports UNCHANGED. The test suite covers exactly this case.

**What counts as CHANGED?**
Any semantic edit: a node added, removed, renamed, or edited (parameters, retry, continue-on-fail, credentials by type/name), connections rewired, trigger path or schedule changed, or allowlisted settings such as timezone or error workflow changed. The report names the nodes and fields for most edits; active/tags/static-data changes may be reported generically.

**Is it safe to send the manifest to the client?**
Yes, subject to the allowlisted trigger details — it contains inventories, hashes, credential type/name, hostnames, and trigger path/method/response mode or cron, but no other parameter values, no full URLs outside the allowlisted webhook-path/cron fields (copied as-is), and no credential ids or values. Do not put secrets in node names, credential names, webhook paths, or hostnames. The raw exported JSON is the sensitive file; share that only through a channel you trust.

**Does it need n8n running, or any packages?**
No. Python 3 standard library only, fully offline.

**What if my export is a list or wrapped in `data`?**
Both are accepted, as long as they contain exactly one workflow.

## Tests

```sh
python3 -m unittest discover -s tests
```

34 tests, all passing, covering: canonical UNCHANGED after re-export with new ids/positions/timestamps, CHANGED naming added/removed/changed nodes and trigger/settings changes, the fake secret absent from every output, list and `data` wrappers, invalid/missing/empty input (exit 2), malformed workflow/manifest shapes (exit 2, no traceback), a non-schedule `expression` value not copied as cron, disconnected nodes, hostname-only extraction, and pinned-data warnings. The documented run path is `python3 n8n-workflow-handover …` — no `chmod`, no install.

**Is there a free n8n handover checklist template in Excel?**
Yes — `n8n-handover-checklist.xlsx` in this repo: dashboard with completion %,
owner/status dropdowns, blocked and unowned flags, and the fictional Lead
Sync example filled in. MIT licensed, no sign-up or email.

## Troubleshooting

| Message / symptom | Cause | Fix |
|---|---|---|
| Exit code 2, invalid JSON | Truncated or hand-edited export | Re-export the workflow from n8n and retry |
| Exit code 2, not a workflow export | Wrong file (e.g. credentials export, or several workflows in one list) | Export exactly one workflow as JSON |
| `check` says CHANGED right after delivery | A semantic edit after the freeze — or the wrong manifest | Read the named nodes; if the edit was agreed, regenerate the handover and re-freeze |
| Dashboard completion looks wrong | Items marked N/A, or blank rows counted | Completion excludes N/A; clear stray text below your last checklist row |
| A credential owner cell is red | Owner is still `[owner not stated]` | Assign one named owner per credential before sign-off |

## More from this series

Free PM, governance, and automation templates by the same author, same rules — worked example, no sign-up:

- [raci-matrix-template](https://github.com/toukirtasnim/raci-matrix-template) — RACI matrix in Excel with exactly-one-Accountable checks
- [decision-log-template](https://github.com/toukirtasnim/decision-log-template) — decision log in Excel: proposed, accepted, superseded, rejected
- [ai-agent-register-template](https://github.com/toukirtasnim/ai-agent-register-template) — AI agent register with owner and kill-switch checks
- [cutover-checklist-validator](https://github.com/toukirtasnim/cutover-checklist-validator) — go-live plan checked for GO / NO-GO

## Sources

Demand and gap evidence gathered before building (search phrases: "hand over n8n workflows to clients", "n8n workflow handover", "document n8n workflow for a client"):

- n8n Community, delivery-manifest post (~2026-11-23): https://community.n8n.io/t/the-delivery-manifest-what-i-freeze-when-i-hand-a-client-their-n8n-workflow-and-why-it-broke-now-takes-two-minutes-to-answer/330262
- Orch8, handoff guide (~2026-11-29): https://orch8.io/blog/n8n-client-workflow-handoff
- Employee Store, export warning — exported JSON carries credential names/ids and possibly auth headers (~2026-11-10): https://employeestore.app/en/articles/n8n-workflow-export
- Vamimi, document-for-client guide (~2026-11-01): https://www.vamimi.com/blog/how-to-document-n8n-workflows-for-clients
- Existing repos checked: `mjmirza/AI-Workflow-Delivery-Framework`, `waseemnasir2k26/n8n-handover-docs`, `devtechedge/handoffkit`

## License

MIT — see [LICENSE](LICENSE).
