"""Read-only Azure inventory, network, monitoring and auth checks through the az CLI.

Results use one envelope: status (ok/partial/error -> exit 0/2/1), server,
observed_at, data, coverage, errors.  Nothing here changes Azure resources.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import timedelta
from pathlib import Path

import az_support as S
import server_config as C

MAX_DISKS, MAX_NICS, MAX_RULES, MAX_POINTS, MAX_LIST = 20, 8, 200, 2500, 5
INTERVALS = {"PT1M", "PT5M", "PT15M", "PT30M", "PT1H"}
AGGREGATIONS = {"Average", "Minimum", "Maximum", "Total", "Count"}
METRIC_RE = re.compile(r"^[A-Za-z0-9_./ -]{1,128}%?[A-Za-z0-9_./ -]{0,128}$")
NAMESPACE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


class Ctx:
    def __init__(self, az: str, profile: dict, server: str):
        self.az, self.server = az, server
        self.cfg = profile["azure"]
        self.sub, self.rg, self.vm = self.cfg["subscription_id"], self.cfg["resource_group"], self.cfg["vm_name"]
        self.vm_id = (f"/subscriptions/{self.sub}/resourceGroups/{self.rg}"
                      f"/providers/Microsoft.Compute/virtualMachines/{self.vm}")
        self.errors: list[dict] = []
        self.coverage: dict[str, str] = {}

    def call(self, section: str, args: list[str], timeout: int = 90, scoped: bool = True):
        res = S.run_az(self.az, args + (["--subscription", self.sub] if scoped else []), timeout=timeout)
        if res.ok:
            self.coverage.setdefault(section, "ok")
            return res.data
        self.coverage[section] = "error"
        self.errors.append({"section": section, "kind": res.kind, "message": res.message})
        return None

    def own_id(self, resource_id: str) -> bool:
        """Only follow IDs that belong to the bound subscription."""
        return isinstance(resource_id, str) and resource_id.lower().startswith(f"/subscriptions/{self.sub.lower()}/")

    def status(self) -> str:
        if not self.errors:
            return "ok"
        return "partial" if any(v == "ok" for v in self.coverage.values()) else "error"


def _rule(rule: dict) -> dict:
    keys = ("name", "priority", "direction", "access", "protocol", "sourceAddressPrefix", "sourceAddressPrefixes",
            "sourcePortRange", "destinationAddressPrefix", "destinationAddressPrefixes", "destinationPortRange",
            "destinationPortRanges", "sourceApplicationSecurityGroups", "destinationApplicationSecurityGroups")
    out = {k: rule[k] for k in keys if rule.get(k) not in (None, [], "")}
    for k, v in out.items():   # service tags expand to long prefix lists; keep the evidence readable
        if isinstance(v, list) and len(v) > MAX_LIST:
            out[k] = v[:MAX_LIST] + [f"...(+{len(v) - MAX_LIST} more)"]
    return out


def _short(resource_id: str | None) -> str | None:
    return resource_id.rstrip("/").split("/")[-1] if resource_id else None


def cmd_verify_auth(ctx: Ctx, _args) -> int:
    account = ctx.call("account", ["account", "show"])
    cloud = ctx.call("cloud", ["cloud", "show"], scoped=False)
    target = ctx.call("target_read", ["vm", "show", "-g", ctx.rg, "-n", ctx.vm, "--query", "{id:id,location:location}"])
    data = {}
    if account:
        data.update(subscription_matches=str(account.get("id", "")).lower() == ctx.sub.lower(),
                    tenant_matches=str(account.get("tenantId", "")).lower() == ctx.cfg["tenant_id"].lower(),
                    subscription_state=account.get("state"),
                    identity_type=(account.get("user") or {}).get("type"))
    if cloud:
        data["cloud"] = cloud.get("name")
        want = ctx.cfg.get("cloud")
        if want:
            data["cloud_matches"] = cloud.get("name") == want
    data["target_readable"] = bool(target)
    return S.emit(ctx.status(), ctx.server, data, ctx.coverage, ctx.errors)


def cmd_inventory(ctx: Ctx, _args) -> int:
    vm = ctx.call("vm", ["vm", "show", "-g", ctx.rg, "-n", ctx.vm, "-d"])
    if not vm:
        return S.emit("error", ctx.server, None, ctx.coverage, ctx.errors)
    sp = vm.get("storageProfile") or {}
    nets = [n.get("id") for n in (vm.get("networkProfile") or {}).get("networkInterfaces", [])]
    data = {
        "name": vm.get("name"), "id": vm.get("id"), "location": vm.get("location"), "zones": vm.get("zones"),
        "size": (vm.get("hardwareProfile") or {}).get("vmSize"), "power_state": vm.get("powerState"),
        "provisioning_state": vm.get("provisioningState"), "priority": vm.get("priority"),
        "os_type": (sp.get("osDisk") or {}).get("osType"), "image": sp.get("imageReference"),
        "identity": (vm.get("identity") or {}).get("type"), "public_ips": vm.get("publicIps"),
        "private_ips": vm.get("privateIps"), "fqdns": vm.get("fqdns"), "tags": vm.get("tags"),
    }
    ext = ctx.call("extensions", ["vm", "extension", "list", "-g", ctx.rg, "--vm-name", ctx.vm])
    data["extensions"] = [{"name": e.get("name"), "publisher": e.get("publisher"), "type": e.get("typePropertiesType"),
                           "version": e.get("typeHandlerVersion"), "state": e.get("provisioningState")}
                          for e in (ext or [])]
    disk_ids = [(sp.get("osDisk") or {}).get("managedDisk", {}).get("id")]
    disk_ids += [d.get("managedDisk", {}).get("id") for d in sp.get("dataDisks", [])]
    data["disks"] = []
    for did in [d for d in disk_ids if d][:MAX_DISKS]:
        if not ctx.own_id(did):
            ctx.errors.append({"section": "disks", "kind": "scope", "message": "disk outside bound subscription skipped"})
            continue
        d = ctx.call("disks", ["disk", "show", "--ids", did])
        if d:
            data["disks"].append({"name": d.get("name"), "size_gb": d.get("diskSizeGb", d.get("diskSizeGB")), "sku": (d.get("sku") or {}).get("name"),
                                  "state": d.get("diskState"), "tier": d.get("tier"),
                                  "encryption": (d.get("encryption") or {}).get("type"),
                                  "managed_by_vm": _short(d.get("managedBy")) == ctx.vm})
    data["nics"] = []
    for nid in [n for n in nets if n][:MAX_NICS]:
        if not ctx.own_id(nid):
            continue
        n = ctx.call("nics", ["network", "nic", "show", "--ids", nid])
        if not n:
            continue
        ips = []
        for ic in n.get("ipConfigurations", []):
            pip = (ic.get("publicIPAddress") or {}).get("id")
            pip_data = ctx.call("public_ips", ["network", "public-ip", "show", "--ids", pip]) if pip and ctx.own_id(pip) else None
            ips.append({"private_ip": ic.get("privateIPAddress"), "subnet": _short((ic.get("subnet") or {}).get("id")),
                        "public_ip": (pip_data or {}).get("ipAddress"), "public_sku": ((pip_data or {}).get("sku") or {}).get("name"),
                        "public_allocation": (pip_data or {}).get("publicIPAllocationMethod")})
        data["nics"].append({"name": n.get("name"), "nsg": _short((n.get("networkSecurityGroup") or {}).get("id")),
                             "accelerated": n.get("enableAcceleratedNetworking"), "ip_configurations": ips})
    return S.emit(ctx.status(), ctx.server, data, ctx.coverage, ctx.errors)


def cmd_network(ctx: Ctx, _args) -> int:
    vm = ctx.call("vm", ["vm", "show", "-g", ctx.rg, "-n", ctx.vm, "-d"])
    if not vm:
        return S.emit("error", ctx.server, None, ctx.coverage, ctx.errors)
    running = str(vm.get("powerState", "")).lower() == "vm running"
    out = {"power_state": vm.get("powerState"), "reachability": "not_evaluated", "nics": []}
    for ref in (vm.get("networkProfile") or {}).get("networkInterfaces", [])[:MAX_NICS]:
        nid = ref.get("id")
        if not ctx.own_id(nid):
            continue
        nic = ctx.call("nics", ["network", "nic", "show", "--ids", nid])
        if not nic:
            continue
        entry = {"name": nic.get("name"), "nsg_on_nic": None, "nsg_on_subnet": None, "subnets": []}
        nsg_ids = []
        if (nic.get("networkSecurityGroup") or {}).get("id"):
            nsg_ids.append(("nic", nic["networkSecurityGroup"]["id"]))
        for ic in nic.get("ipConfigurations", []):
            sid = (ic.get("subnet") or {}).get("id")
            if sid and ctx.own_id(sid):
                sub = ctx.call("subnets", ["network", "vnet", "subnet", "show", "--ids", sid])
                if sub:
                    entry["subnets"].append({
                        "name": sub.get("name"), "prefix": sub.get("addressPrefix") or sub.get("addressPrefixes"),
                        "route_table": _short((sub.get("routeTable") or {}).get("id")),
                        "nat_gateway": _short((sub.get("natGateway") or {}).get("id")),
                        "default_outbound_access": sub.get("defaultOutboundAccess")})
                    if (sub.get("networkSecurityGroup") or {}).get("id"):
                        nsg_ids.append(("subnet", sub["networkSecurityGroup"]["id"]))
        for where, gid in nsg_ids:
            if not ctx.own_id(gid):
                continue
            nsg = ctx.call("nsgs", ["network", "nsg", "show", "--ids", gid])
            if nsg:
                entry[f"nsg_on_{where}"] = {"name": nsg.get("name"),
                                           "rules": [_rule(r) for r in nsg.get("securityRules", [])][:MAX_RULES]}
        if not nsg_ids:
            entry["note"] = "no NSG on NIC or subnet: Azure default rules do not apply as a filter"
        if running:
            eff = ctx.call("effective_nsg", ["network", "nic", "list-effective-nsg", "-g", ctx.rg, "-n", nic["name"]], timeout=180)
            if eff is not None:
                groups = eff.get("value", eff) if isinstance(eff, dict) else eff
                entry["effective_nsg"] = [{"association": (g.get("association") or {}).get("networkInterface", {}) and "nic" or "subnet",
                                          "nsg": _short((g.get("networkSecurityGroup") or {}).get("id")),
                                          "rules": [_rule(r) for r in g.get("effectiveSecurityRules", [])][:MAX_RULES]}
                                         for g in groups]
            routes = ctx.call("effective_routes", ["network", "nic", "show-effective-route-table", "-g", ctx.rg, "-n", nic["name"]], timeout=180)
            if routes is not None:
                rv = routes.get("value", routes) if isinstance(routes, dict) else routes
                # Azure adds ~100 system blackhole routes (nextHopType None); count them, list the real ones.
                real = [r for r in rv if r.get("nextHopType") != "None"]
                entry["effective_routes"] = [{k: r.get(k) for k in ("source", "state", "addressPrefix", "nextHopType", "nextHopIpAddress")}
                                             for r in real][:MAX_RULES]
                entry["blackhole_routes"] = len(rv) - len(real)
        else:
            ctx.coverage["effective_nsg"] = ctx.coverage.get("effective_nsg", "skipped: VM not running")
        out["nics"].append(entry)
    return S.emit(ctx.status(), ctx.server, out, ctx.coverage, ctx.errors)


def cmd_monitoring_inspect(ctx: Ctx, args) -> int:
    out = {}
    defs = ctx.call("metric_definitions", ["monitor", "metrics", "list-definitions", "--resource", ctx.vm_id])
    if defs is not None:
        names = sorted({d.get("name", {}).get("value") for d in defs if d.get("name")})
        out["platform_metrics"] = names[:100]
    ns = ctx.call("metric_namespaces", ["monitor", "metrics", "list-namespaces", "--resource-uri", ctx.vm_id])
    if ns is not None:
        out["metric_namespaces"] = sorted({n.get("name") or n.get("properties", {}).get("metricNamespaceName", "") for n in ns})
    arg = ctx.cfg.get("alert_resource_group") or ctx.rg
    alerts = ctx.call("alert_rules", ["monitor", "metrics", "alert", "list", "-g", arg])
    if alerts is not None:
        mine = [a for a in alerts if any(s.lower() == ctx.vm_id.lower() for s in a.get("scopes", []))]
        out["alert_rules"] = [{
            "name": a.get("name"), "enabled": a.get("enabled"), "severity": a.get("severity"),
            "window": a.get("windowSize"), "frequency": a.get("evaluationFrequency"),
            "criteria": [{k: c.get(k) for k in ("metricNamespace", "metricName", "operator", "threshold", "timeAggregation")}
                         for c in (a.get("criteria") or {}).get("allOf", [])],
            "actions": [_short(x.get("actionGroupId")) for x in a.get("actions", [])]} for a in mine]
        out["alert_rules_unscoped_in_group"] = len(alerts) - len(mine)
    ags = ctx.call("action_groups", ["monitor", "action-group", "list", "-g", arg])
    if ags is not None:
        out["action_groups"] = [{"name": g.get("name"), "id": g.get("id"), "enabled": g.get("enabled"),
                                 "email_receivers": len(g.get("emailReceivers", [])),
                                 "sms_receivers": len(g.get("smsReceivers", [])),
                                 "webhook_receivers": len(g.get("webhookReceivers", []))} for g in ags]
    assoc = ctx.call("dcr_associations", ["monitor", "data-collection", "rule", "association", "list", "--resource", ctx.vm_id])
    if assoc is not None:
        out["dcr_associations"] = [{"name": a.get("name"), "rule": _short(a.get("dataCollectionRuleId"))} for a in assoc]
    return S.emit(ctx.status(), ctx.server, out, ctx.coverage, ctx.errors)


def cmd_monitoring_query(ctx: Ctx, args) -> int:
    end = S.utc_now()
    start = end - timedelta(hours=args.hours)
    cmd = ["monitor", "metrics", "list", "--resource", ctx.vm_id, "--metric", args.metric,
           "--interval", args.interval, "--aggregation", args.aggregation,
           "--start-time", S.iso(start), "--end-time", S.iso(end)]
    if args.namespace:
        cmd += ["--namespace", args.namespace]
    data = ctx.call("metrics", cmd)
    if data is None:
        return S.emit("error", ctx.server, None, ctx.coverage, ctx.errors)
    series, truncated, total = [], False, 0
    for metric in data.get("value", []):
        for ts in metric.get("timeseries", []):
            pts = [{"t": p.get("timeStamp"), "v": p.get(args.aggregation.lower())} for p in ts.get("data", [])]
            total += len(pts)
            if total > MAX_POINTS:
                truncated = True
                pts = pts[: max(0, len(pts) - (total - MAX_POINTS))]
            series.append({"metric": (metric.get("name") or {}).get("value"), "unit": metric.get("unit"),
                           "dimensions": ts.get("metadatavalues"), "points": pts,
                           "latest": next((p for p in reversed(pts) if p["v"] is not None), None)})
    if truncated:
        ctx.errors.append({"section": "metrics", "kind": "truncated", "message": f"output capped at {MAX_POINTS} points"})
    ctx.coverage["metrics"] = "ok"
    return S.emit("partial" if truncated else "ok", ctx.server, {"window": [S.iso(start), S.iso(end)], "series": series},
                  ctx.coverage, ctx.errors)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=None)
    p.add_argument("--server", required=True)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify-auth")
    sub.add_parser("inventory")
    sub.add_parser("network")
    mon = sub.add_parser("monitoring").add_subparsers(dest="mcmd", required=True)
    mon.add_parser("inspect")
    q = mon.add_parser("query")
    q.add_argument("--metric", required=True)
    q.add_argument("--namespace")
    q.add_argument("--hours", type=float, default=1.0)
    q.add_argument("--interval", default="PT1M", choices=sorted(INTERVALS))
    q.add_argument("--aggregation", default="Average", choices=sorted(AGGREGATIONS))
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    path = args.config or C.default_config_path()
    try:
        profile = C.get_profile(path, args.server)
        C.validate_profile(args.server, profile, azure=True)
        if args.cmd == "monitoring" and args.mcmd == "query":
            if not 1 / 60 <= args.hours <= 168:
                raise C.ConfigError("--hours must be between 1 minute and 168 hours")
            if not METRIC_RE.match(args.metric) or args.metric.count("%") > 1:
                raise C.ConfigError("invalid --metric")
            if args.namespace and not NAMESPACE_RE.match(args.namespace):
                raise C.ConfigError("invalid --namespace")
    except C.ConfigError as exc:
        return S.emit("error", args.server, None, None, [{"section": "config", "kind": "config", "message": str(exc)}])
    az = S.find_az(path.parent)
    if not az:
        return S.emit("error", args.server, None, None,
                      [{"section": "runtime", "kind": "missing_cli", "message": "az not found; see references/configuration.md"}])
    ctx = Ctx(az, profile, args.server)
    handlers = {"verify-auth": cmd_verify_auth, "inventory": cmd_inventory, "network": cmd_network}
    if args.cmd == "monitoring":
        return (cmd_monitoring_inspect if args.mcmd == "inspect" else cmd_monitoring_query)(ctx, args)
    return handlers[args.cmd](ctx, args)


if __name__ == "__main__":
    sys.exit(main())
