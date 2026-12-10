import os
import tempfile
import unittest

import rrxp_ws
import rrxp_xp


class FakeRig(object):
    Status = rrxp_xp.ONLINE_STATUS
    StatusStr = "Online"
    FreqA = 7100000
    FreqB = 14000000
    Freq = 7100000
    Mode = rrxp_xp.MODE_VALUES["USB"]


class OmniRigControlTests(unittest.TestCase):
    def setUp(self):
        self.control = rrxp_xp.OmniRigControl()
        self.control.rig = FakeRig()

    def test_snapshot_reads_selected_vfo_and_mode(self):
        state = self.control.snapshot("B")
        self.assertTrue(state["online"])
        self.assertEqual(state["frequency"], 14000000)
        self.assertEqual(state["mode"], "USB")

    def test_frequency_write_targets_selected_vfo(self):
        self.control.set_frequency("B", 14200000)
        self.assertEqual(self.control.rig.FreqB, 14200000)
        self.assertEqual(self.control.rig.FreqA, 7100000)

    def test_mode_write_uses_omnirig_parameter(self):
        self.control.set_mode("CW-R")
        self.assertEqual(self.control.rig.Mode, rrxp_xp.MODE_VALUES["CW-R"])

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            self.control.set_mode("INVALID")

    def test_read_both_reports_both_vfos(self):
        state = self.control.read_both()
        self.assertEqual(state, {"online": True, "freq_a": 7100000,
                                 "freq_b": 14000000, "mode": "USB"})


class FakeVar(object):
    def __init__(self):
        self.value = None

    def set(self, value):
        self.value = value


class WebSocketSyncTests(unittest.TestCase):
    def setUp(self):
        self.app = rrxp_xp.RRXPXPApp.__new__(rrxp_xp.RRXPXPApp)
        self.app.radio = rrxp_xp.OmniRigControl()
        self.app.radio.rig = FakeRig()
        self.app.rig_state = rrxp_ws.RigState()
        self.app.status_var = FakeVar()
        self.rig = rrxp_ws.Rigctl(self.app.rig_state)

    def test_rig_state_is_published(self):
        self.app.sync_websocket()
        self.assertEqual(self.rig.execute(";f VFOB"),
                         "get_freq: VFOB;Frequency: 14000000;RPRT 0\n")

    def test_page_writes_reach_omnirig(self):
        self.app.sync_websocket()
        self.rig.execute(";F 3650000")
        self.rig.execute(";M PKTUSB 0")
        self.app.sync_websocket()
        self.assertEqual(self.app.radio.rig.FreqA, 3650000)
        self.assertEqual(self.app.radio.rig.Mode, rrxp_xp.MODE_VALUES["DATA-U"])

    def test_disconnected_rig_goes_offline(self):
        self.app.sync_websocket()
        self.app.radio.rig = None
        self.app.sync_websocket()
        self.assertEqual(self.rig.execute(";f"), "get_freq:;RPRT -11\n")


class ConfigTests(unittest.TestCase):
    def test_defaults_without_ini(self):
        cfg = rrxp_xp.load_ws_config(os.path.join(tempfile.gettempdir(), "missing.ini"))
        self.assertTrue(cfg["enabled"])
        self.assertEqual((cfg["host"], cfg["port"]), ("127.0.0.1", 4531))
        self.assertIn("https://k9ay.rrxp.be", cfg["allowed_origins"])

    def test_ini_overrides(self):
        handle, path = tempfile.mkstemp(suffix=".ini")
        os.close(handle)
        try:
            with open(path, "w") as f:
                f.write("[wsrigctl]\nport = 4600\nallowed_origins = https://a.example\n")
            cfg = rrxp_xp.load_ws_config(path)
        finally:
            os.remove(path)
        self.assertEqual(cfg["port"], 4600)
        self.assertEqual(cfg["allowed_origins"], ["https://a.example"])


if __name__ == "__main__":
    unittest.main()
