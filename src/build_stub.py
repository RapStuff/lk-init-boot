#!/usr/bin/env python3
"""Assemble src/init_boot_stub.S into raw bytes linked at lk+0x089940."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
CAVE_ADDR = 0x89940
CAVE_MAX_SIZE = 0x8A000 - CAVE_ADDR  # 1728 bytes (keep strictly inside .text RX page)


def build_stub() -> tuple[bytes, dict[str, int]]:
    with tempfile.TemporaryDirectory(prefix="lk_init_boot_stub_") as tmp:
        tmp_path = Path(tmp)
        obj = tmp_path / "stub.o"
        elf = tmp_path / "stub.elf"
        raw = tmp_path / "stub.bin"

        subprocess.run(
            [
                "clang",
                "--target=aarch64-none-elf",
                "-ffreestanding",
                "-nostdlib",
                "-fno-pic",
                "-c",
                str(SRC_DIR / "init_boot_stub.S"),
                "-o",
                str(obj),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ld.lld",
                "-T",
                str(SRC_DIR / "stub.ld"),
                "-o",
                str(elf),
                str(obj),
            ],
            check=True,
        )
        subprocess.run(
            [
                "llvm-objcopy",
                "-O",
                "binary",
                str(elf),
                str(raw),
            ],
            check=True,
        )

        # Read entry symbol addresses
        nm_out = subprocess.check_output(["llvm-objdump", "-t", str(elf)], text=True)
        syms: dict[str, int] = {}
        for line in nm_out.splitlines():
            parts = line.split()
            if len(parts) >= 6 and parts[-1] in (
                "hook_get_ramdisk_size",
                "hook_copy_generic_ramdisk",
                "hook_fastboot_publish",
                "init_boot_probe",
                "str_part_fmt",
            ):
                syms[parts[-1]] = int(parts[0], 16)

        blob = raw.read_bytes()
        assert len(blob) <= CAVE_MAX_SIZE, f"Stub too large: {len(blob)} > {CAVE_MAX_SIZE}"
        return blob, syms


def main() -> int:
    blob, syms = build_stub()
    print(f"Stub size: {len(blob)} bytes (0x{len(blob):x}) / max {CAVE_MAX_SIZE} bytes (0x{CAVE_MAX_SIZE:x})")
    for k, v in sorted(syms.items(), key=lambda kv: kv[1]):
        print(f"  {k:28s} @ 0x{v:05x} (offset +0x{v - CAVE_ADDR:x})")
    print(f"STUB_HEX = {blob.hex()!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
