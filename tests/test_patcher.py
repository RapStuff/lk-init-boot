#!/usr/bin/env python3
"""Automated verification tests for lk-init-boot (init_boot + multi-format decompressor)."""

from __future__ import annotations

import hashlib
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

EXPECTED_INIT_BOOT_TARGETS = {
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

EXPECTED_DECOMP_TARGETS = {
    0x0AF68,  # decompress_kernel
    0x0D698,  # current_time
    0x6780C,  # dprintf
    0x68188,  # memcpy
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


def make_clean_fenrir_base(lk_path: Path, out_path: Path, dev: dict) -> None:
    """Restore an already-patched Fenrir image back to a clean unpatched Fenrir base."""
    raw = bytearray(lk_path.read_bytes())
    lk_off, lk_dsize, lk_pad_end, c2_range, bl2_range = patcher.parse_lk_container(raw)
    lk = bytes(raw[lk_off : lk_off + lk_dsize])
    hash_off, hash_end = patcher.verify_and_locate_fenrir(raw, lk, lk_off, lk_dsize, lk_pad_end, c2_range, bl2_range)

    if patcher.is_init_boot_patched(lk, dev):
        cave_off = dev["cave_off"]
        raw[lk_off + cave_off : lk_off + cave_off + len(dev["stub"])] = b"\x00" * len(dev["stub"])
        raw[lk_off + dev["site_size_off"] : lk_off + dev["site_size_off"] + len(dev["site_size_orig"])] = dev["site_size_orig"]
        raw[lk_off + dev["site_copy_off"] : lk_off + dev["site_copy_off"] + len(dev["site_copy_orig"])] = dev["site_copy_orig"]
        raw[lk_off + dev["site_fb_off"] : lk_off + dev["site_fb_off"] + len(dev["site_fb_orig"])] = dev["site_fb_orig"]

    if patcher.is_decompress_patched(lk, dev):
        dc_off = dev["decomp_cave_off"]
        raw[lk_off + dc_off : lk_off + dc_off + len(dev["decomp_stub"])] = b"\x00" * len(dev["decomp_stub"])
        raw[lk_off + dev["site_decomp_off"] : lk_off + dev["site_decomp_off"] + len(dev["site_decomp_orig"])] = dev["site_decomp_orig"]

    raw[hash_off : hash_off + 32] = hashlib.sha256(raw[lk_off:hash_end]).digest()
    out_path.write_bytes(raw)


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "patch_lk_init_boot.py"), *args],
        capture_output=True,
        text=True,
    )


def verify_stub_disasm(elf_path: Path, start: int, end: int, allowed: set[int], label: str) -> None:
    dis = subprocess.check_output(
        ["llvm-objdump", "-d", f"--start-address={hex(start)}", f"--stop-address={hex(end)}", str(elf_path)],
        text=True,
    )
    assert "udf" not in dis and "<unknown>" not in dis, f"Invalid instruction found in {label}!"
    ext_targets = set()
    for line in dis.splitlines():
        m = re.search(r"\b(bl|b)\s+(0x[0-9a-fA-F]+)", line)
        if m:
            tgt = int(m.group(2), 16)
            if not (start <= tgt < end):
                ext_targets.add(tgt)
    unexpected = ext_targets - allowed
    assert not unexpected, f"Unexpected external branch targets in {label}: {[hex(x) for x in unexpected]}"
    print(f"[PASS] {label} branch targets verified: {[hex(x) for x in sorted(ext_targets)]}")


