"""Render handover.md from a workflow + manifest (allowlisted fields only)."""

from __future__ import annotations

from .core import failure_behaviour, is_trigger


def _trigger_lines(detail):
    lines = [f"- **{detail['name']}** (`{detail['type']}`)"]
    if detail.get("webhook_path"):
        method = detail.get("http_method", "")
        lines.append(
            f"  - Webhook: {method + ' ' if method else ''}"
            f"path `{detail['webhook_path']}`"
        )
    if detail.get("response_mode"):
        lines.append(f"  - Response mode: `{detail['response_mode']}`")
    for cron in detail.get("cron_expressions", []):
        lines.append(f"  - Schedule (cron): `{cron}`")
    if detail.get("schedule_fields"):
        lines.append(
            "  - Schedule fields: "
            + ", ".join(f"`{f}`" for f in detail["schedule_fields"])
            + " (open the trigger node for the exact interval)"
        )
    if detail.get("timezone"):
        lines.append(f"  - Timezone: `{detail['timezone']}`")
    return lines


def render_handover(wf, manifest):
    name = manifest["workflow_name"] or "Untitled workflow"
    settings = manifest["settings"]
    by_name = {}
    for node in wf["nodes"]:
        by_name.setdefault(node["name"], node)

    out = []
    out.append(f"# Handover: {name}")
    out.append("")
    out.append(
        "This runbook was generated offline from the exported n8n workflow "
        "JSON. It lists what starts the workflow, the steps in order, what "
        "happens when a step fails, and every credential and external "
        "service the client needs to own. Credential values and parameter "
        "values are never copied into this document."
    )
    out.append("")
    out.append(f"Delivery manifest hash (SHA-256): `{manifest['canonical_sha256']}`")
    out.append("")

    out.append("## What starts it")
    out.append("")
    if manifest["triggers"]:
        for detail in manifest["triggers"]:
            out.extend(_trigger_lines(detail))
    else:
        out.append(
            "- No trigger node was found. This workflow may only run when "
            "called by another workflow or started by hand — confirm with "
            "the person handing it over."
        )
    if settings.get("timezone"):
        out.append(f"- Workflow timezone: `{settings['timezone']}`")
    else:
        out.append(
            "- Workflow timezone: not set in the export, so the n8n "
            "instance timezone applies."
        )
    out.append("")

    out.append("## Steps in order")
    out.append("")
    if manifest["steps_in_order"]:
        for i, step_name in enumerate(manifest["steps_in_order"], 1):
            node = by_name.get(step_name, {})
            disabled = " (disabled)" if node.get("disabled") else ""
            out.append(f"{i}. **{step_name}** (`{node.get('type', '?')}`){disabled}")
    else:
        out.append("No connected steps were found.")
    if manifest["has_cycle"]:
        out.append("")
        out.append(
            "Note: the connections contain a cycle, so the order above is "
            "approximate for the looping steps."
        )
    if manifest["disconnected_nodes"]:
        out.append("")
        out.append("### Disconnected nodes (not reachable from a trigger)")
        out.append("")
        for step_name in manifest["disconnected_nodes"]:
            node = by_name.get(step_name, {})
            out.append(f"- **{step_name}** (`{node.get('type', '?')}`)")
        out.append("")
        out.append(
            "These nodes never run as exported. Delete them, connect them, "
            "or write down why they are kept before accepting the handover."
        )
    out.append("")

    out.append("## If something fails")
    out.append("")
    if settings.get("errorWorkflow"):
        out.append(
            f"An error workflow is set (`{settings['errorWorkflow']}`). "
            "When a run fails, that workflow is what notifies you — make "
            "sure it is handed over and tested too."
        )
    else:
        out.append(
            "No error workflow is set: if a step fails and does not "
            "continue on fail, the run stops at that step and nobody is "
            "notified automatically."
        )
    out.append("")
    for step_name in manifest["steps_in_order"] + manifest["disconnected_nodes"]:
        node = by_name.get(step_name)
        if node is not None:
            out.append(f"- **{step_name}**: {failure_behaviour(node)}.")
    out.append("")

    out.append("## Credentials to hand over")
    out.append("")
    if manifest["credentials"]:
        out.append(
            "Values are not in this document or in the manifest. The client "
            "creates each credential in their own n8n instance; fill in who "
            "owns it before sign-off."
        )
        out.append("")
        out.append("| Credential type | Credential name | Used by | Owner (fill in) |")
        out.append("|---|---|---|---|")
        for cred in manifest["credentials"]:
            out.append(
                f"| `{cred['type']}` | {cred['name'] or '(unnamed)'} | "
                f"{', '.join(cred['used_by'])} |  |"
            )
    else:
        out.append("No credentials are referenced by this workflow.")
    out.append("")

    out.append("## External services")
    out.append("")
    if manifest["external_hostnames"]:
        out.append("Hostnames only — full URLs are never copied here.")
        out.append("")
        for host in manifest["external_hostnames"]:
            out.append(
                f"- `{host['hostname']}` — used by {', '.join(host['used_by'])}"
            )
    else:
        out.append("No external hostnames were found in node parameters.")
    out.append("")

    out.append("## Warnings before you send this")
    out.append("")
    warnings = []
    if manifest["pinned_data_nodes"]:
        warnings.append(
            "Pinned data is present on: "
            + ", ".join(f"**{n}**" for n in manifest["pinned_data_nodes"])
            + ". Pinned data is sample output frozen into the export; it "
            "was not copied here, but it is inside the exported JSON file "
            "itself. Remove it in n8n and re-export before sending that file."
        )
    for flag in manifest["secret_looking_keys"]:
        warnings.append(
            f"Secret-looking key `{flag['key']}` on node **{flag['node']}** "
            "— its value was not copied here, but it may be inside the "
            "exported JSON. Move it into an n8n credential and rotate it "
            "if the export was already shared."
        )
    warnings.append(
        "The exported workflow JSON itself can carry credential names and "
        "ids, and possibly auth headers typed into node parameters. Treat "
        "the export as sensitive: send this runbook and the manifest "
        "freely, but share the raw export only through a channel you trust."
    )
    for warning in warnings:
        out.append(f"- {warning}")
    out.append("")

    out.append("## What you can edit, and what not to touch")
    out.append("")
    out.append("Safe to edit (then re-run the check below and agree the change):")
    out.append("")
    out.append("- Schedule timing on the trigger, if the business hours change.")
    out.append("- Retry counts and wait times on steps that call external services.")
    out.append("- Message text in notification steps.")
    out.append("")
    out.append("Do not touch without telling the other side first:")
    out.append("")
    out.append(
        "- Node names. Connections and this manifest are keyed by name, so "
        "renaming a node looks like a removal plus an addition."
    )
    out.append("- The webhook path or trigger type — callers depend on it.")
    out.append("- Credential types and names — the inventory above is the contract.")
    out.append("- Adding, removing, or rewiring steps.")
    out.append("")

    out.append("## Checking later whether it changed")
    out.append("")
    out.append(
        "Export the workflow again and compare it with the delivery "
        "manifest. Re-exporting the same workflow (new ids, positions, or "
        "timestamps) still reports UNCHANGED; a real edit names the nodes "
        "that were added, removed, or changed."
    )
    out.append("")
    out.append("```sh")
    out.append(
        "python3 n8n-workflow-handover check workflow.json "
        "--manifest manifest.json"
    )
    out.append("```")
    out.append("")

    out.append("## Acceptance")
    out.append("")
    out.append("- [ ] Trigger tested end to end (webhook called / schedule observed).")
    out.append("- [ ] Every credential above created in the client's n8n and owned by a named person.")
    out.append("- [ ] A forced failure behaved as described in \"If something fails\".")
    out.append("- [ ] Pinned data and secret-looking keys above dealt with.")
    out.append("- [ ] `check` against the delivery manifest reports UNCHANGED.")
    out.append("")
    out.append("Client name: ______________________  Date: ______________________")
    out.append("")
    out.append("Handed over by: ______________________  Date: ______________________")
    out.append("")
    return "\n".join(out)
