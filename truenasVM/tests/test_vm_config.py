import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import migrate_config
import set_phase
import vm_config
sys.path.pop(0)


class VMConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.object(vm_config, "ROOT", self.root))
        self.vm = "test_IP40"
        self.tfvars = {
            "vm_name": self.vm,
            "ip_address": "10.0.203.40",
            "provisioning_phase": "bootstrap",
            "ssh_public_key": "ssh-ed25519 test",
            "vcpus": 4,
            "dns_servers": ["10.0.0.1"],
        }

    def write_legacy_deployment(self):
        target = self.root / "deployments" / self.vm
        target.mkdir(parents=True)
        (target / "deployment.auto.tfvars.json").write_text(json.dumps(self.tfvars))
        (target / "ansible-vars.yml").write_text(
            '---\ndocker_main_hostname: test\nexample: !unsafe "{{ value }}"\n'
        )
        (self.root / "fleet.json").write_text(json.dumps({"deployments": {self.vm: {
            "base_name": "test",
            "ip_address": "10.0.203.40",
            "core_profile": "databases",
        }}}))
        (target / "terraform.tfstate").write_bytes(b"existing state")
        (target / "terraform.tfstate.backup").write_bytes(b"existing backup")
        return target

    def test_migrates_configuration_and_state_and_can_rerun(self):
        old = self.write_legacy_deployment()
        marker = vm_config.build_dir(self.vm) / "base-configured.json"
        vm_config.atomic_write(marker, "existing marker")
        with self.assertRaisesRegex(vm_config.ConfigError, "make migrate-config"):
            vm_config.load_vm(self.vm)
        with self.assertRaisesRegex(vm_config.ConfigError, "make migrate-config"):
            list(vm_config.registered_vms())

        migrate_config.migrate()
        migrate_config.migrate()

        config = vm_config.load_vm(self.vm)
        self.assertEqual(config["core_profile"], "databases")
        self.assertEqual(vm_config.tofu_inputs(self.vm, config), self.tfvars)
        vm_config.render(self.vm, config)
        extra_vars = (vm_config.build_dir(self.vm) / "ansible-vars.yml").read_text()
        self.assertIn('example: !unsafe "{{ value }}"', extra_vars)
        self.assertEqual(vm_config.state_file(self.vm).read_bytes(), b"existing state")
        backup = vm_config.state_file(self.vm).with_name("terraform.tfstate.backup")
        self.assertEqual(backup.read_bytes(), b"existing backup")
        self.assertEqual(marker.read_text(), "existing marker")
        self.assertFalse(old.exists())
        self.assertFalse((self.root / "fleet.json").exists())

    def test_retries_after_copying_a_tagged_definition_and_state(self):
        old = self.write_legacy_deployment()
        registry = {"base_name": "test", "ip_address": "10.0.203.40", "core_profile": "databases"}
        migration = migrate_config.plan_vm(self.vm, old, registry)
        vm_config.write_yaml(vm_config.vm_file(self.vm), migration.config)
        for source, destination in migration.state:
            migrate_config.install_state(source, destination)

        migrate_config.migrate()

        self.assertEqual(vm_config.state_file(self.vm).read_bytes(), b"existing state")
        self.assertFalse(old.exists())

    def test_moves_ignored_state_after_checkout_replaces_tracked_config(self):
        old = self.write_legacy_deployment()
        registry = {"base_name": "test", "ip_address": "10.0.203.40", "core_profile": "databases"}
        migration = migrate_config.plan_vm(self.vm, old, registry)
        vm_config.write_yaml(vm_config.vm_file(self.vm), migration.config)
        for path in migration.legacy_config:
            path.unlink()
        (self.root / "fleet.json").unlink()

        migrate_config.migrate()

        self.assertEqual(vm_config.state_file(self.vm).read_bytes(), b"existing state")
        self.assertEqual(vm_config.load_vm(self.vm)["core_profile"], "databases")
        self.assertFalse(old.exists())

    def test_conflicting_state_aborts_before_moving_legacy_files(self):
        old = self.write_legacy_deployment()
        destination = vm_config.state_file(self.vm)
        vm_config.atomic_write(destination, "different state")
        with self.assertRaisesRegex(vm_config.ConfigError, "Conflicting OpenTofu state"):
            migrate_config.migrate()
        self.assertEqual((old / "terraform.tfstate").read_bytes(), b"existing state")
        self.assertEqual(destination.read_text(), "different state")
        self.assertFalse(vm_config.vm_file(self.vm).exists())

    def test_active_state_lock_blocks_migration(self):
        old = self.write_legacy_deployment()
        (old / ".terraform.tfstate.lock.info").touch()
        with self.assertRaisesRegex(vm_config.ConfigError, "state is locked"):
            migrate_config.migrate()
        self.assertTrue((old / "terraform.tfstate").is_file())

    def test_backup_without_primary_state_requires_recovery(self):
        old = self.write_legacy_deployment()
        (old / "terraform.tfstate").unlink()
        with self.assertRaisesRegex(vm_config.ConfigError, "restore it first"):
            migrate_config.migrate()
        self.assertTrue((old / "terraform.tfstate.backup").is_file())

    def test_existing_invalid_definition_stops_migration(self):
        old = self.write_legacy_deployment()
        vm_config.atomic_write(vm_config.vm_file(self.vm), "null\n")
        with self.assertRaisesRegex(vm_config.ConfigError, "expected a mapping"):
            migrate_config.migrate()
        self.assertTrue((old / "terraform.tfstate").is_file())

    def test_phase_change_preserves_comments_and_refreshes_generated_input(self):
        path = vm_config.vm_file(self.vm)
        vm_config.atomic_write(
            path,
            "# VM settings\n"
            "network:\n  ip_address: 10.0.203.40\n"
            "installation:\n  provisioning_phase: install  # Installer phase\n"
            "  ssh_public_key: ssh-ed25519 test\n",
        )
        generated = vm_config.build_dir(self.vm) / "opentofu.tfvars.json"
        vm_config.render(self.vm, vm_config.load_vm(self.vm))
        self.assertEqual(json.loads(generated.read_text())["provisioning_phase"], "install")

        with patch.object(sys, "argv", ["set_phase.py", self.vm, "bootstrap"]):
            self.assertEqual(set_phase.main(), 0)

        self.assertIn("# VM settings", path.read_text())
        self.assertIn("# Installer phase", path.read_text())
        vm_config.render(self.vm, vm_config.load_vm(self.vm))
        self.assertEqual(json.loads(generated.read_text())["provisioning_phase"], "bootstrap")

    def test_bad_setting_reports_the_file_and_key(self):
        path = vm_config.vm_file(self.vm)
        vm_config.atomic_write(
            path,
            "network:\n  ip_address: 10.0.203.40\n"
            "hardware:\n  vcpus: true\n"
            "installation:\n  ssh_public_key: ssh-ed25519 test\n",
        )
        with self.assertRaisesRegex(vm_config.ConfigError, r"vm.yml: hardware.vcpus must be int"):
            vm_config.load_vm(self.vm)
