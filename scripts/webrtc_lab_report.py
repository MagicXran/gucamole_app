"""Diagnostics for webrtc_lab_trace.js and mesa_present_lab/phase_probe.py.

Browser movement and application lifetimes have independent clocks. Never pair
them by array position or interpret these observations as screen acceptance.
"""
import argparse
import json
import math
from collections import Counter
from pathlib import Path

if __package__:
    from .webrtc_motion_report import motion
else:
    from webrtc_motion_report import motion


def distribution(values):
    values = sorted(values)
    if not values:
        return {"n": 0}
    return dict(n=len(values), p50=values[math.ceil(.50 * len(values)) - 1],
                p95=values[math.ceil(.95 * len(values)) - 1], maximum=values[-1])


def scene_queries(batches, matched):
    """Only report complete per-Paint sets. A late result retains its original ID."""
    if not batches or any("gl" not in batch for batch in batches):
        raise ValueError("Missing GL batch")
    metric = batches[0]["gl"]["metric"]
    if metric not in ("elapsed_ns", "primitives"):
        raise ValueError("Unknown GL metric")
    rows = {}
    started = 0
    for batch in batches:
        gl = batch["gl"]
        if gl["error"] is not None:
            raise ValueError(f'GL probe error: {gl["error"]}')
        if metric != gl["metric"] or gl["started"] < started:
            raise ValueError("GL counter changed or reset")
        for paint, index, value, collected in gl["rows"]:
            if (any(type(v) is not int for v in (paint, index, value, collected))
                    or min(paint, index) < 1 or value < 0 or collected < paint + 2
                    or (paint, index) in rows or (paint in matched and index > matched[paint])):
                raise ValueError("Invalid GL measurement")
            rows[paint, index] = value
        started = gl["started"]
        if not 0 <= gl["pending"] <= 16 or started != len(rows) + gl["pending"]:
            raise ValueError("Inconsistent GL measurement count")
    samples = {}
    complete = used = 0
    for paint, count in matched.items():
        if not count or not all((paint, i) in rows for i in range(1, count + 1)):
            continue
        complete += 1
        used += count
        for i in range(1, count + 1):
            samples.setdefault(f"{count}_pass_{i}", []).append(rows[paint, i])
    return dict(metric=metric, complete_paints=complete, pending=started - len(rows),
                unpaired_results=len(rows) - used,
                samples={key: distribution(values) for key, values in samples.items()})


def _cadence(pairs, commits, batches):
    """Consecutive two-pass Paint events, not a browser motion window or a new-view count."""
    reads = {}
    if any("read_ns" in row for row in batches):
        for row in batches:
            if "read_ns" not in row:
                raise ValueError("Inconsistent readback probe")
            for seq, start, end in row["read_ns"]:
                if (any(type(v) is not int or v <= 0 for v in (seq, start, end))
                        or seq in reads or end < start or end > commits.get(seq, end)):
                    raise ValueError("Invalid readback record")
                reads[seq] = start, end
    samples = {}

    def add(key, ns):
        samples.setdefault(key, []).append(ns)

    for cycle, following in pairs:
        paint, head, _, _, tail, compose, swap = cycle
        seq = swap[3]
        interval = following[0][1] - paint[1]
        wait = swap[6] - compose[6]
        if following[0][1] < swap[1] or not 0 <= wait <= swap[1] - compose[1]:
            raise ValueError("Invalid native interval")
        add("paint_period", interval)
        add("pre", head[1] - paint[1])
        add("scene", tail[1] - head[1])
        add("post", compose[1] - tail[1])
        add("compose_swap", swap[1] - compose[1])
        add("swap_next_paint", following[0][1] - swap[1])
        add("wait", wait)
        # Accounting only: removing the wait may move it to another stage.
        add("period_less_wait", interval - wait)
        if seq not in commits:
            continue
        published = commits[seq]
        if published < compose[1] or commits.get(seq + 1, published) < published:
            raise ValueError("Invalid publication order")
        if seq + 1 in commits:
            add("publication_period", commits[seq + 1] - published)
        add("commit_minus_next_enter", published - following[1][1])
        if seq in reads:
            start, end = reads[seq]
            if start < compose[1]:
                raise ValueError("Read before composition")
            add("compose_read_start", start - compose[1])
            add("take", end - start)
            add("take_end_commit", published - end)

    def stats(values):
        ms = [v / 1e6 for v in values]
        return dict(distribution(ms), mean=sum(values) / len(values) / 1e6)

    return dict(pairs=len(pairs), ms={k: stats(v) for k, v in samples.items()},
                over_budget={k: sum(v * 60 > 1_000_000_000 for v in samples[k])
                             for k in ("paint_period", "period_less_wait", "post", "publication_period")
                             if k in samples},
                read_records=len(reads), matched_reads=len(samples.get("take", [])),
                commit_after_next_enter=sum(v > 0 for v in samples.get("commit_minus_next_enter", [])))


