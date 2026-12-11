"""Tests for n8n-workflow-handover. Run: python3 -m unittest discover -s tests

The wrapper is always invoked through sys.executable, so the suite passes
from a raw clone where the wrapper has no executable bit.
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRAPPER = os.path.join(ROOT, "n8n-workflow-handover")
EXAMPLE = os.path.join(ROOT, "examples", "lead-sync-workflow.json")
CHANGED = os.path.join(ROOT, "examples", "lead-sync-workflow-changed.json")
SECRET = "demo-secret-value-not-real"
PINNED = "pinned-demo-value@example.com"

sys.path.insert(0, ROOT)
from n8n_handover.core import build_manifest, compare  # noqa: E402


def run_cli(*args):
    return subprocess.run(
        [sys.executable, WRAPPER, *args],
        capture_output=True, text=True, cwd=ROOT,
    )


def load_example():
    with open(EXAMPLE, encoding="utf-8") as fh:
        return json.load(fh)


class TempDirMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def write_json(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)
        return path

    def generate(self, workflow_path):
        out = os.path.join(self.dir, "out")
        result = run_cli("generate", workflow_path, "--out", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(os.path.join(out, "handover.md"), encoding="utf-8") as fh:
            handover = fh.read()
        with open(os.path.join(out, "manifest.json"), encoding="utf-8") as fh:
            manifest_text = fh.read()
        return result, handover, manifest_text, json.loads(manifest_text)


class TestGenerate(TempDirMixin, unittest.TestCase):
    def test_generate_example(self):
        result, handover, _, manifest = self.generate(EXAMPLE)
        self.assertIn("Lead Sync (fictional example)", result.stdout)
        self.assertIn("## What starts it", handover)
        self.assertIn("POST path `lead-sync`", handover)
        self.assertIn("Europe/London", handover)
        self.assertEqual(
            manifest["steps_in_order"],
            ["Lead Webhook", "Has Email?", "Create CRM Lead",
             "Notify Sales Channel"],
        )
        self.assertEqual(manifest["workflow_name"],
                         "Lead Sync (fictional example)")
        self.assertEqual(len(manifest["canonical_sha256"]), 64)

    def test_steps_follow_connections_not_export_order(self):
        wf = load_example()
        wf["nodes"] = list(reversed(wf["nodes"]))
        _, _, _, manifest = self.generate(self.write_json("w.json", wf))
        self.assertEqual(manifest["steps_in_order"][0], "Lead Webhook")
        self.assertEqual(manifest["steps_in_order"][-1],
                         "Notify Sales Channel")

    def test_failure_behaviour_and_run_stops(self):
        _, handover, _, _ = self.generate(EXAMPLE)
        self.assertIn("retries on failure (max tries: 3)", handover)
        self.assertIn("continues to the next step if it fails", handover)
        self.assertIn("run stops at that step", handover)

    def test_error_workflow_reported(self):
        wf = load_example()
        wf["settings"]["errorWorkflow"] = "error-workflow-example"
        _, handover, _, _ = self.generate(self.write_json("w.json", wf))
        self.assertIn("An error workflow is set", handover)
        self.assertNotIn("run stops at that step", handover)

    def test_credentials_type_and_name_only_owner_blank(self):
        _, handover, manifest_text, manifest = self.generate(EXAMPLE)
        self.assertIn("| `httpHeaderAuth` | Example CRM API |", handover)
        self.assertIn("Owner (fill in)", handover)
        self.assertNotIn("cred-example-1", handover)
        self.assertNotIn("cred-example-1", manifest_text)
        self.assertEqual(
            {(c["type"], c["name"]) for c in manifest["credentials"]},
            {("httpHeaderAuth", "Example CRM API"),
             ("slackApi", "Example Slack")},
        )

    def test_external_hostname_only_no_full_url(self):
        _, handover, manifest_text, manifest = self.generate(EXAMPLE)
        self.assertEqual(
            [h["hostname"] for h in manifest["external_hostnames"]],
            ["api.example.com"],
        )
        for text in (handover, manifest_text):
            self.assertNotIn("/v1/leads", text)
            self.assertNotIn("source=website", text)

    def test_secret_value_never_in_any_output(self):
        result, handover, manifest_text, manifest = self.generate(EXAMPLE)
        self.assertEqual(
            manifest["secret_looking_keys"],
            [{"node": "Create CRM Lead", "key": "Authorization"}],
        )
        self.assertIn("Secret-looking key `Authorization`", handover)
        json_result = run_cli(
            "generate", EXAMPLE, "--out", os.path.join(self.dir, "o2"),
            "--json")
        self.assertEqual(json_result.returncode, 0, json_result.stderr)
        for text in (result.stdout, result.stderr, handover, manifest_text,
                     json_result.stdout):
            self.assertNotIn(SECRET, text)

    def test_secret_named_parameter_key_flagged(self):
        wf = load_example()
        wf["nodes"][2]["parameters"]["apiKey"] = "another-fake-value"
        _, handover, manifest_text, manifest = self.generate(
            self.write_json("w.json", wf))
        self.assertIn({"node": "Create CRM Lead", "key": "apiKey"},
                      manifest["secret_looking_keys"])
        self.assertNotIn("another-fake-value", handover)
        self.assertNotIn("another-fake-value", manifest_text)

    def test_pinned_data_warned_value_not_copied(self):
        _, handover, manifest_text, manifest = self.generate(EXAMPLE)
        self.assertEqual(manifest["pinned_data_nodes"], ["Lead Webhook"])
        self.assertIn("Pinned data is present on: **Lead Webhook**", handover)
        self.assertNotIn(PINNED, handover)
        self.assertNotIn(PINNED, manifest_text)

    def test_disconnected_node_listed(self):
        wf = load_example()
        wf["nodes"].append({
            "id": "node-orphan", "name": "Forgotten Step",
            "type": "n8n-nodes-base.set", "typeVersion": 3,
            "position": [0, 0], "parameters": {},
        })
        _, handover, _, manifest = self.generate(
            self.write_json("w.json", wf))
        self.assertEqual(manifest["disconnected_nodes"], ["Forgotten Step"])
        self.assertIn("Disconnected nodes", handover)
        self.assertIn("Forgotten Step", handover)

    def test_schedule_trigger_cron_and_timezone(self):
        wf = {
            "name": "Nightly Report",
            "nodes": [
                {"id": "1", "name": "Every Morning",
                 "type": "n8n-nodes-base.scheduleTrigger", "typeVersion": 1.2,
                 "position": [0, 0],
                 "parameters": {"rule": {"interval": [
                     {"field": "cronExpression",
                      "expression": "0 9 * * 1-5"}]}}},
                {"id": "2", "name": "Send Report",
                 "type": "n8n-nodes-base.httpRequest", "typeVersion": 4,
                 "position": [200, 0],
                 "parameters": {"url": "https://reports.example.org/send"}},
            ],
            "connections": {"Every Morning": {"main": [[
                {"node": "Send Report", "type": "main", "index": 0}]]}},
            "settings": {"timezone": "Asia/Dhaka"},
        }
        _, handover, _, manifest = self.generate(self.write_json("w.json", wf))
        self.assertIn("Schedule (cron): `0 9 * * 1-5`", handover)
        self.assertIn("Asia/Dhaka", handover)
        self.assertEqual(manifest["triggers"][0]["cron_expressions"],
                         ["0 9 * * 1-5"])

    def test_non_schedule_expression_not_copied_as_cron(self):
        wf = load_example()
        wf["nodes"][0]["parameters"]["expression"] = \
            "fake-expression-value-not-a-cron"
        wf["nodes"][0]["parameters"]["rule"] = {"interval": [
            {"field": "cronExpression",
             "expression": "fake-cron-value-not-a-schedule"}]}
        _, handover, manifest_text, manifest = self.generate(
            self.write_json("w.json", wf))
        self.assertNotIn("cron_expressions", manifest["triggers"][0])
        for text in (handover, manifest_text):
            self.assertNotIn("fake-expression-value-not-a-cron", text)
            self.assertNotIn("fake-cron-value-not-a-schedule", text)

    def test_generate_json_summary(self):
        out = os.path.join(self.dir, "out")
        result = run_cli("generate", EXAMPLE, "--out", out, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["nodes"], 4)
        self.assertEqual(summary["triggers"], ["Lead Webhook"])
        self.assertTrue(os.path.exists(summary["handover"]))
        self.assertTrue(os.path.exists(summary["manifest"]))


class TestCheck(TempDirMixin, unittest.TestCase):
    def manifest_path(self):
        out = os.path.join(self.dir, "out")
        result = run_cli("generate", EXAMPLE, "--out", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        return os.path.join(out, "manifest.json")

    def test_check_unchanged_exit_0(self):
        result = run_cli("check", EXAMPLE, "--manifest", self.manifest_path())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("UNCHANGED:"))

    def test_reexport_with_new_ids_positions_timestamps_unchanged(self):
        wf = load_example()
        wf["id"] = "totally-different-id"
        wf["versionId"] = "another-version"
        wf["createdAt"] = "2030-01-01T00:00:00.000Z"
        wf["updatedAt"] = "2030-01-02T00:00:00.000Z"
        wf["pinData"] = {}
        for node in wf["nodes"]:
            node["id"] = node["id"] + "-new"
            node["position"] = [999, 999]
            if "webhookId" in node:
                node["webhookId"] = "new-webhook-id"
            for cred in (node.get("credentials") or {}).values():
                cred["id"] = "new-credential-id"
        path = self.write_json("reexport.json", wf)
        result = run_cli("check", path, "--manifest", self.manifest_path())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith("UNCHANGED:"))

    def test_check_changed_names_nodes_and_settings_exit_1(self):
        result = run_cli("check", CHANGED, "--manifest", self.manifest_path())
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stdout.startswith("CHANGED:"))
        self.assertIn("Added nodes: Archive Lead", result.stdout)
        self.assertIn("Changed nodes: Create CRM Lead", result.stdout)
        self.assertIn("Settings changes: timezone:", result.stdout)
        self.assertIn("Trigger changes: trigger Lead Webhook: timezone",
                      result.stdout)
        self.assertNotIn(SECRET, result.stdout)

    def test_check_removed_node_named(self):
        wf = load_example()
        wf["nodes"] = [n for n in wf["nodes"]
                       if n["name"] != "Notify Sales Channel"]
        wf["connections"].pop("Create CRM Lead", None)
        path = self.write_json("removed.json", wf)
        result = run_cli("check", path, "--manifest", self.manifest_path())
        self.assertEqual(result.returncode, 1)
        self.assertIn("Removed nodes: Notify Sales Channel", result.stdout)

    def test_check_trigger_path_change_named(self):
        wf = load_example()
        wf["nodes"][0]["parameters"]["path"] = "lead-sync-v2"
        path = self.write_json("trigger.json", wf)
        result = run_cli("check", path, "--manifest", self.manifest_path())
        self.assertEqual(result.returncode, 1)
        self.assertIn("Changed nodes: Lead Webhook", result.stdout)
        self.assertIn("webhook_path", result.stdout)

    def test_check_json_report(self):
        result = run_cli("check", CHANGED, "--manifest",
                         self.manifest_path(), "--json")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "CHANGED")
        self.assertEqual(report["added_nodes"], ["Archive Lead"])
        self.assertEqual(report["changed_nodes"], ["Create CRM Lead"])
        self.assertNotIn(SECRET, result.stdout)

    def test_compare_unit_unchanged(self):
        wf = load_example()
        report = compare(build_manifest(wf), copy.deepcopy(wf))
        self.assertEqual(report["status"], "UNCHANGED")


class TestInputShapes(TempDirMixin, unittest.TestCase):
    def test_list_wrapper_accepted(self):
        path = self.write_json("list.json", [load_example()])
        result, _, _, manifest = self.generate(path)
        self.assertEqual(manifest["nodes"].__len__(), 4)

    def test_data_wrapper_object_accepted(self):
        path = self.write_json("data.json", {"data": load_example()})
        _, _, _, manifest = self.generate(path)
        self.assertEqual(len(manifest["nodes"]), 4)

    def test_data_wrapper_list_accepted(self):
        path = self.write_json("data.json", {"data": [load_example()]})
        _, _, _, manifest = self.generate(path)
        self.assertEqual(len(manifest["nodes"]), 4)

    def test_two_workflows_in_list_rejected(self):
        path = self.write_json("two.json", [load_example(), load_example()])
        result = run_cli("generate", path, "--out",
                         os.path.join(self.dir, "out"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("exactly one workflow", result.stderr)

    def test_missing_file_exit_2(self):
        result = run_cli("generate", os.path.join(self.dir, "nope.json"),
                         "--out", os.path.join(self.dir, "out"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("not found", result.stderr)

    def test_empty_file_exit_2(self):
        path = self.write_json("empty.json", "   \n")
        result = run_cli("generate", path, "--out",
                         os.path.join(self.dir, "out"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("empty", result.stderr)

    def test_invalid_json_exit_2(self):
        path = self.write_json("bad.json", "{not json")
        result = run_cli("generate", path, "--out",
                         os.path.join(self.dir, "out"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("not valid JSON", result.stderr)

    def test_not_a_workflow_exit_2(self):
        path = self.write_json("nope.json", {"hello": "world"})
        result = run_cli("generate", path, "--out",
                         os.path.join(self.dir, "out"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("does not look like an n8n workflow", result.stderr)

    def test_check_bad_manifest_exit_2(self):
        path = self.write_json("manifest.json", {"hello": "world"})
        result = run_cli("check", EXAMPLE, "--manifest", path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a manifest", result.stderr)

    def test_check_missing_manifest_exit_2(self):
        result = run_cli("check", EXAMPLE, "--manifest",
                         os.path.join(self.dir, "nope.json"))
        self.assertEqual(result.returncode, 2)

    def test_malformed_workflow_shapes_exit_2_no_traceback(self):
        def node_not_object(wf):
            wf["nodes"] = ["oops"]

        def parameters_not_object(wf):
            wf["nodes"][0]["parameters"] = "oops"

        def parameters_list(wf):
            wf["nodes"][2]["parameters"] = ["oops"]

        def node_name_not_string(wf):
            wf["nodes"][0]["name"] = 123

        def credentials_not_object(wf):
            wf["nodes"][2]["credentials"] = ["oops"]

        def connection_target_not_object(wf):
            wf["connections"]["Lead Webhook"]["main"] = [["oops"]]

        def connection_node_not_string(wf):
            wf["connections"]["Lead Webhook"]["main"][0][0]["node"] = ["x"]

        def settings_timezone_not_string(wf):
            wf["settings"]["timezone"] = {"nested": "oops"}

        for mutate in (node_not_object, parameters_not_object,
                       parameters_list, node_name_not_string,
                       credentials_not_object, connection_target_not_object,
                       connection_node_not_string,
                       settings_timezone_not_string):
            with self.subTest(mutate=mutate.__name__):
                wf = load_example()
                mutate(wf)
                result = run_cli(
                    "generate", self.write_json("bad.json", wf),
                    "--out", os.path.join(self.dir, "out"))
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn("error:", result.stderr)

    def test_malformed_manifest_shapes_exit_2_no_traceback(self):
        out = os.path.join(self.dir, "out")
        result = run_cli("generate", EXAMPLE, "--out", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(os.path.join(out, "manifest.json"),
                  encoding="utf-8") as fh:
            good = json.load(fh)

        def nodes_not_list(manifest):
            manifest["nodes"] = "oops"

        def nodes_not_objects(manifest):
            manifest["nodes"] = ["oops"]

        def node_name_not_string(manifest):
            manifest["nodes"] = [{"name": 123, "sha256": "abc"}]

        def node_missing_hash(manifest):
            manifest["nodes"] = [{"name": "Lead Webhook"}]

        def triggers_not_list(manifest):
            manifest["triggers"] = 123

        def trigger_missing_name(manifest):
            manifest["triggers"] = [{"type": "x"},
                                    {"name": "A", "type": "y"}]

        def settings_not_object(manifest):
            manifest["settings"] = ["oops"]

        for mutate in (nodes_not_list, nodes_not_objects,
                       node_name_not_string, node_missing_hash,
                       triggers_not_list, trigger_missing_name, settings_not_object):
            with self.subTest(mutate=mutate.__name__):
                manifest = copy.deepcopy(good)
                mutate(manifest)
                result = run_cli(
                    "check", EXAMPLE, "--manifest",
                    self.write_json("manifest.json", manifest))
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn("error:", result.stderr)

    def test_help_and_version_exit_0(self):
        for args in (["--help"], ["--version"], ["generate", "--help"],
                     ["check", "--help"]):
            result = run_cli(*args)
            self.assertEqual(result.returncode, 0, args)
            self.assertTrue(result.stdout.strip(), args)

    def test_no_command_exit_2(self):
        result = run_cli()
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
