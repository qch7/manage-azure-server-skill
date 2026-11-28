"""Offline tests: synthetic data and mocked az calls; no Azure, SSH or network access."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import az_alerts as A  # noqa: E402
import az_ops as O  # noqa: E402
import az_support as S  # noqa: E402
import server_config as C  # noqa: E402

SUB = "11111111-1111-1111-1111-111111111111"
TENANT = "22222222-2222-2222-2222-222222222222"
AG = f"/subscriptions/{SUB}/resourceGroups/rg-mon/providers/microsoft.insights/actionGroups/ag-mail"
NOW = "2026-01-01T00:00:00+00:00"


def azure_group(**extra):
    base = {"subscription_id": SUB, "tenant_id": TENANT, "resource_group": "rg-app", "vm_name": "vm-home",
            "auth_mode": "user", "confirmed_at": NOW}
    base.update(extra)
    return base


class ConfigTests(unittest.TestCase):
    def test_valid_profile(self):
        C.validate_profile("home", {"azure": azure_group(cloud="AzureChinaCloud")}, azure=True)

    def test_incomplete_group_rejected(self):
        with self.assertRaises(C.ConfigError):
            C.validate_profile("home", {"azure": {"subscription_id": SUB}})

    def test_bad_values_rejected(self):
        for patch in ({"subscription_id": "nope"}, {"vm_name": "bad name!"}, {"auth_mode": "password"},
                      {"confirmed_at": "2026-01-01T00:00:00"}, {"cloud": "Mars"}):
            with self.assertRaises(C.ConfigError, msg=patch):
                C.validate_profile("home", {"azure": azure_group(**patch)})

    def test_ssh_requires_absolute_key(self):
        ssh = {"host": "203.0.113.5", "port": 22, "user": "azureuser", "key_path": "id_ed25519",
               "key_path_confirmed_at": NOW}
        with self.assertRaises(C.ConfigError):
            C.validate_profile("home", {"ssh": ssh})

    def test_upsert_requires_new_confirmation_when_target_changes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "profiles.json"
            C.upsert(path, "home", {"azure": azure_group()})
            with self.assertRaises(C.ConfigError):
                C.upsert(path, "home", {"azure": {"vm_name": "other-vm"}})
            C.upsert(path, "home", {"azure": {"vm_name": "other-vm", "confirmed_at": "2026-02-01T00:00:00+00:00"}})
            self.assertEqual(C.get_profile(path, "home")["azure"]["vm_name"], "other-vm")

    def test_lock_is_not_removed_by_age(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "profiles.json"
            (Path(d) / "profiles.json.lock").write_text("x")
            with self.assertRaises(C.ConfigError):
                C.upsert(path, "home", {"azure": azure_group()})


class SupportTests(unittest.TestCase):
    def test_read_allowlist(self):
        S.check_command(["vm", "show", "-g", "rg", "-n", "vm"])
        S.check_command(["network", "nic", "list-effective-nsg", "-g", "rg", "-n", "nic"])
        S.check_command(["version"])

    def test_read_rejects_mutation_and_secrets(self):
        for args in (["vm", "delete", "-n", "x"], ["vm", "run-command", "show"], ["account", "get-access-token"],
                     ["storage", "account", "keys", "list"], ["keyvault", "secret", "show"],
                     ["vm", "stop", "-n", "x"], ["role", "assignment", "create"]):
            with self.assertRaises(S.AzError, msg=args):
                S.check_command(args)

    def test_write_only_allowlisted(self):
        S.check_command(["monitor", "metrics", "alert", "create", "--name", "x"], write=True)
        with self.assertRaises(S.AzError):
            S.check_command(["vm", "delete", "--name", "x"], write=True)

    def test_unsafe_arguments(self):
        for bad in ("a&b", "a|b", 'a"b', "a\nb", "a^b", "50%x%", "x>y"):
            with self.assertRaises(S.AzError, msg=bad):
                S.validate_args(["vm", "show", "-n", bad])
        S.validate_args(["monitor", "x", "--condition", "avg Percentage CPU > 90"])

    def test_scrub(self):
        self.assertNotIn("eyJ", S.scrub_text("tok eyJabcdefghijk.abcdefghijkl.sig"))
        self.assertIn("[redacted]", S.scrub_text("https://x?sig=SECRET&sv=1"))
        self.assertEqual(S.scrub_data({"adminPassword": "p", "name": "n"}), {"adminPassword": "[redacted]", "name": "n"})

    def test_find_az_uses_runtimes_and_warns_on_invalid_json(self):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "az.cmd"
            fake.write_text("")
            runtimes = Path(d) / "runtimes.json"
            runtimes.write_text(json.dumps({"version": 1, "az_cli": str(fake)}))
            with mock.patch.dict("os.environ", {}, clear=False):
                import os
                os.environ.pop("AZURE_SERVER_AZ", None)
                self.assertEqual(S.find_az(Path(d)), str(fake))
                runtimes.write_text('{"az_cli": "C:\\Program Files\\x"}')   # invalid escape, as hand-written on Windows
                err = io.StringIO()
                with mock.patch.object(S.shutil, "which", return_value="PATH-az"), mock.patch.object(sys, "stderr", err):
                    self.assertEqual(S.find_az(Path(d)), "PATH-az")
                self.assertIn("warning", err.getvalue())

    def test_classify(self):
        self.assertEqual(S.classify("Please run 'az login' to setup account."), "auth")
        self.assertEqual(S.classify("(AuthorizationFailed) The client does not have authorization"), "authz")
        self.assertEqual(S.classify("(ResourceNotFound) not there"), "not_found")
        self.assertEqual(S.classify("ERROR: 'data-collection' is misspelled or not recognized by the system."),
                         "missing_command")


def fake_az(table):
    """table maps a tuple of leading tokens to data; unknown commands fail."""
    def run(az, args, write=False, timeout=60):
        S.check_command(args, write)
        key = tuple(S.command_tokens(args))
        if key in table:
            value = table[key]
            return value if isinstance(value, S.AzResult) else S.AzResult(True, data=value)
        return S.AzResult(False, kind="not_found", message="no such resource")
    return run


class OpsTests(unittest.TestCase):
    def ctx(self):
        return O.Ctx("az", {"azure": azure_group()}, "home")

    def test_inventory_follows_only_bound_subscription(self):
        other = "/subscriptions/99999999-9999-9999-9999-999999999999/resourceGroups/r/providers/Microsoft.Compute/disks/d"
        vm = {"name": "vm-home", "powerState": "VM running", "storageProfile": {
            "osDisk": {"osType": "Linux", "managedDisk": {"id": other}}, "dataDisks": []},
            "networkProfile": {"networkInterfaces": []}, "hardwareProfile": {"vmSize": "Standard_B2s"}}
        table = {("vm", "show"): vm, ("vm", "extension", "list"): []}
        ctx = self.ctx()
        buf = io.StringIO()
        with mock.patch.object(S, "run_az", fake_az(table)), redirect_stdout(buf):
            code = O.cmd_inventory(ctx, None)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["data"]["disks"], [])
        self.assertTrue(any(e["kind"] == "scope" for e in out["errors"]))
        self.assertEqual(code, 2 if out["status"] == "partial" else 0)

    def test_network_reports_not_evaluated_and_skips_effective_when_stopped(self):
        vm = {"powerState": "VM deallocated", "networkProfile": {"networkInterfaces": []}}
        buf = io.StringIO()
        with mock.patch.object(S, "run_az", fake_az({("vm", "show"): vm})), redirect_stdout(buf):
            O.cmd_network(self.ctx(), None)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["data"]["reachability"], "not_evaluated")

    def test_error_envelope_exit_codes(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(S.emit("ok", "s"), 0)
            self.assertEqual(S.emit("partial", "s"), 2)
            self.assertEqual(S.emit("error", "s"), 1)


def spec(**extra):
    base = {"display_name": "home-disk-used", "namespace": "azure.vm.linux.guestmetrics", "metric": "Disk Used Percent",
            "aggregation": "avg", "operator": ">=", "threshold": 85, "window_size": "15m", "evaluation_frequency": "5m",
            "severity": 2, "action_group_id": AG, "dimensions": [{"name": "mountpoint", "operator": "includes", "values": ["/"]}]}
    base.update(extra)
    return base


class AlertTests(unittest.TestCase):
    cfg = azure_group()

    def test_spec_validation(self):
        A.normalize_spec(spec(), self.cfg)
        for bad in ({"threshold": float("nan")}, {"operator": "=="}, {"window_size": "1m", "evaluation_frequency": "5m"},
                    {"display_name": "x;y"}, {"action_group_id": "nope"}, {"severity": 9}, {"description": 'a"b'},
                    {"dimensions": [{"name": "m", "operator": "includes", "values": ["a b"]}]}):
            with self.assertRaises(A.PlanError, msg=bad):
                A.normalize_spec(spec(**bad), self.cfg)

    def test_command_shape(self):
        n = A.normalize_spec(spec(), self.cfg)
        cmd = A.build_command(n, SUB, A.vm_scope(self.cfg))
        cond = cmd[cmd.index("--condition") + 1]
        self.assertEqual(cond, "avg azure.vm.linux.guestmetrics.Disk Used Percent >= 85 where mountpoint includes /")
        S.check_command(cmd, write=True)

    def run_plan(self, table):
        with tempfile.TemporaryDirectory() as d:
            spec_path, out = Path(d) / "spec.json", Path(d) / "plan.json"
            spec_path.write_text(json.dumps(spec()))
            buf = io.StringIO()
            with mock.patch.object(S, "run_az", fake_az(table)), redirect_stdout(buf):
                code = A.cmd_plan("az", self.cfg, "home", spec_path, out)
            return code, json.loads(buf.getvalue()), (json.loads(out.read_text()) if out.exists() else None)

    def test_plan_ok_and_blocked(self):
        base = {("vm", "show"): "id", ("monitor", "action-group", "show"): {"enabled": True}}
        code, out, plan = self.run_plan(base)
        self.assertEqual(code, 0)
        self.assertEqual(plan["plan_sha256"], A.plan_digest(plan))
        code, out, plan = self.run_plan({**base, ("monitor", "metrics", "alert", "show"): {"name": "x"}})
        self.assertEqual(code, 1)
        self.assertIsNone(plan)

    def test_apply_requires_matching_hash_and_never_resubmits(self):
        base = {("vm", "show"): "id", ("monitor", "action-group", "show"): {"enabled": True}}
        _, out, plan = self.run_plan(base)
        n = plan["spec"]
        created = {"scopes": [A.vm_scope(self.cfg)], "windowSize": "PT15M", "evaluationFrequency": "PT5M", "severity": 2,
                   "enabled": True, "actions": [{"actionGroupId": AG}],
                   "criteria": {"allOf": [{"metricName": n["metric"], "operator": "GreaterThanOrEqual", "threshold": 85,
                                           "timeAggregation": "Average"}]}}
        with tempfile.TemporaryDirectory() as d:
            plan_path = Path(d) / "plan.json"
            plan_path.write_text(json.dumps(plan))
            with self.assertRaises(A.PlanError):
                A.cmd_apply("az", self.cfg, "home", plan_path, "0" * 64)
            calls = []
            state = {"created": False}

            def run(az, args, write=False, timeout=60):
                S.check_command(args, write)
                calls.append((tuple(S.command_tokens(args)), write))
                key = tuple(S.command_tokens(args))
                if key == ("monitor", "metrics", "alert", "create"):
                    state["created"] = True
                    return S.AzResult(True, data={})
                if key == ("monitor", "metrics", "alert", "show"):
                    return S.AzResult(True, data=created) if state["created"] else S.AzResult(False, kind="not_found")
                return S.AzResult(True, data=base.get(key))

            buf = io.StringIO()
            with mock.patch.object(S, "run_az", run), redirect_stdout(buf):
                self.assertEqual(A.cmd_apply("az", self.cfg, "home", plan_path, plan["plan_sha256"]), 0)
                self.assertEqual(A.cmd_apply("az", self.cfg, "home", plan_path, plan["plan_sha256"]), 0)
            self.assertEqual(sum(1 for c, w in calls if w), 1)   # exactly one write

    def test_expired_plan_rejected(self):
        base = {("vm", "show"): "id", ("monitor", "action-group", "show"): {"enabled": True}}
        _, _, plan = self.run_plan(base)
        plan["expires_at"] = "2020-01-01T00:00:00Z"
        plan["plan_sha256"] = A.plan_digest(plan)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "plan.json"
            p.write_text(json.dumps(plan))
            with mock.patch.object(S, "run_az", fake_az(base)), self.assertRaises(A.PlanError):
                A.cmd_apply("az", self.cfg, "home", p, plan["plan_sha256"])


if __name__ == "__main__":
    unittest.main()