def _peak_second(timestamps):
    """Most observed events in any half-open second, including idle/startup."""
    times = sorted(timestamps)
    left = peak = 0
    for right, end in enumerate(times):
        while end - times[left] >= 1_000_000_000:
            left += 1
        peak = max(peak, right - left + 1)
    return peak


def phases(batches):
    if len({row["pid"] for row in batches}) != 1:
        raise ValueError("Need one application process")
    cpu = any("cpu_ns" in row for row in batches)
    if cpu and not all(row.get("cpu_ns") == ["gui", "process"] for row in batches):
        raise ValueError("Inconsistent CPU clocks")
    cpu_totals = {}
    events = [event for row in batches for event in row["events"]]
    commits = {e[2]: e[1] for e in events if e[0] == "commit"}
    counts = Counter(e[0] for e in events)
    if len(commits) != counts["commit"]:
        raise ValueError("Duplicate publication")
    durations = {k: [] for k in ("paint_compose", "paint_swap", "compose_swap", "copy_submit",
                                 "present", "wait", "scene", "pre_scene", "post_scene",
                                 "compose_commit")}
    group = []
    matched = 0
    passes = Counter()
    by_paint = {}
    traversals = {}
    pairs, previous = [], None
    for e in events:
        if e[0] == "commit":
            continue
        group.append(e)
        if e[0] != "swap":
            continue
        cycle, group = group, []
        prior, previous = previous, None
        kinds = [r[0] for r in cycle]
        # A single paint can traverse the scene twice. An incomplete or
        # nested pair must not be silently joined to another paint.
        count = (len(cycle) - 3) // 2
        if kinds != ["paint"] + ["enter", "leave"] * count + ["compose", "swap"]:
            continue
        if len({r[2] for r in cycle}) != 1 or any(
                a[1] > b[1] for a, b in zip(cycle, cycle[1:])):
            continue
        paint, compose, swap = cycle[0], cycle[-2], cycle[-1]
        if (swap[3] != swap[4] or swap[3] != compose[3] + 1
                or swap[4] != compose[4] + 1 or swap[7] or swap[9]):
            continue
        matched += 1
        if paint[2] in by_paint:
            raise ValueError("Duplicate Paint ID")
        by_paint[paint[2]] = count
        if count == 2:
            if prior and paint[2] == prior[0][2] + 1 and swap[3] == prior[-1][3] + 1:
                pairs.append((prior, cycle))
            previous = cycle
        if cpu:
            if any(len(e) != (12 if e[0] in ("compose", "swap") else 5)
                   or any(type(v) is not int or v < 0 for v in e[-2:]) for e in cycle):
                raise ValueError("Missing CPU clock")
            if any(y[i] < x[i] for x, y in zip(cycle, cycle[1:]) for i in (-2, -1)):
                raise ValueError("Nonmonotonic CPU clock")
            # Windows CPU clocks can be coarser than a frame. Sum paired deltas,
            # not per-frame percentiles. Process time includes the GUI thread.
            spans = [("paint_swap", paint, swap), ("compose_swap", compose, swap)]
            if count:
                spans.extend([("pre_scene", paint, cycle[1]), ("scene", cycle[1], cycle[-3]),
                              ("post_scene", cycle[-3], compose)])
            for label, left, right in spans:
                total = cpu_totals.setdefault(label, Counter())
                total.update(n=1, wall=right[1]-left[1], gui=right[-2]-left[-2],
                             process=right[-1]-left[-1])
        for index in range(count):
            head, tail = cycle[2 * index + 1:2 * index + 3]
            traversals.setdefault(f"{count}_pass_{index + 1}", []).append((tail[1] - head[1]) / 1e6)
        durations["paint_compose"].append((compose[1] - paint[1]) / 1e6)
        durations["paint_swap"].append((swap[1] - paint[1]) / 1e6)
        durations["compose_swap"].append((swap[1] - compose[1]) / 1e6)
        for idx, key in [(5, "present"), (6, "wait"), (8, "copy_submit")]:
            durations[key].append((swap[idx] - compose[idx]) / 1e6)
        passes[count] += 1
        if count:
            durations["pre_scene"].append((cycle[1][1] - paint[1]) / 1e6)
            durations["scene"].append((cycle[-3][1] - cycle[1][1]) / 1e6)
            durations["post_scene"].append((compose[1] - cycle[-3][1]) / 1e6)
        published = commits.get(swap[3])
        if published is not None and published >= compose[1]:
            durations["compose_commit"].append((published - compose[1]) / 1e6)
    # Include unmatched events too. A high count cannot prove distinct views.
    peaks = {kind: _peak_second(e[1] for e in events if e[0] == kind)
             for kind in ("paint", "swap", "commit")}
    result = dict(events=counts, scene_passes=passes, unmatched_swaps=counts["swap"] - matched,
                  peak_events_per_second=peaks,
                  traversal_ms={k: distribution(v) for k, v in traversals.items()},
                  ms={k: distribution(v) for k, v in durations.items()})
    # Per-cycle wall-time budget, not throughput and not a GPU/CPU lower bound.
    # Do not subtract two unrelated percentiles to estimate a removable cost.
    result["over_60hz_budget"] = {
        k: dict(n=len(durations[k]), over=sum(ms * 60 > 1000 for ms in durations[k]))
        for k in ("paint_swap", "paint_compose", "post_scene", "compose_swap")
    }
    if any("gl" in batch for batch in batches):
        result["gl"] = scene_queries(batches, by_paint)
    if pairs or any("read_ns" in row for row in batches):
        result["two_pass_cadence"] = _cadence(pairs, commits, batches)
    if cpu:
        result["cpu_mean_ms"] = {
            name: dict(n=t["n"], **{k: t[k] / (t["n"] * 1e6) for k in ("wall", "gui", "process")})
            for name, t in cpu_totals.items()}
    return result


