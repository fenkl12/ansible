#!/usr/bin/env python3
"""Manage declarative core-profile assignment for TrueNAS VMs."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from collections.abc import Mapping
from typing import Any

import vm_config


ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "profiles"


class ProfileError(RuntimeError):
    pass


def validate_profile_name(profile: str) -> str:
    if not vm_config.PROFILE_RE.fullmatch(profile):
        raise ProfileError("Profile names must use lowercase kebab-case")
    return profile


def profile_path(profile: str) -> Path:
    return PROFILES / validate_profile_name(profile)


def require_profile(profile: str) -> Path:
    path = profile_path(profile)
    missing = [name for name in ("playbook.yml", "settings.yml") if not (path / name).is_file()]
    if missing:
        raise ProfileError(f"Unknown or incomplete core profile {profile}: missing {', '.join(missing)}")
    return path


def select_profile(vm: str, requested: str | None) -> str:
    return select_for_config(vm, vm_config.load_vm(vm), requested)


def select_for_config(vm: str, config: Mapping[str, Any], requested: str | None) -> str:
    current = config.get("core_profile")
    if current:
        require_profile(current)
        if requested and requested != current:
            raise ProfileError(
                f"{vm} is assigned to {current}, not {requested}; use change-core-profile explicitly"
            )
        return current
    if not requested:
        raise ProfileError(f"{vm} has no core profile; set PROFILE=<name> on the first core setup")
    require_profile(requested)
    return requested


def assign_profile(vm: str, requested: str | None) -> str:
    vm_config.load_vm(vm)
    with vm_config.config_lock(vm):
        config = vm_config.load_vm(vm)
        selected = select_for_config(vm, config, requested)
        if not config.get("core_profile"):
            config["core_profile"] = selected
            vm_config.write_yaml(vm_config.vm_file(vm), config)
        return selected


def profile_metadata(profile: str) -> Mapping[str, Any]:
    path = require_profile(profile) / "settings.yml"
    data = vm_config.load_yaml(path)
    if not isinstance(data, Mapping) or not isinstance(data.get("requires_backup_storage"), bool):
        raise ProfileError(f"Invalid requires_backup_storage value in {path.relative_to(ROOT)}")
    return data


def base_marker(vm: str) -> Path:
    return vm_config.build_dir(vm) / "base-configured.json"


def require_base(vm: str) -> None:
    vm_config.load_vm(vm)
    if not base_marker(vm).is_file():
        raise ProfileError(f"Base configuration has not completed for {vm}; run make provision-base VM={vm}")


def cmd_create(args: argparse.Namespace) -> None:
    target = profile_path(args.profile)
    if target.exists():
        raise ProfileError(f"Core profile already exists: {args.profile}")
    target.mkdir(parents=True)
    (target / "settings.yml").write_text(
        "---\nrequires_backup_storage: false\n\n# Declare profile-specific variables here.\n",
        encoding="utf-8",
    )
    (target / "playbook.yml").write_text(
        "---\n"
        f"- name: Configure {args.profile} core profile\n"
        "  hosts: all\n"
        "  become: true\n"
        "  gather_facts: true\n"
        "  vars_files:\n"
        "    - settings.yml\n"
        "  tasks:\n"
        "    - name: Confirm core profile scaffold\n"
        "      ansible.builtin.debug:\n"
        f"        msg: Replace this task with the declared state for {args.profile}\n"
        "      changed_when: false\n",
        encoding="utf-8",
    )
    print(f"Created core profile: {target.relative_to(ROOT)}")


def cmd_resolve(args: argparse.Namespace) -> None:
    print(assign_profile(args.vm, args.profile))


def cmd_select(args: argparse.Namespace) -> None:
    print(select_profile(args.vm, args.profile))


def cmd_requires_backup(args: argparse.Namespace) -> None:
    print("true" if profile_metadata(args.profile)["requires_backup_storage"] else "false")


def cmd_change(args: argparse.Namespace) -> None:
    require_profile(args.profile)
    current = vm_config.load_vm(args.vm).get("core_profile")
    if current == args.profile:
        print(f"{args.vm} is already assigned to {args.profile}")
        return
    if not args.yes:
        old = current or "unassigned"
        prompt = (
            f"Change {args.vm} from {old} to {args.profile}? Existing guest state will not be removed. [y/N]: "
        )
        if input(prompt).strip().lower() not in {"y", "yes"}:
            raise ProfileError("Profile change cancelled")
    with vm_config.config_lock(args.vm):
        config = vm_config.load_vm(args.vm)
        if config.get("core_profile") != current:
            raise ProfileError(f"The profile for {args.vm} changed while this command was running. Retry.")
        config["core_profile"] = args.profile
        vm_config.write_yaml(vm_config.vm_file(args.vm), config)
    print(f"Assigned {args.vm} to {args.profile}")
    print("For a strictly clean profile transition, rebuild the VM before reconciliation.")


def cmd_mark_base(args: argparse.Namespace) -> None:
    vm_config.load_vm(args.vm)
    marker = {"vm": args.vm, "configured_at": datetime.now(timezone.utc).isoformat()}
    vm_config.atomic_write(base_marker(args.vm), json.dumps(marker, indent=2) + "\n")
    print(f"Recorded successful base configuration for {args.vm}")


def cmd_require_base(args: argparse.Namespace) -> None:
    require_base(args.vm)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    sub = result.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--profile", required=True)
    create.set_defaults(func=cmd_create)
    resolve = sub.add_parser("resolve")
    resolve.add_argument("--vm", required=True)
    resolve.add_argument("--profile")
    resolve.set_defaults(func=cmd_resolve)
    select = sub.add_parser("select")
    select.add_argument("--vm", required=True)
    select.add_argument("--profile")
    select.set_defaults(func=cmd_select)
    requires = sub.add_parser("requires-backup")
    requires.add_argument("--profile", required=True)
    requires.set_defaults(func=cmd_requires_backup)
    change = sub.add_parser("change")
    change.add_argument("--vm", required=True)
    change.add_argument("--profile", required=True)
    change.add_argument("--yes", action="store_true")
    change.set_defaults(func=cmd_change)
    mark = sub.add_parser("mark-base")
    mark.add_argument("--vm", required=True)
    mark.set_defaults(func=cmd_mark_base)
    require = sub.add_parser("require-base")
    require.add_argument("--vm", required=True)
    require.set_defaults(func=cmd_require_base)
    return result


def main() -> None:
    args = parser().parse_args()
    try:
        args.func(args)
    except (ProfileError, vm_config.ConfigError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
