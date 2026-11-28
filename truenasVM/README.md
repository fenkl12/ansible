# TrueNAS VM Factory

Declarative OpenTofu provisioning and Ansible configuration for reproducible Ubuntu VMs on TrueNAS SCALE.

## Where to make changes

| To change | Open |
| --- | --- |
| A VM’s IP, hardware, guest overrides, or assigned profile | [vms/](vms/) → `<vm>/vm.yml` |
| What a profile installs and how it is configured | [profiles/](profiles/) → `<profile>/settings.yml` and `playbook.yml` |
| Service endpoints, data locations, and operating instructions | [Databases](profiles/databases/README.md) and [MCP services](profiles/mcp-docs/README.md) |
| Shared Ubuntu setup | [ansible/](ansible/) |
| TrueNAS provisioning and backup storage | [opentofu/](opentofu/) |

Install the dependencies, register and provision a base VM, then create or assign its core profile.

```sh
make dependencies
make new-vm
make provision-base VM=<name>
make new-core-profile PROFILE=<profile>
make setup-core VM=<name> PROFILE=<profile>
```

After setup, make all guest changes in Ansible and apply them with `make reconcile VM=<name>`. Use
`make preview VM=<name>` first to view both the OpenTofu plan and Ansible check/diff output. Infrastructure
changes are never applied by reconciliation; run `make apply VM=<name>` explicitly.

For an existing checkout with VM state under `deployments/`, run `make python-dependencies` and
`make migrate-config` before operating on a VM. See the [usage and migration guide](docs/USAGE.md).
