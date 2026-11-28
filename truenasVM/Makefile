SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

VM ?=
PROFILE ?=
PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
TOFU ?= .tools/tofu
ANSIBLE_PLAYBOOK ?= ansible-playbook
ANSIBLE_GALAXY ?= ansible-galaxy
TFVARS = ../build/$(VM)/opentofu.tfvars.json
GUEST_VARS = build/$(VM)/ansible-vars.yml
STATE = ../.state/vms/$(VM)/terraform.tfstate
BACKUP_TOFU_DIR = opentofu/backup-storage

.PHONY: help \
        list suggest new-vm new-core-profile \
        plan apply prepare-installer provision-base deploy vm-status vm-password \
        configure-base configure setup-core change-core-profile preview reconcile \
        backup-storage-plan backup-storage-apply backup-storage-check backup-now \
        destroy destroy-disk remove-deployment \
        dependencies python-dependencies migrate-config check \
        init apply-auto preflight render-vm inventory core-storage-preflight backup-storage-init require-vm require-profile

help:
	@printf '%s\n' \
	  'Register VMs and profiles' \
	  '  make list                                        List registered VMs and their profiles' \
	  '  make suggest NAME=web                            Show available names and IP addresses' \
	  '  make new-vm                                      Interactively register a VM' \
	  '  make new-core-profile PROFILE=<name>             Scaffold a core profile' \
	  '' \
	  'Provision and inspect VMs' \
	  '  make plan VM=<name>                              Preview TrueNAS infrastructure changes' \
	  '  make apply VM=<name>                             Apply TrueNAS infrastructure changes' \
	  '  make prepare-installer VM=<name>                 Prepare the shared installer boot files' \
	  '  make provision-base VM=<name>                    Provision Ubuntu and apply the base configuration' \
	  '  make deploy VM=<name>                            Alias for provision-base' \
	  '  make vm-status VM=<name>                         Show VM and installer status' \
	  '  make vm-password VM=<name>                       Show the console and SSH login password' \
	  '' \
	  'Configure guests' \
	  '  make configure-base VM=<name>                    Apply the shared Ubuntu configuration' \
	  '  make configure VM=<name>                         Alias for configure-base' \
	  '  make setup-core VM=<name> [PROFILE=<name>]       Apply the assigned core profile' \
	  '  make change-core-profile VM=<name> PROFILE=<name> Assign a different core profile' \
	  '  make preview VM=<name>                           Preview infrastructure, base, and core drift' \
	  '  make reconcile VM=<name>                         Reapply shared and profile configuration' \
	  '' \
	  'Back up guest data' \
	  '  make backup-storage-plan                         Preview shared backup storage changes' \
	  '  make backup-storage-apply                        Apply shared backup storage changes' \
	  '  make backup-storage-check                        Verify shared backup storage' \
	  '  make backup-now VM=<name>                        Run the VM’s pcData backup' \
	  '' \
	  'Retire VMs' \
	  '  make destroy VM=<name>                           Remove the VM definition while preserving its disk' \
	  '  make destroy-disk VM=<name>                      Delete the retired VM’s disk' \
	  '  make remove-deployment VM=<name>                 Remove local files after retirement' \
	  '' \
	  'Set up and check the local workspace' \
	  '  make dependencies                                Install Python dependencies and Ansible collections' \
	  '  make python-dependencies                         Install the Python dependency in .venv' \
	  '  make migrate-config                              Move legacy VM configuration and local state' \
	  '  make check                                       Run tests and validate Ansible and OpenTofu'

# Register VMs and profiles

list:
	@$(PYTHON) scripts/vm_factory.py list

suggest:
	@$(PYTHON) scripts/vm_factory.py suggest $(if $(NAME),--name "$(NAME)",)

new-vm:
	@$(PYTHON) scripts/vm_factory.py create

new-core-profile: require-profile
	@$(PYTHON) scripts/core_profiles.py create --profile "$(PROFILE)"

# Provision and inspect VMs

