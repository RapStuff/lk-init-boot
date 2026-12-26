# lk-init-boot

Binary patcher for Fenrir-patched Transsion MediaTek AArch64 LK2 bootloader images. It adds Android 13+ `init_boot` (`init_boot_a` / `init_boot_b`) support at boot time (loading the generic ramdisk from `init_boot_<slot>`) and in fastboot mode (publishing slot, size, and partition type variables so `fastboot flash`, `fastboot erase`, and `fastboot getvar` work on `init_boot`).

Supported targets:

| Key | Device | SoC | Bootloader |
| --- | --- | --- | --- |
| `kj7` | TECNO Spark 20 Pro+ (`TECNO-KJ7`) | MediaTek MT6789 (Helio G99) | AArch64 LK2 |

> [!WARNING]
> **DWYOR (Do With Your Own Risk).** Modifying and flashing bootloader partitions (`lk_a` / `lk_b`) can brick the device if flashed to the wrong slot or used on an incompatible build. Back up both `lk_a` and `lk_b` before flashing.
>
> Patch your `lk` image with [Fenrir](https://github.com/RapliVx/fenrir.git) before running this tool. Stock RSA-signed `lk` images are rejected. [Tachikoma](https://github.com/RapliVx/Tachikoma.git) is compatible because `lk+0x00a678..0x00a698` stays untouched.

## Why KJ7 needs this

Starting with Android 13 (GKI 2.0), the generic ramdisk moved out of `boot` into `init_boot`:

| Partition | Contents |
| --- | --- |
| `boot` | Pure GKI kernel image (`Image` / `Image.gz` / `Image.lz4`) |
| `init_boot` | Generic Android first-stage ramdisk (`ramdisk.cpio`) |
| `vendor_boot` | Vendor ramdisk, vendor bootconfig, and DTB |

The TECNO Spark 20 Pro+ (`KJ7`) ships with empty 8 MiB `init_boot_a` (`/dev/block/sdc33`) and `init_boot_b` (`/dev/block/sdc55`) GPT partitions that stock firmware ignores. Its stock LK2 bootloader has two limitations:

1. It only reads the generic ramdisk from `boot_<slot>` and skips `init_boot_<slot>`.
2. It does not publish `has-slot:init_boot`, `partition-size:init_boot_{a,b}`, or `partition-type:init_boot_{a,b}` in fastboot mode, so `fastboot flash init_boot <img.img>` fails on the host.

With this patch applied, LK2 uses `init_boot_<slot>` whenever it holds a valid Android boot header v3/v4 ramdisk (allowing a pure GKI `boot.img` with only the kernel). If `init_boot_<slot>` is empty, erased, missing, or invalid, LK2 falls back to the stock `boot.img` ramdisk.

## Prerequisites and compatibility

### Fenrir (required)

[Fenrir](https://github.com/RapliVx/fenrir.git) disables MediaTek verified-boot signature checks (`sec_get_vfy_policy`) and replaces the stock `cert2` block with a SHA-256 wrapper tagged by `FENRIR_OID`.

Before writing any bytes, `patch_lk_init_boot.py` checks three conditions:

- `sec_get_vfy_policy` in `lk` (and `bl2_ext` when present) matches Fenrir's patched bytes (`00008052c0035fd6`, i.e., `mov w0, #0; ret`), not stock code (`000100b4fd7bbfa9`).
- `cert2` starts with Fenrir's wrapper prefix (`0xa0` for `OVERRIDE` or `0x03` for `WRAP`), rejecting stock X.509 RSA certificates (`0x30`).
- `FENRIR_OID + SHA-256(lk)` inside `cert2` matches the input `lk` payload (checking both padded and unpadded `lk` end offsets).

After injecting the stub and hooks, `patch_lk_init_boot.py` recomputes the `lk` SHA-256 digest and updates it inside `cert2`.

### Tachikoma (compatible)

[Tachikoma](https://github.com/RapliVx/Tachikoma.git) patches the fastboot key check around `lk+0x00a68c`. This patcher leaves `lk+0x00a678..0x00a698` intact, so you can apply Fenrir, Tachikoma, and `lk-init-boot` in any order after Fenrir. The test suite asserts byte-for-byte preservation of that range.

## How it works

### LK2 memory layout and RX code cave (KJ7)

KJ7's `lk.img` uses MediaTek's `MKIMG` container (`magic = 0x58881688`) with a `0x200`-byte sub-image header. The `lk` payload has `dsize = 0xc6fe8` and maps to virtual base `0xffff000050f00000`:

| Region | Offset range (relative to `lk`) | Permissions | Notes |
| --- | --- | --- | --- |
| `.text` (code) | `0x00000 .. 0x89768` | RX (`PXN=0`) | LK2 executable code |
| `.note.gnu.property` | `0x89768 .. 0x89924` | RX (`PXN=0`) | Alignment and property note |
| RX zero code cave | `0x89940 .. 0x89fff` | RX (`PXN=0`) | 1,728 bytes (`0x6c0`) available |
| Stub footprint | `0x89940 .. 0x89d77` | RX (`PXN=0`) | 1,080 bytes (`0x438`) used |
| Remaining cave space | `0x89d78 .. 0x89fff` | RX (`PXN=0`) | 648 bytes (`0x288`) free |
| `.rodata` | `0x8a000 .. 0xb9fff` | RO (`PXN=1`) | Read-only strings and tables |
| `.data` / `.bss` | `0xba000 .. 0x1a2fff` | RW (`PXN=1`) | Mutable runtime data |

The injected stub is position-independent AArch64 (`adr`, relative `b`/`bl` only, no writable globals) and sits strictly inside the executable `.text` zero cave starting at `lk+0x089940`.

### Boot-time `init_boot` ramdisk loading

In stock LK2, `boot_linux_from_storage()` calculates total ramdisk size with `get_ramdisk_size()` (`lk+0x0a338`) and copies the generic ramdisk from `boot.img` right after `vendor_ramdisk`.

Two hooks redirect that path into the stub:

- Hook #1 at `lk+0x00ccd0` replaces `bl 0x0a338` with `bl hook_get_ramdisk_size` (`0x89940`).
- Hook #2 at `lk+0x00cee4..0x00cefc` replaces the 7-instruction `get_boot_ramdisk_addr` + `get_boot_ramdisk_size` + `memcpy(x19, x24, w0)` sequence with `mov x0, x19; bl hook_copy_generic_ramdisk (0x89994); 5x nop`.

```mermaid
flowchart LR
    BOOT["boot_linux_from_storage()"] --> H1["Hook #1: hook_get_ramdisk_size()"]
    H1 --> P1["init_boot_probe()"]
    P1 -- "Valid v3/v4" --> S1["Return vendor_ramdisk_size + init_boot_rd_size"]
    P1 -- "Empty / invalid" --> F1["Call stock get_ramdisk_size()"]

    BOOT --> H2["Hook #2: hook_copy_generic_ramdisk(dst)"]
    H2 --> P2["init_boot_probe()"]
    P2 -- "Valid v3/v4" --> S2["Stream init_boot ramdisk via 64 KiB DMA buffer"]
    P2 -- "Empty / invalid" --> F2["Copy stock boot.img ramdisk"]

    S2 --> LINUX["Boot Linux kernel"]
    F2 --> LINUX
```

Before accepting `init_boot`, `init_boot_probe()` runs seven checks. If any check fails, it returns `NULL` and LK2 falls back to the stock `boot.img` ramdisk:

1. `get_header_version()` returns `>= 3` (only GKI v3/v4 boot layouts).
2. `get_suffix()` returns a non-null A/B slot suffix (`_a` or `_b`) to format `init_boot%s`.
3. `bio_open_by_label()` succeeds and `part_size >= 0x2000` (8 KiB).
4. Reading page 0 (`0x1000` bytes) succeeds and starts with the 8-byte `ANDROID!` magic.
5. The `init_boot` header version is `3` or `4`.
6. `rd_size > 0` and `rd_off + rd_size <= part_size`, where `rd_off = 0x1000 + align_up(kernel_size, 0x1000)` with 64-bit carry-flag overflow protection (`adds` / `b.cs`).
7. `vendor_ramdisk_size + rd_size + 0x400 < 0x4000000` (stays inside LK2's 64 MiB `LK_RAMDISK_SIZE` cap).

When `init_boot` is accepted, `hook_get_ramdisk_size()` prints this line to UART/serial:

```text
[init_boot] active: rd=0x<rd_size> total=0x<vendor_plus_init_boot>
```

`hook_copy_generic_ramdisk()` then allocates a 64 KiB (`0x10000`) DMA-safe bounce buffer via `malloc()`, reads `init_boot_<slot>` in chunks via `bio_read()`, copies each chunk to `dst` (stopping cleanly on a short read), frees the buffer, and closes `bdev`.

### Fastboot `init_boot` support

Disassembling KJ7's fastboot handlers in `device/tecno/kj7/prebuilt-images/lk.img` showed why flashing `init_boot` failed on stock LK2:

- `cmd_flash` (`lk+0x075d4`), `flash_raw` (`lk+0x07fc4`), `flash_sparse` (`lk+0x08180`), and `cmd_erase` (`lk+0x07730`) have no partition whitelist (`0x07c7c` always returns `1`; only private Transsion partitions `tkv` and `tranfs` are checked). All of them resolve GPT labels dynamically through `bio_open_by_label` (`0x65234`).
- `fastboot_init()` calls `publish_attributes()` (`lk+0x06460`) at `lk+0x0059e8` (`9e020094`). That function loops over a static 9-entry table at `lk+0x8b428` (`lk`, `boot`, `vendor_boot`, `dtbo`, `md1img`, `super`, `system`, `vbmeta`, `userdata`), which omits `init_boot`.
- Without `has-slot:init_boot`, host `fastboot flash init_boot init_boot.img` sends `flash:init_boot` with no slot suffix, and LK2 responds with `partition does not exist`.

Hook #3 at `lk+0x0059e8` replaces `bl 0x06460` with `bl hook_fastboot_publish` (`0x89bb8`):

```mermaid
flowchart LR
    INIT["fastboot_init()"] --> H3["Hook #3: hook_fastboot_publish()"]
    H3 --> ORIG["Call stock publish_attributes() (9 partitions)"]
    ORIG --> PROBE_A["bio_open_by_label('init_boot_a')"]
    PROBE_A -- "Found" --> PUB_A["Publish has-slot:init_boot = yes\npartition-size:init_boot_a = hex\npartition-type:init_boot_a = raw"]
    PUB_A --> PROBE_B["bio_open_by_label('init_boot_b')"]
    PROBE_B -- "Found" --> PUB_B["Publish partition-size:init_boot_b = hex\npartition-type:init_boot_b = raw"]
    PUB_B --> LOG["dprintf('[init_boot] fastboot published (sz=0x%llx)\\n')"]
    PROBE_A -- "Missing" --> DONE["Return"]
    PROBE_B -- "Missing" --> LOG
    LOG --> DONE
```

`fastboot_publish(const char *name, const char *val)` (`lk+0x04d44`) duplicates both arguments internally via `strdup` (`0x684d4`), so stack-formatted buffers (`sz_buf[32]`) and `.rodata` string literals are safe to pass. Both `bdev` handles are closed right after reading `*(u64 *)(bdev + 0x20)`.

## Repository layout

| Path | Role |
| --- | --- |
| [`patch_lk_init_boot.py`](patch_lk_init_boot.py) | CLI patcher and verifier. Parses MTK `MKIMG`, validates Fenrir patches and hook sites, injects the stub and 3 hooks, and updates Fenrir's `cert2` SHA-256. |
| [`src/init_boot_stub.S`](src/init_boot_stub.S) | Position-independent AArch64 assembly source for `hook_get_ramdisk_size`, `hook_copy_generic_ramdisk`, `init_boot_probe`, `hook_fastboot_publish`, and `.rodata` strings. |
| [`src/stub.ld`](src/stub.ld) | Linker script pinning the stub base to `0x89940` and defining all 17 verified KJ7 LK2 symbol offsets. |
| [`src/build_stub.py`](src/build_stub.py) | Builds the stub with `clang`, `ld.lld`, and `llvm-objcopy`, enforces the 1,728-byte cave limit, and prints entry addresses and hex bytes. |
| [`tests/test_patcher.py`](tests/test_patcher.py) | Automated verification script checking stub rebuild parity, `--verify`, re-patch and stock rejection, Tachikoma preservation, branch targets, fastboot strings, and hook disassembly. |
| [`LICENSE`](LICENSE) | Apache License 2.0. |

## Usage

```text
usage: patch_lk_init_boot.py [device] <image> [-o output] [--verify]
```

The optional `device` argument defaults to `kj7`. Without `-o`, output is written to `<stem>-initboot<suffix>`. Passing `--verify` checks Fenrir state, `cert2` SHA-256, stub bytes, and all 3 hooks without modifying the file.

```bash
# Patch a Fenrir-patched lk.img
python3 patch_lk_init_boot.py kj7 lk.img -o lk-initboot.img

# Verify an already-patched image
python3 patch_lk_init_boot.py --verify lk-initboot.img
```

### Pre-patch checks

`patch_lk_init_boot.py` aborts without writing if:

- The input is not a valid MTK `MKIMG` container (`0x58881688`) with an `lk` sub-image.
- Fenrir's `sec_get_vfy_policy` patch is absent from `lk` or `bl2_ext`.
- `cert2` is missing, still carries stock X.509 RSA framing, or fails the `FENRIR_OID` SHA-256 check.
- The stub would cross the RX `.text` boundary at `0x8a000`.
- The image already contains this patch (blocks double-patching).
- Any of the 3 hook sites differs from the expected original instruction bytes.
- The code cave `lk+0x089940..0x089d78` contains non-zero bytes.

### Flashing and testing

Back up both `lk` slots from a rooted Android shell and copy the backups off the phone:

```bash
dd if=/dev/block/by-name/lk_a of=/sdcard/lk_a_backup.img
dd if=/dev/block/by-name/lk_b of=/sdcard/lk_b_backup.img
```

Patch and verify the Fenrir-patched image, then flash one slot first to test safely:

```bash
python3 patch_lk_init_boot.py kj7 lk.img -o lk-initboot.img
python3 patch_lk_init_boot.py --verify lk-initboot.img
fastboot flash lk_a lk-initboot.img
fastboot reboot bootloader
```

Check that LK2 publishes the `init_boot` fastboot variables:

```bash
fastboot getvar has-slot:init_boot
# has-slot:init_boot: yes

fastboot getvar partition-size:init_boot_a
# partition-size:init_boot_a: 0x800000

fastboot getvar partition-type:init_boot_a
# partition-type:init_boot_a: raw
```

Once verified, flash or erase `init_boot` like any other slotted partition:

```bash
fastboot flash init_boot init_boot.img
fastboot flash --slot=all init_boot init_boot.img
fastboot erase init_boot
```

### Rollback

To return to loading the generic ramdisk from `boot.img` while keeping the patched `lk`, erase `init_boot` (`fastboot erase init_boot`, or target `init_boot_a` / `init_boot_b`). With `init_boot` empty, `init_boot_probe()` automatically falls back to `boot.img`.

To restore the previous bootloader, flash your backup image back (`fastboot flash lk_a lk_a_backup.img`) or switch back to the untouched slot.

## KJ7 reference tables

### Hook table

| Address (relative to `lk`) | Original bytes | Patched instruction(s) | Purpose |
| --- | --- | --- | --- |
| `0x0059e8` | `9e020094` (`bl 0x06460`) | `bl 0x89bb8` | Hook #3: wrap `publish_attributes()` to publish `init_boot` fastboot vars |
| `0x00ccd0` | `9af5ff97` (`bl 0x0a338`) | `bl 0x89940` | Hook #1: override `get_ramdisk_size()` when `init_boot` is valid |
| `0x00cee4 .. 0x00cefc` | `get_boot_ramdisk_addr` + `size` + `memcpy` | `mov x0, x19; bl 0x89994; 5x nop` | Hook #2: stream `init_boot` ramdisk or fall back to `boot.img` |
| `0x089940 .. 0x089d77` | `0x00` zero padding | PIC AArch64 stub + `.rodata` | 1,080 / 1,728 bytes inside RX `.text` cave (648 bytes free) |

### Stub entry points

| Symbol | Address (relative to `lk`) | Offset in cave |
| --- | --- | --- |
| `hook_get_ramdisk_size` | `0x89940` | `+0x000` |
| `hook_copy_generic_ramdisk` | `0x89994` | `+0x054` |
| `init_boot_probe` | `0x89a78` | `+0x138` |
| `hook_fastboot_publish` | `0x89bb8` | `+0x278` |

### Verified LK2 symbols

| Offset | Symbol | Role |
| --- | --- | --- |
| `0x04d44` | `fastboot_publish(name, val)` | Publishes a fastboot `getvar` pair (`strdup`s both arguments) |
| `0x06460` | `publish_attributes()` | Publishes the 9 stock partition attributes |
| `0x09b6c` | `get_header_version()` | Returns `boot.img` header version |
| `0x09fe4` | `get_boot_ramdisk_addr()` | Returns address of `boot.img` generic ramdisk |
| `0x0a13c` | `get_boot_ramdisk_size()` | Returns size of `boot.img` generic ramdisk |
| `0x0a1c8` | `get_vendor_ramdisk_size()` | Returns size of `vendor_boot` ramdisk |
| `0x0a338` | `get_ramdisk_size()` | Returns combined stock ramdisk size |
| `0x14dbc` | `get_suffix()` | Returns active slot suffix (`"_a"` / `"_b"`) |
| `0x651c4` | `bio_close(bdev)` | Closes a block device handle |
| `0x65234` | `bio_open_by_label(name)` | Opens a GPT partition by label |
| `0x652c0` | `bio_read(bdev, buf, off, len)` | Reads bytes from a block device |
| `0x6646c` | `malloc(size)` | Allocates heap memory |
| `0x6659c` | `free(ptr)` | Frees heap memory |
| `0x66b58` | `snprintf(buf, n, fmt, ...)` | Formats strings safely into stack buffers |
| `0x6780c` | `dprintf(fmt, ...)` | Prints debug logs to UART/serial console |
| `0x68188` | `memcpy(dst, src, n)` | Copies memory |
| `0x68638` | `memcmp(a, b, n)` | Compares memory |

## Building and testing

Requires `clang` (AArch64 target), `ld.lld`, `llvm-objcopy`, `llvm-objdump`, and `python3`.

```bash
# Rebuild the stub and print entry offsets + hex bytes
python3 src/build_stub.py

# Run the automated verification suite against a Fenrir-patched lk.img
python3 tests/test_patcher.py /path/to/fenrir-lk.img
```

`tests/test_patcher.py` checks:

1. Assembling `src/init_boot_stub.S` matches `KJ7_STUB_HEX` byte-for-byte, and all 3 entry symbols match `patch_lk_init_boot.py`.
2. All 5 fastboot variable strings (`has-slot:init_boot`, `partition-size:init_boot_{a,b}`, `partition-type:init_boot_{a,b}`) appear in the stub.
3. Patching a temporary copy succeeds and `--verify` passes.
4. Re-patching an already-patched image fails cleanly.
5. Stock (non-Fenrir) images are rejected.
6. Tachikoma's fastboot-key region (`lk+0x00a678..0x00a698`) is unchanged.
7. Disassembling the stub finds no `udf` or `<unknown>` instructions, and every external branch target belongs to the 17-symbol allowlist.
8. Disassembling Hook #1 (`0x00ccd0`), Hook #2 (`0x00cee4..0x00cefc`), and Hook #3 (`0x0059e8`) is valid and branches to the expected entry points.

## Porting to other MediaTek LK2 devices

To add another entry to `DEVICES` in `patch_lk_init_boot.py`:

1. Confirm the bootloader is AArch64 LK2 and find an aligned zero cave inside an executable RX `.text` page.
2. Verify all 17 LK2 symbol offsets for that binary in `src/stub.ld`.
3. Find the 3 hook sites: the `publish_attributes()` call inside `fastboot_init()`, the `get_ramdisk_size()` call inside `boot_linux_from_storage()`, and the generic ramdisk `memcpy()` block inside `boot_linux_from_storage()`.
4. Confirm the `bdev->total_size` field offset (`0x20` on KJ7) and the `LK_RAMDISK_SIZE` limit (`0x4000000` on KJ7).
5. Rebuild with `src/build_stub.py`, add the device config to `patch_lk_init_boot.py`, and run `tests/test_patcher.py`.

## Credits and license

- [Fenrir](https://github.com/RapliVx/fenrir.git): Transsion MediaTek LK signature and `cert2` bypass.
- [Tachikoma](https://github.com/RapliVx/Tachikoma.git): LK2 fastboot-key helper and safety model reference.

Licensed under the Apache License, Version 2.0. See [`LICENSE`](LICENSE).
