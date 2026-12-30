"""bridge.py: Python side of esp32/pio_bridge. Sends text commands over the ESP32's USB serial port.

Usage:
    from bridge import Bridge
    b = Bridge("COM5")
    b.load(0, [0xE001, 0x80A0])
    print(b.status())
"""

import random
import sys
import time


class BridgeError(RuntimeError):
    pass


def crc16(text):
    c = 0xFFFF
    for b in text.encode():
        c ^= b << 8
        for _ in range(8):
            c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
    return c


class Bridge:
    def __init__(self, port, baud=115200, verbose=False):
        import serial  # pyserial
        try:
            self.ser = serial.Serial(port, baud, timeout=0.1)
        except serial.SerialException as e:
            if "denied" in str(e).lower() or "PermissionError" in str(e):
                raise SystemExit(f"{port} is in use by another program. Close the Arduino IDE Serial Monitor "
                                 f"(or the whole Arduino IDE) and any other terminal on {port}, then try again.")
            if "FileNotFoundError" in str(e) or "cannot find" in str(e).lower():
                raise SystemExit(f"{port} does not exist. Check the ESP32's port in Device Manager > Ports.")
            raise
        self.verbose = verbose
        self._buf = b""
        self.number = random.randrange(1, 0xFFFF)          # never the last number of the session before
        time.sleep(0.3)                       # opening the port can reset the ESP32
        self.ser.reset_input_buffer()
        self._wait_ready()

    def _wait_ready(self, seconds=4.0):
        end = time.time() + seconds
        while time.time() < end:
            try:
                hello = self.cmd("ping", timeout=0.5)
                if hello:
                    self.safe = "pio_bridge 2" in hello
                    return
            except (BridgeError, TimeoutError):
                time.sleep(0.2)
                self.ser.reset_input_buffer()
                self._buf = b""
        raise TimeoutError("the ESP32 does not answer: is pio_bridge uploaded, and is this its COM port?")

    def close(self):
        self.ser.close()

    safe = False                  # the ESP32 sketch knows numbered commands ("pio_bridge 2")
    resent = 0                    # lines that were lost or damaged and sent again
    number = 0

    def cmd(self, text, timeout=3.0):
        """Send one command. Returns the response lines (without the final 'ok').

        Numbered commands (see the sketch): a line that got lost is noticed after 0.4 s and sent again. No command runs twice."""
        if self.verbose:
            print(">", text)
        if not self.safe:
            return self._plain(text, timeout)
        self.number = self.number % 0xFFFF + 1
        no = f"{self.number:X}"
        packet = f"#{no} {crc16(f'{no} {text}'):04X} {text}\n".encode()
        lines, running, tries = [], False, 1
        self.ser.write(packet)
        end = ask = time.time()
        end, ask = end + timeout + 2, ask + 0.4
        while time.time() < end:
            s = self._line()
            if s is None:
                if not running and time.time() > ask:        # no "got" yet: what has arrived?
                    self.ser.write(b"#?\n")
                    ask = time.time() + 0.4
                continue
            if self.verbose:
                print("<", s)
            if s == f"got {no}":
                running, end = True, time.time() + timeout
            elif s == "ok":
                return lines
            elif s.startswith("err"):
                raise BridgeError(f"{text!r}: {s}")
            elif s == "again" or s.startswith("last "):
                if running or s.startswith(f"last {no} "):
                    if not running:                          # it has run, its answer is lost
                        raise BridgeError(f"{text!r}: the ESP32 ran it, but its answer was lost")
                    continue
                if tries == 5:
                    break
                tries += 1
                self.resent += 1
                print(f"note: command line {'damaged' if s == 'again' else 'lost'} between PC and ESP32, sent again ({s}): {text[:60]}",
                      file=sys.stderr)
                self.ser.write(packet)
                ask = time.time() + 0.4
            elif s == f"done {no}":
                raise BridgeError(f"{text!r}: the ESP32 ran it, but its answer was lost")
            elif not s.startswith(("got ", "done ")):
                lines.append(s)
        raise TimeoutError(f"no 'ok' for {text!r} (got {lines}, {tries} tries). {self.why_silent()}")

    def _line(self):
        """The next line that is not empty, or None if nothing came for a moment."""
        if b"\n" not in self._buf:
            self._buf += self.ser.read(max(1, self.ser.in_waiting))      # (read(256) always waited the full 0.1 s timeout)
        if b"\n" not in self._buf:
            return None
        raw, self._buf = self._buf.split(b"\n", 1)
        return raw.decode(errors="replace").strip() or None

    def _plain(self, text, timeout):
        """For a sketch from before 22 Dec 2026."""
        self.ser.write((text + "\n").encode())
        lines, end = [], time.time() + timeout
        while time.time() < end:
            s = self._line()
            if s is None:
                continue
            if self.verbose:
                print("<", s)
            if s == "ok":
                return lines
            if s.startswith("err"):
                raise BridgeError(f"{text!r}: {s}")
            lines.append(s)
        raise TimeoutError(f"no 'ok' for {text!r} (got {lines}). {self.why_silent()}")

    def why_silent(self):
        """After a missing reply: was the end of the line lost, the whole line, or does the ESP32 not run any more?"""
        def ask(b, t=0.7):
            self.ser.write(b)
            got, end = b"", time.time() + t
            while time.time() < end:
                got += self.ser.read(max(1, self.ser.in_waiting))
            return got
        try:
            first, second = ask(b"\n"), ask(b"ping\n")
        except Exception as e:
            return f"The port itself fails: {e}"
        if first:
            return f"The end of the line was lost: after another line end the ESP32 answered {first[:80]!r}"
        return ("The whole line was lost: the ESP32 runs and answers ping" if b"ok" in second else
                f"The ESP32 does not answer at all any more (ping: {second[:80]!r})")

    # ----- engine (SPI host) -----
    REPEATABLE = (0x06, 0x0A, 0x0D, 0x0E, 0x17, 0x18)        # status, version, write and read a program: twice = once

    def xfer(self, data):
        for left in (2, 1, 0):
            r = self.cmd("x " + " ".join(f"{b:02X}" for b in data))
            got = [int(t, 16) for t in r[-1].split()[1:]]
            if len(got) == len(data) or data[0] not in self.REPEATABLE or not left:
                break
            self.resent += 1
            print(f"note: part of the ESP32's answer was lost, command {data[0]:02X} is sent again", file=sys.stderr)
        if len(got) != len(data):              # a character of the answer was lost on the way
            raise BridgeError(f"sent {len(data)} bytes, the ESP32 clocked {len(got)}: the USB serial line lost something")
        return got

    def attention(self, ms):
        """V3: True as soon as the chip asks for service on MISO (CS high), False after ms."""
        return any(x.split()[1] == "1" for x in self.cmd(f"attn {ms}", timeout=ms / 1000 + 3) if x.startswith("attn"))

    def drain(self, sm, words, ms):
        """V3: read a queue inside the ESP32, driven by the attention level. Returns (words, the ESP32's summary)."""
        r = self.cmd(f"drain {sm} {words} {ms}", timeout=ms / 1000 + 3)
        data = next(x for x in r if x.startswith("data"))
        return [int(t, 16) for t in data.split()[1:]], next((x for x in r if x.startswith("drained")), "")

    def load(self, addr, words):
        for i in range(0, len(words), 16):
            chunk = words[i:i + 16]
            self.cmd(f"load {addr + i} " + " ".join(f"{w:04X}" for w in chunk))

    def setting(self, sm, sel, value):
        self.cmd(f"set {sm} {sel} {value:04X}")

    def run(self, mask):
        self.cmd(f"run {mask:X}")

    def push(self, sm, words):
        for i in range(0, len(words), 32):
            self.cmd(f"push {sm} " + " ".join(f"{w:04X}" for w in words[i:i + 32]))

    def push_fast(self, sm, words, run_mask=None):
        """Command 0C through the sketch (engine v2.1, 4 MHz SPI). With run_mask: run first, then push at once."""
        head = f"rpf {run_mask:X} {sm} " if run_mask is not None else f"pushf {sm} "
        self.cmd(head + " ".join(f"{w:04X}" for w in words))

    def read(self, sm, n, ms):
        r = self.cmd(f"read {sm} {n} {ms}", timeout=ms / 1000 + 3)
        return [int(t, 16) for t in r[-1].split()[1:]]

    def status(self):
        return int(self.cmd("status")[-1].split()[1], 16)

    def clear_irq(self, mask):
        self.cmd(f"clrirq {mask:X}")

    # ----- device (protocol peer) -----
    def pulses(self, gpio, first_level, durations_us):
        """Drive a pulse train with the RMT. Levels alternate, starting at first_level."""
        self.cmd(f"pulses {gpio} {first_level} " + " ".join(f"{d:.1f}" for d in durations_us), timeout=8)

    def cap_arm(self, gpio, idle_us):
        self.cmd(f"cap {gpio} {idle_us}")

    def cap_get(self, ms=1000):
        """Returns a list of (level, microseconds)."""
        r = self.cmd(f"capget {ms}", timeout=ms / 1000 + 3)
        out = []
        for t in r[-1].split()[1:]:
            lv, us = t.split(":")
            out.append((int(lv), float(us)))
        return out

    def gpio(self, pin, mode):
        r = self.cmd(f"gpio {pin} {mode}")
        if mode == "in":
            return int(r[-1].split()[1])
        return None

    def quad(self, states, step_us):
        self.cmd(f"quad {states} {step_us}", timeout=10)

    def stream(self, sm, nread, ms, words):
        """Push words and read nread words at the same time (the engine needs input while it outputs)."""
        r = self.cmd(f"stream {sm} {nread} {ms} " + " ".join(f"{w:04X}" for w in words), timeout=ms / 1000 + 3)
        return [int(t, 16) for t in r[-1].split()[1:]]

    # ----- device responders (run on the ESP32's core 0; start them BEFORE the engine) -----
    def dev(self, kind, timeout_ms, *args):
        self.cmd(f"dev {kind} {timeout_ms} " + " ".join(str(a) for a in args))

    def devwait(self, ms=2000):
        """Wait for the responder to finish (or stop it). Returns its log lines."""
        r = self.cmd(f"devwait {ms}", timeout=ms / 1000 + 3)
        return [line[4:] for line in r if line.startswith("dev ")]
