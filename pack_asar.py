#!/usr/bin/env python3
"""
ASAR Archive Packer
Packs a directory into Electron's .asar archive format.

Author: GalTransl-TyranoScript Project
"""

import json
import struct
import argparse
from pathlib import Path


def align4(n: int) -> int:
    """Align to 4-byte boundary."""
    return (n + 3) & ~3


def build_header(source_dir: Path):
    """
    Build the ASAR header by scanning the directory tree.

    Returns:
        (header_dict, file_list) where file_list is [(relative_path, size)]
        ordered by their offset in the archive.
    """
    file_list = []
    offset = 0

    def scan_dir(dir_path: Path, rel_base: Path):
        nonlocal offset
        result = {'files': {}}

        # Sort entries for deterministic output
        entries = sorted(dir_path.iterdir(), key=lambda p: p.name)

        for entry in entries:
            rel_path = entry.relative_to(source_dir)

            if entry.is_dir():
                result['files'][entry.name] = scan_dir(entry, rel_base)
            elif entry.is_file():
                size = entry.stat().st_size
                result['files'][entry.name] = {
                    'size': size,
                    'offset': str(offset)
                }
                file_list.append((entry, size))
                offset += size

        return result

    header = scan_dir(source_dir, source_dir)
    return header, file_list


def pack_asar(source_dir: Path, output_path: Path):
    """
    Pack a directory into an ASAR archive.
    """
    print(f"Packing: {source_dir}")
    print(f"Output:  {output_path}")

    # Build header
    header, file_list = build_header(source_dir)
    header_json = json.dumps(header, separators=(',', ':'), ensure_ascii=False)
    header_bytes = header_json.encode('utf-8')
    str_len = len(header_bytes)

    # Build header pickle buffer:
    # [uint32 payload_size][uint32 str_len][str_bytes][padding]
    payload_size = 4 + str_len
    padded_payload_size = align4(payload_size)
    header_pickle_buf = struct.pack('<II', payload_size, str_len) + \
        header_bytes + b'\0' * (padded_payload_size - payload_size)
    header_buf_size = 4 + padded_payload_size  # includes the payload_size field

    # Actually, header_pickle_buf should be:
    # [uint32 payload_size] + [uint32 str_len] + [str_bytes] + [padding]
    # Total size = 4 + padded(4 + str_len) = 4 + align4(4 + str_len)
    inner_content_size = 4 + str_len  # str_len field + str bytes
    padded_inner = align4(inner_content_size)
    header_pickle_buf = struct.pack('<I', inner_content_size) + \
        struct.pack('<I', str_len) + header_bytes + \
        b'\0' * (padded_inner - inner_content_size)
    header_buf_size = len(header_pickle_buf)

    # Write output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, 'wb') as f:
        # Outer pickle: payload_size=4, then uint32 header_buf_size
        f.write(struct.pack('<II', 4, header_buf_size))

        # Header pickle buffer
        f.write(header_pickle_buf)

        # File data
        for file_path, size in file_list:
            with open(file_path, 'rb') as src:
                data = src.read(size)
                f.write(data)

    total_size = output_path.stat().st_size
    print(f"Packed {len(file_list)} files ({total_size:,} bytes)")


def main():
    parser = argparse.ArgumentParser(
        description='Pack a directory into an ASAR archive')
    parser.add_argument('source_dir', type=Path,
                        help='Source directory to pack')
    parser.add_argument('-o', '--output', type=Path,
                        default=Path('resources_translated/app.asar'),
                        help='Output .asar file path '
                             '(default: resources_translated/app.asar)')

    args = parser.parse_args()

    if not args.source_dir.exists():
        print(f"Error: Directory not found: {args.source_dir}")
        return 1

    if not args.source_dir.is_dir():
        print(f"Error: Not a directory: {args.source_dir}")
        return 1

    pack_asar(args.source_dir, args.output)
    return 0


if __name__ == '__main__':
    exit(main())
