import argparse
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import vm_config
import vm_factory as factory
sys.path.pop(0)


class FactoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.vm = "test_IP40"
        self.enterContext(patch.object(vm_config, "ROOT", self.root))
        self.enterContext(patch.object(factory, "ROOT", self.root))

    def write_vm(self):
        path = vm_config.vm_file(self.vm)
        vm_config.write_yaml(path, {
            "network": {"ip_address": "10.0.203.40"},
            "hardware": {"storage_pool": "WD1TB"},
            "installation": {"ssh_public_key": "ssh-ed25519 test"},
        })
        return path

    def test_name_validation(self):
        self.assertEqual(factory.validate_base_name("web-1"), "web-1")
        for value in ("", "1web", "web_name", "web name"):
            with self.assertRaises(factory.FactoryError):
                factory.validate_base_name(value)

    @patch.object(factory, "ping_in_use", return_value=False)
    @patch.object(factory, "discovered_allocations")
    def test_suggestions_skip_allocated_tens(self, allocations, _ping):
        allocations.return_value = ({"web_IP20"}, {"10.0.203.30"})
        self.assertEqual(
            factory.suggestions("web", count=3),
            [("web_IP40", "10.0.203.40"), ("web_IP50", "10.0.203.50"), ("web_IP60", "10.0.203.60")],
        )

    @patch.object(factory, "neighbor_addresses", return_value=set())
    @patch.object(factory, "api_get", return_value=[])
    def test_allocations_include_vm_yaml(self, _api, _neighbors):
        self.write_vm()
        names, addresses = factory.discovered_allocations()
        self.assertIn(self.vm, names)
        self.assertIn("10.0.203.40", addresses)

    @patch.object(factory, "find_public_key", return_value=(Path("key.pub"), "ssh-ed25519 test"))
    def test_register_writes_one_definition_without_guest_overrides(self, _key):
        factory.register("test", self.vm, "10.0.203.40")

        config = vm_config.load_vm(self.vm)
        self.assertEqual(list(vm_config.vm_dir(self.vm).iterdir()), [vm_config.vm_file(self.vm)])
        self.assertEqual(config["guest"], {})
        self.assertIsNone(config["core_profile"])
        self.assertEqual(config["installation"]["provisioning_phase"], "install")

    def test_list_discovers_vm_definitions_and_base_markers(self):
        self.write_vm()
        vm_config.vm_dir("missing_IP50").mkdir()
        vm_config.atomic_write(vm_config.build_dir(self.vm) / "base-configured.json", "{}")
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            factory.cmd_list(argparse.Namespace())
        self.assertEqual(stdout.getvalue().split(), [self.vm, "10.0.203.40", "base-ready", "unassigned"])

    def test_remove_deployment_refuses_existing_vm(self):
        path = self.write_vm()
        with patch.object(factory, "api_get", return_value=[{"name": self.vm}]):
            with self.assertRaisesRegex(factory.FactoryError, "VM still exists"):
                factory.cmd_remove(argparse.Namespace(vm=self.vm))
        self.assertTrue(path.is_file())

    def test_remove_deployment_refuses_existing_zvol(self):
        path = self.write_vm()
        with patch.object(factory, "api_get", side_effect=[[], [{"id": "WD1TB/test-ip40-disk0"}]]):
            with self.assertRaisesRegex(factory.FactoryError, "Zvol still exists"):
                factory.cmd_remove(argparse.Namespace(vm=self.vm))
        self.assertTrue(path.is_file())

    def test_remove_deployment_clears_its_config_state_and_working_files(self):
        self.write_vm()
        build_dir = vm_config.build_dir(self.vm)
        state_path = vm_config.state_file(self.vm)
        vm_config.atomic_write(build_dir / "inventory.yml", "all:\n")
        vm_config.atomic_write(state_path, "{}\n")
        secrets_dir = self.root / ".secrets"
        for suffix in ("console_password", "login_password", "login_password_hash"):
            vm_config.atomic_write(secrets_dir / f"{self.vm}.{suffix}", "secret\n")

        with patch.object(factory, "api_get", side_effect=[[], []]):
            factory.cmd_remove(argparse.Namespace(vm=self.vm))

        self.assertFalse(vm_config.vm_dir(self.vm).exists())
        self.assertFalse(build_dir.exists())
        self.assertFalse(state_path.parent.exists())
        self.assertFalse(any(secrets_dir.iterdir()))

    def test_remove_deployment_allows_missing_build_and_state_directories(self):
        path = self.write_vm()
        with patch.object(factory, "api_get", side_effect=[[], []]):
            factory.cmd_remove(argparse.Namespace(vm=self.vm))
        self.assertFalse(path.parent.exists())

    def test_remove_unknown_deployment_leaves_other_vms_untouched(self):
        path = self.write_vm()
        with self.assertRaisesRegex(vm_config.ConfigError, "Unknown deployment"):
            factory.cmd_remove(argparse.Namespace(vm="missing_IP60"))
        self.assertTrue(path.is_file())

    def test_env_file_does_not_override_environment(self):
        path = self.root / "env"
        path.write_text("TRUENAS_API_KEY=file-value\n")
        with patch.dict(factory.os.environ, {"TRUENAS_API_KEY": "session-value"}, clear=False):
            factory.load_env_file(path)
            self.assertEqual(factory.os.environ["TRUENAS_API_KEY"], "session-value")

    @patch.object(factory, "api_get")
    def test_preflight_blocks_existing_vm_without_state(self, api_get):
        self.write_vm()
        api_get.side_effect = [{"version": "24.04.2.5"}, [{"name": self.vm}]]
        with self.assertRaisesRegex(factory.FactoryError, "this deployment has no state"):
            factory.cmd_preflight(argparse.Namespace(vm=self.vm))


if __name__ == "__main__":
    unittest.main()