def main() -> int:
    lk_input = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_LK
    assert lk_input.is_file(), f"Missing LK image: {lk_input}"

    dev = patcher.DEVICES["kj7"]

    # 1. Both embedded stubs match freshly assembled sources byte-for-byte
    blob, syms = build_stub.build_stub()
    assert blob == dev["stub"], "Embedded init_boot stub differs from src/init_boot_stub.S!"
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
    print(f"[PASS] init_boot stub matches src/init_boot_stub.S ({len(blob)} bytes)")

    dblob, dsyms = build_stub.build_decompress_stub()
    assert dblob == dev["decomp_stub"], "Embedded decompress stub differs from src/decompress_stub.S!"
    assert dsyms["hook_decompress_kernel"] == dev["hook_decomp_entry"]
    print(f"[PASS] decompress stub matches src/decompress_stub.S ({len(dblob)} bytes)")

    with tempfile.TemporaryDirectory(prefix="test_lk_patcher_") as tmp:
        tmp_path = Path(tmp)
        base_img = tmp_path / "base-fenrir.img"
        make_clean_fenrir_base(lk_input, base_img, dev)

        ib_img = tmp_path / "only-ib.img"
        dc_img = tmp_path / "only-dc.img"
        all_img = tmp_path / "all.img"
        inc1_img = tmp_path / "inc-ib-then-dc.img"
        inc2_img = tmp_path / "inc-dc-then-ib.img"

        # 2. Standalone --init-boot
        assert run_cli(str(base_img), "--init-boot", "-o", str(ib_img)).returncode == 0
        assert run_cli("--verify", str(ib_img)).returncode == 0
        assert run_cli("--verify", "--init-boot", str(ib_img)).returncode == 0
        assert run_cli("--verify", "--decompress", str(ib_img)).returncode != 0
        assert run_cli("--verify", "--all", str(ib_img)).returncode != 0
        print("[PASS] --init-boot standalone + --verify checks")

        # 3. Standalone --decompress / --lz4
        assert run_cli(str(base_img), "--lz4", "-o", str(dc_img)).returncode == 0
        assert run_cli("--verify", str(dc_img)).returncode == 0
        assert run_cli("--verify", "--decompress", str(dc_img)).returncode == 0
        assert run_cli("--verify", "--init-boot", str(dc_img)).returncode != 0
        assert run_cli("--verify", "--all", str(dc_img)).returncode != 0
        print("[PASS] --decompress/--lz4 standalone + --verify checks")

        # 4. Full --all (and default with no flags)
        assert run_cli(str(base_img), "--all", "-o", str(all_img)).returncode == 0
        assert run_cli("--verify", "--all", str(all_img)).returncode == 0
        default_img = tmp_path / "default.img"
        assert run_cli(str(base_img), "-o", str(default_img)).returncode == 0
        assert default_img.read_bytes() == all_img.read_bytes()
        print("[PASS] --all matches default (no feature flags)")

        # 5. Incremental patching in both orders produces byte-identical output
        assert run_cli(str(ib_img), "--decompress", "-o", str(inc1_img)).returncode == 0
        assert run_cli(str(dc_img), "--init-boot", "-o", str(inc2_img)).returncode == 0
        assert inc1_img.read_bytes() == all_img.read_bytes()
        assert inc2_img.read_bytes() == all_img.read_bytes()
        print("[PASS] Incremental patching (both orders) byte-identical to --all")

        # 6. Double-patch rejection
        r = run_cli(str(ib_img), "--init-boot", "-o", str(tmp_path / "dup1.img"))
        assert r.returncode != 0 and "already patched" in r.stderr.lower()
        r = run_cli(str(dc_img), "--decompress", "-o", str(tmp_path / "dup2.img"))
        assert r.returncode != 0 and "already patched" in r.stderr.lower()
        r = run_cli(str(all_img), "--all", "-o", str(tmp_path / "dup3.img"))
        assert r.returncode != 0 and "already patched" in r.stderr.lower()
        print("[PASS] Double-patch rejected cleanly")

        # 7. Stock (non-Fenrir) rejection
        stock_img = tmp_path / "stock.img"
        sraw = bytearray(base_img.read_bytes())
        sraw[0x200 : 0x208] = patcher.SEC_VFY_STOCK
        stock_img.write_bytes(sraw)
        r = run_cli(str(stock_img), "--all", "-o", str(tmp_path / "stock-out.img"))
        assert r.returncode != 0 and "fenrir" in r.stderr.lower()
        print("[PASS] Stock (non-Fenrir) image rejected cleanly")

        # 8. Tachikoma preservation + disassembly & branch target checks
        patched_raw = all_img.read_bytes()
        orig_raw = base_img.read_bytes()
        lk_off, lk_dsize, _, _, _ = patcher.parse_lk_container(patched_raw)
        orig_lk = orig_raw[lk_off : lk_off + lk_dsize]
        lk = patched_raw[lk_off : lk_off + lk_dsize]

        assert lk[0xA678:0xA698] == orig_lk[0xA678:0xA698], "Tachikoma fastboot region was modified!"
        print("[PASS] Tachikoma fastboot patch site (lk+0x00a678..0x00a698) untouched")

        elf_path = tmp_path / "patched_lk.elf"
        elf_path.write_bytes(make_elf64_aarch64(lk))

        ib_rodata = dev["cave_off"] + blob.index(b"init_boot%s")
        verify_stub_disasm(elf_path, dev["cave_off"], ib_rodata, EXPECTED_INIT_BOOT_TARGETS, "init_boot stub")

        dc_rodata = dev["decomp_cave_off"] + dblob.index(b"[decomp]")
        verify_stub_disasm(elf_path, dev["decomp_cave_off"], dc_rodata, EXPECTED_DECOMP_TARGETS, "decompress stub")

        for label, s, e, expect_bl in [
            ("hook #1 (size)", 0xCCD0, 0xCCD4, dev["hook_size_entry"]),
            ("hook #2 (copy)", 0xCEE4, 0xCF00, dev["hook_copy_entry"]),
            ("hook #3 (fb)", 0x59E8, 0x59EC, dev["hook_fb_entry"]),
            ("hook #4 (decomp)", 0xC36C, 0xC370, dev["hook_decomp_entry"]),
        ]:
            dis_h = subprocess.check_output(
                ["llvm-objdump", "-d", f"--start-address={hex(s)}", f"--stop-address={hex(e)}", str(elf_path)],
                text=True,
            )
            assert "udf" not in dis_h and "<unknown>" not in dis_h
            assert re.search(rf"\bbl\s+0x{expect_bl:x}\b", dis_h), f"{label} missing bl 0x{expect_bl:x}:\n{dis_h}"
            print(f"[PASS] {label} -> bl 0x{expect_bl:x}")

    print("\nALL TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
