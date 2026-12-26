#!/usr/bin/env python3
"""Transsion MediaTek LK2 init_boot partition loader patcher.

Adds Android 13+ init_boot_a / init_boot_b generic ramdisk loading support to
Fenrir-patched Transsion MediaTek AArch64 LK2 bootloader images. When init_boot
is empty or invalid, falls back cleanly to stock boot.img ramdisk loading.
"""

from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from pathlib import Path

MTK_MAGIC = 0x58881688
HDR_SZ = 0x200
NOP = bytes.fromhex("1f2003d5")
FENRIR_OID = bytes.fromhex("060760867693160201032100")
SEC_VFY_STOCK = bytes.fromhex("000100b4fd7bbfa9")
SEC_VFY_FENRIR = bytes.fromhex("00008052c0035fd6")

# Verified KJ7 stub built from src/init_boot_stub.S via src/build_stub.py
KJ7_STUB_HEX = (
    "fd7bbda9fd030091f30b00f9e0830091e193009149000094800100b41a6eff97"
    "1a02fe97e12740b91300010ba0180010e203132aa677ff97e003132af30b40f9"
    "fd7bc3a8c0035fd6f30b40f9fd7bc3a86a02fe17fd7bbaa9fd030091f35301a9"
    "f55b02a9f76303a9f92300f9f30300aae0430191e153019130000094000400b4"
    "f40300aaf55340b9f65740b92000a0d2a772ff97e00200b4f70300aa76020034"
    "3800a052df02186bd832981ae00314aae10317aae20315aae30318aa316eff97"
    "1f0018eb21010054e00313aae10317aae20318aadd79ff977302188bb502188b"
    "d602184beeffff17e00317aadc72ff97e00314aae46dff970a0000146a01fe97"
    "f40300aabe01fe97d40000b4a0000034e203002ae10314aae00313aacb79ff97"
    "f92340f9f76343a9f55b42a9f35341a9fd7bc6a8c0035fd6fd7bb9a9fd030091"
    "f35301a9f55b02a9f76303a9f30300aaf40301aa3600fe971f0c007123080054"
    "c72cfe97e00700b4e30300aae0030191010480d2c20d00102874ff97e0030191"
    "dd6dff97e00600b4f50300aab61240f9df0a40f123060054000082d26472ff97"
    "c00500b4f70300aae00315aae10317aae2031faa030082d2f26dff971f0440f1"
    "81040054e00317aa810b0010020180d2ca7aff97e0030035e82a40b91f0d0071"
    "600000541f11007141030054e80a40b908fd3f9108cd749208054091f80e40b9"
    "98020034090118ab420200543f0116eb08020054e83300f99c01fe97ea03002a"
    "4a01188b4a0110910b80a0d25f010beb02010054e00317aa8972ff97e83340f9"
    "680200b9980200b9e00315aa06000014e00317aa8272ff97e00315aa8a6dff97"
    "e0031faaf76343a9f55b42a9f35341a9fd7bc7a8c0035fd6fd7bbba9fd030091"
    "f35301a927f2fd97000700109a6dff97800400b4131040f97b6dff9720070010"
    "e10a007058ecfd97e0830091010480d2a20a0070e30313aad873ff97a0060070"
    "e183009150ecfd9700080030a10900704decfd9700050010876dff97c00100b4"
    "141040f9686dff97e0830091010480d2a2080070e30314aac873ff9780050050"
    "e183009140ecfd97e0060010a10700703decfd97c0070010e10313aaec76ff97"
    "f35341a9fd7bc5a8c0035fd6696e69745f626f6f74257300414e44524f494421"
    "5b696e69745f626f6f745d206163746976653a2072643d3078257820746f7461"
    "6c3d307825780a00696e69745f626f6f745f6100696e69745f626f6f745f6200"
    "6861732d736c6f743a696e69745f626f6f7400706172746974696f6e2d73697a"
    "653a696e69745f626f6f745f6100706172746974696f6e2d73697a653a696e69"
    "745f626f6f745f6200706172746974696f6e2d747970653a696e69745f626f6f"
    "745f6100706172746974696f6e2d747970653a696e69745f626f6f745f620079"
    "65730072617700256c6c78005b696e69745f626f6f745d2066617374626f6f74"
    "207075626c69736865642028737a3d3078256c6c78290a00"
)

