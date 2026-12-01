#!/usr/bin/env python3
"""Convert little-endian KITTI XYZI float32 records to RTL $readmemb words."""
import argparse
import hashlib
import json
from pathlib import Path
import struct


def convert(source: Path, destination: Path) -> dict:
    raw = source.read_bytes()
    if not raw or len(raw) % 16:
        raise ValueError("KITTI input must contain complete 16-byte XYZI records")
    if source.resolve() == destination.resolve():
        raise ValueError("Input and output must be different files")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="ascii", newline="\n") as stream:
            for index, words in enumerate(struct.iter_unpack("<4I", raw)):
                if any(word & 0x7f800000 == 0x7f800000 for word in words):
                    raise ValueError(f"NaN/Inf in point {index}")
                # Preserve all 32-bit float patterns, including negative zero.
                # RTL: x[127:96], y[95:64], z[63:32], intensity[31:0].
                stream.write("".join(f"{word:032b}" for word in words) + "\n")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return {"source": str(source.resolve()), "output": str(destination.resolve()),
            "source_bytes": len(raw), "points": len(raw) // 16,
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "packing": "little-endian float32 XYZI -> {x,y,z,intensity}, x at bits 127:96",
            "point_order": "unchanged"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        info = convert(args.source, args.destination)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"ERROR: {exc}\n")
    args.destination.with_suffix(".json").write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
