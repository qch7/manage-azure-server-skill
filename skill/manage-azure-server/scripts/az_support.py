"""Shared helpers for the Azure CLI wrappers (standard library only).

Every Azure call goes through ``run_az``.  It never uses a shell, rejects
arguments that are unsafe for ``az.cmd`` on Windows, limits read calls to an
allow-list of read-only command groups/verbs and refuses writes unless the
caller names an explicitly allowed write command.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Command groups (prefix of the non-flag tokens) that read-only calls may use.
READ_GROUPS = (
    ("account",), ("cloud",), ("group",), ("vm",), ("disk",), ("snapshot",),
    ("network", "nic"), ("network", "nsg"), ("network", "vnet"),
    ("network", "public-ip"), ("network", "route-table"), ("network", "nat"),
    ("monitor", "metrics"), ("monitor", "action-group"),
    ("monitor", "data-collection"), ("monitor", "activity-log"),
)
READ_VERBS = frozenset({
    "show", "list", "list-definitions", "list-namespaces", "list-effective-nsg",
    "show-effective-route-table", "list-ip-addresses", "get-instance-view",
})
# Tokens that can expose secrets or run code; never allowed in a read call.
DENY_TOKENS = frozenset({
    "run-command", "boot-diagnostics", "secret", "credential", "key", "keys",
    "get-access-token", "encryption-keys", "grant-access",
})
# The only write commands this package may run (prefix match on tokens).
WRITE_COMMANDS = (("monitor", "metrics", "alert", "create"),)

_UNSAFE = re.compile(r"[\r\n\x00\"^&|]")
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]*")
_KV = re.compile(r"(?i)\b(sig|sv|se|sp|key|secret|password|token|sas)=[^&\s\"']+")
_SECRET_KEY = re.compile(r"(?i)(secret|password|passwd|token|sshprivatekey|connectionstring|customdata|key)$")


class AzError(Exception):
    """Raised for rejected commands or unusable local setup."""


@dataclass
class AzResult:
    ok: bool
    data: Any = None
    kind: str = ""        # auth | authz | not_found | timeout | exec | error
    message: str = ""
    returncode: int | None = None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def command_tokens(args: list[str]) -> list[str]:
    tokens: list[str] = []
    for arg in args:
        if arg.startswith("-"):
            break
        tokens.append(arg)
    return tokens


def validate_args(args: list[str]) -> None:
    for arg in args:
        if not isinstance(arg, str) or not arg:
            raise AzError("empty or non-string argument")
        if _UNSAFE.search(arg):
            raise AzError("argument contains characters that are unsafe for az.cmd")
        if arg.count("%") > 1:
            raise AzError("argument contains multiple percent signs")
        if ("<" in arg or ">" in arg) and not any(c.isspace() for c in arg):
            raise AzError("redirection characters are only allowed in quoted (spaced) arguments")


def check_command(args: list[str], write: bool = False) -> None:
    validate_args(args)
    tokens = command_tokens(args)
    if not tokens:
        raise AzError("no az command given")
    if write:
        if not any(tuple(tokens[: len(p)]) == p for p in WRITE_COMMANDS):
            raise AzError(f"write command not allowed: {' '.join(tokens)}")
        return
    if tokens == ["version"]:
        return
    if any(t in DENY_TOKENS for t in tokens):
        raise AzError(f"command group not allowed in read mode: {' '.join(tokens)}")
    if not any(tuple(tokens[: len(g)]) == g for g in READ_GROUPS):
        raise AzError(f"command group not allowed in read mode: {' '.join(tokens)}")
    if tokens[-1] not in READ_VERBS:
        raise AzError(f"verb not allowed in read mode: {' '.join(tokens)}")


def scrub_text(text: str, limit: int = 600) -> str:
    text = _JWT.sub("[redacted-token]", text or "")
    text = _KV.sub(lambda m: f"{m.group(1)}=[redacted]", text)
    text = " ".join(text.split())
    return text[:limit]


def scrub_data(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[redacted]" if _SECRET_KEY.search(k) and isinstance(v, str) else scrub_data(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_data(v) for v in value]
    if isinstance(value, str):
        return _JWT.sub("[redacted-token]", value)
    return value


def classify(stderr: str) -> str:
    low = stderr.lower()
    if "az login" in low or "aadsts" in low or "interactiveauthrequired" in low or "refresh token" in low:
        return "auth"
    if "authorizationfailed" in low or "does not have authorization" in low or "forbidden" in low:
        return "authz"
    if "resourcenotfound" in low or "was not found" in low or "could not be found" in low or "notfound" in low:
        return "not_found"
    if "misspelled or not recognized" in low or "is not in the" in low and "command group" in low:
        return "missing_command"   # usually a CLI extension that is not installed (dynamic install is disabled)
    return "error"


MISSING_COMMAND_HINT = (" [hint: the command group likely belongs to an Azure CLI extension that is not installed; "
                        "dynamic install is disabled on purpose, see references/configuration.md]")


def find_az(config_dir: Path | None = None) -> str | None:
    """Locate the az executable: AZURE_SERVER_AZ, runtimes.json, then PATH."""
    explicit = os.environ.get("AZURE_SERVER_AZ")
    if explicit and Path(explicit).is_file():
        return explicit
    if config_dir:
        runtimes = Path(config_dir) / "runtimes.json"
        if runtimes.is_file():
            try:
                recorded = json.loads(runtimes.read_text(encoding="utf-8")).get("az_cli")
            except (OSError, ValueError, AttributeError):
                print(f"warning: ignoring unreadable {runtimes}; regenerate it with json.dumps "
                      "(see references/troubleshooting.md)", file=sys.stderr)
                recorded = None
            if recorded and Path(recorded).is_file():
                return recorded
    return shutil.which("az")


def run_az(az: str, args: list[str], *, write: bool = False, timeout: int = 60) -> AzResult:
    check_command(args, write)
    cmd = [az, *args, "--only-show-errors", "--output", "json"]
    env = dict(os.environ)
    env.update({
        "AZURE_EXTENSION_USE_DYNAMIC_INSTALL": "no",   # never install extensions implicitly
        "AZURE_CORE_NO_COLOR": "true",
        "PYTHONIOENCODING": "utf-8",
    })
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return AzResult(False, kind="timeout", message=f"timed out after {timeout}s")
    except OSError as exc:
        return AzResult(False, kind="exec", message=scrub_text(str(exc)))
    if proc.returncode != 0:
        kind = classify(proc.stderr)
        message = scrub_text(proc.stderr) + (MISSING_COMMAND_HINT if kind == "missing_command" else "")
        return AzResult(False, kind=kind, message=message, returncode=proc.returncode)
    out = proc.stdout.strip()
    if not out:
        return AzResult(True, data=None, returncode=0)
    try:
        return AzResult(True, data=scrub_data(json.loads(out)), returncode=0)
    except ValueError:
        return AzResult(False, kind="error", message="az returned non-JSON output", returncode=0)


def emit(status: str, server: str | None, data: Any = None, coverage: Any = None,
         errors: list | None = None) -> int:
    """Print the common result envelope; ok/partial/error -> exit 0/2/1."""
    print(json.dumps({
        "status": status, "server": server, "observed_at": iso(utc_now()),
        "data": data, "coverage": coverage or {}, "errors": errors or [],
    }, ensure_ascii=False, indent=2))
    return {"ok": 0, "partial": 2}.get(status, 1)
