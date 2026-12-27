"""Shared entry point for the local rtc19* launchers; never load lab credentials here."""
from pathlib import Path
import re
import sys
import uuid


def deploy(ssh, cmd, prefix, archive, *, centos7=False, supervised=False):
    if not re.fullmatch(r"rtc[0-9a-f]{8}", prefix):
        raise ValueError("Invalid test network name")
    guard = Path(__file__).with_name("webrtc_lab_network.py").read_bytes()
    owner = uuid.uuid4().hex
    interpreter = "/usr/bin/python" if centos7 else "python3"
    with ssh() as conn:
        # Run preflight, creation, route comparison and rollback in ONE remote process.
        result = cmd(conn, f"{interpreter} - create {prefix} {owner}", guard, show=False)
        network_id = result.strip()
        if not re.fullmatch(r"[0-9a-f]{64}", network_id):
            raise RuntimeError("Missing verified network ID; no containers started")
        print(f"Verified lab network: {prefix} {network_id}", flush=True)
        try:
            cmd(conn, "set -eu; umask 077; mkdir @d; cd @d; tar xzf -; chmod 755 payload; chmod 644 payload/*; sha256sum payload/*", archive, 200)
            launch(conn, cmd, network_id, supervised=supervised)
        except BaseException:
            # Never disconnect containers or delete a replacement network.
            try:
                cmd(conn, f"{interpreter} - cleanup {prefix} {owner} {network_id}", guard)
            except Exception as error:
                print(f"Review lab resources for {prefix} {network_id}: {error}", file=sys.stderr)
            raise
        return network_id, owner


def launch(conn, cmd, network_id, *, supervised=False):
    proof = ""
    if supervised:
        cmd(conn, "set -eu; umask 077; mkdir @d/seat-proof")
        proof = "-v @d/seat-proof:/run/portal-seat-proof:ro "
    cmd(conn, r"""set -eu
cd @d
docker run -d --pull=never --name @p-db --network {network_id} \
  --network-alias db --env-file db.env \
  --tmpfs /var/lib/mysql:rw,size=640m \
  --memory 1g \
  -v @d/init.sql:/docker-entrypoint-initdb.d/10-portal.sql:ro mysql:8 --innodb-buffer-pool-size=128M;
docker run -d --pull=never --name @p-guacd --network {network_id} \
  --network-alias guacd \
  --memory 780m nercar-portal-guacd:1.6.0-user-space""".replace("{network_id}", network_id))
    cmd(conn, r"""for i in $(seq 1 55); do docker exec @p-db sh -c 'MYSQL_PWD=$MYSQL_PASSWORD mysql -h127.0.0.1 -u rtc -NB guacamole_portal_db -e "select count(*) from remote_app"' 2>/dev/null && exit 0; sleep 1; done; exit 2""")
    cmd(conn, r"""set -eu;
docker run -d --pull=never --name @p-web --network {network_id} \
  --network-alias portal \
  --memory 1400m --log-driver none -p 127.0.0.1:18961:8000 \
  {proof}-v @d/backend:/app/backend:ro \
  -v @d/frontend:/app/frontend:ro \
  -v @d/config:/app/config:ro \
  -v @d/scripts:/app/scripts:ro nercar-portal-portal-backend:latest python backend/app.py
docker run -d --pull=never --name @p-edge --network {network_id} \
  --memory 128m -p 10.0.9.93:18962:8080 \
  -v @d/nginx.conf:/etc/nginx/nginx.conf:ro \
  -v @d/payload:/srv/payload:ro nginx:alpine
sleep 4;
docker ps -a --filter name=@p --format '{{.Names}} {{.Status}}';
curl -sf http://127.0.0.1:18961/health/ready | head -c 650;
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18961/stream.html""".replace("{proof}", proof).replace("{network_id}", network_id))


def publish_departure(conn, cmd, *, lease, host, target_pid, owner_sid, login_instance, witness):
    """Relay only trusted Observe-PortalSeat.ps1 output, never user-provided files.

    The harness pins the lease and process identity before starting observation.
    A failed/incomplete observation must not publish either record. Exclusive
    creates also reject accidental replays. The portal reads the mount read-only.
    """
    import json
    import math
    if (str(uuid.UUID(lease)) != lease or not host or type(target_pid) is not int or target_pid <= 0
            or not re.fullmatch(r'S-1-5-21-\d+-\d+-\d+-\d+', owner_sid)
            or not re.fullmatch(r'[1-9]\d*/[1-9]\d*', login_instance)):
        raise ValueError('Invalid supervisor binding')
    expected = dict(session_id=lease, host=host, target_pid=target_pid, owner_sid=owner_sid,
                    login_instance=login_instance)
    start, end = [json.loads(line) for line in witness.splitlines() if line.strip()]
    for row in (start, end):
        if (not isinstance(row, dict) or any(row.get(k) != v for k, v in expected.items())
                or row.get('bound') is not True or type(row.get('at')) not in (int, float)
                or not math.isfinite(row['at'])):
            raise ValueError('Unexpected seat evidence')
    if (start['at'] >= end['at'] or end.get('processes_empty') is not True
            or end.get('rds_absent') is not True):
        raise ValueError('Incomplete departure')
    for phase, row in [('start', start), ('end', end)]:
        record = dict(expected, at=row['at'], bound=True)
        if phase == 'end':
            record.update(processes_empty=True, rds_absent=True)
        cmd(conn, f'set -euC; umask 077; test ! -L @d/seat-proof; cd @d/seat-proof; cat > {lease}.{phase}.json',
            json.dumps(record).encode('utf8'), show=False)
