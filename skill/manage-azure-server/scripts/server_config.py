"""Private server profiles: validation, atomic update and CLI (standard library only)."""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
RG_RE = re.compile(r"^[-\w\._\(\)]{1,89}[-\w_\(\)]$|^[-\w_\(\)]$")
VM_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_])?$|^[A-Za-z0-9]$")
HOST_RE = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9.-]{0,253}[A-Za-z0-9])?|[0-9A-Fa-f:]+)$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")
ACTION_GROUP_RE = re.compile(
    r"^/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[-\w\._\(\)]+/providers/microsoft\.insights/actionGroups/[-\w\._ ]+$",
    re.IGNORECASE)
AUTH_MODES = {"user", "service_principal", "managed_identity"}
CLOUDS = {"AzureCloud", "AzureChinaCloud", "AzureUSGovernment"}
SSH_REQUIRED = ("host", "port", "user", "key_path", "key_path_confirmed_at")
AZURE_REQUIRED = ("subscription_id", "tenant_id", "resource_group", "vm_name", "auth_mode", "confirmed_at")
AZURE_TARGET = ("subscription_id", "tenant_id", "resource_group", "vm_name", "auth_mode", "cloud")
AZURE_OPTIONAL = ("cloud", "location", "alert_resource_group", "action_group_id")


class ConfigError(Exception):
    pass


def default_config_path() -> Path:
    env = os.environ.get("AZURE_SERVER_CONFIG")
    return Path(env) if env else Path.home() / ".config" / "azure-server" / "profiles.json"


def _aware_timestamp(value: object, field: str) -> None:
    if not isinstance(value, str):
        raise ConfigError(f"{field} must be an ISO 8601 timestamp with timezone")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConfigError(f"{field} is not a valid ISO 8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ConfigError(f"{field} must include a timezone")


def _need(group: dict, fields: tuple, label: str) -> None:
    missing = [f for f in fields if f not in group or group[f] in ("", None)]
    if missing:
        raise ConfigError(f"{label} group is incomplete, missing: {', '.join(missing)}")


def validate_ssh(ssh: dict) -> None:
    _need(ssh, SSH_REQUIRED, "ssh")
    if not HOST_RE.match(str(ssh["host"])) or str(ssh["host"]).startswith("["):
        raise ConfigError("ssh.host must be an IP or host name (IPv6 without brackets)")
    if not isinstance(ssh["port"], int) or isinstance(ssh["port"], bool) or not 1 <= ssh["port"] <= 65535:
        raise ConfigError("ssh.port must be an integer 1-65535")
    if not USER_RE.match(str(ssh["user"])):
        raise ConfigError("ssh.user is not a valid Linux account name")
    key = Path(str(ssh["key_path"]))
    if not key.is_absolute():
        raise ConfigError("ssh.key_path must be a native absolute path")
    _aware_timestamp(ssh["key_path_confirmed_at"], "ssh.key_path_confirmed_at")


def validate_azure(az: dict) -> None:
    _need(az, AZURE_REQUIRED, "azure")
    for field in ("subscription_id", "tenant_id"):
        if not GUID_RE.match(str(az[field])):
            raise ConfigError(f"azure.{field} must be a GUID")
    if not RG_RE.match(str(az["resource_group"])):
        raise ConfigError("azure.resource_group is not a valid resource group name")
    if not VM_RE.match(str(az["vm_name"])):
        raise ConfigError("azure.vm_name is not a valid VM name")
    if az["auth_mode"] not in AUTH_MODES:
        raise ConfigError(f"azure.auth_mode must be one of {sorted(AUTH_MODES)}")
    if "cloud" in az and az["cloud"] not in CLOUDS:
        raise ConfigError(f"azure.cloud must be one of {sorted(CLOUDS)}")
    if "alert_resource_group" in az and not RG_RE.match(str(az["alert_resource_group"])):
        raise ConfigError("azure.alert_resource_group is not a valid resource group name")
    if "action_group_id" in az and not ACTION_GROUP_RE.match(str(az["action_group_id"])):
        raise ConfigError("azure.action_group_id must be an action group resource ID")
    _aware_timestamp(az["confirmed_at"], "azure.confirmed_at")


def validate_profile(alias: str, profile: dict, *, ssh: bool = False, azure: bool = False) -> None:
    if not ALIAS_RE.match(alias):
        raise ConfigError("alias must be lowercase letters, digits, '_' or '-' (max 64)")
    if not isinstance(profile, dict):
        raise ConfigError("profile must be an object")
    if "ssh" in profile:
        validate_ssh(profile["ssh"])
    if "azure" in profile:
        validate_azure(profile["azure"])
    if ssh and "ssh" not in profile:
        raise ConfigError("profile has no ssh group")
    if azure and "azure" not in profile:
        raise ConfigError("profile has no azure group")


def load_config(path: Path) -> dict:
    if not path.is_absolute():
        raise ConfigError("config path must be absolute")
    if not path.exists():
        return {"version": 1, "profiles": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read config: {exc}") from exc
    if data.get("version") != 1 or not isinstance(data.get("profiles"), dict):
        raise ConfigError("unknown config version or shape; stop and inspect")
    return data


def get_profile(path: Path, alias: str) -> dict:
    profile = load_config(path)["profiles"].get(alias)
    if profile is None:
        raise ConfigError(f"no profile named {alias!r}")
    return profile


def _merge(base: dict, fragment: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in fragment.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def upsert(path: Path, alias: str, fragment: dict) -> dict:
    if "profiles" in fragment:
        raise ConfigError("fragment is the profile object, without the 'profiles' wrapper")
    config = load_config(path)
    old = config["profiles"].get(alias, {})
    new = _merge(old, fragment)
    validate_profile(alias, new)
    old_az, new_az = old.get("azure"), new.get("azure")
    if old_az and new_az and any(old_az.get(f) != new_az.get(f) for f in AZURE_TARGET):
        if old_az.get("confirmed_at") == new_az.get("confirmed_at"):
            raise ConfigError("azure target changed: provide a new real azure.confirmed_at")
    config["profiles"][alias] = new
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise ConfigError(f"lock exists: {lock}; check the holding process, do not delete by age") from exc
    try:
        os.close(fd)
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass
    return new


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=None, help="absolute profiles.json path")
    sub = parser.add_subparsers(dest="cmd", required=True)
    chk = sub.add_parser("check", help="validate local configuration only")
    chk.add_argument("--server")
    chk.add_argument("--ssh", action="store_true")
    chk.add_argument("--azure", action="store_true")
    up = sub.add_parser("upsert", help="merge a profile fragment")
    up.add_argument("--server", required=True)
    up.add_argument("--input", type=Path, required=True)
    sub.add_parser("list", help="list profile aliases")
    args = parser.parse_args(argv)
    path = args.config or default_config_path()
    try:
        if args.cmd == "list":
            print(json.dumps(sorted(load_config(path)["profiles"])))
        elif args.cmd == "check":
            config = load_config(path)
            if args.server:
                validate_profile(args.server, get_profile(path, args.server), ssh=args.ssh, azure=args.azure)
            else:
                for alias, profile in config["profiles"].items():
                    validate_profile(alias, profile)
            print(json.dumps({"status": "ok", "note": "local validation only; not proof of SSH/Azure access"}))
        else:
            if not args.input.is_absolute():
                raise ConfigError("--input must be an absolute path")
            fragment = json.loads(args.input.read_text(encoding="utf-8"))
            upsert(path, args.server, fragment)
            print(json.dumps({"status": "ok", "server": args.server}))
    except (ConfigError, OSError, ValueError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
