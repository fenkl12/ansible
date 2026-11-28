# Databases profile

The included `databases` profile installs Docker Engine from Docker's official Ubuntu repository,
installs Compose v2, and deploys Portainer plus PostgreSQL using the pgvector image:

```sh
make setup-core VM=trial_IP40 PROFILE=databases
```

## Portainer and PostgreSQL

Portainer is exposed on port `9000`; its persistent data and Compose definition live under
`/home/fenkil/pcData/portainer`. PostgreSQL uses `pgvector/pgvector:0.8.5-pg17` and is exposed on port `5432` bound to the VM's
assigned address. Its persistent data, protected environment file, Compose definition, and initialization
schema live under `/home/fenkil/pcData/pgvector`. The default database is `pi_memory`; `init.sql` enables
the `vector` extension when a new data directory is initialized.

Open `http://<vm-ip>:9000` to create Portainer's admin account after the first deployment. Portainer locks
the initial setup screen after its setup window expires; if that happens, run
`ssh fenkil@<vm-ip> 'docker restart portainer'` and complete setup after the restart.

## Guest hostname

The guest hostname defaults to the registered VM name converted to lowercase DNS form. For example,
`trial_IP40` becomes `trial-ip40`. To override it, add the variable under the existing
`guest` section of `vms/<vm>/vm.yml`.

```yaml
guest:
  docker_main_hostname: databases
```

Backup directories continue using the stable registered VM name when the guest hostname changes.

## pcData backups

Backups are disabled by default because a VM attached directly to the TrueNAS physical interface cannot
reach an NFS service on that same host. After configuring a bridge or otherwise confirming guest access
to the TrueNAS NFS address, add this variable under the VM's existing `guest` section.

```yaml
guest:
  docker_main_backup_enabled: true
```

Check the shared backup storage with `make backup-storage-check` and rerun `make setup-core`.
See the [shared backup storage setup](../../docs/USAGE.md#shared-vm-backup-storage).
The enabled profile mounts the shared export at `/mnt/tn_truenasVMData` and installs a persistent midnight
systemd timer. A backup verifies the destination is NFS, stops Portainer, mirrors all of
`/home/fenkil/pcData` with deletion propagation, and restarts Portainer even when rsync fails. Run one
immediately with:

```sh
make backup-now VM=trial_IP40
```

Inspect scheduled and manual runs with:

```sh
systemctl status pcdata-backup.timer
journalctl -u pcdata-backup.service
```

Because the mirror propagates deletions, use the TrueNAS snapshots to recover older files.
