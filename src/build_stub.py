#!/usr/bin/env python3
"""Assemble KJ7 LK2 code-cave stubs into raw AArch64 machine code."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent

CAVE_ADDR = 0x89940
CAVE_MAX_SIZE = 0x8A000 - CAVE_ADDR  # 1728 bytes (RX .text cave)

DECOMP_CAVE_ADDR = 0x01880
DECOMP_CAVE_MAX_SIZE = 0x02400 - DECOMP_CAVE_ADDR  # 2944 bytes (RX .text cave)


def _assemble(asm_name: str, ld_name: str, max_size: int, sym_names: tuple[str, ...]) -> tuple[bytes, dict[str, int]]:
    with tempfile.TemporaryDirectory(prefix="lk_stub_") as tmp:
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
                str(SRC_DIR / asm_name),
                "-o",
                str(obj),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ld.lld",
                "-T",
                str(SRC_DIR / ld_name),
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

        nm_out = subprocess.check_output(["llvm-objdump", "-t", str(elf)], text=True)
        syms: dict[str, int] = {}
        for line in nm_out.splitlines():
            parts = line.split()
            if len(parts) >= 6 and parts[-1] in sym_names:
                syms[parts[-1]] = int(parts[0], 16)

        blob = raw.read_bytes()
        assert len(blob) <= max_size, f"{asm_name} too large: {len(blob)} > {max_size}"
        return blob, syms


def build_stub() -> tuple[bytes, dict[str, int]]:
    """Build the init_boot ramdisk + fastboot stub (lk+0x089940)."""
    return _assemble(
        "init_boot_stub.S",
        "stub.ld",
        CAVE_MAX_SIZE,
        (
            "hook_get_ramdisk_size",
            "hook_copy_generic_ramdisk",
            "hook_fastboot_publish",
            "init_boot_probe",
            "str_part_fmt",
        ),
    )


def build_decompress_stub() -> tuple[bytes, dict[str, int]]:
    """Build the multi-format kernel decompression stub (lk+0x001880)."""
    return _assemble(
        "decompress_stub.S",
        "decompress_stub.ld",
        DECOMP_CAVE_MAX_SIZE,
        (
            "hook_decompress_kernel",
            "lz4_decode_block",
            "str_legacy",
        ),
    )


def main() -> int:
    blob, syms = build_stub()
    print(f"[init_boot] Stub size: {len(blob)} bytes (0x{len(blob):x}) / max {CAVE_MAX_SIZE} bytes (0x{CAVE_MAX_SIZE:x})")
    for k, v in sorted(syms.items(), key=lambda kv: kv[1]):
        print(f"  {k:28s} @ 0x{v:05x} (offset +0x{v - CAVE_ADDR:x})")
    print(f"KJ7_STUB_HEX = {blob.hex()!r}\n")

    dblob, dsyms = build_decompress_stub()
    print(f"[decompress] Stub size: {len(dblob)} bytes (0x{len(dblob):x}) / max {DECOMP_CAVE_MAX_SIZE} bytes (0x{DECOMP_CAVE_MAX_SIZE:x})")
    for k, v in sorted(dsyms.items(), key=lambda kv: kv[1]):
        print(f"  {k:28s} @ 0x{v:05x} (offset +0x{v - DECOMP_CAVE_ADDR:x})")
    print(f"KJ7_DECOMPRESS_STUB_HEX = {dblob.hex()!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
