#!/usr/bin/env python3
"""Read VM settings and prepare the inputs for OpenTofu and Ansible."""

from __future__ import annotations

import argparse
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
import fcntl
import io
import ipaddress
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from typing import Any

try:
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
except ModuleNotFoundError as exc:
    raise SystemExit("Install the VM configuration dependency with make python-dependencies") from exc


ROOT = Path(__file__).resolve().parents[1]
VM_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]*_IP\d{1,3}")
PROFILE_RE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
PHASES = ("install", "bootstrap")
TFVARS_SECTIONS = {
    "network": {
        "ip_address": str, "nic_attach": str, "prefix_length": int, "gateway": str,
        "dns_servers": list, "truenas_url": str,
    },
    "hardware": {"vcpus": int, "memory_mb": int, "disk_size_gb": int, "storage_pool": str},
    "installation": {
        "provisioning_phase": str, "ubuntu_iso_path": str, "ssh_user": str, "ssh_public_key": str,
    },
}


class ConfigError(RuntimeError):
    pass


def vm_dir(vm: str) -> Path:
    if not VM_RE.fullmatch(vm):
        raise ConfigError(f"Invalid deployment name: {vm}")
    return ROOT / "vms" / vm


def vm_file(vm: str) -> Path:
    return vm_dir(vm) / "vm.yml"


def state_file(vm: str) -> Path:
    return ROOT / ".state" / "vms" / vm_dir(vm).name / "terraform.tfstate"


def build_dir(vm: str) -> Path:
    return ROOT / "build" / vm_dir(vm).name


def yaml_format() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 120
    return yaml


def load_yaml(path: Path) -> Any:
    try:
        return yaml_format().load(path.read_text(encoding="utf-8"))
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = f":{mark.line + 1}" if mark else ""
        raise ConfigError(f"{path}{line}: invalid YAML") from exc


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temp_path = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def write_yaml(path: Path, data: Mapping[str, Any]) -> None:
    stream = io.StringIO()
    yaml_format().dump(data, stream)
    atomic_write(path, stream.getvalue())


@contextmanager
def config_lock(vm: str) -> Iterator[None]:
    lock = state_file(vm).with_name("config.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def legacy_dirs() -> Iterator[Path]:
    return (path for path in sorted((ROOT / "deployments").glob("*")) if path.is_dir())


def legacy_state_files(directory: Path) -> list[Path]:
    return sorted(
        path for path in directory.glob("terraform.tfstate*")
        if path.name == "terraform.tfstate" or path.name.startswith("terraform.tfstate.")
    )


def has_legacy_config(directory: Path) -> bool:
    return any((directory / name).exists() for name in ("deployment.auto.tfvars.json", "ansible-vars.yml"))


def needs_migration(directory: Path) -> bool:
    return bool(
        has_legacy_config(directory)
        or legacy_state_files(directory)
        or (directory / ".terraform.tfstate.lock.info").exists()
    )


def require_migrated(vm: str) -> None:
    legacy = ROOT / "deployments" / vm_dir(vm).name
    if needs_migration(legacy):
        raise ConfigError(f"{vm} has legacy configuration or state. Run make migrate-config.")


def registered_vms() -> Iterator[tuple[str, Mapping[str, Any]]]:
    if (ROOT / "fleet.json").exists() or any(needs_migration(path) for path in legacy_dirs()):
        raise ConfigError("Legacy VM configuration or state found. Run make migrate-config.")
    for path in sorted((ROOT / "vms").glob("*/vm.yml")):
        yield path.parent.name, load_vm(path.parent.name)


def validate_vm(vm: str, data: Any) -> None:
    path = vm_file(vm)
    if not isinstance(data, Mapping):
        raise ConfigError(f"{path}: expected a mapping")
    for key in data:
        if key not in (*TFVARS_SECTIONS, "core_profile", "guest"):
            raise ConfigError(f"{path}: unknown key {key}")
    profile = data.get("core_profile")
    if profile is not None and (not isinstance(profile, str) or not PROFILE_RE.fullmatch(profile)):
        raise ConfigError(f"{path}: core_profile must be a lowercase kebab-case profile name or null")
    if not isinstance(data.get("guest", {}), Mapping):
        raise ConfigError(f"{path}: guest must be a mapping of Ansible variables")
    for section, fields in TFVARS_SECTIONS.items():
        settings = data.get(section, {})
        if not isinstance(settings, Mapping):
            raise ConfigError(f"{path}: {section} must be a mapping")
        for key, value in settings.items():
            expected = fields.get(key)
            if expected is None:
                raise ConfigError(f"{path}: unknown key {section}.{key}")
            if isinstance(value, bool) or not isinstance(value, expected):
                raise ConfigError(f"{path}: {section}.{key} must be {expected.__name__}")
    network = data.get("network", {})
    try:
        ipaddress.IPv4Address(network.get("ip_address", ""))
    except ipaddress.AddressValueError as exc:
        raise ConfigError(f"{path}: network.ip_address must be an IPv4 address") from exc
    if not all(isinstance(server, str) for server in network.get("dns_servers", [])):
        raise ConfigError(f"{path}: network.dns_servers must contain strings")
    installation = data.get("installation", {})
    if not installation.get("ssh_public_key", "").strip():
        raise ConfigError(f"{path}: installation.ssh_public_key is required")
    if installation.get("provisioning_phase", "install") not in PHASES:
        raise ConfigError(f"{path}: installation.provisioning_phase must be install or bootstrap")
    vcpus = data.get("hardware", {}).get("vcpus", 2)
    if not 1 <= vcpus <= 16:
        raise ConfigError(f"{path}: hardware.vcpus must be between 1 and 16")


def load_vm(vm: str) -> Mapping[str, Any]:
    require_migrated(vm)
    path = vm_file(vm)
    if not path.is_file():
        raise ConfigError(f"Unknown deployment: {vm} (expected {path})")
    data = load_yaml(path)
    validate_vm(vm, data)
    return data


def tofu_inputs(vm: str, config: Mapping[str, Any]) -> dict[str, Any]:
    inputs: dict[str, Any] = {"vm_name": vm}
    for section in TFVARS_SECTIONS:
        inputs.update(config.get(section, {}))
    return inputs


def render(vm: str, config: Mapping[str, Any]) -> None:
    output = build_dir(vm)
    state_file(vm).parent.mkdir(parents=True, exist_ok=True)
    atomic_write(output / "opentofu.tfvars.json", json.dumps(tofu_inputs(vm, config), indent=2) + "\n")
    write_yaml(output / "ansible-vars.yml", config.get("guest", {}))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("validate", "render", "ip", "phase"))
    parser.add_argument("--vm", required=True)
    args = parser.parse_args()
    try:
        config = load_vm(args.vm)
        if args.command == "render":
            render(args.vm, config)
        elif args.command == "ip":
            print(config["network"]["ip_address"])
        elif args.command == "phase":
            print(config["installation"].get("provisioning_phase", "install"))
        return 0
    except (ConfigError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
