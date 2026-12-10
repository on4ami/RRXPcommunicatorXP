import base64
import os
import socket
import struct
import unittest

import rrxp_ws


class FakeClock(object):
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def online_state(clock=None):
    state = rrxp_ws.RigState(clock or FakeClock())
    state.update_from_rig(True, 7100000, 14025000, "USB")
    return state


class RigctlTests(unittest.TestCase):
    def setUp(self):
        self.state = online_state()
        self.rig = rrxp_ws.Rigctl(self.state)

    def test_extended_reads_match_cat_worker(self):
        self.assertEqual(self.rig.execute(";f"),
                         "get_freq:;Frequency: 7100000;RPRT 0\n")
        self.assertEqual(self.rig.execute(";f VFOB"),
                         "get_freq: VFOB;Frequency: 14025000;RPRT 0\n")
        self.assertEqual(self.rig.execute(";m"),
                         "get_mode:;Mode: USB;Passband: 2400;RPRT 0\n")

    def test_plain_reads(self):
        self.assertEqual(self.rig.execute("f"), "7100000\n")
        self.assertEqual(self.rig.execute("\\get_freq"), "7100000\n")
        self.assertEqual(self.rig.execute("m"), "USB\n2400\n")

    def test_writes_are_queued_for_the_tk_thread(self):
        self.assertEqual(self.rig.execute(";F 7050000"),
                         "set_freq: 7050000;RPRT 0\n")
        self.assertEqual(self.rig.execute(";F VFOB 14070000"),
                         "set_freq: VFOB 14070000;RPRT 0\n")
        self.assertEqual(self.rig.execute(";M CWR 0"),
                         "set_mode: CWR 0;RPRT 0\n")
        self.assertEqual(self.state.take_requests(), [
            ("freq", "A", 7050000), ("freq", "B", 14070000), ("mode", "CW-R")])
        self.assertEqual(self.state.take_requests(), [])

    def test_only_newest_write_per_target_is_applied(self):
        self.rig.execute(";F 7000000")
        self.rig.execute(";F 7001000")
        self.rig.execute(";F 7002000")
        self.assertEqual(self.state.take_requests(), [("freq", "A", 7002000)])

    def test_written_value_is_reported_until_rig_catches_up(self):
        clock = FakeClock()
        state = online_state(clock)
        rig = rrxp_ws.Rigctl(state)
        rig.execute(";F 3650000")
        state.update_from_rig(True, 7100000, 14025000, "USB")  # stale read
        self.assertEqual(rig.execute("f"), "3650000\n")
        clock.now += rrxp_ws.WRITE_HOLD + 0.1
        state.update_from_rig(True, 3650000, 14025000, "USB")
        self.assertEqual(rig.execute("f"), "3650000\n")

    def test_mode_mapping(self):
        for hamlib, app in (("PKTUSB", "DATA-U"), ("PKTLSB", "DATA-L"),
                            ("RTTY", "DATA-L"), ("RTTYR", "DATA-U"),
                            ("LSB", "LSB"), ("AM", "AM")):
            self.rig.execute("M {} 0".format(hamlib))
            self.assertEqual(self.state.take_requests(), [("mode", app)])
        state = online_state()
        state.update_from_rig(True, mode="CW-R")
        self.assertEqual(rrxp_ws.Rigctl(state).execute("m"), "CWR\n500\n")

    def test_invalid_and_unsupported(self):
        self.assertEqual(self.rig.execute(";M XYZ 0"), "set_mode: XYZ 0;RPRT -1\n")
        self.assertEqual(self.rig.execute("F abc"), "RPRT -1\n")
        self.assertEqual(self.rig.execute("T 1"), "RPRT -11\n")
        self.assertEqual(self.state.take_requests(), [])

    def test_offline_rig_reports_no_frequency(self):
        self.state.set_offline()
        self.assertEqual(self.rig.execute(";f"), "get_freq:;RPRT -11\n")
        self.assertEqual(self.rig.execute(";F 7000000"), "set_freq: 7000000;RPRT -11\n")
        self.assertEqual(self.state.take_requests(), [])

    def test_block_and_quit(self):
        out, quit_ = self.rig.execute_block("f\nm\nq\nf\n")
        self.assertEqual(out, "7100000\nUSB\n2400\n")
        self.assertTrue(quit_)


