"""Exercise the deployment boundary without Docker, credentials or an SSH connection."""
import json
from contextlib import nullcontext

import pytest

from scripts import webrtc_lab_deploy as deployer
from scripts import webrtc_lab_network as guard

NAME = "rtc0123abcd"
OWNER = "a" * 32
NEW = "b" * 64
OLD = "c" * 64
PEER = "192.168.100.77"


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setenv("SSH_CONNECTION", f"{PEER} 42000 10.0.9.93 22")
    state = {
        "routes": ["default", "10.0.0.0/16", "172.16.0.0/24", "172.16.1.1"],
        "existing": {"Name": "bridge", "IPAM": {"Config": [{"Subnet": "172.16.0.0/24"}]}},
        "created": {"Name": NAME, "Id": NEW, "Driver": "bridge", "Containers": {},
                    "Labels": {guard.LABEL: OWNER},
                    "IPAM": {"Config": [{"Subnet": "172.16.192.0/28", "Gateway": "172.16.192.1"}]}},
        "calls": [], "writes": [],
    }

    def run(*args):
        state["calls"].append(args)
        if args[:5] == ("ip", "-4", "-j", "route", "show"):
            assert args[5:] == ("table", "all")
            return json.dumps([{"dst": dst} for dst in state["routes"]])
        if args[:5] == ("ip", "-4", "-j", "route", "get"):
            hop = {"dev": "eth0", "gateway": "10.0.0.201", "prefsrc": "10.0.9.93"}
            if args[-1] == state.get("bad_before"):
                hop["dev"] = "br-wrong"
            if state["writes"] and args[-1] == state.get("changed"):
                hop["gateway"] = "10.0.0.202"
            return json.dumps([hop])
        assert args[:2] == ("docker", "network")
        if args[2] == "ls":
            return OLD
        if args[2] == "inspect":
            assert args[3] in (OLD, NEW)
            return json.dumps([state["existing" if args[3] == OLD else "created"]])
        state["writes"].append(args)
        if args[2] == "create":
            if state.get("race"):
                raise RuntimeError("name in use")
            return NEW
        assert args == ("docker", "network", "rm", NEW)
        return NEW

    monkeypatch.setattr(guard, "run", run)
    return state


def test_realistic_allocation_and_route_checks(host):
    assert guard.create(NAME, OWNER) == NEW
    assert host["writes"] == [
        ("docker", "network", "create", "--driver", "bridge", "--subnet", "172.16.192.0/28",
         "--gateway", "172.16.192.1", "--label", guard.LABEL + "=" + OWNER, NAME)]
    for addr in ("192.168.100.1", "192.168.100.23", "192.168.101.1", "10.10.10.1", PEER):
        assert host["calls"].count(("ip", "-4", "-j", "route", "get", addr)) == 2


def test_preflight_only_never_creates(host):
    guard.main(["check"])
    assert not host["writes"]


def test_reject_ssh_peer_inside_slot_before_creation(host, monkeypatch):
    monkeypatch.setenv("SSH_CONNECTION", "172.16.192.6 42000 10.0.9.93 22")
    with pytest.raises(RuntimeError, match="capture"):
        guard.create(NAME, OWNER)
    assert not host["writes"]


def test_cli_rejects_override_and_wrong_owner(host):
    with pytest.raises(ValueError):
        guard.main(["create", NAME, OWNER, "192.168.96.0/20"])
    with pytest.raises(RuntimeError):
        guard.main(["cleanup", NAME, "d" * 32, NEW])
    assert not host["writes"]
    guard.main(["cleanup", NAME, OWNER, NEW])
    assert host["writes"] == [("docker", "network", "rm", NEW)]


@pytest.mark.parametrize("subnet", ["192.168.96.0/20", "10.10.10.0/24", "172.16.0.0/17",
                                    "172.16.192.16/28", "172.16.192.0/24"])
def test_cannot_move_slot(host, monkeypatch, subnet):
    monkeypatch.setattr(guard, "SUBNET", subnet)
    with pytest.raises(ValueError):
        guard.create(NAME, OWNER)
    assert not host["writes"]


@pytest.mark.parametrize("case", ["parent", "child", "same", "name", "docker", "route",
                                  "missing_peer", "wrong_host", "empty"])
def test_preflight_fails_without_writes(host, monkeypatch, case):
    if case in ("parent", "child", "same"):
        host["routes"].append({"parent": "172.16.0.0/16", "child": "172.16.192.3",
                               "same": "172.16.192.0/28"}[case])
    elif case == "name":
        host["existing"]["Name"] = NAME
    elif case == "docker":
        host["existing"]["IPAM"]["Config"].append({"Subnet": "172.16.192.8/29"})
    elif case == "route":
        host["bad_before"] = "192.168.101.1"
    elif case == "missing_peer":
        monkeypatch.delenv("SSH_CONNECTION")
    elif case == "wrong_host":
        monkeypatch.setenv("SSH_CONNECTION", f"{PEER} 42000 10.0.9.108 22")
    else:
        host["routes"] = []
    with pytest.raises((RuntimeError, KeyError)):
        guard.create(NAME, OWNER)
    assert not host["writes"]