def motion_delivery(data, sender_lines):
    """The lanes overlap. A missing motion ID is not proof of network loss."""
    writes, skipped = {}, set()
    for line in sender_lines:
        parts = line.split()
        if parts and parts[0].isdigit():
            parts = parts[1:]
        if not parts or parts[0] not in ("PDE-MOTION", "PDE-MOTION-DROP"):
            continue
        drop = parts[0] == "PDE-MOTION-DROP"
        if ((drop and (len(parts) != 3 or parts[-1] != "backlog"))
                or (not drop and (len(parts) != 6 or parts[2] not in ("0", "1")))
                or not all(x.isdecimal() for x in (parts[1:2] if drop else parts[1:]))):
            raise ValueError("Malformed motion sender record")
        frame = int(parts[1])
        if frame in writes or frame in skipped:
            raise ValueError("Repeated motion sender ID")
        if drop:
            skipped.add(frame)
        else:
            writes[frame] = tuple(map(int, parts[2:]))
    if not writes or not data.get("motionLane") or data.get("invalid"):
        raise ValueError("Incomplete motion run")
    flow = data["flow"]
    ages = []
    for key, row in flow.items():
        frame = int(key)
        base = row["base"]
        if (frame not in writes or row["id"] != frame or frame <= base
                or writes[frame][:2] != (int(not row.get("transient")), row["bytes"])
                or row["worker"] < row["header"]):
            raise ValueError("Unmatched motion frame")
        if base:
            ref = flow.get(str(base), {})
            ack = ref.get("submitted", ref.get("received", math.inf))
            if ref.get("transient") or not math.isfinite(ack) or ack > row["header"]:
                raise ValueError("Unconfirmed motion reference")
            ages.append(row["header"] - ack)
    result = dict(scope="entire_sender_log", backlog_drops=len(skipped), base_age_ms=distribution(ages))
    for name, flag in (("anchor", 1), ("motion", 0)):
        records = {k: v for k, v in writes.items() if v[0] == flag}
        result[name] = dict(sent=len(records), not_queued=sum(str(k) not in flow for k in records),
                            bytes=distribution(v[1] for v in records.values()),
                            encode_ms=distribution(v[2] / 1000 for v in records.values()),
                            write_ms=distribution(v[3] / 1000 for v in records.values()))
    return result


