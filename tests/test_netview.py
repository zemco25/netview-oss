import json
import tempfile
import unittest
from pathlib import Path
from netview import parse_resources, parse_interfaces, calculate_rates, load_config, Monitor

class TestNetView(unittest.TestCase):
    def test_resources(self):
        raw = "cpu-load: 12%\nfree-memory: 32.0MiB\ntotal-memory: 64.0MiB\nboard-name: DemoBoard\nversion: 7.0\n"
        self.assertEqual(parse_resources(raw)["ram"], 50.0)
        self.assertEqual(parse_resources(raw)["cpu"], 12)
    def test_interfaces(self):
        raw = '0 name="ether1" rx-byte=1 000 tx-byte=2 000\n1 name="ether2" rx-byte=10 tx-byte=12\n'
        self.assertEqual(parse_interfaces(raw)["ether1"]["rx-byte"], 1000)
        self.assertEqual(parse_interfaces(raw)["ether2"]["tx-byte"], 12)
    def test_rates(self):
        self.assertEqual(calculate_rates({"rx-byte":0,"tx-byte":0},{"rx-byte":1000000,"tx-byte":500000},1),[8.0,4.0])
        self.assertEqual(calculate_rates({"rx-byte":100}, {"rx-byte":50}, 1), [None,None])
        self.assertEqual(calculate_rates(None,{},1),[None,None])
    def test_config(self):
        interval, routers = load_config(Path(__file__).resolve().parents[1] / "config.example.json")
        self.assertEqual(interval,30)
        self.assertEqual(routers[0]["host"],"router.example.invalid")
    def test_demo(self):
        monitor = Monitor([{"name":"Test","phase":0}],3,True)
        monitor.poll(monitor.routers[0])
        state=monitor.state()
        self.assertTrue(state["demo"])
        self.assertEqual(len(state["routers"][0]["history"]),1)
        self.assertIn("cpu",state["routers"][0]["sample"])

if __name__ == "__main__":
    unittest.main()