@pytest.mark.parametrize("case", ["ipam", "peer", "vpn"])
def test_postcheck_rolls_back_only_new_id(host, case):
    if case == "ipam":
        host["created"]["IPAM"]["Config"][0]["Gateway"] = "172.16.192.3"
    else:
        host["changed"] = PEER if case == "peer" else "10.10.10.1"
    with pytest.raises(RuntimeError):
        guard.create(NAME, OWNER)
    assert host["writes"][1:] == [("docker", "network", "rm", NEW)]


@pytest.mark.parametrize("case", ["race", "Id", "Name", "Labels", "Containers"])
def test_never_remove_others_or_attached_network(host, case):
    if case == "race":
        host["race"] = True
    else:
        host["created"][case] = {"Id": OLD, "Name": "another", "Labels": {},
                                 "Containers": {"other": {}}}[case]
    with pytest.raises(RuntimeError):
        guard.create(NAME, OWNER)
    assert [call[2] for call in host["writes"]] == ["create"]


@pytest.mark.parametrize("result", ["success", "rejected", "missing_id", "upload_failed"])
def test_launcher_orders_guard_before_archive_and_four_containers(result):
    calls = []

    def cmd(conn, command, data=b"", timeout=120, show=True):
        calls.append(command)
        if command.startswith("python3 - create "):
            assert b"def check_available(" in data
            if result == "rejected":
                raise RuntimeError("route")
            return "" if result == "missing_id" else NEW + "\n"
        if data == b"archive" and result == "upload_failed":
            raise RuntimeError("upload")

    if result == "success":
        deployer.deploy(nullcontext, cmd, NAME, b"archive")
        assert calls[0].startswith("python3 - create " + NAME + " ")
        assert "tar xzf" in calls[1]
        assert "cd @d\n" in calls[2]
        assert sum(line.count("--network " + NEW) for line in calls) == 4
        assert not any("docker network create" in line for line in calls)
    else:
        with pytest.raises(RuntimeError):
            deployer.deploy(nullcontext, cmd, NAME, b"archive")
        assert not any("docker run" in line for line in calls)
        if result == "upload_failed":
            assert calls[-1] == calls[0].replace(" create ", " cleanup ") + " " + NEW
        else:
            assert len(calls) == 1


@pytest.mark.parametrize("dst", ["172.16.192.0/28", "local 172.16.192.15", "blackhole 172.16.0.0/16",
                                 "throw 172.16.192.4/30", "unrecognized", "172.16.192.0/33"])
def test_centos7_overlap_or_unparseable_stops_before_create(host, monkeypatch, dst):
    monkeypatch.setattr(guard, "LEGACY", True)

    def run(*args):
        assert args[:4] == ("ip", "-4", "-o", "route")
        if args[4] == "get":
            return args[-1] + " via 10.0.0.201 dev eth0 src 10.0.9.93 \\    cache"
        return "default via 10.0.0.201 dev eth0\n" + dst + " dev eth0"

    monkeypatch.setattr(guard, "run", run)
    with pytest.raises((RuntimeError, OSError, ValueError)):
        guard.create(NAME, OWNER)


def test_legacy_get_rejects_incomplete_or_ambiguous():
    for raw in ("", "1.2.3.4 dev eth0", "1.2.3.4 dev eth0 dev br-bad src 10.0.9.93"):
        with pytest.raises(ValueError):
            guard.legacy_get("1.2.3.4", raw)


def test_supervisor_mount_and_evidence_scope():
    import json
    import uuid
    calls = []

    def cmd(conn, line, data=None, show=True):
        calls.append((line, data))

    deployer.launch(None, cmd, NEW, supervised=True)
    assert 'mkdir @d/seat-proof' in calls[0][0]
    assert '-v @d/seat-proof:/run/portal-seat-proof:ro' in calls[-1][0]
    calls.clear()
    lease = str(uuid.uuid4())
    scope = dict(host='lab', owner_sid='S-1-5-21-1-2-3-4', login_instance='2/123', target_pid=10)
    start = dict(scope, session_id=lease, at=2, bound=True)
    end = dict(start, at=3, processes_empty=True, rds_absent=True)

    def relay(row):
        deployer.publish_departure(None, cmd, lease=lease, **scope,
                                   witness=json.dumps(start) + '\n' + json.dumps(row))

    for bad in [dict(end, target_pid=11), dict(end, login_instance='2/124'), dict(end, at=1),
                dict(end, rds_absent=False), dict(end, processes_empty=False), dict(end, host='other')]:
        with pytest.raises(ValueError):
            relay(bad)
    assert not calls
    relay(end)
    assert len(calls) == 2
    assert calls[1][0].endswith(lease + '.end.json') and json.loads(calls[1][1]) == end