def delivery(data, sender_lines):
    """Join only by frame ID. Sender clocks are independent of the browser."""
    if data.get("protocol") == "portal-mask-br-v3-dual":
        return motion_delivery(data, sender_lines)
    fields = {"PDE-WRITE": 6, "PDE-CREDIT": 3, "PDE-RECEIPT": 1, "PDE-FEEDBACK": 2}
    by_id = {}
    for line in sender_lines:
        parts = line.split()
        if parts and parts[0].isdigit():
            parts = parts[1:]
        if not parts or parts[0] not in fields:
            continue
        name = parts[0]
        if len(parts) != fields[name] + 2 or not all(s.isdecimal() for s in parts[1:]):
            raise ValueError("Malformed sender sample")
        sample = by_id.setdefault(int(parts[1]), {})
        if name in sample:
            raise ValueError("Repeated sender sample")
        sample[name] = list(map(int, parts[2:]))
    start, end = data["start"], data["end"]
    if not math.isfinite(end - start) or end <= start or data.get("invalid"):
        raise ValueError("Invalid time window or trace")
    missing, slow, pending = Counter(), Counter(), Counter()
    turnover = []
    durations, encode, receipt, sent, ack_age, longest, tail, sizes = [], [], [], [], [], [], [], []
    last = -math.inf
    busy = 0
    protocol = data.get("protocol")
    for key, row in sorted(data["flow"].items(), key=lambda kv: int(kv[0])):
        frame = int(key)
        header, worker, chunks = row["header"], row["worker"], row["chunks"]
        times = [header, *(v[0] for v in chunks), worker]
        if (not chunks or not all(math.isfinite(t) for t in times) or header < last
                or any(a > b for a, b in zip(times, times[1:]))
                or any(type(n) is not int or n <= 0 for _, n in chunks)
                or sum(n for _, n in chunks) != row["bytes"] or row["size"] != row["bytes"]
                or row.get("id", frame) != frame):
            raise ValueError("Invalid fragment timeline or size")
        last = worker
        busy += max(0, min(end, worker) - max(start, header))
        if not start <= header < end:
            continue
        if protocol == "portal-mask-br-v3" and row["base"]:
            base = data["flow"].get(str(row["base"]), {})
            age = header - base.get("submitted", math.inf)
            if row["base"] >= frame or not math.isfinite(age) or age < 0:
                raise ValueError("Missing or unconfirmed reference")
            ack_age.append(age)
        durations.append(worker - header)
        sizes.append(row["bytes"])
        gaps = [b - a for a, b in zip(times, times[1:-1])]
        longest.append(max(gaps))
        tail.append(worker - times[-2])
        if worker - header > 100:
            i = gaps.index(max(gaps))
            where = ("single" if len(gaps) == 1 else "first" if i == 0 else
                     "last" if i == len(gaps) - 1 else "middle")
            slow[where] += 1
        sender = by_id.get(frame, {})
        missing.update(k for k in fields if k not in sender)
        if "PDE-WRITE" in sender:
            n, _, _, enc, _, write = sender["PDE-WRITE"]
            if n != row["bytes"]:
                raise ValueError("Sender and browser byte counts disagree")
            encode.append(enc / 1000)
            sent.append(write / 1000)
        if "PDE-CREDIT" in sender:
            pending[sender["PDE-CREDIT"][1]] += 1
        if "PDE-RECEIPT" in sender:
            receipt.append(sender["PDE-RECEIPT"][0] / 1000)
        if all(field in sender for field in fields):
            # Both intervals come from the Agent's monotonic clock. A receipt
            # does not free a buffer. The submission ACK must also be serviced.
            ack, service = sender["PDE-FEEDBACK"]
            if ack < sender["PDE-RECEIPT"][0]:
                raise ValueError("Submission precedes receipt")
            turnover.append((ack + service) / 1000)
    samples = [s for s in data["net"] if start <= s["t"] < end]
    rtt = [s["rtt"] * 1000 for s in samples if s.get("rtt") is not None]
    if any(not math.isfinite(v) or v < 0 for v in rtt):
        raise ValueError("Invalid RTT sample")
    # Demand at unchanged service times and frame sizes, not measured capacity.
    budget = None
    if turnover and not missing and protocol in ("portal-mask-br-v2", "portal-mask-br-v3"):
        mean = sum(turnover) / len(turnover)
        budget = dict(turnover_ms=distribution(turnover), mean_ms=mean,
                      mean_inflight_at_60=mean * 60 / 1000,
                      payload_mbps_at_60=sum(sizes) / len(sizes) * 60 * 8 / 1e6)
    return dict(headers=len(durations), missing_sender=missing, partial=bool(data.get("partial")),
                credit_budget=budget,
                protocol=protocol, pending=pending, over_100ms_by_largest_gap=slow,
                assembly_fraction=busy / (end - start), assembly_ms=distribution(durations),
                largest_fragment_gap_ms=distribution(longest), last_to_worker_ms=distribution(tail),
                bytes=distribution(sizes), payload_mbps=sum(sizes) * .008 / (end - start),
                encode_ms=distribution(encode), write_ms=distribution(sent),
                receipt_ms=distribution(receipt), base_ack_to_header_ms=distribution(ack_age),
                ice_rtt_ms=distribution(rtt), missing_rtt=len(samples) - len(rtt))