plan: render-vm preflight init
	@TF_VAR_truenas_api_key="$$($(PYTHON) scripts/truenas_ops.py secret)" TF_VAR_display_password="$$($(PYTHON) scripts/console_password.py $(VM))" TF_VAR_login_password_hash="$$($(PYTHON) scripts/login_password.py $(VM) --hash)" $(TOFU) -chdir=opentofu plan -state="$(STATE)" -var-file="$(TFVARS)"

apply: render-vm preflight init
	@TF_VAR_truenas_api_key="$$($(PYTHON) scripts/truenas_ops.py secret)" TF_VAR_display_password="$$($(PYTHON) scripts/console_password.py $(VM))" TF_VAR_login_password_hash="$$($(PYTHON) scripts/login_password.py $(VM) --hash)" $(TOFU) -chdir=opentofu apply $(TOFU_APPLY_ARGS) -state="$(STATE)" -var-file="$(TFVARS)"
	@$(PYTHON) scripts/console_password.py "$(VM)" >/dev/null
	@$(PYTHON) scripts/ensure_console.py "$(VM)"
	@$(PYTHON) scripts/truenas_ops.py verify --vm "$(VM)"

prepare-installer: require-vm preflight
	@$(PYTHON) scripts/installer_boot.py prepare --vm "$(VM)"

provision-base: require-vm preflight init
	@echo "[provision] Verify installer boot artifacts"
	@set -e; phase="$$($(PYTHON) scripts/vm_config.py phase --vm "$(VM)")"; if [ "$$phase" = install ]; then \
		$(PYTHON) scripts/installer_boot.py prepare --vm "$(VM)"; \
	fi
	@echo "[provision] Apply initial TrueNAS VM and disk definition"
	@$(MAKE) --no-print-directory apply-auto VM="$(VM)"
	@echo "[provision] Install Ubuntu and transition to bootstrap phase if needed"
	@set -e; phase="$$($(PYTHON) scripts/vm_config.py phase --vm "$(VM)")"; if [ "$$phase" = install ]; then \
		$(PYTHON) scripts/installer_boot.py install --vm "$(VM)"; \
		$(PYTHON) scripts/installer_boot.py stop --vm "$(VM)"; \
		$(PYTHON) scripts/truenas_ops.py detach-installer --vm "$(VM)"; \
		$(PYTHON) scripts/set_phase.py "$(VM)" bootstrap; \
		$(MAKE) --no-print-directory apply-auto VM="$(VM)"; \
	fi
	@echo "[provision] Start installed guest and verify SSH readiness"
	@$(PYTHON) scripts/restart_vm.py --start "$(VM)"
	@$(PYTHON) scripts/truenas_ops.py wait --vm "$(VM)"
	@$(PYTHON) scripts/truenas_ops.py wait-installed --vm "$(VM)"
	@echo "[provision] Configure Ubuntu base with Ansible"
	@$(MAKE) --no-print-directory inventory VM="$(VM)"
	@$(MAKE) --no-print-directory configure-base VM="$(VM)"

deploy: provision-base

vm-status: require-vm
	@$(PYTHON) scripts/truenas_ops.py status --vm "$(VM)"

vm-password: require-vm
	@$(PYTHON) scripts/login_password.py "$(VM)"

# Configure guests

configure-base: require-vm inventory
	@ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) --ssh-common-args "-o UserKnownHostsFile=build/$(VM)/known_hosts -o StrictHostKeyChecking=yes" -i "build/$(VM)/inventory.yml" ansible/site.yml \
		-e "@$(GUEST_VARS)" \
		-e "vm_login_password_hash=$$($(PYTHON) scripts/login_password.py $(VM) --hash)"
	@$(PYTHON) scripts/core_profiles.py mark-base --vm "$(VM)"

configure: configure-base

