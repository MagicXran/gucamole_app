"""Verify discrete application poses against full-window readbacks, not display FPS."""
import argparse
import hashlib
import json
import zlib
from pathlib import Path

from scripts.mesa_present_lab.check_series import compare

SIZE = 1920 * 1080 * 4
LATTICE = bytes((v + 2) // 5 * 5 for v in range(256))


def canvas_hash(bgra):
    """Independent reference for the mode-137 RGB tolerance and channel order."""
    rgba = bytearray(len(bgra))
    for i in range(3):
        rgba[i::4] = bgra[2 - i::4].translate(LATTICE)
    rgba[3::4] = b"\xff" * (len(bgra) // 4)
    return hashlib.sha256(rgba).hexdigest()


def ordered(expected, observations, label):
    # Restoring an earlier state still requires another submission.
    remaining = iter(observations)
    for i, digest in enumerate(expected, 1):
        if digest not in remaining:
            raise ValueError(f"{label}: missing or reordered image {i}")


def verify(folder, cached):
    def load(stem):
        return json.loads((folder / (stem + ".json")).read_text(encoding="utf-8-sig"))

    def require(test, why):
        if not test:
            raise ValueError(f"{folder.name}: {why}")

    require(load("bounds") == [[0, 0, 1920, 1080, 1]] * 2, "not full size")
    roots = load("roots")
    expected = ["SoFCSelectionRoot", "2", "1" if cached else "2"]
    require(roots and all(row == expected for row in roots), "unexpected cache mode")
    present, browser, source = load("present"), load("browser"), load("source")
    require([row[0] for row in source] == [row[0] for row in present["reads"]], "read sequence")
    published = {seq: digest for seq, _, digest in source}
    checks = browser["checks"]
    require(checks and len(checks) == len(browser["frames"]), "incomplete Canvas readback")
    ordered(checks, published.values(), f"{folder.name} Canvas")
    require(checks[-1] == source[-1][2], "missing final image")

    angles = [row[0] for row in load("moments")]
    require(angles == [11 * min(i, 20) for i in range(1, 31)], "unexpected pose series")
    refs = present["reference"]
    require(len(refs) == len(angles), "incomplete references")
    previous, poses, quantized = 0, [], []
    for i, (pose, seq, equal, digest) in enumerate(refs, 1):
        require(pose == i and previous < seq and equal is True, f"reference {i}")
        previous = seq
        reader = zlib.decompressobj()
        with (folder / f"pose{i:02d}.z").open("rb") as stream:
            raw = reader.decompress(stream.read(SIZE + 65536), SIZE + 1)
            require(reader.eof and not reader.unused_data and not stream.read(1)
                    and len(raw) == SIZE, f"invalid image {i}")
        require(hashlib.sha256(raw).hexdigest() == digest, f"source mismatch {i}")
        value = canvas_hash(raw)
        require(published.get(seq) == value, f"wrong quantization at {i}")
        poses.append(digest)
        quantized.append(value)
    require(len(set(quantized[:20])) == 20, "duplicate rotation")
    require(all(a != b for a, b in zip(quantized[19:], quantized[20:])), "unchanged edit")
    ordered(quantized, checks, f"{folder.name} poses")
    require(quantized[-1] == checks[-1], "wrong final edit")
    require(poses[19] == poses[21] == poses[23], "material or visibility not restored")
    require(poses[26:28] == poses[28:30], "redo or undo not restored")
    return poses, len(checks), len(roots)


def verify_pair(baseline, candidate):
    compare([baseline, candidate])
    original, a, objects = verify(baseline, False)
    modified, b, other = verify(candidate, True)
    if objects != other:
        raise ValueError("object count changed")
    for i, (left, right) in enumerate(zip(original, modified, strict=True), 1):
        if left != right:
            raise ValueError(f"application pixels differ at pose {i}")
    return dict(identical_poses=len(original), baseline_canvas=a, candidate_canvas=b)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_pair(args.baseline, args.candidate)))