DEVICES = {
    "kj7": {
        "name": "Tecno Spark 20 Pro+ (KJ7 / MT6789)",
        "rx_end": 0x8A000,
        "cave_off": 0x89940,
        "stub": bytes.fromhex(KJ7_STUB_HEX),
        "hook_size_entry": 0x89940,
        "hook_copy_entry": 0x89994,
        "hook_fb_entry": 0x89BB8,
        # boot_linux_from_storage(): bl 0xa338 (get_ramdisk_size)
        "site_size_off": 0x00CCD0,
        "site_size_orig": bytes.fromhex("9af5ff97"),
        # boot_linux_from_storage(): get_boot_ramdisk_addr + size + memcpy(x19, x24, w0)
        "site_copy_off": 0x00CEE4,
        "site_copy_orig": bytes.fromhex(
            "40f4ff97"  # bl 0x9fe4 (get_boot_ramdisk_addr)
            "f80300aa"  # mov x24, x0
            "94f4ff97"  # bl 0xa13c (get_boot_ramdisk_size)
            "e203002a"  # mov w2, w0
            "e00313aa"  # mov x0, x19
            "e10318aa"  # mov x1, x24
            "a36c0194"  # bl 0x68188 (memcpy)
        ),
        # fastboot_init(): bl 0x06460 (publish_attributes)
        "site_fb_off": 0x0059E8,
        "site_fb_orig": bytes.fromhex("9e020094"),
    },
}


def align16(n: int) -> int:
    return (n + 15) & ~15


