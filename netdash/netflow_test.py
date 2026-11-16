"""NetFlow (IPFIX) export test. Records what the router sends for a few
minutes, then reports what the export contains.

Run: python -m netdash.netflow_test [capture_minutes] [wait_minutes]
The router must have NetFlow enabled and pointed at this PC, UDP 2055.
"""
from __future__ import annotations

import collections
import ipaddress
import json
import socket
import struct
import sys
import time

from .config import DATA_DIR

PORT = 2055
RAW = DATA_DIR / "netflow_raw.jsonl"
RESULT = DATA_DIR / "netflow_result.json"

# IANA IPFIX information elements this test is likely to meet.
NAMES = {
    1: "octetDeltaCount", 2: "packetDeltaCount", 4: "protocolIdentifier",
    5: "ipClassOfService", 6: "tcpControlBits", 7: "sourceTransportPort",
    8: "sourceIPv4Address", 10: "ingressInterface",
    11: "destinationTransportPort", 12: "destinationIPv4Address",
    14: "egressInterface", 21: "flowEndSysUpTime", 22: "flowStartSysUpTime",
    27: "sourceIPv6Address", 28: "destinationIPv6Address",
    34: "samplingInterval", 35: "samplingAlgorithm", 48: "samplerId",
    49: "samplerMode", 50: "samplerRandomInterval", 56: "sourceMacAddress",
    58: "vlanId", 61: "flowDirection", 80: "destinationMacAddress",
    85: "octetTotalCount", 86: "packetTotalCount", 136: "flowEndReason",
    148: "flowId", 149: "observationDomainId", 150: "flowStartSeconds",
    151: "flowEndSeconds", 152: "flowStartMilliseconds",
    153: "flowEndMilliseconds", 176: "icmpTypeIPv4", 177: "icmpCodeIPv4",
    225: "postNATSourceIPv4Address", 226: "postNATDestinationIPv4Address",
    227: "postNAPTSourceTransportPort", 228: "postNAPTDestinationTransportPort",
    243: "dot1qVlanId", 256: "ethernetType", 302: "selectorId",
    304: "selectorAlgorithm", 305: "samplingPacketInterval",
    306: "samplingPacketSpace", 309: "samplingSize", 310: "samplingPopulation",
    318: "selectorIdTotalPktsObserved", 319: "selectorIdTotalPktsSelected",
    326: "digestHashValue", 329: "hashOutputRangeMin",
    330: "hashOutputRangeMax", 331: "hashSelectedRangeMin",
    332: "hashSelectedRangeMax",
}
IPV4 = {8, 12, 225, 226}
IPV6 = {27, 28}
MACS = {56, 80}


