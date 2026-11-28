#!/usr/bin/env python3
"""Convert legacy local TrueNAS VM definitions and move their OpenTofu state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import fcntl
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import NamedTemporaryFile
from typing import Any

import vm_config
from vm_config import ConfigError
from ruamel.yaml.comments import TaggedScalar


@dataclass
class Migration:
    vm: str
    config: Mapping[str, Any]
    legacy_config: list[Path]
    state: list[tuple[Path, Path]]


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path}:{exc.lineno}: invalid JSON") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping")
    return data


def value_signature(value: Any) -> Any:
    # Round-trip YAML nodes carry formatting. Compare their values and tags for retries.
    if isinstance(value, TaggedScalar):
        return (str(value.tag), value.value)
    tag = getattr(getattr(value, "tag", None), "value", None)
    if isinstance(value, Mapping):
        return (tag, {key: value_signature(item) for key, item in value.items()})
    if isinstance(value, list):
        return (tag, [value_signature(item) for item in value])
    if isinstance(value, bool):
        return (bool, value)
    return value


def checksum(path: Path) -> bytes:
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").digest()


def check_state_copy(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise ConfigError(f"Expected a state file at {source}")
    if destination.exists() and (not destination.is_file() or checksum(source) != checksum(destination)):
        raise ConfigError(f"Conflicting OpenTofu state at {destination}")


def plan_vm(vm: str, directory: Path, registry: Any) -> Migration:
    configuration = vm_config.vm_file(vm)
    tfvars_file = directory / "deployment.auto.tfvars.json"
    vars_file = directory / "ansible-vars.yml"
    legacy_config = [path for path in (tfvars_file, vars_file) if path.exists()]
    state_dir = vm_config.state_file(vm).parent
    for path in (directory, state_dir):
        if (path / ".terraform.tfstate.lock.info").exists():
            raise ConfigError(f"OpenTofu state is locked in {path}")
    state = [(source, state_dir / source.name) for source in vm_config.legacy_state_files(directory)]
    for source, destination in state:
        check_state_copy(source, destination)
    if state and not vm_config.state_file(vm).is_file() and not (directory / "terraform.tfstate").is_file():
        raise ConfigError(f"{vm}: found state backups without a primary terraform.tfstate; restore it first")

    tfvars = read_json(tfvars_file) if tfvars_file.exists() else None
    guest = vm_config.load_yaml(vars_file) if vars_file.exists() else None
    if vars_file.exists() and guest is None:
        guest = {}
    if tfvars is not None and tfvars.get("vm_name") != vm:
        raise ConfigError(f"{tfvars_file}: vm_name must match {vm}")
    if configuration.exists():
        config = vm_config.load_yaml(configuration)
    else:
        if tfvars is None:
            raise ConfigError(f"{vm}: missing both {configuration} and {tfvars_file}")
        if registry is None:
            raise ConfigError(f"{vm}: restore its legacy fleet.json entry before migrating the definition")
        remaining = {key: value for key, value in tfvars.items() if key != "vm_name"}
        config = {"core_profile": registry.get("core_profile")}
        for section, fields in vm_config.TFVARS_SECTIONS.items():
            config[section] = {key: remaining.pop(key) for key in fields if key in remaining}
        if remaining:
            raise ConfigError(f"{tfvars_file}: unsupported keys: {', '.join(sorted(remaining))}")
        config["guest"] = guest if guest is not None else {}
    vm_config.validate_vm(vm, config)
    if tfvars is not None and tfvars != vm_config.tofu_inputs(vm, config):
        raise ConfigError(f"Conflicting OpenTofu settings in {tfvars_file} and {configuration}")
    if vars_file.exists() and value_signature(guest) != value_signature(config.get("guest", {})):
        raise ConfigError(f"Conflicting guest variables in {vars_file} and {configuration}")
    if registry is not None:
        expected = {
            "base_name": vm.rsplit("_IP", 1)[0],
            "ip_address": config["network"]["ip_address"],
            "core_profile": config.get("core_profile"),
        }
        for key, value in expected.items():
            if registry.get(key) != value:
                raise ConfigError(f"fleet.json: conflicting {key} for {vm}")
    return Migration(vm, config, legacy_config, state)


def install_state(source: Path, destination: Path) -> None:
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, prefix=".migration-", delete=False) as temporary:
            temp_path = Path(temporary.name)
        try:
            shutil.copy2(source, temp_path)
            with temp_path.open("rb") as staged:
                os.fsync(staged.fileno())
            check_state_copy(source, temp_path)
            try:
                os.link(temp_path, destination)
            except FileExistsError:
                pass
        finally:
            temp_path.unlink(missing_ok=True)
    check_state_copy(source, destination)


def migrate() -> None:
    lock = vm_config.ROOT / ".state" / "migration.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        migrate_locked()


def migrate_locked() -> None:
    root = vm_config.ROOT
    fleet = root / "fleet.json"
    registry = read_json(fleet).get("deployments") if fleet.exists() else {}
    if not isinstance(registry, dict) or not all(isinstance(item, dict) for item in registry.values()):
        raise ConfigError(f"{fleet}: expected a deployments mapping")
    legacy = {path.name for path in vm_config.legacy_dirs() if vm_config.needs_migration(path)}
    names = sorted(legacy | registry.keys())
    if not names and not fleet.exists():
        print("No legacy TrueNAS VM configuration or state found.")
        return

    migrations = [plan_vm(vm, root / "deployments" / vm, registry.get(vm)) for vm in names]
    for migration in migrations:
        path = vm_config.vm_file(migration.vm)
        if not path.exists():
            vm_config.write_yaml(path, migration.config)
        for source, destination in migration.state:
            install_state(source, destination)

    for migration in migrations:
        for source, destination in migration.state:
            if not destination.is_file():
                raise ConfigError(f"Destination state disappeared at {destination}")
            check_state_copy(source, destination)
            source.unlink()
        for path in migration.legacy_config:
            path.unlink()
        directory = root / "deployments" / migration.vm
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
        print(f"Migrated {migration.vm}")
    fleet.unlink(missing_ok=True)
    deployments = root / "deployments"
    if deployments.is_dir() and not any(deployments.iterdir()):
        deployments.rmdir()


def main() -> int:
    try:
        migrate()
        return 0
    except (ConfigError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
