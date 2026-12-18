"""Records where each device sends data, from the router's NetFlow export.

The router's exporter (softflowd) sends IPFIX packets to this computer.
They are accepted from the router's address only, never answered, and kept
as hourly totals. Recording runs in a thread of the dashboard, so it ends
when the dashboard closes.
"""
from __future__ import annotations

import collections
import ipaddress
import socket
import sqlite3
import struct
import threading
import time

from . import store

PORT = 2055
HOUR = 3600 * 1000
SILENCE = 5 * 60 * 1000   # the router reports every minute or so
FLUSH_SECONDS = 10
MAX_WAITING = 1000        # what may wait for a template or the router's MAC address
PROTOCOLS = {1: "ICMP", 6: "TCP", 17: "UDP", 58: "ICMPv6"}
LOCAL = [ipaddress.ip_network(n) for n in
         ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")]
# IPFIX field numbers
BYTES, PROTOCOL, SOURCE_PORT, DESTINATION_PORT = 1, 4, 7, 11
SOURCE_MAC, DESTINATION_MAC = 56, 57
ADDRESSES = ((8, 12), (27, 28))  # source and destination, IPv4 and IPv6


class Decoder:
    """Turns IPFIX packets into records: dicts of field number to bytes."""

    def __init__(self):
        self.templates = {}  # number -> list of (field, length), None for options
        self.waiting = collections.deque(maxlen=MAX_WAITING)

    def read(self, data: bytes) -> list:
        """The records that can be read now. Raises ValueError or
        struct.error if the packet is damaged, and then uses none of it."""
        if struct.unpack_from("!H", data)[0] != 10:
            raise ValueError("not IPFIX")
        sets, position = [], 16
        while position + 4 <= len(data):
            number, length = struct.unpack_from("!HH", data, position)
            if length < 4 or position + length > len(data):
                raise ValueError("damaged packet")
            sets.append((number, data[position + 4:position + length]))
            position += length
        if not sets:
            raise ValueError("empty packet")
        templates = {}
        for number, body in sets:
            if number in (2, 3):
                templates.update(self._templates(body, options=number == 3))
        self.templates.update(templates)
        ready = [entry for entry in self.waiting if entry[0] in self.templates]
        for entry in ready:
            self.waiting.remove(entry)
        for entry in sets:
            if entry[0] >= 256:
                (ready if entry[0] in self.templates else self.waiting).append(entry)
        return [record for number, body in ready for record in self._records(number, body)]

    @staticmethod
    def _templates(body, options):
        found, position = {}, 0
        while position + 4 <= len(body):
            number, count = struct.unpack_from("!HH", body, position)
            position += 4
            if number < 256:
                break  # padding
            position += 2 if options else 0
            fields = []
            for _ in range(count):
                field, length = struct.unpack_from("!HH", body, position)
                position += 4
                if field & 0x8000:  # a vendor's own field
                    position += 4
                fields.append((field, length))
            # Options describe the exporter, not traffic. 65535 marks a
            # variable length, which softflowd does not use.
            unusable = options or not fields or any(length == 65535 for _, length in fields)
            found[number] = None if unusable else fields
        return found

    def _records(self, number, body):
        fields = self.templates[number] or ()
        size = sum(length for _, length in fields)
        for start in range(0, len(body) - size + 1, size) if size else ():
            record = {}
            for field, length in fields:
                record[field] = body[start:start + length]
                start += length
            yield record


def _on_the_internet(address) -> bool:
    return not (any(address in network for network in LOCAL) or address.is_multicast
                or address.is_link_local or address.is_loopback or address.is_unspecified
                or address.is_reserved)


class Recorder:
    def __init__(self, router: str, path, port: int = PORT):
        self.router, self.path, self.port = router, path, port
        self.address = None
        self._lock = threading.Lock()  # for everything below
        self._thread = None
        self._stopping = threading.Event()
        self._error = None
        self._decoder = Decoder()
        self._router_macs = collections.Counter()
        self._ipv6 = collections.deque(maxlen=MAX_WAITING)
        self._totals = {}
        self._periods = {}   # start -> end, with data from the router
        self._last = self._started = None

    # ---- on and off ----
    def start(self) -> None:
        """Raises OSError if the router or the port cannot be used."""
        if self._thread and self._thread.is_alive():
            return
        self.stop()
        self.router = socket.gethostbyname(self.router)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((self.router, 9))  # sends nothing: finds this PC's own address
            here = probe.getsockname()[0]
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            listener.bind((here, self.port))
            listener.settimeout(0.5)
            self.address = listener.getsockname()
            db = store.open_db(self.path)
        except Exception:
            listener.close()
            raise
        with self._lock:
            self._decoder, self._error = Decoder(), None
            self._ipv6.clear()
            self._last = self._started = None
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, args=(listener, db), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread:
            self._stopping.set()
            self._thread.join()
            self._thread = None

    def state(self) -> dict:
        with self._lock:
            return {"on": bool(self._thread and self._thread.is_alive()),
                    "last_packet_ms": self._last, "error": self._error}

    def _run(self, listener, db):
        flush_at = time.monotonic() + FLUSH_SECONDS
        try:
            while not self._stopping.is_set():
                try:
                    data, sender = listener.recvfrom(65535)
                except socket.timeout:
                    pass
                else:
                    if sender[0] == self.router:
                        self.receive(data, int(time.time() * 1000))
                if time.monotonic() >= flush_at:
                    self.flush(db)
                    flush_at = time.monotonic() + FLUSH_SECONDS
            self.flush(db)
        except Exception as exc:
            with self._lock:
                self._error = "Recording stopped: %s" % type(exc).__name__
        finally:
            listener.close()
            db.close()

    # ---- what arrives ----
    def receive(self, data: bytes, now_ms: int) -> None:
        with self._lock:
            try:
                records = self._decoder.read(data)
            except (ValueError, struct.error):
                return
            if self._last is None or now_ms - self._last > SILENCE:
                self._started = now_ms
            self._last = now_ms
            self._periods[self._started] = now_ms
            for record in records:
                self._count(record, now_ms // HOUR * HOUR)

    def _count(self, record, hour):
        pair = next((p for p in ADDRESSES if p[0] in record and p[1] in record), None)
        if pair is None or BYTES not in record:
            return
        if SOURCE_MAC not in record or DESTINATION_MAC not in record:
            self._error = ("The router sends no device addresses. Set softflowd's "
                           "tracking_level to 'ether' and restart it.")
            return
        self._error = None
        source, destination = (ipaddress.ip_address(record[field]) for field in pair)
        macs = record[SOURCE_MAC].hex(":"), record[DESTINATION_MAC].hex(":")
        if source.version == 6:
            self._ipv6.append((hour, source, destination, macs, record))
        else:
            out, back = _on_the_internet(destination), _on_the_internet(source)
            if out != back:
                self._router_macs[macs[1] if out else macs[0]] += 1
                self._add(hour, out, source, destination, macs, record)
        # A home's IPv6 addresses look like any other, and the router's MAC
        # address is what tells the two sides apart. IPv4 shows which it is.
        if self._router_macs:
            router = self._router_macs.most_common(1)[0][0]
            while self._ipv6:
                hour, source, destination, macs, record = self._ipv6.popleft()
                out = macs[1] == router
                if (out != (macs[0] == router)
                        and _on_the_internet(destination if out else source)
                        and int(source) >> 64 != int(destination) >> 64):
                    self._add(hour, out, source, destination, macs, record)

    def _add(self, hour, out, source, destination, macs, record):
        number = lambda field: int.from_bytes(record.get(field, b""), "big")
        protocol = number(PROTOCOL)
        key = (hour, macs[0] if out else macs[1], str(destination if out else source),
               PROTOCOLS.get(protocol, "Protocol %d" % protocol),
               number(DESTINATION_PORT if out else SOURCE_PORT))
        self._totals.setdefault(key, [0, 0])[0 if out else 1] += number(BYTES)

    # ---- what is kept ----
    def flush(self, db) -> None:
        with self._lock:
            try:
                with db:
                    store.add_destinations(db, self._totals, self._periods)
            except sqlite3.OperationalError:
                return  # busy: kept for the next time
            self._totals, self._periods = {}, {}

    def delete_all(self, db) -> None:
        with self._lock:
            with db:
                store.delete_destinations(db)
            self._totals, self._periods = {}, {}
            self._ipv6.clear()
            self._decoder.waiting.clear()
            self._last = self._started = None