def capture(minutes: float, wait_minutes: float) -> int:
    """Waits for the first datagram, then records for the given minutes."""
    DATA_DIR.mkdir(exist_ok=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", PORT))
    sock.settimeout(1.0)
    print("Listening on UDP %d. Waiting up to %g minutes for the router."
          % (PORT, wait_minutes), flush=True)
    deadline = time.time() + wait_minutes * 60
    count = 0
    with RAW.open("w", encoding="utf-8") as out:
        while time.time() < deadline:
            try:
                data, sender = sock.recvfrom(65535)
            except socket.timeout:
                continue
            if count == 0:
                deadline = time.time() + minutes * 60
                print("First packet from %s. Recording for %g minutes."
                      % (sender[0], minutes), flush=True)
            count += 1
            out.write(json.dumps({"t": time.time(), "from": sender[0],
                                  "hex": data.hex()}) + "\n")
            out.flush()
    sock.close()
    return count


def _value(ie, raw: bytes):
    if ie in IPV4 and len(raw) == 4:
        return str(ipaddress.IPv4Address(raw))
    if ie in IPV6 and len(raw) == 16:
        return str(ipaddress.IPv6Address(raw))
    if ie in MACS:
        return raw.hex(":")
    if len(raw) <= 8:
        return int.from_bytes(raw, "big")
    return raw.hex()


def analyze() -> dict:
    with RAW.open(encoding="utf-8") as handle:
        packets = [json.loads(line) for line in handle]
    versions = collections.Counter()
    sets = []
    for packet in packets:
        data = bytes.fromhex(packet["hex"])
        version = struct.unpack_from("!H", data)[0] if len(data) >= 2 else 0
        versions[version] += 1
        if version != 10:
            continue
        pos = 16
        while pos + 4 <= len(data):
            set_id, set_len = struct.unpack_from("!HH", data, pos)
            if set_len < 4:
                break
            sets.append((set_id, data[pos + 4:pos + set_len]))
            pos += set_len

    # Templates first: a data set can arrive before the template it uses.
    templates = {}
    for set_id, body in sets:
        if set_id not in (2, 3):
            continue
        pos = 0
        while pos + 4 <= len(body):
            template_id, count = struct.unpack_from("!HH", body, pos)
            pos += 4
            if template_id < 256:
                break  # padding
            if set_id == 3:
                pos += 2  # scope field count
            fields = []
            for _ in range(count):
                ie, length = struct.unpack_from("!HH", body, pos)
                pos += 4
                if ie & 0x8000:  # vendor-specific element
                    vendor = struct.unpack_from("!I", body, pos)[0]
                    pos += 4
                    fields.append((None, "vendor%d.%d" % (vendor, ie & 0x7FFF), length))
                else:
                    fields.append((ie, NAMES.get(ie, "ie%d" % ie), length))
            templates[template_id] = {"options": set_id == 3, "fields": fields}

    records = collections.defaultdict(list)
    no_template = collections.Counter()
    for set_id, body in sets:
        if set_id < 256:
            continue
        template = templates.get(set_id)
        if not template:
            no_template[set_id] += 1
            continue
        fields = template["fields"]
        minimum = sum(1 if length == 65535 else length for _, _, length in fields)
        pos = 0
        while minimum and pos + minimum <= len(body):
            record = {}
            for ie, name, length in fields:
                if length == 65535:  # variable length
                    length = body[pos]
                    pos += 1
                    if length == 255:
                        length = struct.unpack_from("!H", body, pos)[0]
                        pos += 2
                record[name] = _value(ie, body[pos:pos + length])
                pos += length
            records[set_id].append(record)

    def private(address):
        return ipaddress.ip_address(address).is_private

    flows = [r for tid, rows in records.items() if not templates[tid]["options"]
             for r in rows]
    v4 = [r for r in flows
          if "sourceIPv4Address" in r and "destinationIPv4Address" in r]
    sides = collections.Counter(
        "%s to %s" % ("local" if private(r["sourceIPv4Address"]) else "internet",
                      "local" if private(r["destinationIPv4Address"]) else "internet")
        for r in v4)
    outbound = [r for r in v4 if private(r["sourceIPv4Address"])
                and not private(r["destinationIPv4Address"])]
    options = []
    for tid, rows in records.items():
        if templates[tid]["options"]:
            for row in rows:
                if row not in options:
                    options.append(row)

    return {
        "datagrams": len(packets),
        "senders": sorted({p["from"] for p in packets}),
        "seconds": round(packets[-1]["t"] - packets[0]["t"]) if packets else 0,
        "versions": dict(versions),
        "templates": {
            tid: {"options": t["options"],
                  "fields": ["%s(%d)" % (name, length) for _, name, length in t["fields"]]}
            for tid, t in templates.items()},
        "data_sets_without_template": dict(no_template),
        "record_counts": {tid: len(rows) for tid, rows in records.items()},
        "options_records": options[:20],
        "summary": {
            "flow_records": len(flows),
            "ipv4_flow_records": len(v4),
            "by_side": dict(sides),
            "local_devices_as_source": dict(collections.Counter(
                r["sourceIPv4Address"] for r in outbound).most_common()),
            "distinct_internet_destinations": len(
                {r["destinationIPv4Address"] for r in outbound}),
            "protocols": dict(collections.Counter(
                r.get("protocolIdentifier") for r in v4)),
            "octets": sum(r.get("octetDeltaCount", 0) for r in flows),
            "packets": sum(r.get("packetDeltaCount", 0) for r in flows),
        },
        "samples": {tid: rows[:5] for tid, rows in records.items()},
    }


def main() -> int:
    minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 10
    wait_minutes = float(sys.argv[2]) if len(sys.argv) > 2 else 30
    if capture(minutes, wait_minutes) == 0:
        print("Nothing arrived. Check that NetFlow is enabled on the router,")
        print("pointed at this PC on UDP %d, and that the firewall allows it." % PORT)
        return 1
    result = analyze()
    RESULT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    for key in ("datagrams", "senders", "seconds", "versions", "record_counts",
                "data_sets_without_template", "options_records", "summary"):
        print("  %-28s %s" % (key, result[key]))
    for tid, template in result["templates"].items():
        print("  template %s%s: %s" % (
            tid, " (options)" if template["options"] else "",
            ", ".join(template["fields"])))
    print("\nSaved details to %s" % RESULT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
