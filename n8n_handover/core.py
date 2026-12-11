"""Core logic: parse an exported n8n workflow, build a handover runbook
and a delivery manifest, and later check whether the workflow changed.

Secret-safety rule: parameter values are never dumped wholesale. Only an
allowlist of fields (node name/type, trigger path/method/cron, hostnames,
credential type+name, failure settings, a few workflow settings) ever
reaches the handover, the manifest, stdout, or --json output. Values
under secret-looking keys are flagged by key and node name only.

The manifest hash is canonical: it covers semantic fields and excludes
volatile ones (workflow/version ids, timestamps, node positions and ids,
credential ids, webhook ids, pinData), so re-exporting the same workflow
checks as UNCHANGED.
"""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlparse

MANIFEST_FORMAT = "n8n-workflow-handover/manifest"
MANIFEST_VERSION = 1

# Node fields that change on re-export / re-import and carry no meaning.
VOLATILE_NODE_KEYS = {"id", "position", "webhookId", "createdAt", "updatedAt"}
# Workflow-level fields excluded from the canonical hash.
VOLATILE_WORKFLOW_KEYS = {
    "id", "versionId", "createdAt", "updatedAt", "meta", "pinData",
    "shared", "homeProject", "parentFolder", "isArchived", "triggerCount",
}
# The only workflow settings copied into outputs (all safe scalars).
SETTINGS_ALLOWLIST = (
    "timezone", "errorWorkflow", "saveExecutionProgress",
    "saveManualExecutions", "saveDataErrorExecution",
    "saveDataSuccessExecution", "executionTimeout", "maxExecutionTimeout",
)

SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|authorization|auth[_-]?header|"
    r"private[_-]?key|access[_-]?key|client[_-]?secret|bearer|cookie|"
    r"credential|session[_-]?key|signing[_-]?key|x-api-key)",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s\"'<>\)\]}]+")


class InputError(Exception):
    """Bad input: caller maps this to exit code 2."""


# ---------------------------------------------------------------- loading

def load_json_file(path, what="workflow"):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        raise InputError(f"{what} file not found: {path}")
    except IsADirectoryError:
        raise InputError(f"{what} path is a directory, not a file: {path}")
    except OSError as exc:
        raise InputError(f"cannot read {what} file {path}: {exc.strerror or exc}")
    if not text.strip():
        raise InputError(f"{what} file is empty: {path}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(
            f"{what} file is not valid JSON: {path} "
            f"(line {exc.lineno}, column {exc.colno}: {exc.msg})"
        )


