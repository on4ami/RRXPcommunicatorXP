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


class OmniRigConfigTests(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".ini")
        os.close(handle)
        os.remove(self.path)

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)

    def write(self, text):
        with open(self.path, "w") as f:
            f.write(text)

    def read(self):
        with open(self.path) as f:
            return f.read()

    def test_defaults(self):
        self.assertEqual(rrxp_xp.load_omnirig_config(self.path),
                         {"rig": "1", "vfo": "A", "auto_connect": True})

    def test_values_and_invalid_values(self):
        self.write("[omnirig]\nrig = 2\nvfo = b\nauto_connect = no\n")
        self.assertEqual(rrxp_xp.load_omnirig_config(self.path),
                         {"rig": "2", "vfo": "B", "auto_connect": False})
        self.write("[omnirig]\nrig = 7\nvfo = C\n")
        cfg = rrxp_xp.load_omnirig_config(self.path)
        self.assertEqual((cfg["rig"], cfg["vfo"]), ("1", "A"))

    def test_save_replaces_value_and_keeps_comments(self):
        self.write("; top comment\n[wsrigctl]\nport = 4531\n\n"
                   "[omnirig]\n; which rig\nrig = 1\nvfo = A\n")
        rrxp_xp.save_setting(self.path, "omnirig", "rig", "2")
        self.assertEqual(self.read(), "; top comment\n[wsrigctl]\nport = 4531\n\n"
                         "[omnirig]\n; which rig\nrig = 2\nvfo = A\n")

    def test_save_adds_key_inside_section(self):
        self.write("[omnirig]\nrig = 1\n\n[wsrigctl]\nport = 4531\n")
        rrxp_xp.save_setting(self.path, "omnirig", "vfo", "B")
        self.assertEqual(self.read(), "[omnirig]\nrig = 1\nvfo = B\n\n"
                         "[wsrigctl]\nport = 4531\n")
        self.assertEqual(rrxp_xp.load_ws_config(self.path)["port"], 4531)

    def test_save_adds_section_and_creates_file(self):
        rrxp_xp.save_setting(self.path, "omnirig", "vfo", "B")
        self.assertEqual(self.read(), "[omnirig]\nvfo = B\n")
        self.write("[wsrigctl]\nport = 4600\n")
        rrxp_xp.save_setting(self.path, "omnirig", "rig", "2")
        self.assertEqual(self.read(), "[wsrigctl]\nport = 4600\n\n[omnirig]\nrig = 2\n")

    def test_commented_key_is_not_replaced(self):
        self.write("[omnirig]\n; rig = 1 is the default\n")
        rrxp_xp.save_setting(self.path, "omnirig", "rig", "2")
        self.assertEqual(self.read(), "[omnirig]\n; rig = 1 is the default\nrig = 2\n")


if __name__ == "__main__":
    unittest.main()
