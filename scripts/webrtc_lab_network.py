"""Host-side guard. CentOS 7 also needs Python 2.7 and text iproute2 support."""
import json
import os
import re
import socket
import struct
import subprocess
import sys

HOST = "10.0.9.93"
SUBNET = "172.16.192.0/28"
GATEWAY = "172.16.192.1"
LEGACY = sys.version_info[0] == 2
VPN = ("192.168.100.1", "192.168.100.23", "192.168.101.1", "10.10.10.1")
LABEL = "nercar.webrtc.run"
FULL_ID = r"[0-9a-f]{64}"


def run(*args):
    if LEGACY:
        return subprocess.check_output(["timeout", "15"] + list(args)).strip()
    return subprocess.check_output(args, timeout=15, universal_newlines=True).strip()


def overlaps_slot(cidr):
    # Compare the shared prefix, including host routes and enclosing networks.
    address, sep, prefix = cidr.partition("/")
    if ":" in address:
        socket.inet_pton(socket.AF_INET6, str(address))
        if sep and not 0 <= int(prefix) <= 128:
            raise ValueError("Invalid IPv6 prefix")
        return False
    bits = int(prefix) if sep else 32
    if not 0 <= bits <= 32:
        raise ValueError("Invalid IPv4 prefix")
    number = struct.unpack("!I", socket.inet_pton(socket.AF_INET, str(address)))[0]
    if number & ((1 << (32 - bits)) - 1):
        raise ValueError("Not a network address")
    shift = 32 - min(bits, 28)
    slot = struct.unpack("!I", socket.inet_pton(socket.AF_INET, "172.16.192.0"))[0]
    return number >> shift == slot >> shift


def legacy_routes(raw):
    rows = []
    for line in raw.splitlines():
        words = line.split()
        if words[0] in ("local", "broadcast", "unreachable", "prohibit", "throw",
                        "blackhole", "anycast", "multicast", "unicast"):
            words.pop(0)
        rows.append({"dst": words[0]})
    return rows


def legacy_get(address, raw):
    line, = raw.splitlines()
    fields = line.split("\\", 1)[0].split()
    if fields[0] != address or fields.count("dev") != 1 or fields.count("src") != 1 or fields.count("via") > 1:
        raise ValueError("Unexpected route output")
    return {"dev": fields[fields.index("dev") + 1], "prefsrc": fields[fields.index("src") + 1],
            "gateway": fields[fields.index("via") + 1] if "via" in fields else None}


def network_info(network_id):
    info, = json.loads(run("docker", "network", "inspect", network_id))
    return info


def check_available(name):
    if SUBNET != "172.16.192.0/28" or GATEWAY != "172.16.192.1":
        raise ValueError("Only the reserved WebRTC slot and gateway are allowed")
    routes = (legacy_routes(run("ip", "-4", "-o", "route", "show", "table", "all"))
              if LEGACY else json.loads(run("ip", "-4", "-j", "route", "show", "table", "all")))
    if not routes:
        raise RuntimeError("Missing host routes")
    for route in routes:
        dst = route["dst"]
        if dst not in ("default", "0.0.0.0/0") and overlaps_slot(dst):
            raise RuntimeError("Host route overlaps WebRTC slot: " + dst)
    ids = run("docker", "network", "ls", "--no-trunc", "-q").split()
    if not ids:
        raise RuntimeError("Missing Docker network inventory")
    for network_id in ids:
        info = network_info(network_id)
        if info["Name"] == name:
            raise RuntimeError("Test network name already exists")
        for block in info["IPAM"]["Config"] or []:
            if overlaps_slot(block["Subnet"]):
                raise RuntimeError("Docker network overlaps WebRTC slot: " + info["Name"])


def routes():
    peer, _, local, _ = os.environ["SSH_CONNECTION"].split()
    socket.inet_pton(socket.AF_INET, peer)
    if local != HOST:
        raise RuntimeError("Expected an IPv4 SSH connection to " + HOST)
    if overlaps_slot(peer):
        raise RuntimeError("Test network would capture the active SSH peer")
    snapshot = {}
    for address in dict.fromkeys(VPN + (peer,)):
        if LEGACY:
            route = legacy_get(address, run("ip", "-4", "-o", "route", "get", address))
        else:
            route, = json.loads(run("ip", "-4", "-j", "route", "get", address))
        hop = (route["dev"], route.get("gateway"), route["prefsrc"])
        if hop[0] != "eth0" or hop[2] != HOST or (address in VPN and hop[1] != "10.0.0.201"):
            raise RuntimeError("Unexpected management route: " + address)
        snapshot[address] = hop
    return snapshot


def owned_empty(network_id, name, owner):
    if not re.match(FULL_ID + r"\Z", network_id):
        raise ValueError("Expected full network ID")
    info = network_info(network_id)
    if (info["Id"] != network_id or info["Name"] != name
            or (info["Labels"] or {}).get(LABEL) != owner or info["Containers"] != {}):
        raise RuntimeError("Not an empty network owned by this deployment: " + network_id)
    return info


def remove_empty(network_id, name, owner):
    owned_empty(network_id, name, owner)
    run("docker", "network", "rm", network_id)


def create(name, owner):
    before = routes()
    check_available(name)
    network_id = run("docker", "network", "create", "--driver", "bridge",
                     "--subnet", SUBNET, "--gateway", GATEWAY,
                     "--label", LABEL + "=" + owner, name)
    try:
        info = owned_empty(network_id, name, owner)
        if (info["Driver"] != "bridge" or info["IPAM"]["Config"] != [
                {"Subnet": SUBNET, "Gateway": GATEWAY}]):
            raise RuntimeError("Unexpected bridge or IPAM configuration")
        if routes() != before:
            raise RuntimeError("Management route changed")
    except Exception:
        remove_empty(network_id, name, owner)
        raise
    return network_id


def main(args):
    if args == ["check"]:
        routes()
        check_available(None)
        print("WebRTC route and subnet preflight OK: " + SUBNET)
        return
    action, name, owner = args[:3]
    extra = args[3:]
    if not re.match(r"rtc[0-9a-f]{8}\Z", name) or not re.match(r"[0-9a-f]{32}\Z", owner):
        raise ValueError("Invalid deployment identity")
    if action == "create" and not extra:
        print(create(name, owner))
    elif action == "cleanup" and len(extra) == 1:
        remove_empty(extra[0], name, owner)
    else:
        raise ValueError("Expected create or cleanup with full ID")


if __name__ == "__main__":
    main(sys.argv[1:])