def unwrap_workflow(data, path="workflow"):
    """Accept a single workflow object, a one-item list, or a data wrapper."""
    if isinstance(data, list):
        if len(data) == 1 and isinstance(data[0], dict):
            return _validate_workflow(data[0], path)
        raise InputError(
            f"expected exactly one workflow in {path}, found a list of "
            f"{len(data)} item(s); export a single workflow and try again"
        )
    if isinstance(data, dict) and "data" in data and "nodes" not in data:
        return unwrap_workflow(data["data"], path)
    if isinstance(data, dict):
        return _validate_workflow(data, path)
    raise InputError(
        f"{path} does not look like an n8n workflow export: expected a JSON "
        f"object with 'name' and 'nodes', got {type(data).__name__}"
    )


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_workflow(wf, path):
    """Reject malformed shapes with InputError (exit 2), never a traceback."""
    if not isinstance(wf, dict):
        raise InputError(
            f"{path} does not look like an n8n workflow export: "
            f"expected a JSON object, got {type(wf).__name__}"
        )
    if "name" in wf and wf["name"] is not None \
            and not isinstance(wf["name"], str):
        raise InputError(f"{path}: workflow 'name' is not a string")
    if "active" in wf and not isinstance(wf["active"], bool):
        raise InputError(f"{path}: 'active' is not a boolean")
    if not isinstance(wf.get("nodes"), list):
        raise InputError(
            f"{path} does not look like an n8n workflow export: "
            "missing a 'nodes' list"
        )
    seen_names = set()
    for i, node in enumerate(wf["nodes"]):
        if not isinstance(node, dict):
            raise InputError(
                f"{path}: node #{i + 1} is not an object; "
                "this does not look like an n8n workflow export"
            )
        if not isinstance(node.get("name"), str) or not node["name"] \
                or not isinstance(node.get("type"), str) or not node["type"]:
            raise InputError(
                f"{path}: node #{i + 1} is missing a 'name' or 'type'; "
                "this does not look like an n8n workflow export"
            )
        if node["name"] in seen_names:
            raise InputError(
                f"{path}: duplicate node name {node['name']!r}; "
                "node names must be unique in an n8n workflow export"
            )
        seen_names.add(node["name"])
        if "parameters" in node and not isinstance(node["parameters"], dict):
            raise InputError(
                f"{path}: node {node['name']!r}: 'parameters' is not an object"
            )
        if "credentials" in node:
            if not isinstance(node["credentials"], dict):
                raise InputError(
                    f"{path}: node {node['name']!r}: "
                    "'credentials' is not an object"
                )
            for ctype, cval in node["credentials"].items():
                if not isinstance(ctype, str) or not isinstance(cval, dict):
                    raise InputError(
                        f"{path}: node {node['name']!r}: credential "
                        f"{ctype!r} is not an object"
                    )
                if "name" in cval and cval["name"] is not None \
                        and not isinstance(cval["name"], str):
                    raise InputError(
                        f"{path}: node {node['name']!r}: credential "
                        f"{ctype!r} name is not a string"
                    )
        # Failure fields are copied into the runbook: scalars only.
        for field in ("disabled", "retryOnFail", "continueOnFail"):
            if field in node and not isinstance(node[field], bool):
                raise InputError(
                    f"{path}: node {node['name']!r}: {field!r} is not a boolean"
                )
        for field in ("maxTries", "waitBetweenTries"):
            if field in node and node[field] is not None \
                    and not _is_number(node[field]):
                raise InputError(
                    f"{path}: node {node['name']!r}: {field!r} is not a number"
                )
        if "onError" in node and node["onError"] is not None \
                and not isinstance(node["onError"], str):
            raise InputError(
                f"{path}: node {node['name']!r}: 'onError' is not a string"
            )
    if "connections" in wf:
        if not isinstance(wf["connections"], dict):
            raise InputError(f"{path}: 'connections' is not an object")
        for source, by_type in wf["connections"].items():
            if not isinstance(source, str) or not isinstance(by_type, dict):
                raise InputError(
                    f"{path}: connections for {source!r} are not an object"
                )
            for conn_type, outputs in by_type.items():
                if not isinstance(conn_type, str) \
                        or not isinstance(outputs, list):
                    raise InputError(
                        f"{path}: connections {source!r}/{conn_type!r} "
                        "are not a list"
                    )
                for targets in outputs:
                    if not isinstance(targets, list):
                        raise InputError(
                            f"{path}: connections {source!r}/{conn_type!r} "
                            "contain a non-list output"
                        )
                    for target in targets:
                        if not isinstance(target, dict) \
                                or not isinstance(target.get("node"), str) \
                                or not target["node"]:
                            raise InputError(
                                f"{path}: a connection from {source!r} "
                                "is not an object with a node name"
                            )
                        if "type" in target \
                                and not isinstance(target["type"], str):
                            raise InputError(
                                f"{path}: a connection from {source!r} "
                                "has a non-string type"
                            )
                        if "index" in target and (
                                not isinstance(target["index"], int)
                                or isinstance(target["index"], bool)):
                            raise InputError(
                                f"{path}: a connection from {source!r} "
                                "has a non-integer index"
                            )
    if "settings" in wf:
        if not isinstance(wf["settings"], dict):
            raise InputError(f"{path}: 'settings' is not an object")
        # Allowlisted settings are copied into outputs: scalars only.
        for field in ("timezone", "errorWorkflow"):
            value = wf["settings"].get(field)
            if value is not None and not isinstance(value, str):
                raise InputError(
                    f"{path}: setting {field!r} is not a string"
                )
        for field in ("saveExecutionProgress", "saveManualExecutions",
                      "saveDataErrorExecution", "saveDataSuccessExecution"):
            value = wf["settings"].get(field)
            if value is not None and not isinstance(value, bool):
                raise InputError(
                    f"{path}: setting {field!r} is not a boolean"
                )
        for field in ("executionTimeout", "maxExecutionTimeout"):
            value = wf["settings"].get(field)
            if value is not None and not _is_number(value):
                raise InputError(
                    f"{path}: setting {field!r} is not a number"
                )
    if "tags" in wf and wf["tags"] is not None:
        if not isinstance(wf["tags"], list) or any(
                not isinstance(tag, (str, dict))
                or (isinstance(tag, dict) and "name" in tag
                    and tag["name"] is not None
                    and not isinstance(tag["name"], str))
                for tag in wf["tags"]):
            raise InputError(f"{path}: 'tags' is not a list of tags")
    if "pinData" in wf and wf["pinData"] is not None \
            and not isinstance(wf["pinData"], dict):
        raise InputError(f"{path}: 'pinData' is not an object")
    return wf


