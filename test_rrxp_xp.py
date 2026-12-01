import unittest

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


if __name__ == "__main__":
    unittest.main()
