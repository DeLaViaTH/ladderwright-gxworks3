"""Minimal MELSEC SLMP (MC protocol, binary) client.

Used for PLC remote control (RUN / STOP / PAUSE / RESET) and simple word
device access over an SLMP TCP port:

* GX Simulator3 exposes SLMP on 127.0.0.1:5511 for **iQ-R / iQ-L only**.
  An FX5U (iQ-F) simulation is a different process (FSimRun3/FSim3Dlg) and
  answers nothing useful on 5511 — for the FX5U simulator use the GX
  Simulator3 window buttons (``gxw3ctl.simui`` / ``Project.plc_run`` etc.);
* a real FX5U / iQ-R exposes SLMP on its Ethernet port (configure the port
  with GX Works3 Parameter > Module Parameter > Ethernet Port > SLMP).

Both 3E (QnA-compatible) and 4E frames are implemented.  ``frame="auto"``
tries 3E first and falls back to 4E when the first exchange fails.
"""
import re
import socket
import struct
import time

DEVICE_CODES = {
    "SM": 0x91, "SD": 0xA9, "X": 0x9C, "Y": 0x9D, "M": 0x90, "L": 0x92,
    "F": 0x93, "V": 0x94, "B": 0xA0, "D": 0xA8, "W": 0xB4, "R": 0xAF,
    "ZR": 0xB0, "SB": 0xA1, "SW": 0xB5, "DX": 0xA2, "DY": 0xA3,
}
_HEX_DEVICES = {"X", "Y", "B", "W", "ZR", "SB", "SW"}

_DEVICE_RE = re.compile(r"^\s*([A-Za-z]+)\s*([0-9A-Fa-fxX]+)\s*$")


def parse_device(device):
    """Return (device_code, device_number) for the SLMP request."""
    m = _DEVICE_RE.match(device or "")
    if not m:
        raise ValueError("bad device: %r" % (device,))
    prefix = m.group(1).upper()
    code = DEVICE_CODES.get(prefix)
    if code is None:
        raise ValueError("unsupported device family for SLMP: %s" % prefix)
    text = m.group(2)
    base = 16 if prefix in _HEX_DEVICES else 10
    if text.lower().startswith("0x"):
        number = int(text, 16)
    else:
        number = int(text, base)
    return code, number


class SlmpError(RuntimeError):
    """SLMP returned a non-zero end code or the transport failed."""

    def __init__(self, message, end_code=None, frame=None):
        self.end_code = end_code
        self.frame = frame
        if end_code is not None:
            message = "%s (end code 0x%04x)" % (message, end_code)
        super().__init__(message)


