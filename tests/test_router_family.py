"""A second router family uses the same entry points as UniFi: config,
connection test and sync, with no family-specific code in shared parts.
Everything runs against a temporary config and data folder, never the
real config.json or data/."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from netdash import adapters, collector, config, probe, store
from netdash.adapters.base import CAP_DEVICES, Device, RouterAdapter

NOW = 1_800_000_000_000
SECRET = "MARKER-SECRET-7f3c"


class DevicesOnlyAdapter(RouterAdapter):
    """A test-only family: a password instead of an API key, devices only."""
    name = "devicesonly"
    label = "Devices-only test router"
    capabilities = frozenset({CAP_DEVICES})

    def __init__(self, router_config):
        super().__init__(router_config)
        if not router_config.get("password"):
            raise SystemExit("No password yet.")
        self.unsupported_calls = []

    def probe(self):
        return {"reachable": True, "verdict": {"devices": True},
                "checks": [{"purpose": "Client list", "ok": True, "count": 2}]}

    def get_devices(self):
        return [Device(mac="aa:01", name="TV"), Device(mac="aa:02", name="Phone")]

    def get_flows(self, since_ms, until_ms):
        self.unsupported_calls.append("flows")
        return []

    def get_app_usage(self, since_ms, until_ms):
        self.unsupported_calls.append("app_usage")
        return []


class FamilyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.config_path = self.dir / "config.json"
        for patch in (mock.patch.object(config, "CONFIG_PATH", self.config_path),
                      mock.patch.object(probe, "DATA_DIR", self.dir / "data"),
                      mock.patch.dict(adapters.ADAPTERS, {
                          "devicesonly": "tests.test_router_family:DevicesOnlyAdapter"})):
            patch.start()
            self.addCleanup(patch.stop)

    def write_config(self, content):
        self.config_path.write_text(json.dumps(content), encoding="utf-8")

    def use_devices_only(self):
        self.write_config({"router": {"adapter": "devicesonly", "host": "192.0.2.1",
                                      "password": SECRET}})


class DevicesOnlyFamilyTest(FamilyTest):
    def test_a_config_without_an_api_key_loads(self):
        self.use_devices_only()
        adapter = adapters.load_adapter(config.load_config()["router"])
        self.assertIsInstance(adapter, DevicesOnlyAdapter)

    def test_the_connection_test_shows_only_what_the_family_tested(self):
        self.use_devices_only()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(probe.main(), 0)
        printed = out.getvalue()
        self.assertIn("Client list", printed)
        self.assertRegex(printed, r"Device list\s+available")
        self.assertNotIn("Blocked traffic", printed)
        self.assertNotIn("API key", printed)
        saved = (self.dir / "data" / "probe_result.json").read_text(encoding="utf-8")
        self.assertNotIn(SECRET, printed)
        self.assertNotIn(SECRET, saved)

    def test_a_sync_stores_devices_and_reads_nothing_else(self):
        self.use_devices_only()
        adapter = adapters.load_adapter(config.load_config()["router"])
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        report = collector.sync(adapter, db, NOW)
        self.assertEqual(set(report), {"devices", "flags"})
        self.assertTrue(report["devices"]["ok"])
        self.assertEqual(store.counts(db)["devices"], 2)
        self.assertEqual(adapter.unsupported_calls, [])


class SharedConfigTest(FamilyTest):
    def test_a_unifi_config_without_a_usable_key_stops_with_the_setup_message(self):
        for router in ({"adapter": "unifi", "host": "https://router.test"},
                       {"adapter": "unifi", "host": "https://router.test", "api_key": ""},
                       {"adapter": "unifi", "host": "https://router.test",
                        "api_key": "PASTE_YOUR_API_KEY_HERE"}):
            with self.subTest(router=router):
                self.write_config({"router": router})
                with self.assertRaises(SystemExit) as caught:
                    adapters.load_adapter(config.load_config()["router"])
                self.assertIn("No API key yet", str(caught.exception))

    def test_a_config_without_a_router_section_stops(self):
        self.write_config({"something": "else"})
        with self.assertRaises(SystemExit) as caught:
            config.load_config()
        self.assertIn('"router"', str(caught.exception))


if __name__ == "__main__":
    unittest.main()
