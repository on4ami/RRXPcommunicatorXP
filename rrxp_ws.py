"""rigctl-over-WebSocket server for RRXPV2 web pages (Windows XP edition).

The RRXPV2 web app (for example https://k9ay.rrxp.be) runs ``cat_worker.js``
in the browser. That worker opens a WebSocket to the RRXP communicator on the
same PC, by default ``ws://localhost:4531/proxy``, and speaks the Hamlib
rigctl text protocol in its ';'-extended form:

    ;f            -> get_freq:;Frequency: 7100000;RPRT 0
    ;f VFOB       -> get_freq: VFOB;Frequency: 14000000;RPRT 0
    ;m            -> get_mode:;Mode: USB;Passband: 2400;RPRT 0
    ;F 7100000    -> set_freq: 7100000;RPRT 0
    ;F VFOB 14e6  -> set_freq: VFOB 14000000;RPRT 0
    ;M CWR 0      -> set_mode: CWR 0;RPRT 0

When nothing listens on that port the page shows "niet verbonden" /
"WS not connected". This module provides that listener for RRXP communicator
XP. It is written for Python 3.4 (no f-strings, no variable annotations) and
uses the standard library only.

Threading: OmniRig is a COM object that belongs to the Tk main thread. The
WebSocket handler threads therefore never touch COM. They read a thread-safe
``RigState`` snapshot and put write requests on a queue that the main thread
drains (see ``RigState.take_requests``).
"""

from __future__ import print_function

import base64
import hashlib
import socket
import struct
import threading
import time

try:
    import socketserver
except ImportError:  # Python 2, only for running the tests there
    import SocketServer as socketserver

try:
    from urllib.parse import urlparse
except ImportError:
    from urlparse import urlparse


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 4531
DEFAULT_ALLOWED_ORIGINS = "https://k9ay.rrxp.be https://beverages.rrxp.be https://*.rrxp.be"
CAT_WS_PATH = "/proxy"
CAT_STATUS_PATH = "/cat/status"
CAT_SUBPROTOCOL = "rrxp-cat-v1"
MAX_CLIENTS = 32
MAX_FRAME = 65536
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# A write is shown to the page at once; OmniRig may still report the old
# value for a moment, so rig reads are ignored for this long after a write.
WRITE_HOLD = 0.8
MODE_HOLD = 2.5

# App mode names (rrxp_xp.MODE_VALUES) <-> Hamlib mode names used by the page.
APP_TO_HAMLIB = {
    "USB": "USB", "LSB": "LSB", "CW": "CW", "CW-R": "CWR",
    "AM": "AM", "FM": "FM", "DATA-U": "PKTUSB", "DATA-L": "PKTLSB",
}
# OmniRig has no RTTY mode: RTTY (Hamlib = lower sideband) goes to DATA-L,
# RTTYR to DATA-U, the same way OmniRig itself treats RTTY as DIG.
HAMLIB_TO_APP = {
    "USB": "USB", "LSB": "LSB", "CW": "CW", "CWR": "CW-R", "AM": "AM",
    "SAM": "AM", "AMN": "AM", "FM": "FM", "FMN": "FM", "WFM": "FM",
    "PKTFM": "FM", "PKTUSB": "DATA-U", "PKTLSB": "DATA-L",
    "RTTY": "DATA-L", "RTTYR": "DATA-U",
}
PASSBAND = {"USB": 2400, "LSB": 2400, "CW": 500, "CWR": 500, "AM": 6000,
            "FM": 12000, "PKTUSB": 3000, "PKTLSB": 3000}

RPRT_OK = "RPRT 0\n"
RPRT_EINVAL = "RPRT -1\n"
RPRT_ENAVAIL = "RPRT -11\n"
QUIT = "\x00QUIT"