def video_startup(data, rows):
    """Times relative to trace start, not paired input-to-display latencies."""
    start, end = data["start"], data["end"]
    first = rows[0]
    head = first[0]
    result = {"callback_ms": head - start, "presented": first[1]}
    down = next((t for t, kind, _, *value in data.get("inputs", [])
                 if start <= t < end and kind == 2 and value == [1]), None)
    if down is not None:
        result["button_down_ms"] = down - start
    result["first_sample_over_threshold_ms"] = next(
        (r[0] - start for r in rows if r[2] is not None and r[2] > 30), None)
    if len(first) >= 9 and first[8] is not None:
        result["receive_ms"] = first[8] - start
        result["receive_to_callback_ms"] = head - first[8]
    active, idle = data.get("firstActive", {}), data.get("lastIdle", {})
    if active.get("presented") == first[1]:
        if active.get("presentation") is not None:
            result["presentation_ms"] = active["presentation"] - start
        if idle and idle["callback"] <= start and idle["presented"] < first[1]:
            result["idle_to_start_ms"] = start - idle["callback"]
            result["missed_callbacks_since_idle"] = first[1] - idle["presented"] - 1
            if active.get("rtp") is not None and idle.get("rtp") is not None:
                result["rtp_gap_ms"] = ((active["rtp"] - idle["rtp"]) % (1 << 32)) / 90
        result["keyframe_requests_ms"] = [
            e[0] - start for e in data.get("events", [])
            if e[1] == "request_keyframe" and start <= e[0] < head]
    # getStats and playback quality are asynchronous counters, not queue depth.
    # The first callback can precede a long stall. Include later polls too.
    before = data["before"]
    counters = ("framesDecoded", "videoTotal")
    if all(type(before.get(k)) is int for k in counters):
        polls = [s for s in data["net"]
                 if start <= s["t"] <= s.get("completed", math.inf) < min(end, start + 3000)
                 and all(type(s.get(k)) is int and s[k] >= before[k] for k in counters)]
        if polls:
            peak = max(polls, key=lambda s: s["framesDecoded"] - s["videoTotal"])
            result["peak_counter_gap_first_3s"] = dict(
                completed_ms=peak["completed"] - start, polls=len(polls),
                decoded_delta=peak["framesDecoded"] - before["framesDecoded"],
                video_delta=peak["videoTotal"] - before["videoTotal"])
    # A getStats() call can straddle the callback. Old traces recorded only
    # the request time, so mark those snapshots explicitly as estimates.
    polls = [s for s in data["net"] if start <= s["t"] <= s.get("completed", s["t"]) < head]
    if polls:
        last = max(polls, key=lambda s: s["t"])
        result["last_poll"] = dict(
            requested_ms=last["t"] - start,
            completed_ms=last["completed"] - start if "completed" in last else None,
            delta={k: last[k] - data["before"][k] for k in (
                "framesReceived", "framesDecoded", "framesRendered", "framesDropped",
                "videoTotal", "videoDropped", "keyFramesDecoded", "freezeCount")
                if last.get(k) is not None and data["before"].get(k) is not None})
    return result