class Slmp:
    """One TCP connection to an SLMP endpoint."""

    def __init__(self, host="127.0.0.1", port=5511, frame="auto", timeout=3.0,
                 network=0, pc=0xFF, io=0x03FF, station=0, timer=4):
        self.host = host
        self.port = int(port)
        self.frame = (frame or "auto").lower()
        self.timeout = float(timeout)
        self.network = network
        self.pc = pc
        self.io = io
        self.station = station
        self.timer = timer
        self._sock = None
        self._active_frame = None

    # -- connection -----------------------------------------------------
    def connect(self):
        self.close()
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self._sock.settimeout(self.timeout)
        self._active_frame = None
        return self

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._active_frame = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    # -- framing --------------------------------------------------------
    def _build(self, frame, command, subcommand, data):
        body = struct.pack("<HH", command, subcommand) + data
        length = 2 + len(body)          # timer + command..data
        if frame == "3e":
            header = bytes([0x50, 0x00, self.network, self.pc]) + struct.pack("<H", self.io) + bytes([self.station])
            return header + struct.pack("<H", length) + struct.pack("<H", self.timer) + body
        if frame == "4e":
            header = (bytes([0x54, 0x00]) + struct.pack("<H", 0) + struct.pack("<H", 0)
                      + bytes([self.network, self.pc]) + struct.pack("<H", self.io) + bytes([self.station]))
            return header + struct.pack("<H", length) + struct.pack("<H", self.timer) + body
        raise ValueError("unknown frame: " + str(frame))

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise SlmpError("connection closed by peer", frame=self._active_frame)
            buf += chunk
        return buf

    def _exchange(self, frame, command, subcommand, data):
        self._sock.sendall(self._build(frame, command, subcommand, data))
        hdr_len = 9 if frame == "3e" else 13
        head = self._recv_exact(hdr_len)
        body_len = struct.unpack("<H", head[hdr_len - 2:hdr_len])[0]
        body = self._recv_exact(body_len) if body_len else b""
        if len(body) < 2:
            raise SlmpError("short SLMP response", frame=frame)
        end_code = struct.unpack("<H", body[:2])[0]
        if end_code != 0:
            raise SlmpError("SLMP command 0x%04x/0x%04x failed" % (command, subcommand),
                            end_code=end_code, frame=frame)
        return body[2:]

    def request(self, command, subcommand, data=b""):
        """Send one MC command and return the response data (without end code)."""
        if self._sock is None:
            self.connect()
        frames = [self.frame] if self.frame in ("3e", "4e") else ["3e", "4e"]
        last = None
        for frame in frames:
            try:
                self._active_frame = frame
                result = self._exchange(frame, command, subcommand, data)
                self.frame = frame
                return result
            except (OSError, SlmpError) as exc:
                last = exc
                self.close()
                if self.frame != "auto":
                    raise
                try:
                    self.connect()
                except OSError:
                    pass
        raise last

    # -- remote control -------------------------------------------------
    def remote_run(self, clear_mode=0, force_exec=False):
        """Remote RUN. clear_mode: 0 none, 1 clear except latch, 2 clear all."""
        if clear_mode not in (0, 1, 2):
            raise ValueError("clear_mode must be 0, 1 or 2")
        mode = 0x0003 if force_exec else 0x0001
        self.request(0x1001, 0x0000, struct.pack("<HBB", mode, clear_mode, 0))

    def remote_stop(self):
        self.request(0x1002, 0x0000, struct.pack("<H", 1))

    def remote_pause(self, force_exec=False):
        self.request(0x1003, 0x0000, struct.pack("<H", 0x0003 if force_exec else 0x0001))

    def remote_reset(self):
        """Remote RESET. The PLC usually drops the connection; that is fine."""
        if self._sock is None:
            self.connect()
        frame = self.frame if self.frame in ("3e", "4e") else "3e"
        try:
            self._sock.sendall(self._build(frame, 0x1006, 0x0000, struct.pack("<H", 1)))
            old = self.timeout
            self._sock.settimeout(min(1.5, old))
            try:
                hdr_len = 9 if frame == "3e" else 13
                head = self._recv_exact(hdr_len)
                blen = struct.unpack("<H", head[hdr_len - 2:hdr_len])[0]
                if blen >= 2:
                    body = self._recv_exact(blen)
                    end_code = struct.unpack("<H", body[:2])[0]
                    if end_code != 0:
                        raise SlmpError("remote RESET failed", end_code=end_code, frame=frame)
            except (OSError, SlmpError):
                pass  # the PLC may reset and drop the socket before answering
        except OSError:
            pass
        finally:
            time.sleep(0.2)
            self.close()

    def set_plc_remote_status(self, command, subcommand=0, data=b""):
        """Raw remote-control command (e.g. 0x1001 RUN / 0x1002 STOP)."""
        return self.request(command, subcommand, data)

    # -- word devices ---------------------------------------------------
    # QnA-compatible 3E/4E binary device specification: number (3 bytes LE)
    # followed by the device code (1 byte) — verified against GX Simulator3.
    @staticmethod
    def _device_spec(code, number):
        return number.to_bytes(3, "little") + bytes([code])

    def read_words(self, device, count=1):
        code, number = parse_device(device)
        data = self._device_spec(code, number) + struct.pack("<H", int(count))
        res = self.request(0x0401, 0x0000, data)
        need = 2 * int(count)
        if len(res) < need:
            raise SlmpError("short word read response: %d < %d" % (len(res), need))
        return list(struct.unpack("<%dH" % int(count), res[:need]))

    def write_words(self, device, values):
        values = list(values)
        code, number = parse_device(device)
        data = self._device_spec(code, number) + struct.pack("<H", len(values))
        data += b"".join(struct.pack("<H", int(v) & 0xFFFF) for v in values)
        self.request(0x1401, 0x0000, data)

    def read_dword(self, device):
        words = self.read_words(device, 2)
        return words[0] | (words[1] << 16)
