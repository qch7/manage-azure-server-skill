"""Plan and apply Azure Monitor metric alert rules (create only) with a review gate.

plan-alarm   read-only checks, writes a new private plan valid for 15 minutes
apply-alarm  re-checks, creates the rule once, reads it back

The plan hash only binds the content; it is not a substitute for the user's
explicit approval of the shown plan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import az_support as S
import server_config as C

PLAN_TTL = timedelta(minutes=15)
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$")
METRIC_RE = re.compile(r"^[A-Za-z0-9_./ -]{1,128}%?[A-Za-z0-9_./ -]{0,128}$")
NAMESPACE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
DIM_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
DIM_VALUE_RE = re.compile(r"^(?:\*|[A-Za-z0-9_./:-]{1,128})$")
AGGREGATIONS = {"avg": "Average", "min": "Minimum", "max": "Maximum", "total": "Total", "count": "Count"}
OPERATORS = {">": "GreaterThan", ">=": "GreaterThanOrEqual", "<": "LessThan", "<=": "LessThanOrEqual"}
WINDOWS = {"1m": "PT1M", "5m": "PT5M", "15m": "PT15M", "30m": "PT30M", "1h": "PT1H", "2h": "PT2H",
           "6h": "PT6H", "12h": "PT12H", "24h": "PT24H"}
FREQUENCIES = {"1m": "PT1M", "5m": "PT5M", "15m": "PT15M", "30m": "PT30M", "1h": "PT1H"}


class PlanError(Exception):
    pass


def _minutes(code: str) -> int:
    return int(code[:-1]) * (60 if code.endswith("h") else 1)


def normalize_spec(spec: dict, cfg: dict) -> dict:
    """Validate the spec; returns normalized fields.  No arbitrary query text is accepted."""
    def pick(key, default=None):
        return spec.get(key, default)

    name = pick("display_name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise PlanError("display_name is missing or contains unsupported characters")
    metric = pick("metric")
    if not isinstance(metric, str) or not METRIC_RE.match(metric) or metric.count("%") > 1:
        raise PlanError("metric is missing or invalid")
    namespace = pick("namespace")
    if namespace is not None and not NAMESPACE_RE.match(str(namespace)):
        raise PlanError("namespace is invalid")
    aggregation = pick("aggregation", "avg")
    if aggregation not in AGGREGATIONS:
        raise PlanError(f"aggregation must be one of {sorted(AGGREGATIONS)}")
    operator = pick("operator")
    if operator not in OPERATORS:
        raise PlanError(f"operator must be one of {sorted(OPERATORS)}")
    threshold = pick("threshold")
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
        raise PlanError("threshold must be a finite number")
    window, freq = pick("window_size", "5m"), pick("evaluation_frequency", "1m")
    if window not in WINDOWS or freq not in FREQUENCIES:
        raise PlanError("window_size/evaluation_frequency not supported")
    if _minutes(window) < _minutes(freq):
        raise PlanError("window_size must not be shorter than evaluation_frequency")
    severity = pick("severity", 2)
    if isinstance(severity, bool) or severity not in (0, 1, 2, 3, 4):
        raise PlanError("severity must be 0-4")
    group = pick("action_group_id", cfg.get("action_group_id"))
    if not isinstance(group, str) or not C.ACTION_GROUP_RE.match(group):
        raise PlanError("action_group_id must be an existing action group resource ID")
    rg = pick("resource_group", cfg.get("alert_resource_group") or cfg["resource_group"])
    if not C.RG_RE.match(str(rg)):
        raise PlanError("resource_group is invalid")
    desc = pick("description")
    if desc is not None and (not isinstance(desc, str) or len(desc) > 512 or re.search(r"[\r\n\"^&|%]", desc)):
        raise PlanError("description must be <=512 chars without quotes, newlines or shell-special characters")
    dims = []
    for d in pick("dimensions", []) or []:
        if (not isinstance(d, dict) or not DIM_NAME_RE.match(str(d.get("name", "")))
                or d.get("operator") not in ("includes", "excludes")
                or not d.get("values") or not all(DIM_VALUE_RE.match(str(v)) for v in d["values"])):
            raise PlanError("each dimension needs name, operator includes|excludes and values")
        dims.append({"name": d["name"], "operator": d["operator"], "values": [str(v) for v in d["values"]]})
    return {"name": name, "resource_group": rg, "metric": metric, "namespace": namespace, "aggregation": aggregation,
            "operator": operator, "threshold": threshold, "window_size": window, "evaluation_frequency": freq,
            "severity": severity, "action_group_id": group, "description": desc, "dimensions": dims,
            "enabled": bool(pick("enabled", True)), "auto_mitigate": bool(pick("auto_mitigate", True))}


def build_command(n: dict, sub: str, scope: str) -> list[str]:
    metric = f"{n['namespace']}.{n['metric']}" if n["namespace"] else n["metric"]
    cond = f"{n['aggregation']} {metric} {n['operator']} {n['threshold']}"
    for d in n["dimensions"]:
        cond += f" where {d['name']} {d['operator']} " + " or ".join(d["values"])
    cmd = ["monitor", "metrics", "alert", "create", "--name", n["name"], "--resource-group", n["resource_group"],
           "--subscription", sub, "--scopes", scope, "--condition", cond, "--window-size", n["window_size"],
           "--evaluation-frequency", n["evaluation_frequency"], "--severity", str(n["severity"]),
           "--action", n["action_group_id"], "--auto-mitigate", "true" if n["auto_mitigate"] else "false"]
    if n["description"]:
        cmd += ["--description", n["description"]]
    if not n["enabled"]:
        cmd += ["--disabled", "true"]
    return cmd


def plan_digest(plan: dict) -> str:
    body = {k: v for k, v in plan.items() if k != "plan_sha256"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def vm_scope(cfg: dict) -> str:
    return (f"/subscriptions/{cfg['subscription_id']}/resourceGroups/{cfg['resource_group']}"
            f"/providers/Microsoft.Compute/virtualMachines/{cfg['vm_name']}")


def _read(az, cfg, args):
    return S.run_az(az, args + ["--subscription", cfg["subscription_id"]])


def preflight(az: str, cfg: dict, n: dict) -> list[str]:
    """Return blocking problems; empty means safe to create."""
    problems = []
    vm = _read(az, cfg, ["vm", "show", "-g", cfg["resource_group"], "-n", cfg["vm_name"], "--query", "id"])
    if not vm.ok:
        problems.append(f"target VM not readable ({vm.kind}): {vm.message}")
    ag = _read(az, cfg, ["monitor", "action-group", "show", "--ids", n["action_group_id"]])
    if not ag.ok:
        problems.append(f"action group not readable ({ag.kind}): {ag.message}")
    elif ag.data and ag.data.get("enabled") is False:
        problems.append("action group is disabled")
    existing = _read(az, cfg, ["monitor", "metrics", "alert", "show", "-g", n["resource_group"], "-n", n["name"]])
    if existing.ok:
        problems.append("an alert rule with this name already exists; this tool only creates, choose a new name")
    elif existing.kind != "not_found":
        problems.append(f"could not confirm the name is free ({existing.kind}): {existing.message}")
    return problems


def cmd_plan(az: str, cfg: dict, server: str, spec_path: Path, out: Path) -> int:
    if not spec_path.is_absolute() or not out.is_absolute():
        raise PlanError("--spec and --out must be absolute paths")
    if out.exists():
        raise PlanError("--out already exists; plans are never overwritten")
    n = normalize_spec(json.loads(spec_path.read_text(encoding="utf-8")), cfg)
    problems = preflight(az, cfg, n)
    now = S.utc_now()
    scope = vm_scope(cfg)
    plan = {"version": 1, "kind": "metric_alert_create", "server": server, "subscription_id": cfg["subscription_id"],
            "created_at": S.iso(now), "expires_at": S.iso(now + PLAN_TTL), "spec": n,
            "command": build_command(n, cfg["subscription_id"], scope)}
    plan["plan_sha256"] = plan_digest(plan)
    review = {"operation": "create metric alert rule", "subscription": cfg["subscription_id"],
              "resource_group": n["resource_group"], "target_vm": cfg["vm_name"], "condition": plan["command"][plan["command"].index("--condition") + 1],
              "window": n["window_size"], "frequency": n["evaluation_frequency"], "severity": n["severity"],
              "enabled": n["enabled"], "action_group": n["action_group_id"], "expires_at": plan["expires_at"],
              "impact": "the rule can notify action group receivers immediately; metric alert rules are billed per signal/time series"}
    if problems:
        return S.emit("error", server, {"review": review}, None, [{"section": "preflight", "kind": "blocked", "message": p} for p in problems])
    out.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    return S.emit("ok", server, {"plan_file": str(out), "plan_sha256": plan["plan_sha256"], "review": review})


def verify_created(az: str, cfg: dict, n: dict) -> tuple[bool, list[str]]:
    res = _read(az, cfg, ["monitor", "metrics", "alert", "show", "-g", n["resource_group"], "-n", n["name"]])
    if not res.ok:
        return False, [f"read-back failed ({res.kind}): {res.message}"]
    a, diffs = res.data or {}, []
    crit = ((a.get("criteria") or {}).get("allOf") or [{}])[0]
    checks = {
        "metricName": (crit.get("metricName"), n["metric"]),
        "operator": (crit.get("operator"), OPERATORS[n["operator"]]),
        "threshold": (crit.get("threshold"), n["threshold"]),
        "timeAggregation": (crit.get("timeAggregation"), AGGREGATIONS[n["aggregation"]]),
        "windowSize": (a.get("windowSize"), WINDOWS[n["window_size"]]),
        "evaluationFrequency": (a.get("evaluationFrequency"), FREQUENCIES[n["evaluation_frequency"]]),
        "severity": (a.get("severity"), n["severity"]),
        "enabled": (a.get("enabled"), n["enabled"]),
    }
    for field, (got, want) in checks.items():
        if str(got).lower() != str(want).lower() and not (isinstance(got, (int, float)) and got == want):
            diffs.append(f"{field}: expected {want!r}, got {got!r}")
    if not any(s.lower() == vm_scope(cfg).lower() for s in a.get("scopes", [])):
        diffs.append("scopes do not contain the bound VM")
    if not any(x.get("actionGroupId", "").lower() == n["action_group_id"].lower() for x in a.get("actions", [])):
        diffs.append("action group not attached")
    return not diffs, diffs


def cmd_apply(az: str, cfg: dict, server: str, plan_path: Path, approved: str) -> int:
    if not plan_path.is_absolute():
        raise PlanError("--plan must be an absolute path")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    digest = plan_digest(plan)
    if digest != plan.get("plan_sha256") or digest != approved:
        raise PlanError("plan hash does not match the plan file or --approve-plan")
    if plan.get("server") != server or plan.get("subscription_id") != cfg["subscription_id"]:
        raise PlanError("plan belongs to a different server or subscription")
    stored = dict(plan["spec"])
    stored["display_name"] = stored.pop("name", None)   # re-validate the stored, normalized spec
    n = normalize_spec(stored, cfg)
    if plan["command"] != build_command(n, cfg["subscription_id"], vm_scope(cfg)):
        raise PlanError("plan command does not match its spec")
    journal = plan_path.with_name(plan_path.name + ".journal.json")
    prior = json.loads(journal.read_text(encoding="utf-8")) if journal.exists() else None
    if prior and prior.get("state") in ("started", "created", "uncertain", "applied"):
        ok, diffs = verify_created(az, cfg, n)     # never re-submit: only read the real state
        state = "already_applied" if ok else "uncertain"
        return S.emit("ok" if ok else "partial", server, {"state": state, "cloud_write_attempted": True, "diffs": diffs})
    if S.utc_now() > datetime.fromisoformat(plan["expires_at"].replace("Z", "+00:00")):
        raise PlanError("plan expired; create a new plan after re-checking the current state")
    problems = preflight(az, cfg, n)
    if problems:
        return S.emit("error", server, {"cloud_write_attempted": False}, None,
                      [{"section": "preflight", "kind": "blocked", "message": p} for p in problems])
    journal.write_text(json.dumps({"state": "started", "at": S.iso(S.utc_now())}), encoding="utf-8")
    res = S.run_az(az, plan["command"], write=True, timeout=180)
    journal.write_text(json.dumps({"state": "created" if res.ok else "uncertain", "at": S.iso(S.utc_now())}), encoding="utf-8")
    ok, diffs = verify_created(az, cfg, n)
    if ok:
        journal.write_text(json.dumps({"state": "applied", "at": S.iso(S.utc_now())}), encoding="utf-8")
        return S.emit("ok", server, {"state": "applied", "cloud_write_attempted": True})
    errors = [{"section": "apply", "kind": res.kind or "readback", "message": res.message}] if not res.ok else []
    return S.emit("partial", server, {"state": "uncertain", "cloud_write_attempted": True, "diffs": diffs}, None, errors)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=None)
    p.add_argument("--server", required=True)
    sub = p.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan-alarm")
    pl.add_argument("--spec", type=Path, required=True)
    pl.add_argument("--out", type=Path, required=True)
    ap = sub.add_parser("apply-alarm")
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("--approve-plan", required=True, help="plan sha256 the user approved")
    args = p.parse_args(argv)
    path = args.config or C.default_config_path()
    try:
        profile = C.get_profile(path, args.server)
        C.validate_profile(args.server, profile, azure=True)
        az = S.find_az(path.parent)
        if not az:
            raise PlanError("az not found; see references/configuration.md")
        cfg = profile["azure"]
        if args.cmd == "plan-alarm":
            return cmd_plan(az, cfg, args.server, args.spec, args.out)
        return cmd_apply(az, cfg, args.server, args.plan, args.approve_plan)
    except (PlanError, C.ConfigError, OSError, ValueError, S.AzError) as exc:
        return S.emit("error", args.server, None, None, [{"section": "alert", "kind": "rejected", "message": str(exc)}])


if __name__ == "__main__":
    sys.exit(main())