def browser(data):
    a, b = data["before"], data["after"]
    start, end = data["start"], data["end"]
    rows = [r for r in data["frames"] if start <= r[0] < end]
    if (data.get("invalid") or not rows or not all(r[5] is True for r in rows)
            or any(s["rtc"] != "connected" or not s["focused"] or s.get("dtls") != "connected"
                   for s in [a, b] + [s for s in data["net"] if start <= s["t"] < end])):
        raise ValueError("Invalid foreground or connection, or no frame callback")
    mode = "rgb" if data.get("rgbCount") else data.get("videoProbe", "main")
    if mode not in ("main", "count", "worker", "rgb") or not math.isfinite(end - start) or end - start < 1000:
        raise ValueError("Invalid probe or movement window")
    pending = data.get("pendingSamples", 0)
    if any(type(n) is not int or n < 0 for n in (pending, data.get("skippedSamples", 0))):
        raise ValueError("Invalid sample counter")
    if any(y[0] < x[0] or y[1] <= x[1] for x, y in zip(rows, rows[1:])):
        raise ValueError("Non-monotonic presentation")
    missing = sum(r[2] is None for r in rows)
    if mode == "worker" and any(r[2] is not None and (len(r) < 11 or not all(
            type(t) in (float, int) and math.isfinite(t) and t >= 0 for t in r[9:11])) for r in rows):
        raise ValueError("Missing worker timing")
    if mode == "count" and missing != len(rows):
        raise ValueError("Count probe contains pixel samples")
    if mode != "count" and any(r[2] is not None and (type(r[2]) is not int or not 0 <= r[2] <= 128*72) for r in rows):
        raise ValueError("Invalid pixel sample")
    # Legacy traces have no finish marker. Never upgrade a running or incomplete
    # worker trace to measured motion, even if a late reply filled the last row.
    status = data.get("sampleStatus", "running" if mode == "worker" else "complete")
    if status not in ("running", "complete", "timeout", "skipped", "error", "count"):
        raise ValueError("Invalid probe status")
    if data.get("probeError"):
        status = "error"
    elif status == "complete":
        if pending:
            status = "timeout"
        elif data.get("skippedSamples") or (mode != "count" and missing):
            status = "skipped"
        elif mode == "count":
            status = "count"
    result = dict(seconds=(end - start) / 1000, metric="callbacks_only", sample_status=status)
    if mode != "count" and status == "complete":
        result.update(motion([r[0] - start for r in rows if r[2] > 30], end - start))
        result["metric"] = "sampled_changes"
    result.update(probe=mode, callbacks=len(rows), callbacks_per_s=len(rows) / result["seconds"],
                  moves_per_s=data["moves"] / result["seconds"],
                  skipped_samples=data.get("skippedSamples", 0), pending_samples=pending,
                  missing_samples=missing if mode != "count" else None,
                  probe_ms=distribution(r[4] for r in rows),
                  moves=data["moves"], long_tasks=sum(start <= t < end for t, _ in data["long"]))
    if mode == "worker":
        result["worker_ms"] = distribution(r[9] for r in rows if r[2] is not None)
        result["sample_roundtrip_ms"] = distribution(r[10] for r in rows if r[2] is not None)
    if mode != "rgb":
        result["presented_gaps"] = sum(max(0, y[1] - x[1] - 1) for x, y in zip(rows, rows[1:]))
        result["complete_sampling"] = result["metric"] == "sampled_changes" and not result["presented_gaps"]
    if not data.get("rgbCount"):
        result["video_startup"] = video_startup(data, rows)
        result["callback_cadence"] = motion([r[0] - start for r in rows], end - start)
    result["delta"] = {k: b[k] - a[k] for k in (
        "packetsLost", "framesDropped", "framesReceived", "framesDecoded", "freezeCount",
        "nackCount", "pliCount", "bytesReceived", "bytes", "packetsReceived", "keyFramesDecoded",
        "jitterBufferDelay", "jitterBufferEmittedCount") if k in a and k in b}
    packets = [v for v in data["flow"].values() if start <= v["header"] < end]
    if packets:
        packets.sort(key=lambda r: r["header"])
        if data.get("protocol") == "portal-mask-br-v3-dual":
            if not data.get("motionLane"):
                raise ValueError("Missing motion channel")
            result["dual"] = {
                "motion_decodes_queued": sum(bool(r.get("transient")) for r in packets),
                "anchor_decodes_queued": sum(not r.get("transient") for r in packets),
                "anchor_retained_only": sum("received" in r for r in packets),
                "anchor_submitted": sum("submitted" in r for r in packets),
                "anchor_assembly_ms": distribution(r["worker"] - r["header"] for r in packets if not r.get("transient")),
                "anchor_bytes": distribution(r["bytes"] for r in packets if not r.get("transient")),
                "assembly_ms": distribution(r["worker"] - r["header"] for r in packets if r.get("transient")),
                "bytes": distribution(r["bytes"] for r in packets if r.get("transient")),
            }
            return result
        result["rgb"] = dict(
            bytes=distribution(r["bytes"] for r in packets),
            header_spacing_ms=distribution(y["header"] - x["header"]
                                           for x, y in zip(packets, packets[1:])),
            assembly_ms=distribution(r["worker"] - r["header"] for r in packets),
            worker_to_ack_ms=distribution(r["submitted"] - r["worker"]
                                          for r in packets if "submitted" in r),
            missing_receipts=sum("received" not in r for r in packets),
            missing_submissions=sum("submitted" not in r for r in packets))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix", type=Path, help="run path without -trace.json or .jsonl")
    parser.add_argument("--sender", action="store_true", help="join -sender.txt by frame ID")
    args = parser.parse_args()
    base = str(args.prefix)
    with open(base + ".jsonl", encoding="utf8") as f:
        native = phases([json.loads(line) for line in f])
    with open(base + "-trace.json", encoding="utf8") as f:
        trace = json.load(f)
    report = dict(application=native, browser=browser(trace))
    if args.sender:
        with open(base + "-sender.txt", encoding="utf-8-sig") as f:
            report["delivery"] = delivery(trace, f)
    print(json.dumps(report, indent=2))