setup-core: require-vm
	@$(PYTHON) scripts/core_profiles.py require-base --vm "$(VM)"
	@if [ "$(STORAGE_PREFLIGHT_DONE)" != "1" ]; then \
		$(MAKE) --no-print-directory core-storage-preflight VM="$(VM)" $(if $(PROFILE),PROFILE="$(PROFILE)",); \
	fi
	@$(MAKE) --no-print-directory inventory VM="$(VM)"
	@profile="$$($(PYTHON) scripts/core_profiles.py resolve --vm "$(VM)" $(if $(PROFILE),--profile "$(PROFILE)",))" || exit $$?; \
		ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) \
		--ssh-common-args "-o UserKnownHostsFile=build/$(VM)/known_hosts -o StrictHostKeyChecking=yes" \
		-i "build/$(VM)/inventory.yml" "profiles/$$profile/playbook.yml" \
		-e "@$(GUEST_VARS)"

change-core-profile: require-vm require-profile
	@requires="$$($(PYTHON) scripts/core_profiles.py requires-backup --profile "$(PROFILE)")" || exit $$?; \
		if [ "$$requires" = "true" ]; then \
			$(PYTHON) scripts/truenas_ops.py backup-storage-check; \
		fi
	@$(PYTHON) scripts/core_profiles.py change --vm "$(VM)" --profile "$(PROFILE)"

preview: require-vm
	@$(MAKE) --no-print-directory core-storage-preflight VM="$(VM)"
	@profile="$$($(PYTHON) scripts/core_profiles.py select --vm "$(VM)")" || exit $$?; \
		$(MAKE) --no-print-directory plan VM="$(VM)" && \
		$(MAKE) --no-print-directory inventory VM="$(VM)" && \
		ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) --check --diff \
		--ssh-common-args "-o UserKnownHostsFile=build/$(VM)/known_hosts -o StrictHostKeyChecking=yes" \
		-i "build/$(VM)/inventory.yml" ansible/site.yml \
		-e "@$(GUEST_VARS)" \
		-e "vm_login_password_hash=$$($(PYTHON) scripts/login_password.py $(VM) --hash)" && \
		ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) --check --diff \
		--ssh-common-args "-o UserKnownHostsFile=build/$(VM)/known_hosts -o StrictHostKeyChecking=yes" \
		-i "build/$(VM)/inventory.yml" "profiles/$$profile/playbook.yml" \
		-e "@$(GUEST_VARS)"

reconcile: require-vm
	@$(MAKE) --no-print-directory core-storage-preflight VM="$(VM)"
	@$(MAKE) --no-print-directory configure-base VM="$(VM)"
	@$(MAKE) --no-print-directory setup-core VM="$(VM)" STORAGE_PREFLIGHT_DONE=1

# Back up guest data

backup-storage-plan: backup-storage-init
	@TF_VAR_truenas_api_key="$$($(PYTHON) scripts/truenas_ops.py secret)" $(TOFU) -chdir=$(BACKUP_TOFU_DIR) plan

backup-storage-apply: backup-storage-init
	@TF_VAR_truenas_api_key="$$($(PYTHON) scripts/truenas_ops.py secret)" $(TOFU) -chdir=$(BACKUP_TOFU_DIR) apply

backup-storage-check:
	@$(PYTHON) scripts/truenas_ops.py backup-storage-check

backup-now: require-vm
	@$(PYTHON) scripts/core_profiles.py require-base --vm "$(VM)"
	@$(MAKE) --no-print-directory core-storage-preflight VM="$(VM)"
	@$(MAKE) --no-print-directory inventory VM="$(VM)"
	@ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) \
		--ssh-common-args "-o UserKnownHostsFile=build/$(VM)/known_hosts -o StrictHostKeyChecking=yes" \
		-i "build/$(VM)/inventory.yml" ansible/backup-now.yml

# Retire VMs

destroy: render-vm preflight init
	@echo "The VM disk has prevent_destroy protection. This target removes only what OpenTofu can safely destroy."
	@TF_VAR_truenas_api_key="$$($(PYTHON) scripts/truenas_ops.py secret)" TF_VAR_display_password="$$($(PYTHON) scripts/console_password.py $(VM))" TF_VAR_login_password_hash="$$($(PYTHON) scripts/login_password.py $(VM) --hash)" $(TOFU) -chdir=opentofu destroy -target=truenas_vm.this -state="$(STATE)" -var-file="$(TFVARS)"

