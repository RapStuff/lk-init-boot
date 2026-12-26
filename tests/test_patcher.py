#!/usr/bin/env python3
"""Automated verification tests for lk-init-boot."""

from __future__ import annotations

import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import build_stub
import patch_lk_init_boot as patcher

DEFAULT_LK = Path("/home/rapli/Documents/TECNO-KJ7-SRC/device/tecno/kj7/prebuilt-images/lk.img")

EXPECTED_LK_TARGETS = {
    0x04D44,  # fastboot_publish
    0x06460,  # publish_attributes
    0x09B6C,  # get_header_version
    0x09FE4,  # get_boot_ramdisk_addr
    0x0A13C,  # get_boot_ramdisk_size
    0x0A1C8,  # get_vendor_ramdisk_size
    0x0A338,  # get_ramdisk_size
    0x14DBC,  # get_suffix
    0x651C4,  # bio_close
    0x65234,  # bio_open_by_label
    0x652C0,  # bio_read
    0x6646C,  # malloc
    0x6659C,  # free
    0x66B58,  # snprintf
    0x6780C,  # dprintf
    0x68188,  # memcpy
    0x68638,  # memcmp
}


def make_elf64_aarch64(blob: bytes) -> bytes:
    ehdr_sz, shdr_sz = 64, 64
    shstrtab = b"\x00.text\x00.shstrtab\x00"
    text_off = ehdr_sz
    shstr_off = text_off + len(blob)
    pad = (-shstr_off - len(shstrtab)) & 7
    shoff = shstr_off + len(shstrtab) + pad
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        2, 183, 1, 0, 0, shoff, 0, ehdr_sz, 0, 0, shdr_sz, 3, 2,
    )
    sh0 = b"\x00" * 64
    sh1 = struct.pack("<IIQQQQIIQQ", 1, 1, 6, 0, text_off, len(blob), 0, 0, 4, 0)
    sh2 = struct.pack("<IIQQQQIIQQ", 7, 3, 0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    return ehdr + blob + shstrtab + (b"\x00" * pad) + sh0 + sh1 + sh2


def main() -> int:
    lk_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_LK
    assert lk_path.is_file(), f"Missing LK image: {lk_path}"

    dev = patcher.DEVICES["kj7"]

    # 1. Stub rebuild matches embedded bytes & entry points exactly
    blob, syms = build_stub.build_stub()
    assert blob == dev["stub"], "Embedded stub bytes differ from freshly assembled src/init_boot_stub.S!"
    assert syms["hook_get_ramdisk_size"] == dev["hook_size_entry"]
    assert syms["hook_copy_generic_ramdisk"] == dev["hook_copy_entry"]
    assert syms["hook_fastboot_publish"] == dev["hook_fb_entry"]
    for var in (
        b"has-slot:init_boot",
        b"partition-size:init_boot_a",
        b"partition-size:init_boot_b",
        b"partition-type:init_boot_a",
        b"partition-type:init_boot_b",
    ):
        assert var in blob, f"Missing fastboot variable string in stub: {var!r}"
    print(f"[PASS] Stub matches src/init_boot_stub.S byte-for-byte ({len(blob)} bytes)")

    with tempfile.TemporaryDirectory(prefix="test_lk_init_boot_") as tmp:
        tmp_path = Path(tmp)
        out_img = tmp_path / "lk-initboot.img"

        # 2. Patch temp copy of Fenrir-patched lk.img
        res = subprocess.run(
            [sys.executable, str(ROOT / "patch_lk_init_boot.py"), str(lk_path), "-o", str(out_img)],
            capture_output=True, text=True,
        )
        assert res.returncode == 0, f"Patch failed: {res.stderr}"
        print("[PASS] Patch succeeded")

        # 3. Verify mode passes
        res = subprocess.run(
            [sys.executable, str(ROOT / "patch_lk_init_boot.py"), "--verify", str(out_img)],
            capture_output=True, text=True,
        )
        assert res.returncode == 0, f"Verify failed: {res.stderr}"
        print("[PASS] --verify passed")

        # 4. Re-patching must fail cleanly
        res = subprocess.run(
            [sys.executable, str(ROOT / "patch_lk_init_boot.py"), str(out_img), "-o", str(tmp_path / "again.img")],
            capture_output=True, text=True,
        )
        assert res.returncode != 0 and "already patched" in res.stderr.lower()
        print("[PASS] Re-patch rejected cleanly")

        # 5. Synthetic stock image (no Fenrir bypass) must be rejected
        stock_img = tmp_path / "stock.img"
        raw = bytearray(lk_path.read_bytes())
        raw[0x200 : 0x208] = patcher.SEC_VFY_STOCK
        stock_img.write_bytes(raw)
        res = subprocess.run(
            [sys.executable, str(ROOT / "patch_lk_init_boot.py"), str(stock_img), "-o", str(tmp_path / "stock-out.img")],
            capture_output=True, text=True,
        )
        assert res.returncode != 0 and "fenrir" in res.stderr.lower()
        print("[PASS] Stock (non-Fenrir) image rejected cleanly")

        # 6. Disassemble patched hooks + stub and verify EVERY branch target & no udf/unknown
        patched_raw = out_img.read_bytes()
        orig_raw = lk_path.read_bytes()
        lk_off, lk_dsize, _, _, _ = patcher.parse_lk_container(patched_raw)
        orig_lk = orig_raw[lk_off : lk_off + lk_dsize]
        lk = patched_raw[lk_off : lk_off + lk_dsize]

        # Tachikoma fastboot patch site at lk+0x00a68c must be byte-identical
        assert lk[0xA678:0xA698] == orig_lk[0xA678:0xA698], "Tachikoma fastboot region was modified!"
        print("[PASS] Tachikoma fastboot patch site (lk+0x00a678..0x00a698) untouched")

        elf_path = tmp_path / "patched_lk.elf"
        elf_path.write_bytes(make_elf64_aarch64(lk))

        # Check stub code section ends before rodata string "init_boot%s"
        rodata_off = dev["cave_off"] + blob.index(b"init_boot%s")
        dis_stub = subprocess.check_output(
            ["llvm-objdump", "-d", f"--start-address={hex(dev['cave_off'])}", f"--stop-address={hex(rodata_off)}", str(elf_path)],
            text=True,
        )
        assert "udf" not in dis_stub and "<unknown>" not in dis_stub, "Invalid instruction found in stub!"

        stub_start = dev["cave_off"]
        stub_end = rodata_off
        ext_targets = set()
        for line in dis_stub.splitlines():
            m = re.search(r'\b(bl|b)\s+(0x[0-9a-fA-F]+)', line)
            if m:
                tgt = int(m.group(2), 16)
                if not (stub_start <= tgt < stub_end):
                    ext_targets.add(tgt)

        unexpected = ext_targets - EXPECTED_LK_TARGETS
        assert not unexpected, f"Unexpected external branch targets in stub: {[hex(x) for x in unexpected]}"
        print(f"[PASS] All {len(ext_targets)} external LK2 branch targets verified: {[hex(x) for x in sorted(ext_targets)]}")

        # Verify hook site disassemblies
        for label, s, e in [
            ("hook #1", 0xCCD0, 0xCCD4),
            ("hook #2", 0xCEE4, 0xCF00),
            ("hook #3", 0x59E8, 0x59EC),
        ]:
            dis_h = subprocess.check_output(
                ["llvm-objdump", "-d", f"--start-address={hex(s)}", f"--stop-address={hex(e)}", str(elf_path)],
                text=True,
            )
            assert "udf" not in dis_h and "<unknown>" not in dis_h
            if label == "hook #3":
                assert re.search(rf'\bbl\s+0x{dev["hook_fb_entry"]:x}\b', dis_h), (
                    f"hook #3 does not branch to 0x{dev['hook_fb_entry']:x}:\n{dis_h}"
                )
            print(f"[PASS] {label} disassembly clean:\n" + "\n".join("  " + l for l in dis_h.splitlines()[6:]))

    print("\nALL TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