LONG_NAMES = {
    "get_freq": "f", "set_freq": "F", "get_mode": "m", "set_mode": "M",
    "get_vfo": "v", "set_vfo": "V", "get_ptt": "t", "set_ptt": "T",
    "get_split_vfo": "s", "set_split_vfo": "S",
}
EXT_HEADER = dict((short, name) for name, short in LONG_NAMES.items())
EXT_KEYS = {"f": ["Frequency"], "m": ["Mode", "Passband"], "v": ["VFO"],
            "t": ["PTT"], "s": ["Split", "TX VFO"]}
VFO_TOKENS = {"VFOA": "A", "MAIN": "A", "VFOB": "B", "SUB": "B",
              "CURRVFO": "A", "CURR": "A"}
DUMP_STATE = (
    "0\n2\n2\n"
    "150000.000000 1500000000.000000 0x1ff -1 -1 0x10000003 0x3\n"
    "0 0 0 0 0 0 0\n"
    "0 0 0 0 0 0 0\n"
    "0x1ff 1\n0x1ff 0\n0 0\n"
    "0x1e 2400\n0x2 500\n0x1 8000\n0x1 2400\n"
    "0x20 15000\n0x20 8000\n0x40 230000\n0 0\n"
    "0\n0\n0\n0\n0\n0\n0\n"
    "0x40000020\n0x20\n0\n0\n"
)


