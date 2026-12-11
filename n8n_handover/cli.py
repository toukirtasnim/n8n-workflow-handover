"""Command line interface.

Exit codes: 0 success / UNCHANGED, 1 CHANGED (check only), 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from .core import InputError, build_manifest, compare, load_manifest, load_workflow
from .handover import render_handover


def build_parser():
    parser = argparse.ArgumentParser(
        prog="n8n-workflow-handover",
        description=(
            "Hand over an n8n workflow to a client: generate a handover "
            "runbook and delivery manifest from exported JSON, then check "
            "later if it changed since delivery. Offline, no dependencies."
        ),
    )
    parser.add_argument("--version", action="version",
                        version=f"n8n-workflow-handover {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    gen = sub.add_parser(
        "generate",
        help="write handover.md and manifest.json from an exported workflow",
        description="Write handover.md and manifest.json into --out DIR.",
    )
    gen.add_argument("workflow", help="exported n8n workflow JSON file")
    gen.add_argument("--out", required=True,
                     help="directory to write handover.md and manifest.json into")
    gen.add_argument("--json", action="store_true",
                     help="print a machine-readable summary")

    chk = sub.add_parser(
        "check",
        help="check a workflow against a delivery manifest",
        description=(
            "Exit 0 and print UNCHANGED if the workflow matches the "
            "manifest; exit 1 and name added/removed/changed nodes if not."
        ),
    )
    chk.add_argument("workflow", help="exported n8n workflow JSON file")
    chk.add_argument("--manifest", required=True,
                     help="manifest.json written by generate at delivery")
    chk.add_argument("--json", action="store_true",
                     help="print a machine-readable report")
    return parser


def _cmd_generate(args):
    wf = load_workflow(args.workflow)
    manifest = build_manifest(wf)
    handover = render_handover(wf, manifest)
    try:
        os.makedirs(args.out, exist_ok=True)
    except OSError as exc:
        raise InputError(
            f"cannot create output directory {args.out}: {exc.strerror or exc}")
    if not os.path.isdir(args.out):
        raise InputError(f"output path is not a directory: {args.out}")
    handover_path = os.path.join(args.out, "handover.md")
    manifest_path = os.path.join(args.out, "manifest.json")
    try:
        with open(handover_path, "w", encoding="utf-8") as fh:
            fh.write(handover)
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    except OSError as exc:
        raise InputError(f"cannot write output: {exc.strerror or exc}")

    summary = {
        "workflow_name": manifest["workflow_name"],
        "nodes": len(manifest["nodes"]),
        "triggers": [t["name"] for t in manifest["triggers"]],
        "credentials": len(manifest["credentials"]),
        "external_hostnames": [h["hostname"]
                                for h in manifest["external_hostnames"]],
        "secret_looking_keys": manifest["secret_looking_keys"],
        "pinned_data_nodes": manifest["pinned_data_nodes"],
        "disconnected_nodes": manifest["disconnected_nodes"],
        "canonical_sha256": manifest["canonical_sha256"],
        "handover": handover_path,
        "manifest": manifest_path,
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"Workflow: {summary['workflow_name']}")
        print(f"Nodes: {summary['nodes']} "
              f"(triggers: {', '.join(summary['triggers']) or 'none'})")
        print(f"Credentials: {summary['credentials']}, "
              f"external hostnames: {len(summary['external_hostnames'])}, "
              f"secret-looking keys flagged: "
              f"{len(summary['secret_looking_keys'])}")
        print(f"Manifest SHA-256: {summary['canonical_sha256']}")
        print(f"Wrote {handover_path}")
        print(f"Wrote {manifest_path}")
    return 0


def _cmd_check(args):
    wf = load_workflow(args.workflow)
    manifest = load_manifest(args.manifest)
    report = compare(manifest, wf)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif report["status"] == "UNCHANGED":
        print(f"UNCHANGED: {report['workflow_name']} matches the delivery "
              f"manifest ({report['manifest_sha256']})")
    else:
        print(f"CHANGED: {report['workflow_name']} differs from the "
              "delivery manifest")
        for label, key in (("Added nodes", "added_nodes"),
                           ("Removed nodes", "removed_nodes"),
                           ("Changed nodes", "changed_nodes")):
            if report[key]:
                print(f"{label}: {', '.join(report[key])}")
        for label, key in (("Trigger changes", "trigger_changes"),
                           ("Settings changes", "settings_changes"),
                           ("Other changes", "other_changes")):
            for line in report[key]:
                print(f"{label}: {line}")
    return 0 if report["status"] == "UNCHANGED" else 1


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        return _cmd_check(args)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