def load_workflow(path):
    return unwrap_workflow(load_json_file(path, "workflow"), path)


def _validate_manifest(data, path="manifest"):
    """Reject malformed manifest shapes with InputError (exit 2)."""
    if not isinstance(data, dict) or data.get("format") != MANIFEST_FORMAT:
        raise InputError(
            f"{path} is not a manifest written by n8n-workflow-handover "
            f"(missing format '{MANIFEST_FORMAT}')"
        )

    def damaged(detail):
        raise InputError(f"{path} is a damaged manifest: {detail}")

    if not isinstance(data.get("canonical_sha256"), str) \
            or not data["canonical_sha256"]:
        damaged("missing hash")
    if not isinstance(data.get("nodes"), list):
        damaged("'nodes' is not a list")
    for i, entry in enumerate(data["nodes"]):
        if not isinstance(entry, dict):
            damaged(f"node #{i + 1} is not an object")
        if not isinstance(entry.get("name"), str) or not entry["name"]:
            damaged(f"node #{i + 1} is missing a name")
        if not isinstance(entry.get("sha256"), str) or not entry["sha256"]:
            damaged(f"node {entry['name']!r} is missing its hash")
        if "type" in entry and not isinstance(entry["type"], str):
            damaged(f"node {entry['name']!r} type is not a string")
    if "workflow_name" in data and data["workflow_name"] is not None \
            and not isinstance(data["workflow_name"], str):
        damaged("'workflow_name' is not a string")
    if "triggers" in data:
        if not isinstance(data["triggers"], list):
            damaged("'triggers' is not a list")
        for trigger in data["triggers"]:
            if not isinstance(trigger, dict):
                damaged("a trigger is not an object")
            if not isinstance(trigger.get("name"), str) or not trigger["name"] \
                    or not isinstance(trigger.get("type"), str) or not trigger["type"]:
                damaged("a trigger is missing its name or type")
            for field in ("name", "type", "webhook_path", "http_method",
                          "response_mode", "timezone"):
                if field in trigger and not isinstance(trigger[field], str):
                    damaged(f"trigger field {field!r} is not a string")
            for field in ("cron_expressions", "schedule_fields"):
                if field in trigger and (
                        not isinstance(trigger[field], list)
                        or any(not isinstance(v, str)
                               for v in trigger[field])):
                    damaged(f"trigger field {field!r} is not a list of strings")
    if "settings" in data and data["settings"] is not None:
        if not isinstance(data["settings"], dict):
            damaged("'settings' is not an object")
        for key, value in data["settings"].items():
            if not isinstance(key, str) or not (
                    value is None or isinstance(value, (str, bool))
                    or _is_number(value)):
                damaged(f"setting {key!r} is not a scalar")
    for field in ("connections", "credentials", "external_hostnames",
                  "secret_looking_keys"):
        if field in data and (
                not isinstance(data[field], list)
                or any(not isinstance(v, dict) for v in data[field])):
            damaged(f"{field!r} is not a list of objects")
    for field in ("steps_in_order", "disconnected_nodes",
                  "pinned_data_nodes"):
        if field in data and (
                not isinstance(data[field], list)
                or any(not isinstance(v, str) for v in data[field])):
            damaged(f"{field!r} is not a list of strings")
    if "has_cycle" in data and not isinstance(data["has_cycle"], bool):
        damaged("'has_cycle' is not a boolean")
    return data


