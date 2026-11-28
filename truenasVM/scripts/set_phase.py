#!/usr/bin/env python3
"""Set a deployment's persistent provisioning phase."""

import sys

import vm_config


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[2] not in vm_config.PHASES:
        raise SystemExit("usage: set_phase.py <deployment-name> <install|bootstrap>")
    vm, phase = sys.argv[1:]
    try:
        vm_config.load_vm(vm)
        with vm_config.config_lock(vm):
            config = vm_config.load_vm(vm)
            config["installation"]["provisioning_phase"] = phase
            vm_config.write_yaml(vm_config.vm_file(vm), config)
        print(f"{vm} phase={phase}")
        return 0
    except (vm_config.ConfigError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

