"""Offline CPU experiment, NOT a transport or display FPS test.

From the repo root with GCC, Python brotli and LZ4 sources:
gcc -O3 -msse2 -shared scripts/pde_wasm/temporal_mask.c stream-agent/native/rgb.c \
    "$PDE_LZ4_DIR/lz4.c" -o mask.dll
python scripts/pde_wasm/bench_temporal.py mask.dll sample.rgb --quality 6

Use a trusted, verified rgb_replay --export file. RGB errors are relative to
its decoded pixels. The input must itself be lossless for a source comparison.
"""
import argparse
import ctypes as c
import hashlib
import json
import struct
import time
from pathlib import Path

import brotli

N = 1920 * 1080
MASK = N // 8
CAP = MASK + 3 * N
BLACK = b"\0\0\0\xff" * N
LATTICE = bytes((v + 2) // 5 * 5 for v in range(256))


def frames(lib, path, digest):
    scratch = c.create_string_buffer(N * 5)
    raw = c.create_string_buffer(N * 17 // 4)
    with path.open("rb") as stream:
        for seq in range(1, 301):
            header = stream.read(12)
            size, frame_id, unpacked = struct.unpack("<III", header)
            if not (9 <= size <= 1458333 and frame_id == seq and N // 16 < unpacked <= len(raw)):
                raise ValueError(f"invalid packet header at {seq}")
            data = stream.read(size - 8)
            if len(data) != size - 8 or lib.LZ4_decompress_safe(data, raw, len(data), unpacked) != unpacked:
                raise ValueError(f"invalid LZ4 packet at {seq}")
            if lib.rgb_decode(scratch, raw, unpacked):
                raise ValueError(f"invalid RGB data at {seq}")
            digest.update(header)
            digest.update(data)
            yield scratch
        if stream.read(1):
            raise ValueError("extra bytes after 300 frames")


def run(args):
    lib = c.CDLL(str(args.library.resolve(strict=True)))
    encoder = c.create_string_buffer(BLACK, len(BLACK))
    decoder = c.create_string_buffer(BLACK, len(BLACK))
    packet = c.create_string_buffer(CAP)
    digest = hashlib.sha256()
    records = []
    for i, src in enumerate(frames(lib, args.source, digest)):
        start = time.perf_counter_ns()
        if i % args.refresh == 0:
            encoder.raw = BLACK
        size = lib.mask_pack(src, encoder, packet)
        if not MASK <= size <= CAP:
            raise ValueError("invalid mask size")
        block = brotli.compress(packet[:size], quality=args.quality)
        middle = time.perf_counter_ns()
        if i % args.refresh == 0:
            decoder.raw = BLACK
        data = brotli.decompress(block)
        if lib.mask_unpack(data, len(data), decoder):
            raise ValueError(f"invalid mask at frame {i+1}")
        end = time.perf_counter_ns()
        # Independent scalar oracle, including all unchanged pixels and alpha.
        if decoder.raw != src[:4*N].translate(LATTICE) or decoder.raw != encoder.raw:
            raise ValueError(f"reference mismatch at frame {i+1}")
        if i == 0:
            if lib.mask_unpack(data, len(data)-1, decoder) != -1 or decoder.raw != encoder.raw:
                raise ValueError("truncated mask changed the previous frame")
        records.append((len(block), (middle-start)/1e6, (end-middle)/1e6))
    lengths, encode, decode = zip(*records)
    return dict(source_sha256=digest.hexdigest(), quality=args.quality, refresh=args.refresh,
                max_error_bound=max(abs(i-v) for i, v in enumerate(LATTICE)),
                payload_mbps_60=sum(lengths)*8/5e6, bytes_p95=sorted(lengths)[284],
                encode_p95_ms=sorted(encode)[284], decode_p95_ms=sorted(decode)[284],
                samples=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("--quality", type=int, choices=range(12), default=6)
    parser.add_argument("--refresh", type=int, choices=range(1, 301), default=300,
                        metavar="1..300", help="period of independent frames")
    print(json.dumps(run(parser.parse_args())))
