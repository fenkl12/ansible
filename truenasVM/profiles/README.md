# Core profiles

Each directory defines the services and software for one kind of VM. A VM selects its profile
with `core_profile` in `vms/<vm>/vm.yml`.

- `settings.yml` holds profile defaults. Set `requires_backup_storage: true` for a profile that
  requires shared backup storage before setup. New profiles default to `false`.
- `playbook.yml` applies the settings to the guest.
- `README.md` documents how to use the installed services.
- `files/` and `templates/` hold assets used by the playbook.

Create both entry files with `make new-core-profile PROFILE=<name>` and replace the scaffold task.
Use `guest` in a VM's YAML for per-VM overrides.

Keep tasks idempotent. When removing software or configuration, declare `state: absent` explicitly so a
reconciliation removes it from existing guests as well as omitting it from clean rebuilds.

## Included profiles

- [databases](databases/README.md) runs Portainer and PostgreSQL with pgvector. A VM can opt in to
  nightly pcData backups.
- [mcp-docs](mcp-docs/README.md) runs Context7, Playwright, GitHub, Pascal, and Semantica MCP containers and limits
  SSH and MCP ingress to the LAN.
