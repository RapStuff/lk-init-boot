# lk-init-boot

Binary patcher for Fenrir-patched Transsion MediaTek AArch64 LK2 bootloader images. It provides two modular patches controlled by CLI flags:

- `--init-boot`: adds Android 13+ `init_boot` (`init_boot_a` / `init_boot_b`) generic ramdisk loading at boot time and publishes `init_boot` variables in fastboot mode.
- `--decompress` (alias `--lz4`): replaces the single `decompress_kernel()` call site with a multi-format decompressor supporting LZ4 Legacy, LZ4 Standard Frame (plus Skippable Frames), Gzip passthrough, and raw uncompressed ARM64 `Image`.

Supported targets:

| Key | Device | SoC | Bootloader |
| --- | --- | --- | --- |
| `kj7` | TECNO Spark 20 Pro+ (`TECNO-KJ7`) | MediaTek MT6789 (Helio G99) | AArch64 LK2 |

> [!WARNING]
> **DWYOR (Do With Your Own Risk).** Modifying and flashing bootloader partitions (`lk_a` / `lk_b`) can brick the device if flashed to the wrong slot or used on an incompatible build. Back up both `lk_a` and `lk_b` before flashing.
>
> Patch your `lk` image with [Fenrir](https://github.com/RapliVx/fenrir.git) before running this tool. Stock RSA-signed `lk` images are rejected. [Tachikoma](https://github.com/RapliVx/Tachikoma.git) is compatible because `lk+0x00a678..0x00a698` stays untouched.

## Why KJ7 needs this

Starting with Android 13 (GKI 2.0), the generic ramdisk moved out of `boot` into `init_boot`, and GKI kernel builds ship compressed with LZ4 or Gzip (or as raw `Image`). Stock KJ7 LK2 has three limitations:

1. It only reads the generic ramdisk from `boot_<slot>` and ignores `init_boot_<slot>`.
2. It omits `init_boot` from the static fastboot attribute table, so `fastboot flash init_boot <img.img>` fails on the host.
3. Its `decompress_kernel()` (`lk+0x00af68`) only accepts Gzip (`1f 8b`) and rejects LZ4 and raw ARM64 `Image` kernels.

With `--all` (the default when patching), KJ7 LK2 boots pure GKI `boot.img` images compressed with Gzip, LZ4 Legacy, LZ4 Standard Frame, or raw `Image`, while loading the generic ramdisk from `init_boot_<slot>` (falling back to `boot.img` when `init_boot` is empty or invalid).

## Prerequisites and compatibility

### Fenrir (required)

[Fenrir](https://github.com/RapliVx/fenrir.git) disables MediaTek verified-boot signature checks (`sec_get_vfy_policy`) and replaces the stock `cert2` block with a SHA-256 wrapper tagged by `FENRIR_OID`.

Before writing any bytes, `patch_lk_init_boot.py` verifies:

- `sec_get_vfy_policy` in `lk` (and `bl2_ext` when present) matches Fenrir's patched bytes (`00008052c0035fd6`).
- `cert2` starts with Fenrir's wrapper prefix (`0xa0` for `OVERRIDE` or `0x03` for `WRAP`), rejecting stock X.509 RSA certificates (`0x30`).
- `FENRIR_OID + SHA-256(lk)` inside `cert2` matches the input `lk` payload.

After injecting the selected stub(s) and hook(s), `patch_lk_init_boot.py` recomputes the `lk` SHA-256 digest and updates it inside `cert2`.

### Tachikoma (compatible)

[Tachikoma](https://github.com/RapliVx/Tachikoma.git) patches the fastboot key check around `lk+0x00a68c`. Neither patch touches `lk+0x00a678..0x00a698`, and `tests/test_patcher.py` asserts byte-for-byte preservation of that region.

## Memory layout and RX code caves (KJ7)

KJ7's `lk.img` uses MediaTek's `MKIMG` container (`magic = 0x58881688`) with a `0x200`-byte sub-image header. The `lk` payload maps to virtual base `0xffff000050f00000`:

| Region | Offset range (relative to `lk`) | Permissions | Notes |
| --- | --- | --- | --- |
| Decompress zero cave | `0x001880 .. 0x0023ff` | RX (`PXN=0`) | 2,944 bytes (`0xb80`) after EL1 `eret` (`0x1878`) |
| Decompress stub footprint | `0x001880 .. 0x001df8` | RX (`PXN=0`) | 1,401 bytes (`0x579`) used, 1,543 bytes free |
| `init_boot` zero cave | `0x089940 .. 0x089fff` | RX (`PXN=0`) | 1,728 bytes (`0x6c0`) at end of `.text` |
| `init_boot` stub footprint | `0x089940 .. 0x089d77` | RX (`PXN=0`) | 1,080 bytes (`0x438`) used, 648 bytes free |
| `.rodata` | `0x08a000 .. 0x0b9fff` | RO (`PXN=1`) | Read-only strings and tables |
| `.data` / `.bss` | `0x0ba000 .. 0x1a2fff` | RW (`PXN=1`) | Mutable runtime data |

Both stubs are position-independent AArch64 (`adr`, relative `b`/`bl` only, no writable globals) and use completely non-overlapping caves.

## Multi-format kernel decompressor (`--decompress` / `--lz4`)

In stock KJ7 LK2, `boot_linux()` (`lk+0x00bdf8`) calls `decompress_kernel(in, out, inlen, outlen)` (`lk+0x00af68`) at a single call site: `lk+0x00c36c` (`fffaff97`). Hook #4 redirects that `bl` to `hook_decompress_kernel()` (`lk+0x001880`):

| Input format | Magic (LE) | Handling |
| --- | --- | --- |
| Gzip | `1f 8b` (`inlen >= 10`) | Tail-calls stock `decompress_kernel()` (`0x00af68`) with original registers intact |
| LZ4 Legacy | `0x184C2102` | Decodes block sequence, supports concatenated legacy streams and trailing 4-byte Linux `size_append` |
| LZ4 Standard Frame | `0x184D2204` | Supports `-B4..-B7` independent and `-BD` dependent blocks, uncompressed blocks (bit 31), optional content size, dict ID, block checksum, and content checksum |
| LZ4 Skippable Frame | `0x184D2A50 .. 0x184D2A5F` | Skips arbitrary metadata frames before, between, or after standard frames |
| Raw ARM64 `Image` | `"ARM\x64"` at `+0x38` | Copies directly to `out` (skips copy if `in == out`) when `inlen <= outlen` |

Implementation safety notes:

- All unaligned header and block-size fields are read byte-by-byte via `ldrb` (`READ_U32_LE`), avoiding alignment faults even when `SCTLR_EL1.A == 1`.
- Literal copying uses 8-byte `ldr`/`str` only when both source and destination pointers are 8-byte aligned.
- Match copying runs byte-by-byte for overlap and RLE (`offset == 1`) safety.
- Every block length, offset, and output write performs overflow-safe bounds checks against `src_end`, `dst_end`, and `dst_base`.

Verification on AArch64 (`qemu-aarch64-static` against a real 43.6 MB 6.12 ARM64 `Image` plus synthetic payloads, unaligned inputs, Gzip passthrough, and 10 negative cases) passed 14/14 test vectors with bit-exact output matching.

## Boot-time `init_boot` and fastboot support (`--init-boot`)

- Hook #1 at `lk+0x00ccd0` wraps `get_ramdisk_size()` (`0x0a338`) to return `vendor_ramdisk_size + init_boot_rd_size` when `init_boot_<slot>` holds a valid boot header v3/v4 ramdisk.
- Hook #2 at `lk+0x00cee4..0x00cefc` streams the `init_boot_<slot>` ramdisk through a 64 KiB DMA-safe buffer, or falls back to the stock `boot.img` ramdisk if `init_boot` is empty or invalid.
- Hook #3 at `lk+0x0059e8` wraps `publish_attributes()` (`0x06460`) to dynamically publish `has-slot:init_boot`, `partition-size:init_boot_{a,b}`, and `partition-type:init_boot_{a,b}` from GPT.

When `init_boot` is accepted, UART logs:

```text
[init_boot] active: rd=0x<rd_size> total=0x<vendor_plus_init_boot>
```

## Usage

```text
usage: patch_lk_init_boot.py [device] <image> [flags] [-o output]
```

| Flag | Description |
| --- | --- |
| `--init-boot` | Patch `init_boot` ramdisk loader and fastboot variables |
| `--decompress`, `--lz4` | Patch multi-format kernel decompressor (LZ4 Legacy, LZ4 Frame, Gzip, Raw) |
| `--all` | Apply both `--init-boot` and `--decompress` (default when no feature flag is passed) |
| `--verify` | Check Fenrir `cert2` SHA-256 and installed patch status without modifying the file |
| `-o`, `--output` | Output path (defaults to `<stem>-initboot`, `-decompress`, or `-patched`) |

Examples:

```bash
# Apply both patches (default)
python3 patch_lk_init_boot.py kj7 lk.img -o lk-patched.img

# Apply only the multi-format decompressor (or add it onto an existing init_boot-patched image)
python3 patch_lk_init_boot.py kj7 lk-initboot.img --decompress -o lk-full.img

# Apply only init_boot (or add it onto an existing decompress-patched image)
python3 patch_lk_init_boot.py kj7 lk.img --init-boot -o lk-initboot.img

# Verify installed patches (prints status of both init_boot and decompress)
python3 patch_lk_init_boot.py --verify lk-patched.img
python3 patch_lk_init_boot.py --verify --all lk-patched.img
```

Incremental patching in either order (`--init-boot` then `--decompress`, or `--decompress` then `--init-boot`) produces byte-identical output to `--all`. Re-applying a patch that is already installed aborts cleanly.

## Repository layout

| Path | Role |
| --- | --- |
| [`patch_lk_init_boot.py`](patch_lk_init_boot.py) | CLI patcher and verifier with modular feature flags and incremental patching |
| [`src/init_boot_stub.S`](src/init_boot_stub.S) | PIC AArch64 assembly for `init_boot` ramdisk loading and fastboot publishing |
| [`src/stub.ld`](src/stub.ld) | Linker script for `init_boot_stub.S` (`lk+0x089940`, 17 LK2 symbols) |
| [`src/decompress_stub.S`](src/decompress_stub.S) | PIC AArch64 assembly for multi-format kernel decompression |
| [`src/decompress_stub.ld`](src/decompress_stub.ld) | Linker script for `decompress_stub.S` (`lk+0x001880`, 4 LK2 symbols) |
| [`src/build_stub.py`](src/build_stub.py) | Assembles both stubs with `clang`, `ld.lld`, and `llvm-objcopy`, enforcing cave limits |
| [`tests/test_patcher.py`](tests/test_patcher.py) | Automated tests for stub parity, all flag combinations, incremental patching, disassembly, and safety checks |
| [`LICENSE`](LICENSE) | Apache License 2.0 |

## KJ7 reference tables

### Hook table

| Address (relative to `lk`) | Original bytes | Patched instruction(s) | Purpose |
| --- | --- | --- | --- |
| `0x0059e8` | `9e020094` (`bl 0x06460`) | `bl 0x89bb8` | Hook #3: wrap `publish_attributes()` for `init_boot` fastboot vars |
| `0x00c36c` | `fffaff97` (`bl 0x0af68`) | `bl 0x01880` | Hook #4: replace `decompress_kernel()` call with multi-format stub |
| `0x00ccd0` | `9af5ff97` (`bl 0x0a338`) | `bl 0x89940` | Hook #1: override `get_ramdisk_size()` when `init_boot` is valid |
| `0x00cee4 .. 0x00cefc` | `get_boot_ramdisk_addr` + `size` + `memcpy` | `mov x0, x19; bl 0x89994; 5x nop` | Hook #2: stream `init_boot` ramdisk or fall back to `boot.img` |
| `0x001880 .. 0x001df8` | `0x00` zero padding | PIC AArch64 decompress stub | 1,401 / 2,944 bytes inside RX cave (1,543 bytes free) |
| `0x089940 .. 0x089d77` | `0x00` zero padding | PIC AArch64 `init_boot` stub | 1,080 / 1,728 bytes inside RX cave (648 bytes free) |

### Verified LK2 symbols

| Offset | Symbol | Used by |
| --- | --- | --- |
| `0x04d44` | `fastboot_publish(name, val)` | `init_boot` |
| `0x06460` | `publish_attributes()` | `init_boot` |
| `0x09b6c` | `get_header_version()` | `init_boot` |
| `0x09fe4` | `get_boot_ramdisk_addr()` | `init_boot` |
| `0x0a13c` | `get_boot_ramdisk_size()` | `init_boot` |
| `0x0a1c8` | `get_vendor_ramdisk_size()` | `init_boot` |
| `0x0a338` | `get_ramdisk_size()` | `init_boot` |
| `0x0af68` | `decompress_kernel(in, out, inlen, outlen)` | `decompress` |
| `0x0d698` | `current_time()` | `decompress` |
| `0x14dbc` | `get_suffix()` | `init_boot` |
| `0x651c4` | `bio_close(bdev)` | `init_boot` |
| `0x65234` | `bio_open_by_label(name)` | `init_boot` |
| `0x652c0` | `bio_read(bdev, buf, off, len)` | `init_boot` |
| `0x6646c` | `malloc(size)` | `init_boot` |
| `0x6659c` | `free(ptr)` | `init_boot` |
| `0x66b58` | `snprintf(buf, n, fmt, ...)` | `init_boot` |
| `0x6780c` | `dprintf(fmt, ...)` | both |
| `0x68188` | `memcpy(dst, src, n)` | both |
| `0x68638` | `memcmp(a, b, n)` | `init_boot` |

## Building and testing

Requires `clang` (AArch64 target), `ld.lld`, `llvm-objcopy`, `llvm-objdump`, and `python3`.

```bash
# Rebuild both stubs and print entry offsets + hex bytes
python3 src/build_stub.py

# Run the automated verification suite (accepts clean or already-patched Fenrir lk.img)
python3 tests/test_patcher.py /path/to/fenrir-lk.img
```

## Credits and license

- [Fenrir](https://github.com/RapliVx/fenrir.git): Transsion MediaTek LK signature and `cert2` bypass.
- [Tachikoma](https://github.com/RapliVx/Tachikoma.git): LK2 fastboot-key helper and safety model reference.

Licensed under the Apache License, Version 2.0. See [`LICENSE`](LICENSE).