def load_manifest(path):
    return _validate_manifest(load_json_file(path, "manifest"), path)


# ------------------------------------------------------------- canonical

def _canonical(value):
    """Recursively sort dict keys so key order never changes a hash."""
    if isinstance(value, dict):
        return {k: _canonical(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [_canonical(v) for v in value]
    return value


def _sha256(obj):
    blob = json.dumps(
        _canonical(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def semantic_node(node):
    """The meaning-bearing part of a node, for hashing only (never printed)."""
    out = {}
    for key, value in node.items():
        if key in VOLATILE_NODE_KEYS:
            continue
        if key == "credentials" and isinstance(value, dict):
            # Credential type + name are meaning; the id is volatile.
            out[key] = {
                ctype: {"name": (cval or {}).get("name")}
                if isinstance(cval, dict) else {}
                for ctype, cval in value.items()
            }
            continue
        out[key] = value
    return out


def semantic_settings(wf):
    settings = wf.get("settings") or {}
    return {k: settings[k] for k in SETTINGS_ALLOWLIST if k in settings}


def edges_of(wf):
    """Sorted connection edges: source -> target (names, type, indexes)."""
    edges = []
    connections = wf.get("connections") or {}
    for source in sorted(connections):
        by_type = connections[source]
        if not isinstance(by_type, dict):
            continue
        for conn_type in sorted(by_type):
            outputs = by_type[conn_type]
            if not isinstance(outputs, list):
                continue
            for out_index, targets in enumerate(outputs):
                if not isinstance(targets, list):
                    continue
                for target in targets:
                    if isinstance(target, dict) and target.get("node"):
                        edges.append({
                            "from": source,
                            "to": target["node"],
                            "type": target.get("type", conn_type),
                            "output_index": out_index,
                            "input_index": target.get("index", 0),
                        })
    edges.sort(key=lambda e: (e["from"], e["to"], e["type"],
                              e["output_index"], e["input_index"]))
    return edges


def tag_names(wf):
    tags = wf.get("tags")
    if not isinstance(tags, list):
        return []
    names = []
    for tag in tags:
        if isinstance(tag, dict) and tag.get("name"):
            names.append(str(tag["name"]))
        elif isinstance(tag, str):
            names.append(tag)
    return sorted(names)


def canonical_workflow(wf):
    """Everything the delivery hash covers. Hash input only, never printed."""
    nodes = sorted(
        (semantic_node(n) for n in wf["nodes"]),
        key=lambda n: (n.get("name", ""), n.get("type", "")),
    )
    return {
        "name": wf.get("name"),
        "active": bool(wf.get("active", False)),
        "nodes": nodes,
        "connections": edges_of(wf),
        "settings": semantic_settings(wf),
        "tags": tag_names(wf),
        # Hashed (so a change is detected) but never copied into outputs.
        "staticData": wf.get("staticData"),
    }


# -------------------------------------------------------------- inventory

def is_trigger(node):
    ntype = node.get("type", "")
    short = ntype.rsplit(".", 1)[-1].lower()
    return (
        short.endswith("trigger")
        or short in {"webhook", "cron", "manualtrigger"}
        or "trigger" in short
    )


def _find_cron_expressions(value, found):
    if isinstance(value, dict):
        for key, val in value.items():
            if key in ("cronExpression", "expression") and isinstance(val, str) \
                    and val.strip():
                found.append(val.strip())
            else:
                _find_cron_expressions(val, found)
    elif isinstance(value, list):
        for item in value:
            _find_cron_expressions(item, found)
    return found


def trigger_detail(node, timezone):
    """Allowlisted trigger facts: name, type, webhook path/method or cron."""
    params = node.get("parameters") or {}
    if not isinstance(params, dict):
        raise InputError(
            f"node {node.get('name')!r}: 'parameters' is not an object")
    detail = {"name": node["name"], "type": node["type"]}
    short = node["type"].rsplit(".", 1)[-1].lower()
    if short == "webhook":
        if isinstance(params.get("path"), str) and params["path"]:
            detail["webhook_path"] = params["path"]
        if isinstance(params.get("httpMethod"), str) and params["httpMethod"]:
            detail["http_method"] = params["httpMethod"]
        if isinstance(params.get("responseMode"), str) and params["responseMode"]:
            detail["response_mode"] = params["responseMode"]
    # Only schedule/cron triggers carry a cron expression worth copying;
    # an "expression" parameter on any other node is never copied.
    is_schedule = "schedule" in node["type"].lower() \
        or "cron" in node["type"].lower()
    crons = _find_cron_expressions(params, []) if is_schedule else []
    if crons:
        detail["cron_expressions"] = sorted(set(crons))
    elif is_schedule:
        # Interval-style schedule: report the field names only, e.g. "hours".
        fields = []

        def collect(v):
            if isinstance(v, dict):
                if isinstance(v.get("field"), str):
                    fields.append(v["field"])
                for val in v.values():
                    collect(val)
            elif isinstance(v, list):
                for item in v:
                    collect(item)

        collect(params)
        if fields:
            detail["schedule_fields"] = sorted(set(fields))
    if timezone:
        detail["timezone"] = timezone
    return detail


def failure_behaviour(node):
    parts = []
    if node.get("retryOnFail"):
        tries = node.get("maxTries")
        wait = node.get("waitBetweenTries")
        text = f"retries on failure (max tries: {tries})" if tries \
            else "retries on failure"
        if wait:
            text += f", waiting {wait} ms between tries"
        parts.append(text)
    on_error = node.get("onError")
    if node.get("continueOnFail") or on_error == "continueRegularOutput":
        parts.append("continues to the next step if it fails")
    elif on_error == "continueErrorOutput":
        parts.append("sends failures down its error output")
    elif on_error == "stopWorkflow":
        parts.append("stops the workflow if it fails")
    if not parts:
        parts.append("no retry and no continue-on-fail set")
    return "; ".join(parts)


def credentials_inventory(wf):
    by_key = {}
    for node in wf["nodes"]:
        creds = node.get("credentials")
        if not isinstance(creds, dict):
            continue
        for ctype in sorted(creds):
            cval = creds[ctype]
            cname = cval.get("name") if isinstance(cval, dict) else None
            key = (ctype, cname)
            entry = by_key.setdefault(
                key, {"type": ctype, "name": cname, "used_by": []})
            entry["used_by"].append(node["name"])
    out = sorted(by_key.values(), key=lambda e: (e["type"], e["name"] or ""))
    for entry in out:
        entry["used_by"] = sorted(set(entry["used_by"]))
    return out


def external_hosts(wf):
    """Hostnames only — never a full URL, path, or query string."""
    by_host = {}

    def scan(value, node_name):
        if isinstance(value, str):
            for match in URL_RE.findall(value):
                host = urlparse(match).hostname
                if host:
                    by_host.setdefault(host.lower(), set()).add(node_name)
        elif isinstance(value, dict):
            for val in value.values():
                scan(val, node_name)
        elif isinstance(value, list):
            for item in value:
                scan(item, node_name)

    for node in wf["nodes"]:
        scan(node.get("parameters") or {}, node["name"])
    return [
        {"hostname": host, "used_by": sorted(by_host[host])}
        for host in sorted(by_host)
    ]


def secret_flags(wf):
    """Flag secret-looking keys by key + node only. Values never read out."""
    flags = []

    def scan(value, node_name, key_path):
        if isinstance(value, dict):
            # n8n header/query parameter shape: {"name": "Authorization",
            # "value": ...} — the header name is the secret-looking key.
            name_val = value.get("name")
            if isinstance(name_val, str) and "value" in value \
                    and SECRET_KEY_RE.search(name_val):
                flags.append({"node": node_name, "key": name_val})
            for key, val in value.items():
                if SECRET_KEY_RE.search(str(key)):
                    flags.append({"node": node_name, "key": str(key)})
                else:
                    scan(val, node_name, key_path + [str(key)])
        elif isinstance(value, list):
            for item in value:
                scan(item, node_name, key_path)

    for node in wf["nodes"]:
        scan(node.get("parameters") or {}, node["name"], [])
    seen, out = set(), []
    for flag in sorted(flags, key=lambda f: (f["node"], f["key"])):
        key = (flag["node"], flag["key"])
        if key not in seen:
            seen.add(key)
            out.append(flag)
    return out


def pinned_data_nodes(wf):
    pin = wf.get("pinData")
    if not isinstance(pin, dict):
        return []
    return sorted(k for k, v in pin.items() if v not in (None, [], {}, ""))


def ordered_steps(wf):
    """Nodes in connection (topological) order; disconnected listed apart.

    Returns (ordered_node_names, disconnected_names, has_cycle).
    Ties keep the export's original node order.
    """
    names = [n["name"] for n in wf["nodes"]]
    order_index = {name: i for i, name in enumerate(names)}
    edges = edges_of(wf)
    adjacency = {name: [] for name in names}
    indegree = {name: 0 for name in names}
    for edge in edges:
        if edge["from"] in adjacency and edge["to"] in indegree:
            adjacency[edge["from"]].append(edge["to"])
            indegree[edge["to"]] += 1

    # Reachable from any trigger (or, with no trigger, part of any edge).
    triggers = [n["name"] for n in wf["nodes"] if is_trigger(n)]
    if triggers:
        reachable, stack = set(), list(triggers)
        while stack:
            current = stack.pop()
            if current in reachable:
                continue
            reachable.add(current)
            stack.extend(adjacency.get(current, []))
    else:
        reachable = {e["from"] for e in edges} | {e["to"] for e in edges}
    disconnected = [n for n in names if n not in reachable]

    # Kahn's algorithm over reachable nodes, original order for ties.
    remaining_indegree = {
        n: sum(1 for e in edges if e["to"] == n and e["from"] in reachable)
        for n in reachable
    }
    ready = sorted(
        [n for n in reachable if remaining_indegree[n] == 0],
        key=lambda n: order_index[n],
    )
    ordered = []
    while ready:
        current = ready.pop(0)
        ordered.append(current)
        for nxt in adjacency.get(current, []):
            if nxt not in reachable:
                continue
            remaining_indegree[nxt] -= 1
            if remaining_indegree[nxt] == 0:
                ready.append(nxt)
        ready.sort(key=lambda n: order_index[n])
    has_cycle = len(ordered) < len(reachable)
    if has_cycle:
        ordered.extend(
            sorted(reachable - set(ordered), key=lambda n: order_index[n]))
    return ordered, disconnected, has_cycle


def build_manifest(wf):
    _validate_workflow(wf, "workflow")
    settings = semantic_settings(wf)
    timezone = settings.get("timezone")
    ordered, disconnected, has_cycle = ordered_steps(wf)
    nodes = []
    for node in sorted(wf["nodes"], key=lambda n: n["name"]):
        entry = {
            "name": node["name"],
            "type": node["type"],
            "sha256": _sha256(semantic_node(node)),
        }
        if node.get("disabled"):
            entry["disabled"] = True
        nodes.append(entry)
    return {
        "format": MANIFEST_FORMAT,
        "format_version": MANIFEST_VERSION,
        "workflow_name": wf.get("name"),
        "canonical_sha256": _sha256(canonical_workflow(wf)),
        "settings": settings,
        "triggers": [
            trigger_detail(n, timezone) for n in wf["nodes"] if is_trigger(n)
        ],
        "steps_in_order": ordered,
        "disconnected_nodes": disconnected,
        "has_cycle": has_cycle,
        "nodes": nodes,
        "connections": edges_of(wf),
        "credentials": credentials_inventory(wf),
        "external_hostnames": external_hosts(wf),
        "secret_looking_keys": secret_flags(wf),
        "pinned_data_nodes": pinned_data_nodes(wf),
    }


# ------------------------------------------------------------------ check

def compare(manifest, wf):
    """Diff a stored manifest against a fresh workflow. Returns a report."""
    _validate_manifest(manifest)
    current = build_manifest(wf)
    report = {
        "status": "UNCHANGED",
        "workflow_name": current["workflow_name"],
        "manifest_sha256": manifest.get("canonical_sha256"),
        "current_sha256": current["canonical_sha256"],
        "added_nodes": [],
        "removed_nodes": [],
        "changed_nodes": [],
        "trigger_changes": [],
        "settings_changes": [],
        "other_changes": [],
    }
    if manifest.get("canonical_sha256") == current["canonical_sha256"]:
        return report
    report["status"] = "CHANGED"

    old_nodes = {}
    for entry in manifest.get("nodes", []):
        old_nodes.setdefault(entry.get("name"), []).append(entry.get("sha256"))
    new_nodes = {}
    for entry in current["nodes"]:
        new_nodes.setdefault(entry.get("name"), []).append(entry.get("sha256"))
    for name in sorted(set(new_nodes) - set(old_nodes)):
        report["added_nodes"].append(name)
    for name in sorted(set(old_nodes) - set(new_nodes)):
        report["removed_nodes"].append(name)
    for name in sorted(set(old_nodes) & set(new_nodes)):
        if sorted(old_nodes[name]) != sorted(new_nodes[name]):
            report["changed_nodes"].append(name)

    old_triggers = {t.get("name"): t for t in manifest.get("triggers", [])
                    if isinstance(t, dict)}
    new_triggers = {t.get("name"): t for t in current["triggers"]}
    for name in sorted(set(new_triggers) - set(old_triggers)):
        report["trigger_changes"].append(f"trigger added: {name}")
    for name in sorted(set(old_triggers) - set(new_triggers)):
        report["trigger_changes"].append(f"trigger removed: {name}")
    for name in sorted(set(old_triggers) & set(new_triggers)):
        old_t, new_t = old_triggers[name], new_triggers[name]
        for key in sorted(set(old_t) | set(new_t)):
            if key != "name" and old_t.get(key) != new_t.get(key):
                report["trigger_changes"].append(
                    f"trigger {name}: {key} {old_t.get(key)!r} -> "
                    f"{new_t.get(key)!r}"
                )

    old_settings = manifest.get("settings") or {}
    new_settings = current["settings"]
    for key in sorted(set(old_settings) | set(new_settings)):
        if old_settings.get(key) != new_settings.get(key):
            report["settings_changes"].append(
                f"{key}: {old_settings.get(key)!r} -> {new_settings.get(key)!r}"
            )

    if manifest.get("workflow_name") != current["workflow_name"]:
        report["other_changes"].append(
            f"workflow renamed: {manifest.get('workflow_name')!r} -> "
            f"{current['workflow_name']!r}"
        )
    if manifest.get("connections") != current["connections"]:
        report["other_changes"].append("connections changed")
    if manifest.get("credentials") != current["credentials"]:
        report["other_changes"].append(
            "credentials inventory changed (type/name/used-by)")
    if manifest.get("external_hostnames") != current["external_hostnames"]:
        report["other_changes"].append("external hostnames changed")
    if not (report["added_nodes"] or report["removed_nodes"]
            or report["changed_nodes"] or report["trigger_changes"]
            or report["settings_changes"] or report["other_changes"]):
        report["other_changes"].append(
            "workflow content changed (hash differs; no node, trigger, or "
            "settings difference could be named)")
    return report