destroy-disk: require-vm
	@command -v $(TOFU) >/dev/null || { echo "OpenTofu is required to remove the retired disk from state"; exit 1; }
	@$(PYTHON) scripts/truenas_ops.py retire-disk --vm "$(VM)"
	@$(TOFU) -chdir=opentofu state rm -state="$(STATE)" truenas_dataset.vm_disk

remove-deployment: require-vm
	@$(PYTHON) scripts/vm_factory.py remove --vm "$(VM)"

# Set up and check the local workspace

dependencies: python-dependencies
	@$(ANSIBLE_GALAXY) collection install -r ansible/requirements.yml

python-dependencies:
	@python3 -m venv .venv
	@.venv/bin/python -m pip install -r requirements.txt

migrate-config:
	@$(PYTHON) scripts/migrate_config.py

check:
	@$(PYTHON) -m unittest discover -s tests -v
	@$(PYTHON) -m py_compile scripts/vm_factory.py
	@$(PYTHON) -m py_compile scripts/core_profiles.py
	@$(PYTHON) -m py_compile scripts/restart_vm.py
	@$(PYTHON) -m py_compile scripts/installer_boot.py
	@$(PYTHON) -m py_compile scripts/vm_config.py scripts/migrate_config.py
	@$(PYTHON) -m py_compile ansible/filter_plugins/truenas_names.py
	@ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) --syntax-check -i ansible/inventory.test.yml ansible/site.yml
	@ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) --syntax-check -i ansible/inventory.test.yml ansible/backup-now.yml
	@set -e; for playbook in profiles/*/playbook.yml; do \
		test -e "$$playbook" || continue; \
		ANSIBLE_CONFIG=ansible/ansible.cfg $(ANSIBLE_PLAYBOOK) --syntax-check -i ansible/inventory.test.yml "$$playbook"; \
	done
	@if command -v $(TOFU) >/dev/null; then \
		$(TOFU) -chdir=opentofu fmt -check -recursive && \
		$(TOFU) -chdir=opentofu validate && \
		$(TOFU) -chdir=$(BACKUP_TOFU_DIR) init -backend=false >/dev/null && \
		$(TOFU) -chdir=$(BACKUP_TOFU_DIR) validate; \
	else echo "SKIP: tofu is not installed"; fi

# Internal targets

init:
	@command -v $(TOFU) >/dev/null || { echo "OpenTofu is required: https://opentofu.org/docs/intro/install/"; exit 1; }
	@$(TOFU) -chdir=opentofu init

apply-auto: TOFU_APPLY_ARGS = -auto-approve
apply-auto: apply

preflight: require-vm
	@$(PYTHON) scripts/truenas_ops.py preflight --vm "$(VM)"

render-vm: require-vm
	@$(PYTHON) scripts/vm_config.py render --vm "$(VM)"

inventory: render-vm
	@$(PYTHON) scripts/vm_factory.py inventory --vm "$(VM)"
	@set -e; host="$$($(PYTHON) scripts/vm_config.py ip --vm "$(VM)")"; \
		ssh-keyscan -T 5 -H "$$host" > "build/$(VM)/known_hosts" 2>/dev/null || true

core-storage-preflight: require-vm
	@profile="$$($(PYTHON) scripts/core_profiles.py select --vm "$(VM)" $(if $(PROFILE),--profile "$(PROFILE)",))" || exit $$?; \
		requires="$$($(PYTHON) scripts/core_profiles.py requires-backup --profile "$$profile")" || exit $$?; \
		if [ "$$requires" = "true" ]; then \
			$(PYTHON) scripts/truenas_ops.py backup-storage-check; \
		fi

backup-storage-init:
	@command -v $(TOFU) >/dev/null || { echo "OpenTofu is required: https://opentofu.org/docs/intro/install/"; exit 1; }
	@$(TOFU) -chdir=$(BACKUP_TOFU_DIR) init

require-vm:
	@test -n "$(VM)" || { echo "Set VM=<deployment-name>"; exit 2; }
	@$(PYTHON) scripts/vm_config.py validate --vm "$(VM)"

require-profile:
	@test -n "$(PROFILE)" || { echo "Set PROFILE=<core-profile-name>"; exit 2; }
