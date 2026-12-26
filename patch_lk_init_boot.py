#!/usr/bin/env python3
"""Transsion MediaTek LK2 binary patcher (init_boot + multi-format decompressor).

Adds Android 13+ init_boot_a / init_boot_b generic ramdisk loading, fastboot
init_boot attribute publishing, and multi-format kernel decompression
(LZ4 Legacy, LZ4 Standard/Skippable Frame, Gzip passthrough, Raw ARM64 Image)
to Fenrir-patched Transsion MediaTek AArch64 LK2 bootloader images.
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

# Verified KJ7 init_boot stub built from src/init_boot_stub.S via src/build_stub.py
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

# Verified KJ7 multi-format decompressor stub built from src/decompress_stub.S
KJ7_DECOMPRESS_STUB_HEX = (
    "c00100b4a10100b45f1000716301005443010034080040391f7d007121010054"
    "080440391f2d0271c10000545f28007143000054ad25001400008012c0035fd6"
    "fd7bbaa9fd030091f35301a9f55b02a9f76303a9f96b04a9fb2b00f9f30300aa"
    "f803022a7402188bf50301aae803032ab602088bf70301aa682f0094f903002a"
    "68024039700640390821102a700a40390841102a700e40390861102a49208452"
    "8909a3721f01096b0005005489408452a909a3721f01096b000a00540a6d1c12"
    "094a8552a909a3725f01096b600900541f030171e31700546ae2009148014039"
    "500540390821102a500940390841102a500d40390861102a29488a52a989ac72"
    "1f01096b61160054ca0217cb1f030aeb081600547f0217eba0000054e00317aa"
    "e10313aae20318aaf89901943b2f00940300194b00210030e103182ae203182a"
    "93970194a100001473120091890213cb3f1100f1030400547a02403970064039"
    "5a23102a700a40395a43102a700e40395a63102a73120091fa02003449208452"
    "8909a3725f03096b20feff54890213cb5f0309eba9000054c91100b5bf0217eb"
    "a80100548b0000147b021a8be00313aae1031baae20315aae30316aae40317aa"
    "8c000094601000b4f50300aaf3031baadfffff17bf0217ebc90f00540f2f0094"
    "0300194be0180010e103182aa20217cb6797019475000014890213cb3f1100f1"
    "430d005468024039700640390821102a700a40390841102a700e40390861102a"
    "731200910a6d1c12094a8552a909a3725f01096b21020054890213cb3f1100f1"
    "830c00546a024039700640394a21102a700a40394a41102a700e40394a61102a"
    "73120091890213cb5f0109eb280b005473020a8be1ffff1789408452a909a372"
    "1f01096be0000054bf0217eb290a0054c80800347f0214eb800800544d000014"
    "890213cb3f0d00f1430900547a02403949071a123f010171c1080054ba080837"
    "6a0080525a0018364a2100115a0000364a110011890213cb5f0109eba8070054"
    "73020a8b890213cb3f1100f12307005468024039700640390821102a700a4039"
    "0841102a700e40390861102a73120091e80000353af71736890213cb3f1100f1"
    "8305005473120091b4ffff170a790012890213cb5f0109ebc80400547b020a8b"
    "6801f836c90215cb5f0109eb28040054ea010034e00315aae10313aae2030aaa"
    "b5020a8b6999019409000014e00313aae1031baae20315aae30316aae40317aa"
    "1c000094600200b4f50300aaf3031baabafa2736890213cb3f1100f1a3010054"
    "73120091d0ffff17bf0217eb290100549a2e00940300194b800b0070e103182a"
    "a20217cbf2960194e0031f2a0200001400008012fb2b40f9f96b44a9f76343a9"
    "f55b42a9f35341a9fd7bc6a8c0035fd61f0001ebe207005405144038a67c0453"
    "df3c0071e10000541f0001eb6207005407144038c600078bfffc037160ffff54"
    "280000cbdf0008eb88060054680002cbdf0008eb28060054e60100b4080002aa"
    "1f0940f2e1000054df2000f1a3000054098440f8498400f8c62000d1fbffff17"
    "a60000b40914403849140038c60400d1fcffff171f0001ebc0030054280000cb"
    "1f0900f1a30300540714403809144038e720092a27030034480004cbff0008eb"
    "c80200544a0007cba60c0012df3c0071e10000541f0001eb0202005409144038"
    "c600098b3ffd037160ffff54c6100091680002cbdf0008eb0801005449154038"
    "49140038c60400f1a1ffff54c1ffff17e00302aac0035fd6e0031faac0035fd6"
    "5b6465636f6d705d206c7a342d6c65676163793a2030782578202d3e20307825"
    "7820282575206d73290a005b6465636f6d705d206c7a342d6672616d653a2030"
    "782578202d3e203078257820282575206d73290a005b6465636f6d705d207261"
    "773a2030782578202d3e203078257820282575206d73290a00"
)

DEVICES = {
    "kj7": {
        "name": "Tecno Spark 20 Pro+ (KJ7 / MT6789)",
        "rx_end": 0x8A000,
        # init_boot stub & hooks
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
        # multi-format kernel decompressor stub & hook
        "decomp_cave_off": 0x001880,
        "decomp_cave_end": 0x002400,
        "decomp_stub": bytes.fromhex(KJ7_DECOMPRESS_STUB_HEX),
        "hook_decomp_entry": 0x001880,
        # boot_linux(): bl 0x00af68 (decompress_kernel)
        "site_decomp_off": 0x00C36C,
        "site_decomp_orig": bytes.fromhex("fffaff97"),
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


def expected_init_boot_hooks(dev: dict) -> tuple[bytes, bytes, bytes]:
    hook_size = encode_bl(dev["site_size_off"], dev["hook_size_entry"])
    # mov x0, x19 (e00313aa); bl hook_copy_generic_ramdisk; 5x nop
    hook_copy = (
        bytes.fromhex("e00313aa")
        + encode_bl(dev["site_copy_off"] + 4, dev["hook_copy_entry"])
        + (NOP * 5)
    )
    hook_fb = encode_bl(dev["site_fb_off"], dev["hook_fb_entry"])
    return hook_size, hook_copy, hook_fb


def expected_decomp_hook(dev: dict) -> bytes:
    return encode_bl(dev["site_decomp_off"], dev["hook_decomp_entry"])


def is_init_boot_patched(lk: bytes, dev: dict) -> bool:
    hook_size, hook_copy, hook_fb = expected_init_boot_hooks(dev)
    cave_off = dev["cave_off"]
    stub = dev["stub"]
    return (
        lk[dev["site_size_off"] : dev["site_size_off"] + len(hook_size)] == hook_size
        and lk[dev["site_copy_off"] : dev["site_copy_off"] + len(hook_copy)] == hook_copy
        and lk[dev["site_fb_off"] : dev["site_fb_off"] + len(hook_fb)] == hook_fb
        and lk[cave_off : cave_off + len(stub)] == stub
    )


def is_decompress_patched(lk: bytes, dev: dict) -> bool:
    hook_decomp = expected_decomp_hook(dev)
    cave_off = dev["decomp_cave_off"]
    stub = dev["decomp_stub"]
    return (
        lk[dev["site_decomp_off"] : dev["site_decomp_off"] + len(hook_decomp)] == hook_decomp
        and lk[cave_off : cave_off + len(stub)] == stub
    )


def default_output_path(image_path: Path, want_init_boot: bool, want_decomp: bool) -> Path:
    suffix = image_path.suffix or ".img"
    if want_init_boot and want_decomp:
        tag = "patched"
    elif want_init_boot:
        tag = "initboot"
    else:
        tag = "decompress"
    return image_path.with_name(f"{image_path.stem}-{tag}{suffix}")


def main() -> int:
    parser = argparse.ArgumentParser(
        usage="%(prog)s [device] <image> [flags] [-o output]",
        description="Patch Fenrir-injected Transsion LK2 (.img/.bin) for init_boot and multi-format kernel decompression.",
    )
    parser.add_argument("targets", nargs="*", help="[device] <image> (device defaults to kj7 when omitted)")
    parser.add_argument("-o", "--output", type=Path, help="Output file path")
    parser.add_argument("--init-boot", action="store_true", help="Patch init_boot ramdisk loader and fastboot vars")
    parser.add_argument(
        "--decompress",
        "--lz4",
        dest="decompress",
        action="store_true",
        help="Patch multi-format kernel decompressor (LZ4 Legacy, LZ4 Frame, Gzip, Raw ARM64 Image)",
    )
    parser.add_argument("--all", action="store_true", help="Enable both --init-boot and --decompress (default when patching)")
    parser.add_argument("--verify", action="store_true", help="Verify installed patches without writing")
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

    explicit_flags = args.init_boot or args.decompress or args.all
    has_ib = is_init_boot_patched(lk, dev)
    has_dc = is_decompress_patched(lk, dev)

    if args.verify:
        want_ib = args.init_boot or args.all
        want_dc = args.decompress or args.all
        if not explicit_flags:
            if has_ib or has_dc:
                print(
                    f"OK: {image_path} ({dev['name']}) — Fenrir cert2 SHA-256 valid "
                    f"[init_boot={'YES' if has_ib else 'NO'}, decompress={'YES' if has_dc else 'NO'}]."
                )
                return 0
            print(f"FAIL: {image_path} has neither init_boot nor decompress patches.", file=sys.stderr)
            return 1

        missing = []
        if want_ib and not has_ib:
            missing.append("init_boot")
        if want_dc and not has_dc:
            missing.append("decompress")
        if missing:
            print(
                f"FAIL: {image_path} missing requested patch(es): {', '.join(missing)} "
                f"[init_boot={'YES' if has_ib else 'NO'}, decompress={'YES' if has_dc else 'NO'}].",
                file=sys.stderr,
            )
            return 1

        print(
            f"OK: {image_path} ({dev['name']}) — Fenrir cert2 SHA-256 valid "
            f"[init_boot={'YES' if has_ib else 'NO'}, decompress={'YES' if has_dc else 'NO'}]."
        )
        return 0

    want_ib = (args.init_boot or args.all) if explicit_flags else True
    want_dc = (args.decompress or args.all) if explicit_flags else True

    already = []
    if want_ib and has_ib:
        already.append("init_boot")
    if want_dc and has_dc:
        already.append("decompress")
    if already:
        print(f"Error: {image_path} is already patched for {', '.join(already)}. Aborting.", file=sys.stderr)
        return 1

    buf = bytearray(raw)
    applied = []

    if want_ib:
        cave_off = dev["cave_off"]
        stub = dev["stub"]
        if cave_off + len(stub) > dev["rx_end"] or cave_off + len(stub) > len(lk):
            print("Error: init_boot stub exceeds LK executable .text boundary. Aborting.", file=sys.stderr)
            return 1
        for label, off, orig in [
            ("size", dev["site_size_off"], dev["site_size_orig"]),
            ("copy", dev["site_copy_off"], dev["site_copy_orig"]),
            ("fastboot", dev["site_fb_off"], dev["site_fb_orig"]),
        ]:
            if lk[off : off + len(orig)] != orig:
                print(f"Error: Unexpected instruction bytes at init_boot {label} hook lk+0x{off:06x}. Aborting.", file=sys.stderr)
                return 1
        if any(lk[cave_off : cave_off + len(stub)]):
            print(f"Error: init_boot code cave lk+0x{cave_off:06x}..0x{cave_off + len(stub):06x} is not empty zeros. Aborting.", file=sys.stderr)
            return 1

        hook_size, hook_copy, hook_fb = expected_init_boot_hooks(dev)
        buf[lk_off + cave_off : lk_off + cave_off + len(stub)] = stub
        buf[lk_off + dev["site_size_off"] : lk_off + dev["site_size_off"] + len(hook_size)] = hook_size
        buf[lk_off + dev["site_copy_off"] : lk_off + dev["site_copy_off"] + len(hook_copy)] = hook_copy
        buf[lk_off + dev["site_fb_off"] : lk_off + dev["site_fb_off"] + len(hook_fb)] = hook_fb
        applied.append("init_boot")

    if want_dc:
        dc_off = dev["decomp_cave_off"]
        dc_end = dev["decomp_cave_end"]
        dc_stub = dev["decomp_stub"]
        if dc_off + len(dc_stub) > dc_end or dc_off + len(dc_stub) > len(lk):
            print("Error: decompress stub exceeds RX code cave boundary. Aborting.", file=sys.stderr)
            return 1
        site_off = dev["site_decomp_off"]
        site_orig = dev["site_decomp_orig"]
        if lk[site_off : site_off + len(site_orig)] != site_orig:
            print(f"Error: Unexpected instruction bytes at decompress hook lk+0x{site_off:06x}. Aborting.", file=sys.stderr)
            return 1
        if any(lk[dc_off : dc_off + len(dc_stub)]):
            print(f"Error: decompress code cave lk+0x{dc_off:06x}..0x{dc_off + len(dc_stub):06x} is not empty zeros. Aborting.", file=sys.stderr)
            return 1

        hook_dc = expected_decomp_hook(dev)
        buf[lk_off + dc_off : lk_off + dc_off + len(dc_stub)] = dc_stub
        buf[lk_off + site_off : lk_off + site_off + len(hook_dc)] = hook_dc
        applied.append("decompress")

    new_hash = hashlib.sha256(buf[lk_off:hash_end]).digest()
    buf[hash_off : hash_off + 32] = new_hash

    out_path = args.output or default_output_path(image_path, want_ib, want_dc)
    out_path.write_bytes(buf)

    print(f"Patched {dev['name']} [{', '.join(applied)}]:")
    if want_ib:
        print(f"  init_boot cave  : lk+0x{dev['cave_off']:06x} ({len(dev['stub'])} bytes)")
        print(f"  hook #1 (size)  : lk+0x{dev['site_size_off']:06x} -> bl 0x{dev['hook_size_entry']:06x}")
        print(f"  hook #2 (copy)  : lk+0x{dev['site_copy_off']:06x} -> bl 0x{dev['hook_copy_entry']:06x}")
        print(f"  hook #3 (fb)    : lk+0x{dev['site_fb_off']:06x} -> bl 0x{dev['hook_fb_entry']:06x}")
    if want_dc:
        print(f"  decomp cave     : lk+0x{dev['decomp_cave_off']:06x} ({len(dev['decomp_stub'])} bytes)")
        print(f"  hook #4 (decomp): lk+0x{dev['site_decomp_off']:06x} -> bl 0x{dev['hook_decomp_entry']:06x}")
    print(f"  cert2 SHA-256   : {new_hash.hex()[:16]}...")
    print(f"  output          : {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