class OriginTests(unittest.TestCase):
    def test_default_origins(self):
        allowed = rrxp_ws.parse_origins(rrxp_ws.DEFAULT_ALLOWED_ORIGINS)
        self.assertTrue(rrxp_ws.origin_allowed("https://k9ay.rrxp.be", allowed))
        self.assertTrue(rrxp_ws.origin_allowed("https://beverages.rrxp.be", allowed))
        self.assertTrue(rrxp_ws.origin_allowed("https://bev.rrxp.be/", allowed))
        self.assertFalse(rrxp_ws.origin_allowed("http://k9ay.rrxp.be", allowed))
        self.assertFalse(rrxp_ws.origin_allowed("https://evil.example", allowed))
        self.assertFalse(rrxp_ws.origin_allowed("https://rrxp.be.evil.example", allowed))
        self.assertFalse(rrxp_ws.origin_allowed("", allowed))

    def test_explicit_port(self):
        allowed = rrxp_ws.parse_origins("http://bev.rrxp.be:2305, https://*.rrxp.be")
        self.assertTrue(rrxp_ws.origin_allowed("http://bev.rrxp.be:2305", allowed))
        self.assertFalse(rrxp_ws.origin_allowed("https://k9ay.rrxp.be:8443", allowed))


class WsClient(object):
    """Minimal masked WebSocket client for the tests."""

    def __init__(self, port, origin="https://k9ay.rrxp.be", path="/proxy"):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = ("GET {} HTTP/1.1\r\nHost: localhost:{}\r\n"
                   "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: {}\r\nSec-WebSocket-Version: 13\r\n"
                   "Origin: {}\r\n\r\n").format(path, port, key, origin)
        self.sock.sendall(request.encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                break
            data += chunk
        self.response = data.decode("latin-1")
        self.expected_accept = rrxp_ws.websocket_accept(key)

    def send(self, text, opcode=0x1):
        payload = text.encode("utf-8") if not isinstance(text, bytes) else text
        mask = os.urandom(4)
        masked = bytes(bytearray(b ^ bytearray(mask)[i % 4]
                                 for i, b in enumerate(bytearray(payload))))
        head = struct.pack(">BB", 0x80 | opcode, 0x80 | len(payload))
        self.sock.sendall(head + mask + masked)

    def recv(self):
        head = bytearray(rrxp_ws.recv_exact(self.sock, 2))
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", rrxp_ws.recv_exact(self.sock, 2))[0]
        return head[0] & 0x0F, rrxp_ws.recv_exact(self.sock, length)

    def close(self):
        self.sock.close()


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.state = online_state()
        self.server = rrxp_ws.WsRigctlServer(self.state, "127.0.0.1", 0)
        self.assertTrue(self.server.start(), self.server.error)
        self.port = self.server.address[1]

    def tearDown(self):
        self.server.stop()

    def test_cat_worker_round_trip(self):
        client = WsClient(self.port)
        try:
            self.assertIn("101 Switching Protocols", client.response)
            self.assertIn(client.expected_accept, client.response)
            client.send(";f\n")
            self.assertEqual(client.recv(),
                             (0x1, b"get_freq:;Frequency: 7100000;RPRT 0\n"))
            client.send(";F VFOB 14074000\n")
            self.assertEqual(client.recv(),
                             (0x1, b"set_freq: VFOB 14074000;RPRT 0\n"))
            client.send(";m\n")
            self.assertEqual(client.recv(),
                             (0x1, b"get_mode:;Mode: USB;Passband: 2400;RPRT 0\n"))
            self.assertEqual(self.state.take_requests(), [("freq", "B", 14074000)])
            client.send(b"\x03\xe8", 0x8)
            self.assertEqual(client.recv()[0], 0x8)
        finally:
            client.close()

    def test_foreign_origin_is_refused(self):
        client = WsClient(self.port, origin="https://evil.example")
        try:
            self.assertIn("403", client.response.split("\r\n")[0])
        finally:
            client.close()

    def test_beverages_page_is_accepted(self):
        client = WsClient(self.port, origin="https://beverages.rrxp.be")
        try:
            self.assertIn("101 Switching Protocols", client.response)
            client.send(";m\n")
            self.assertEqual(client.recv(),
                             (0x1, b"get_mode:;Mode: USB;Passband: 2400;RPRT 0\n"))
        finally:
            client.close()

    def test_status_endpoint(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(b"GET /cat/status HTTP/1.1\r\nHost: x\r\n"
                         b"Origin: https://k9ay.rrxp.be\r\n\r\n")
            data = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        finally:
            sock.close()
        text = data.decode("latin-1")
        self.assertIn("200 OK", text)
        self.assertIn("Access-Control-Allow-Origin: https://k9ay.rrxp.be", text)
        self.assertIn('"rig_online":true', text)

    def test_port_in_use_is_reported(self):
        other = rrxp_ws.WsRigctlServer(self.state, "127.0.0.1", self.port)
        self.assertFalse(other.start())
        self.assertTrue(other.error)


if __name__ == "__main__":
    unittest.main()
