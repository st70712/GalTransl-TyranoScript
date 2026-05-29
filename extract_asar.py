#!/usr/bin/env python3
"""
ASAR Archive Extractor
Extracts files from Electron's .asar archive format.

The ASAR format uses Chromium's Pickle serialization:
- Bytes 0-3: uint32 LE (always 4) - outer pickle payload size
- Bytes 4-7: uint32 LE - header pickle buffer size
- Bytes 8+: header pickle buffer containing JSON header string
- After header: concatenated file data

Author: GalTransl-TyranoScript Project
"""

import json
import struct
import argparse
from pathlib import Path


def align4(n: int) -> int:
    """Align to 4-byte boundary."""
    return (n + 3) & ~3


def read_asar_header(filepath: Path):
    """
    Read and parse the ASAR archive header.

    Returns:
        (header_dict, data_offset, file_handle)
    """
    f = open(filepath, 'rb')

    # Read outer pickle: 4 bytes payload_size (always 4) + 4 bytes value
    buf = f.read(8)
    if len(buf) < 8:
        f.close()
        raise ValueError("File too small to be a valid ASAR archive")

    _outer_payload_size, header_buf_size = struct.unpack('<II', buf)

    # Read the header pickle buffer
    header_pickle_buf = f.read(header_buf_size)
    if len(header_pickle_buf) < 8:
        f.close()
        raise ValueError("Invalid header pickle buffer")

    # Parse header pickle: 4 bytes payload_size + 4 bytes str_len + str_bytes
    _payload_size = struct.unpack('<I', header_pickle_buf[0:4])[0]
    str_len = struct.unpack('<I', header_pickle_buf[4:8])[0]
    header_json = header_pickle_buf[8:8 + str_len].decode('utf-8')

    # Data starts right after the header section
    data_offset = 8 + header_buf_size

    header = json.loads(header_json)
    return header, data_offset, f


def extract_files(header: dict, base_path: Path, f, data_offset: int,
                  current_path: Path = None):
    """
    Recursively extract files from the ASAR archive.
    """
    if current_path is None:
        current_path = base_path

    files = header.get('files', {})

    for name, entry in files.items():
        entry_path = current_path / name

        if 'files' in entry:
            # It's a directory
            entry_path.mkdir(parents=True, exist_ok=True)
            extract_files(entry, base_path, f, data_offset, entry_path)
        else:
            # It's a file
            if entry.get('unpacked'):
                # Unpacked files are stored outside the archive
                continue

            size = entry.get('size', 0)
            offset = int(entry.get('offset', '0'))

            # Read file data
            f.seek(data_offset + offset)
            file_data = f.read(size)

            # Write file
            entry_path.parent.mkdir(parents=True, exist_ok=True)
            with open(entry_path, 'wb') as out_f:
                out_f.write(file_data)


def extract_asar(asar_path: Path, output_dir: Path):
    """
    Extract an ASAR archive to a directory.
    """
    print(f"Extracting: {asar_path}")
    print(f"Output dir: {output_dir}")

    header, data_offset, f = read_asar_header(asar_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    extract_files(header, output_dir, f, data_offset)
    f.close()

    # Count extracted files
    file_count = sum(1 for _ in output_dir.rglob('*') if _.is_file())
    print(f"Extracted {file_count} files")


def main():
    parser = argparse.ArgumentParser(
        description='Extract files from an ASAR archive')
    parser.add_argument('asar_file', type=Path,
                        help='Path to the .asar file')
    parser.add_argument('-o', '--output', type=Path, default=Path('Game'),
                        help='Output directory (default: Game)')

    args = parser.parse_args()

    if not args.asar_file.exists():
        print(f"Error: File not found: {args.asar_file}")
        return 1

    extract_asar(args.asar_file, args.output)
    return 0


if __name__ == '__main__':
    exit(main())