def encode_bl(pc: int, target: int) -> bytes:
    delta = target - pc
    if delta % 4 != 0 or not (-0x8000000 <= delta < 0x8000000):
        raise ValueError(f"BL target out of range: pc=0x{pc:x}, target=0x{target:x}")
    imm26 = (delta // 4) & 0x03FFFFFF
    return struct.pack("<I", 0x94000000 | imm26)


def parse_lk_container(
    raw: bytes,
) -> tuple[int, int, int, tuple[int, int] | None, tuple[int, int] | None]:
    """Return (lk_off, lk_dsize, lk_padded_end, cert2_range, bl2_ext_range)."""
    if len(raw) < HDR_SZ or struct.unpack_from("<I", raw, 0)[0] != MTK_MAGIC:
        raise ValueError("Input is not a valid MTK MKIMG lk container.")

    pos, subs = 0, {}
    while pos + HDR_SZ <= len(raw):
        magic, dsize = struct.unpack_from("<II", raw, pos)
        if magic != MTK_MAGIC:
            break
        name = raw[pos + 8 : pos + 40].split(b"\x00", 1)[0].decode(errors="replace")
        if name not in subs:
            subs[name] = (pos + HDR_SZ, dsize, pos + HDR_SZ + align16(dsize))
        pos += HDR_SZ + align16(dsize)

    if "lk" not in subs:
        raise ValueError("Missing 'lk' sub-image in container.")

    lk_off, lk_dsize, lk_pad_end = subs["lk"]
    c2_range = (subs["cert2"][0], subs["cert2"][0] + subs["cert2"][1]) if "cert2" in subs else None
    bl2_range = (subs["bl2_ext"][0], subs["bl2_ext"][0] + subs["bl2_ext"][1]) if "bl2_ext" in subs else None
    return lk_off, lk_dsize, lk_pad_end, c2_range, bl2_range


def verify_and_locate_fenrir(
    raw: bytes,
    lk: bytes,
    lk_off: int,
    lk_dsize: int,
    lk_pad_end: int,
    c2_range: tuple[int, int] | None,
    bl2_range: tuple[int, int] | None,
) -> tuple[int, int]:
    """Ensure Fenrir patches + Fenrir cert2 exist; return (cert2_hash_offset, hash_end_offset)."""
    if SEC_VFY_STOCK in lk or SEC_VFY_FENRIR not in lk:
        raise ValueError(
            "Fenrir patch not found in 'lk'. Patch lk with https://github.com/RapliVx/fenrir.git first. Aborting."
        )

    if bl2_range is not None:
        bl2 = raw[bl2_range[0] : bl2_range[1]]
        if SEC_VFY_STOCK in bl2 or SEC_VFY_FENRIR not in bl2:
            raise ValueError("Fenrir sec_get_vfy_policy patch not found in 'bl2_ext'. Aborting.")

    if c2_range is None:
        raise ValueError("Missing 'cert2' partition (no Fenrir cert2 wrapper). Aborting.")

    c2_start, c2_end = c2_range
    c2 = raw[c2_start:c2_end]
    # Fenrir OVERRIDE starts with [0] (0xa0), WRAP starts with BIT STRING (0x03); stock X.509 starts with 0x30.
    if c2[:1] not in (b"\xa0", b"\x03"):
        raise ValueError("Stock RSA cert2 detected (no Fenrir cert bypass). Aborting.")

    for end in (lk_pad_end, lk_off + lk_dsize):
        old_hash = hashlib.sha256(raw[lk_off:end]).digest()
        pos = c2.find(FENRIR_OID + old_hash)
        if pos != -1:
            return c2_start + pos + len(FENRIR_OID), end

    raise ValueError("Fenrir cert2 SHA-256 digest block not found (hash mismatch). Aborting.")


def expected_hooks(dev: dict) -> tuple[bytes, bytes, bytes]:
    hook_size = encode_bl(dev["site_size_off"], dev["hook_size_entry"])
    # mov x0, x19 (e00313aa); bl hook_copy_generic_ramdisk; 5x nop
    hook_copy = (
        bytes.fromhex("e00313aa")
        + encode_bl(dev["site_copy_off"] + 4, dev["hook_copy_entry"])
        + (NOP * 5)
    )
    hook_fb = encode_bl(dev["site_fb_off"], dev["hook_fb_entry"])
    return hook_size, hook_copy, hook_fb


def is_already_patched(lk: bytes, dev: dict) -> bool:
    hook_size, hook_copy, hook_fb = expected_hooks(dev)
    cave_off = dev["cave_off"]
    stub = dev["stub"]
    return (
        lk[dev["site_size_off"] : dev["site_size_off"] + len(hook_size)] == hook_size
        and lk[dev["site_copy_off"] : dev["site_copy_off"] + len(hook_copy)] == hook_copy
        and lk[dev["site_fb_off"] : dev["site_fb_off"] + len(hook_fb)] == hook_fb
        and lk[cave_off : cave_off + len(stub)] == stub
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        usage="%(prog)s [device] <image> [-o output] [--verify]",
        description="Patch Fenrir-injected Transsion LK2 (.img/.bin) to load Android 13+ init_boot partitions.",
    )
    parser.add_argument("targets", nargs="*", help="[device] <image> (device defaults to kj7 when omitted)")
    parser.add_argument("-o", "--output", type=Path, help="Output file path")
    parser.add_argument("--verify", action="store_true", help="Verify an already-patched image without writing")
    args = parser.parse_args()

    if not args.targets:
        parser.print_help()
        print("\nSupported devices:")
        for k, v in DEVICES.items():
            print(f"  {k:6s} - {v['name']}")
        return 1

    if len(args.targets) == 1:
        device_key = "kj7"
        image_path = Path(args.targets[0])
        if args.targets[0].lower() in DEVICES and not image_path.is_file():
            print("Error: Missing <image> path.", file=sys.stderr)
            return 1
    elif len(args.targets) == 2:
        device_key = args.targets[0].lower()
        if device_key not in DEVICES:
            print(f"Error: Unsupported device '{args.targets[0]}'. Supported: {', '.join(DEVICES)}", file=sys.stderr)
            return 1
        image_path = Path(args.targets[1])
    else:
        parser.error("Expected [device] <image>")

    if not image_path.is_file():
        print(f"Error: File not found: {image_path}", file=sys.stderr)
        return 1

    dev = DEVICES[device_key]
    raw = image_path.read_bytes()

    try:
        lk_off, lk_dsize, lk_pad_end, c2_range, bl2_range = parse_lk_container(raw)
        lk = raw[lk_off : lk_off + lk_dsize]
        hash_off, hash_end = verify_and_locate_fenrir(raw, lk, lk_off, lk_dsize, lk_pad_end, c2_range, bl2_range)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    cave_off = dev["cave_off"]
    stub = dev["stub"]
    if cave_off + len(stub) > dev["rx_end"] or cave_off + len(stub) > len(lk):
        print("Error: Stub exceeds LK executable .text boundary. Aborting.", file=sys.stderr)
        return 1

    if args.verify:
        if is_already_patched(lk, dev):
            print(f"OK: {image_path} is validly patched for {dev['name']} (stub {len(stub)} bytes, Fenrir cert2 SHA-256 valid).")
            return 0
        print(f"FAIL: {image_path} is NOT patched with the expected {dev['name']} init_boot stub.", file=sys.stderr)
        return 1

    if is_already_patched(lk, dev):
        print(f"Error: {image_path} is already patched for {dev['name']}. Aborting.", file=sys.stderr)
        return 1

    size_off = dev["site_size_off"]
    size_orig = dev["site_size_orig"]
    copy_off = dev["site_copy_off"]
    copy_orig = dev["site_copy_orig"]
    fb_off = dev["site_fb_off"]
    fb_orig = dev["site_fb_orig"]

    if lk[size_off : size_off + len(size_orig)] != size_orig:
        print(f"Error: Unexpected instruction bytes at lk+0x{size_off:06x}. Aborting.", file=sys.stderr)
        return 1
    if lk[copy_off : copy_off + len(copy_orig)] != copy_orig:
        print(f"Error: Unexpected instruction bytes at lk+0x{copy_off:06x}. Aborting.", file=sys.stderr)
        return 1
    if lk[fb_off : fb_off + len(fb_orig)] != fb_orig:
        print(f"Error: Unexpected instruction bytes at lk+0x{fb_off:06x}. Aborting.", file=sys.stderr)
        return 1
    if any(lk[cave_off : cave_off + len(stub)]):
        print(f"Error: Code cave lk+0x{cave_off:06x}..0x{cave_off + len(stub):06x} is not empty zeros. Aborting.", file=sys.stderr)
        return 1

    hook_size, hook_copy, hook_fb = expected_hooks(dev)
    buf = bytearray(raw)
    buf[lk_off + cave_off : lk_off + cave_off + len(stub)] = stub
    buf[lk_off + size_off : lk_off + size_off + len(hook_size)] = hook_size
    buf[lk_off + copy_off : lk_off + copy_off + len(hook_copy)] = hook_copy
    buf[lk_off + fb_off : lk_off + fb_off + len(hook_fb)] = hook_fb

    new_hash = hashlib.sha256(buf[lk_off:hash_end]).digest()
    buf[hash_off : hash_off + 32] = new_hash

    out_path = args.output or image_path.with_name(f"{image_path.stem}-initboot{image_path.suffix or '.img'}")
    out_path.write_bytes(buf)

    print(f"Patched {dev['name']}:")
    print(f"  cave   : lk+0x{cave_off:06x} ({len(stub)} bytes)")
    print(f"  hook #1: lk+0x{size_off:06x} -> bl 0x{dev['hook_size_entry']:06x} (get_ramdisk_size)")
    print(f"  hook #2: lk+0x{copy_off:06x} -> bl 0x{dev['hook_copy_entry']:06x} (copy_generic_ramdisk)")
    print(f"  hook #3: lk+0x{fb_off:06x} -> bl 0x{dev['hook_fb_entry']:06x} (fastboot_publish)")
    print(f"  cert2  : updated SHA-256 -> {new_hash.hex()[:16]}...")
    print(f"  output : {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