class RigState(object):
    """Rig values shared between the Tk thread and the WebSocket threads."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self.online = False
        self.freq_a = None
        self.freq_b = None
        self.mode = None
        self._hold = {"A": 0.0, "B": 0.0, "mode": 0.0}
        self._requests = []

    # ---- Tk thread ---------------------------------------------------------
    def update_from_rig(self, online, freq_a=None, freq_b=None, mode=None):
        """Store what OmniRig reports; values just written by the page win
        for a short time so the page does not see the old value bounce back."""
        now = self._clock()
        with self._lock:
            self.online = bool(online)
            if not online:
                return
            if freq_a and now >= self._hold["A"]:
                self.freq_a = int(freq_a)
            if freq_b and now >= self._hold["B"]:
                self.freq_b = int(freq_b)
            if mode and mode in APP_TO_HAMLIB and now >= self._hold["mode"]:
                self.mode = mode

    def set_offline(self):
        with self._lock:
            self.online = False
            del self._requests[:]

    def take_requests(self):
        """Return and clear the queued writes: ("freq", "A"|"B", hz) or
        ("mode", app_mode). Only the newest write per target is kept."""
        with self._lock:
            pending, self._requests = self._requests, []
        latest = {}
        order = []
        for item in pending:
            key = item[:2] if item[0] == "freq" else ("mode",)
            if key not in latest:
                order.append(key)
            latest[key] = item
        return [latest[key] for key in order]

    # ---- WebSocket threads -------------------------------------------------
    def snapshot(self):
        with self._lock:
            return {"online": self.online, "freq_a": self.freq_a,
                    "freq_b": self.freq_b, "mode": self.mode}

    def request_freq(self, vfo, hz):
        with self._lock:
            if not self.online:
                return False
            if vfo == "B":
                self.freq_b = hz
            else:
                self.freq_a = hz
            self._hold[vfo] = self._clock() + WRITE_HOLD
            self._requests.append(("freq", vfo, hz))
            return True

    def request_mode(self, mode):
        with self._lock:
            if not self.online:
                return False
            self.mode = mode
            self._hold["mode"] = self._clock() + MODE_HOLD
            self._requests.append(("mode", mode))
            return True


class Rigctl(object):
    """Executes rigctl text commands against a RigState (VFO A = active)."""

    def __init__(self, state, allow_ptt=False):
        self.state = state
        self.allow_ptt = allow_ptt

    def execute(self, line):
        line = line.strip()
        if not line:
            return ""
        ext = False
        sep = "\n"
        if line[0] in "+;|,":
            ext = True
            sep = "\n" if line[0] == "+" else line[0]
            line = line[1:].strip()
            if not line:
                return ""
        if line.startswith("\\"):
            parts = line[1:].split()
            name = parts[0] if parts else ""
            args = parts[1:]
            if name == "dump_state":
                return DUMP_STATE
            if name == "chk_vfo":
                return "CHKVFO 0\n"
            if name in ("quit", "q"):
                return QUIT
            if name == "get_powerstat":
                return "1\n"
            if name == "get_lock_mode":
                return "0\n"
            cmd = LONG_NAMES.get(name)
            if cmd is None:
                return RPRT_ENAVAIL
        else:
            parts = line.split()
            cmd, args = parts[0], parts[1:]
            if cmd in ("q", "Q"):
                return QUIT

        out = self._run(cmd, args)
        if not ext:
            return out
        header = EXT_HEADER.get(cmd, cmd) + ":" + (" " + " ".join(args) if args else "")
        fields = [header]
        if out.startswith("RPRT"):
            fields.append(out.strip())
        else:
            values = out.strip().split("\n")
            for key, value in zip(EXT_KEYS.get(cmd, []), values):
                fields.append("{}: {}".format(key, value))
            fields.append("RPRT 0")
        return sep.join(fields) + "\n"

    @staticmethod
    def _split_vfo(args):
        if args and args[0].upper() in VFO_TOKENS:
            return VFO_TOKENS[args[0].upper()], args[1:]
        return "A", args

    def _run(self, cmd, args):
        try:
            vfo = "A"
            if cmd in ("f", "F", "m", "M"):
                vfo, args = self._split_vfo(args)
            snap = self.state.snapshot()
            if cmd == "f":
                hz = snap["freq_b"] if vfo == "B" else snap["freq_a"]
                if not snap["online"] or not hz:
                    return RPRT_ENAVAIL
                return "{}\n".format(int(hz))
            if cmd == "F":
                hz = int(round(float(args[0])))
                if hz <= 0:
                    return RPRT_EINVAL
                return RPRT_OK if self.state.request_freq(vfo, hz) else RPRT_ENAVAIL
            if cmd == "m":
                if not snap["online"] or not snap["mode"]:
                    return RPRT_ENAVAIL
                mode = APP_TO_HAMLIB.get(snap["mode"], "USB")
                return "{}\n{}\n".format(mode, PASSBAND.get(mode, 2400))
            if cmd == "M":
                mode = HAMLIB_TO_APP.get(args[0].upper())
                if mode is None:
                    return RPRT_EINVAL
                return RPRT_OK if self.state.request_mode(mode) else RPRT_ENAVAIL
            if cmd == "v":
                return "VFOA\n"
            if cmd in ("V", "S"):
                return RPRT_OK
            if cmd == "t":
                return "0\n"
            if cmd == "T":
                # This edition never transmits.
                if args and args[0] != "0":
                    return RPRT_ENAVAIL
                return RPRT_OK
            if cmd == "s":
                return "0\nVFOA\n"
        except (IndexError, ValueError):
            return RPRT_EINVAL
        return RPRT_ENAVAIL

    def execute_block(self, text):
        out = []
        for line in text.replace("\r", "\n").split("\n"):
            result = self.execute(line)
            if result == QUIT:
                return "".join(out), True
            out.append(result)
        return "".join(out), False


def parse_origins(text):
    return [item.strip().rstrip("/").lower()
            for item in (text or "").replace(",", " ").split() if item.strip()]


def origin_allowed(origin, patterns):
    """Exact origin match, or a wildcard pattern such as https://*.rrxp.be
    (scheme and port must match; the bare domain matches too)."""
    origin = (origin or "").strip().rstrip("/").lower()
    if not origin:
        return False
    parsed = urlparse(origin)
    try:
        origin_port = parsed.port
    except ValueError:
        return False
    for pattern in patterns:
        pattern = (pattern or "").strip().rstrip("/").lower()
        if not pattern:
            continue
        if "*." not in pattern:
            if origin == pattern:
                return True
            continue
        scheme, _, rest = pattern.partition("://")
        if not rest.startswith("*."):
            continue
        domain, _, port = rest[2:].partition(":")
        host = parsed.hostname or ""
        wanted_port = int(port) if port.isdigit() else None
        if (parsed.scheme == scheme and origin_port == wanted_port
                and (host == domain or host.endswith("." + domain))):
            return True
    return False


def websocket_accept(key):
    digest = hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def recv_exact(sock, count):
    buf = b""
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise EOFError("closed")
        buf += chunk
    return buf


def read_frame(sock):
    """Read one client frame; returns (fin, opcode, payload)."""
    head = bytearray(recv_exact(sock, 2))
    fin, opcode = bool(head[0] & 0x80), head[0] & 0x0F
    masked, length = head[1] & 0x80, head[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", recv_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", recv_exact(sock, 8))[0]
    if length > MAX_FRAME:
        raise ValueError("frame too large")
    if not masked:
        raise ValueError("unmasked client frame")
    mask = bytearray(recv_exact(sock, 4))
    data = bytearray(recv_exact(sock, length))
    for i in range(length):
        data[i] ^= mask[i % 4]
    return fin, opcode, bytes(data)


def encode_frame(payload, opcode=0x1):
    size = len(payload)
    if size < 126:
        head = struct.pack(">BB", 0x80 | opcode, size)
    elif size < 65536:
        head = struct.pack(">BBH", 0x80 | opcode, 126, size)
    else:
        head = struct.pack(">BBQ", 0x80 | opcode, 127, size)
    return head + payload


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False   # Windows: reuse would allow a second listener
    request_queue_size = 64

    def __init__(self, address, handler, owner):
        self.owner = owner
        socketserver.TCPServer.__init__(self, address, handler)


class _Handler(socketserver.BaseRequestHandler):

    def _reply(self, status, headers=None, body=b""):
        lines = ["HTTP/1.1 " + status]
        values = dict(headers or {})
        values.setdefault("Content-Length", str(len(body)))
        for key, value in values.items():
            lines.append("{}: {}".format(key, value))
        self.request.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)

    def _read_request(self):
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.request.recv(4096)
            if not chunk:
                return None
            data += chunk
            if len(data) > 16384:
                return None
        head = data.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        lines = head.split("\r\n")
        first = lines[0].split()
        if len(first) < 2:
            return None
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        return first[0].upper(), first[1], headers

    def handle(self):
        owner = self.server.owner
        self.request.settimeout(None)
        slot_taken = False
        try:
            request = self._read_request()
            if request is None:
                return
            method, raw_path, headers = request
            path = urlparse(raw_path).path
            origin = headers.get("origin", "")
            if path == CAT_STATUS_PATH:
                self._serve_status(method, origin)
                return
            if path != CAT_WS_PATH:
                self._reply("404 Not Found", {"Content-Type": "text/plain"},
                            b"Use /proxy for the CAT WebSocket\n")
                return
            key = headers.get("sec-websocket-key")
            if (method != "GET" or not key
                    or "websocket" not in headers.get("upgrade", "").lower()):
                self._reply("400 Bad Request")
                return
            if owner.allowed_origins and not origin_allowed(origin, owner.allowed_origins):
                owner.log("WebSocket geweigerd: origin {} niet toegestaan".format(
                    origin or "(geen)"))
                self._reply("403 Forbidden", {"Content-Type": "text/plain"},
                            b"Origin not allowed\n")
                return
            if not owner.claim_client():
                self._reply("503 Service Unavailable", {"Retry-After": "2"})
                return
            slot_taken = True
            response = ("HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                        "Sec-WebSocket-Accept: {}\r\n").format(websocket_accept(key))
            offered = [p.strip() for p in
                       headers.get("sec-websocket-protocol", "").split(",")]
            if CAT_SUBPROTOCOL in offered:
                response += "Sec-WebSocket-Protocol: {}\r\n".format(CAT_SUBPROTOCOL)
            self.request.sendall((response + "\r\n").encode("ascii"))
            owner.log("WebSocket verbonden: {}".format(origin or "-"))
            self._serve_ws(Rigctl(owner.state))
        except (EOFError, socket.error, ValueError):
            pass
        finally:
            if slot_taken:
                owner.release_client()
                owner.log("WebSocket gesloten: {}".format(
                    self.client_address[0] if self.client_address else "-"))

    def _serve_ws(self, rig):
        partial = b""
        while True:
            fin, opcode, data = read_frame(self.request)
            if opcode == 0x8:
                self.request.sendall(encode_frame(data[:2], 0x8))
                return
            if opcode == 0x9:
                self.request.sendall(encode_frame(data, 0xA))
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x2:
                self.request.sendall(encode_frame(struct.pack(">H", 1003), 0x8))
                return
            if opcode in (0x0, 0x1):
                partial += data
                if len(partial) > MAX_FRAME:
                    raise ValueError("message too large")
                if not fin:
                    continue
                text, partial = partial.decode("utf-8", "ignore"), b""
                response, quit_ = rig.execute_block(text)
                if response:
                    self.request.sendall(encode_frame(response.encode("utf-8")))
                if quit_:
                    self.request.sendall(encode_frame(struct.pack(">H", 1000), 0x8))
                    return

    def _serve_status(self, method, origin):
        owner = self.server.owner
        clean = origin.rstrip("/")
        headers = {"Access-Control-Allow-Methods": "GET, OPTIONS",
                   "Access-Control-Allow-Headers": "Cache-Control",
                   "Access-Control-Allow-Private-Network": "true",
                   "Vary": "Origin"}
        if clean and owner.allowed_origins and not origin_allowed(clean, owner.allowed_origins):
            self._reply("403 Forbidden", {"Content-Type": "text/plain"},
                        b"Origin not allowed\n")
            return
        if clean:
            headers["Access-Control-Allow-Origin"] = clean
        if method == "OPTIONS":
            self._reply("204 No Content", headers)
            return
        snap = owner.state.snapshot()
        body = ('{{"service":"rrxp-cat-websocket","edition":"xp",'
                '"path":"{}","subprotocol":"{}","connected_clients":{},'
                '"max_clients":{},"rig_online":{}}}\n').format(
                    CAT_WS_PATH, CAT_SUBPROTOCOL, owner.clients, MAX_CLIENTS,
                    "true" if snap["online"] else "false").encode("ascii")
        headers["Content-Type"] = "application/json"
        headers["Cache-Control"] = "no-store"
        self._reply("200 OK", headers, body)


class WsRigctlServer(object):
    """Owns the listening socket and its thread. ``start`` returns False and
    sets ``error`` when the port cannot be opened (for example when the full
    RRXP communicator already runs)."""

    def __init__(self, state, host=DEFAULT_HOST, port=DEFAULT_PORT,
                 allowed_origins=None, logger=None):
        self.state = state
        self.host = host
        self.port = int(port)
        if allowed_origins is None:
            allowed_origins = parse_origins(DEFAULT_ALLOWED_ORIGINS)
        self.allowed_origins = list(allowed_origins)
        self.error = None
        self.clients = 0
        self._logger = logger
        self._lock = threading.Lock()
        self._server = None
        self._thread = None

    @property
    def running(self):
        return self._server is not None

    @property
    def address(self):
        if self._server is None:
            return (self.host, self.port)
        return self._server.server_address[:2]

    def log(self, text):
        if self._logger is not None:
            try:
                self._logger(text)
            except Exception:
                pass

    def claim_client(self):
        with self._lock:
            if self.clients >= MAX_CLIENTS:
                return False
            self.clients += 1
            return True

    def release_client(self):
        with self._lock:
            self.clients = max(0, self.clients - 1)

    def start(self):
        if self._server is not None:
            return True
        try:
            self._server = _Server((self.host, self.port), _Handler, self)
        except (socket.error, OverflowError) as exc:
            self._server = None
            self.error = str(exc)
            return False
        self.error = None
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name="rrxp-ws", kwargs={"poll_interval": 0.5})
        self._thread.daemon = True
        self._thread.start()
        return True

    def stop(self):
        server, self._server = self._server, None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if self._thread is not None:
            self._thread.join(2.0)
            self._thread = None
