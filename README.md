# lk-init-boot

Binary patcher for **Fenrir-patched** Transsion MediaTek AArch64 **LK2** bootloader images that adds native Android 13+ **`init_boot`** (`init_boot_a` / `init_boot_b`) support — both at **boot time** (loading the generic ramdisk from `init_boot_<slot>`) and in **fastboot mode** (publishing slot, size, and type metadata for `fastboot flash` / `erase` / `getvar`).

Currently supported target:

| Key | Device | SoC | Bootloader |
| --- | --- | --- | --- |
| `kj7` | TECNO Spark 20 Pro+ (`TECNO-KJ7`) | MediaTek Helio G99 Ultimate (`MT6789`) | AArch64 LK2 |

> [!WARNING]
> **DWYOR (Do With Your Own Risk).** Modifying and flashing bootloader (`lk_a` / `lk_b`) partitions can brick your device if flashed to the wrong slot or used on an incompatible bootloader build. Always keep verified backups of both `lk_a` and `lk_b` before flashing.
>
> You **must** patch your `lk` image with [Fenrir](https://github.com/RapliVx/fenrir.git) first before using this tool. Stock RSA-signed `lk` images are rejected automatically. Compatible with [Tachikoma](https://github.com/RapliVx/Tachikoma.git) (the fastboot-key hook region at `lk+0x00a678..0x00a698` is never touched).

---

## Table of Contents

- [Background & Motivation](#background--motivation)
- [Prerequisites & Ecosystem Compatibility](#prerequisites--ecosystem-compatibility)
- [Technical Architecture & How It Works](#technical-architecture--how-it-works)
  - [LK2 Memory Layout & RX Code Cave (KJ7)](#lk2-memory-layout--rx-code-cave-kj7)
  - [Part 1 — Boot-Time `init_boot` Ramdisk Loading](#part-1--boot-time-init_boot-ramdisk-loading)
  - [Part 2 — Fastboot `init_boot` Support](#part-2--fastboot-init_boot-support)
- [Repository Structure](#repository-structure)
- [Usage, Flashing & Rollback](#usage-flashing--rollback)
  - [CLI Usage](#cli-usage)
  - [Built-in Safety Guards](#built-in-safety-guards)
  - [Step-by-Step Flashing Guide](#step-by-step-flashing-guide)
  - [Rollback & Recovery](#rollback--recovery)
- [KJ7 Reference Tables](#kj7-reference-tables)
  - [Hook Table](#hook-table)
  - [Injected Stub Entry Points](#injected-stub-entry-points)
  - [Verified LK2 Symbols](#verified-lk2-symbols)
- [Building from Source & Automated Verification](#building-from-source--automated-verification)
- [Porting to Other MediaTek LK2 Devices](#porting-to-other-mediatek-lk2-devices)
- [Credits & License](#credits--license)

---

## Background & Motivation

Starting with Android 13 (GKI 2.0), the generic ramdisk was separated from `boot` into a dedicated **`init_boot`** partition:

| Partition | Contents |
| --- | --- |
| `boot` | Pure GKI kernel image (`Image` / `Image.gz` / `Image.lz4`) |
| `init_boot` | Generic Android first-stage ramdisk (`ramdisk.cpio`) |
| `vendor_boot` | Vendor ramdisk, vendor bootconfig, and DTB |

Some MT6789 devices like the **TECNO Spark 20 Pro+ (`KJ7`)** ship with empty 8 MiB `init_boot_a` (`/dev/block/sdc33`) and `init_boot_b` (`/dev/block/sdc55`) GPT partitions left unused by stock firmware. However, the stock LK2 bootloader:

1. Only loads the generic ramdisk from `boot_<slot>`, ignoring `init_boot_<slot>`.
2. Does **not** publish `has-slot:init_boot`, `partition-size:init_boot_{a,b}`, or `partition-type:init_boot_{a,b}` in fastboot mode, causing host `fastboot flash init_boot <img.img>` to fail.

`lk-init-boot` bridges both gaps without breaking compatibility with legacy images:

- When `init_boot_<slot>` contains a valid Android boot header v3/v4 ramdisk, LK2 boots using `init_boot`'s generic ramdisk (allowing a **pure GKI `boot.img`** containing only the kernel).
- When `init_boot_<slot>` is empty, erased, missing, or invalid, LK2 **automatically falls back** to the stock `boot.img` ramdisk.

---

## Prerequisites & Ecosystem Compatibility

### 1. Fenrir (Required)

[Fenrir](https://github.com/RapliVx/fenrir.git) bypasses MediaTek's verified-boot signature checks (`sec_get_vfy_policy`) and wraps `cert2` with a SHA-256 digest block identified by `FENRIR_OID`.

Before patching, `patch_lk_init_boot.py` verifies:
- `sec_get_vfy_policy` in `lk` (and `bl2_ext` if present) is already patched by Fenrir (`00008052c0035fd6` = `mov w0, #0; ret`), rejecting stock code (`000100b4fd7bbfa9`).
- `cert2` starts with Fenrir's wrapper prefix (`0xa0` for `OVERRIDE` or `0x03` for `WRAP`), rejecting stock X.509 RSA `cert2` (`0x30`).
- The existing `FENRIR_OID + SHA-256(lk)` digest inside `cert2` matches the input `lk` payload (tested against both padded and unpadded `lk` end offsets).

After injecting the stub and hooks, the patcher automatically **recomputes and updates** the SHA-256 digest inside Fenrir's `cert2` wrapper.

### 2. Tachikoma (Compatible)

[Tachikoma](https://github.com/RapliVx/Tachikoma.git) patches the fastboot key check around `lk+0x00a68c`. `lk-init-boot` never modifies `lk+0x00a678..0x00a698`, so both tools can be applied in either order. (The automated test suite explicitly asserts byte-for-byte preservation of `lk+0x00a678..0x00a698`.)

---

## Technical Architecture & How It Works

### LK2 Memory Layout & RX Code Cave (KJ7)

The KJ7 `lk.img` is a MediaTek `MKIMG` container (`magic = 0x58881688`) with a `0x200`-byte sub-image header. Inside the `lk` payload (`dsize = 0xc6fe8`, linked at virtual base `0xffff000050f00000`):

| Region | Offset Range (relative to `lk`) | Permissions | Notes |
| --- | --- | --- | --- |
| `.text` (code) | `0x00000 .. 0x89768` | RX (`PXN=0`) | LK2 executable code |
| `.note.gnu.property` | `0x89768 .. 0x89924` | RX (`PXN=0`) | Alignment / property note |
| **RX zero code cave** | **`0x89940 .. 0x89fff`** | **RX (`PXN=0`)** | **`1,728` bytes (`0x6c0`) available** |
| — Used by stub | `0x89940 .. 0x89d77` | RX (`PXN=0`) | `1,080` bytes (`0x438`) |
| — Remaining free | `0x89d78 .. 0x89fff` | RX (`PXN=0`) | `648` bytes (`0x288`) free |
| `.rodata` | `0x8a000 .. 0xb9fff` | RO (`PXN=1`) | Read-only strings & tables |
| `.data` / `.bss` | `0xba000 .. 0x1a2fff` | RW (`PXN=1`) | Mutable runtime data |

The injected stub is assembled as a **position-independent** AArch64 binary (`adr`, relative `b`/`bl` only, zero writable globals) placed entirely inside the executable `.text` zero cave at `lk+0x089940`.

---

### Part 1 — Boot-Time `init_boot` Ramdisk Loading

`boot_linux_from_storage()` normally computes total ramdisk size via `get_ramdisk_size()` (`lk+0x0a338`) and copies the generic ramdisk from `boot.img` into memory immediately after `vendor_ramdisk`.

Two hook sites redirect this flow through our stub:
- **Hook #1 (`lk+0x00ccd0`)**: replaces `bl 0x0a338` with `bl hook_get_ramdisk_size` (`0x89940`).
- **Hook #2 (`lk+0x00cee4..0x00cefc`)**: replaces the 7-instruction `get_boot_ramdisk_addr` + `get_boot_ramdisk_size` + `memcpy(x19, x24, w0)` block with `mov x0, x19; bl hook_copy_generic_ramdisk (0x89994); 5x nop`.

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

#### Safety & Validation Checks in `init_boot_probe()`

Before `init_boot` is used, `init_boot_probe()` enforces all of the following checks (any failure cleanly returns `NULL` and falls back to stock `boot.img` ramdisk):

1. **Boot header version**: `get_header_version() >= 3` (only v3/v4 GKI boot layouts).
2. **Active A/B slot**: queries `get_suffix()` and formats `init_boot%s` (`init_boot_a` / `init_boot_b`).
3. **Partition existence & minimum size**: opens via `bio_open_by_label()` and requires `part_size >= 0x2000` (8 KiB).
4. **Android boot magic**: reads page 0 (`0x1000` bytes) and verifies the 8-byte `"ANDROID!"` magic.
5. **`init_boot` header version**: requires `header_version == 3` or `header_version == 4`.
6. **Non-empty ramdisk & 64-bit bounds check**: computes `rd_off = 0x1000 + align_up(kernel_size, 0x1000)`, requires `rd_size > 0`, and checks `rd_off + rd_size <= part_size` with carry-flag overflow protection (`adds` / `b.cs`).
7. **RAM buffer limit**: verifies `vendor_ramdisk_size + rd_size + 0x400 < 0x4000000` (`64 MiB` `LK_RAMDISK_SIZE` cap).

When valid, `hook_get_ramdisk_size()` logs to UART/serial:

```text
[init_boot] active: rd=0x<rd_size> total=0x<vendor_plus_init_boot>
```

And `hook_copy_generic_ramdisk()` allocates a 64 KiB (`0x10000`) DMA-safe bounce buffer via `malloc()`, streams the ramdisk from `init_boot_<slot>` via `bio_read()` into `dst` (aborting cleanly on short reads), frees the buffer, and closes `bdev`.

---

### Part 2 — Fastboot `init_boot` Support

Reverse-engineering KJ7's LK2 fastboot implementation (`device/tecno/kj7/prebuilt-images/lk.img`) showed:

- `cmd_flash` (`lk+0x075d4`), `flash_raw` (`lk+0x07fc4`), `flash_sparse` (`lk+0x08180`), and `cmd_erase` (`lk+0x07730`) have **no partition whitelist** (`0x07c7c` unconditionally returns `1`; only private Transsion partitions `tkv` and `tranfs` are checked). All of them open any GPT partition dynamically via `bio_open_by_label` (`0x65234`).
- However, `fastboot_init()` calls `publish_attributes()` (`lk+0x06460`) at **`lk+0x0059e8`** (`9e020094`), which iterates over a hardcoded **9-entry table** at `lk+0x8b428`: `lk`, `boot`, `vendor_boot`, `dtbo`, `md1img`, `super`, `system`, `vbmeta`, `userdata` — **`init_boot` is omitted**.
- Because `has-slot:init_boot` is unpublished, host `fastboot flash init_boot init_boot.img` sends `flash:init_boot` without `_a`/`_b`, failing with `partition does not exist`.

**Hook #3 (`lk+0x0059e8`)** redirects `bl 0x06460` to `hook_fastboot_publish` (`0x89bb8`):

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

Because `fastboot_publish(const char *name, const char *val)` (`lk+0x04d44`) internally duplicates both strings with `strdup` (`0x684d4`), publishing from stack-formatted buffers (`sz_buf[32]`) and `.rodata` literals is completely safe. Both `bdev` handles are closed immediately after reading `*(u64 *)(bdev + 0x20)`.

---

## Repository Structure

| Path | Description |
| --- | --- |
| [`patch_lk_init_boot.py`](patch_lk_init_boot.py) | Main CLI patcher & verifier. Parses MTK `MKIMG`, verifies Fenrir patches & `cert2`, validates hook sites & zero cave, writes the embedded stub + 3 hooks, and updates Fenrir's `cert2` SHA-256. |
| [`src/init_boot_stub.S`](src/init_boot_stub.S) | Position-independent AArch64 assembly source for `hook_get_ramdisk_size`, `hook_copy_generic_ramdisk`, `init_boot_probe`, `hook_fastboot_publish`, and `.rodata` literals. |
| [`src/stub.ld`](src/stub.ld) | Linker script pinning the stub base to `0x89940` and defining all 17 verified KJ7 LK2 symbol offsets. |
| [`src/build_stub.py`](src/build_stub.py) | Assembles, links, converts the stub to raw binary (`clang` + `ld.lld` + `llvm-objcopy`), checks size `<= 1,728` bytes, and prints entry offsets and hex bytes. |
| [`tests/test_patcher.py`](tests/test_patcher.py) | Automated test suite verifying byte-for-byte stub rebuild, patching, `--verify`, re-patch/stock rejection, Tachikoma preservation, all 17 branch targets, fastboot strings, and hook disassembly. |
| [`LICENSE`](LICENSE) | Apache License 2.0. |

---

## Usage, Flashing & Rollback

### CLI Usage

```text
usage: patch_lk_init_boot.py [device] <image> [-o output] [--verify]
```

- `device`: optional target key (defaults to `kj7` when omitted).
- `<image>`: path to a **Fenrir-patched** (and optionally Tachikoma-patched) `lk.img` / `lk.bin`.
- `-o`, `--output`: output path (defaults to `<stem>-initboot<suffix>`).
- `--verify`: verify an already-patched image (Fenrir checks, `cert2` SHA-256, stub bytes, and all 3 hooks) without modifying any file.

```bash
# Patch a Fenrir-patched lk.img
python3 patch_lk_init_boot.py kj7 lk.img -o lk-initboot.img

# Verify an already-patched image
python3 patch_lk_init_boot.py --verify lk-initboot.img
```

### Built-in Safety Guards

`patch_lk_init_boot.py` aborts without writing if any of these fail:
- Input is not a valid MTK `MKIMG` container (`0x58881688`) containing an `lk` sub-image.
- Fenrir `sec_get_vfy_policy` patch is missing from `lk` or `bl2_ext`.
- `cert2` is missing, uses stock X.509 RSA framing, or fails the `FENRIR_OID` SHA-256 match.
- Stub exceeds the RX `.text` boundary (`0x8a000`).
- Image is already patched (prevents double-patching).
- Any of the 3 target hook sites does not match the exact expected original instruction bytes.
- Code cave `lk+0x089940..0x089d78` contains any non-zero byte.

### Step-by-Step Flashing Guide

1. **Back up both stock/current `lk` slots from a rooted Android shell:**
   ```bash
   dd if=/dev/block/by-name/lk_a of=/sdcard/lk_a_backup.img
   dd if=/dev/block/by-name/lk_b of=/sdcard/lk_b_backup.img
   ```
   Copy both backups to your PC before flashing.

2. **Patch and verify your Fenrir-patched `lk.img`:**
   ```bash
   python3 patch_lk_init_boot.py kj7 lk.img -o lk-initboot.img
   python3 patch_lk_init_boot.py --verify lk-initboot.img
   ```

3. **Flash to one slot first (recommended for safe testing):**
   ```bash
   fastboot flash lk_a lk-initboot.img
   fastboot reboot bootloader
   ```

4. **Verify fastboot publishes `init_boot` variables:**
   ```bash
   fastboot getvar has-slot:init_boot
   # Expected: has-slot:init_boot: yes

   fastboot getvar partition-size:init_boot_a
   # Expected: partition-size:init_boot_a: 0x800000 (8 MiB)

   fastboot getvar partition-type:init_boot_a
   # Expected: partition-type:init_boot_a: raw
   ```

5. **Flash or erase `init_boot` normally:**
   ```bash
   # Flash active slot
   fastboot flash init_boot init_boot.img

   # Flash both slots
   fastboot flash --slot=all init_boot init_boot.img

   # Erase (triggers automatic fallback to boot.img ramdisk)
   fastboot erase init_boot
   ```

### Rollback & Recovery

- **Return to legacy `boot.img` ramdisk without restoring `lk`**: simply run `fastboot erase init_boot` (or `fastboot erase init_boot_a` / `init_boot_b`). With `init_boot` zeroed, `init_boot_probe()` automatically falls back to `boot.img`'s ramdisk.
- **Restore original `lk`**: flash your backup back via `fastboot flash lk_a lk_a_backup.img` (or switch to the untouched slot if you only flashed one slot).

---

## KJ7 Reference Tables

### Hook Table

| Address (relative to `lk`) | Original Bytes | Patched Instruction(s) | Purpose |
| --- | --- | --- | --- |
| `0x0059e8` | `9e020094` (`bl 0x06460`) | `bl 0x89bb8` | Hook #3: wrap `publish_attributes()` to publish `init_boot` fastboot vars |
| `0x00ccd0` | `9af5ff97` (`bl 0x0a338`) | `bl 0x89940` | Hook #1: override `get_ramdisk_size()` when `init_boot` is valid |
| `0x00cee4 .. 0x00cefc` | `get_boot_ramdisk_addr` + `size` + `memcpy` | `mov x0, x19; bl 0x89994; 5x nop` | Hook #2: stream `init_boot` ramdisk or fall back to `boot.img` |
| `0x089940 .. 0x089d77` | `0x00` zero padding | PIC AArch64 stub + `.rodata` | `1,080` / `1,728` bytes inside RX `.text` cave (`648` bytes free) |

### Injected Stub Entry Points

| Symbol | Address (relative to `lk`) | Offset in Cave |
| --- | --- | --- |
| `hook_get_ramdisk_size` | `0x89940` | `+0x000` |
| `hook_copy_generic_ramdisk` | `0x89994` | `+0x054` |
| `init_boot_probe` | `0x89a78` | `+0x138` |
| `hook_fastboot_publish` | `0x89bb8` | `+0x278` |

### Verified LK2 Symbols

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

---

## Building from Source & Automated Verification

### Requirements

- `clang` (with AArch64 target support)
- `ld.lld`
- `llvm-objcopy`
- `llvm-objdump`
- `python3`

### Commands

```bash
# Rebuild the stub and print entry points + hex bytes
python3 src/build_stub.py

# Run the full automated verification suite against a Fenrir-patched lk.img
python3 tests/test_patcher.py /path/to/fenrir-lk.img
```

`tests/test_patcher.py` verifies:
1. Freshly assembled `src/init_boot_stub.S` matches `KJ7_STUB_HEX` byte-for-byte and all 3 entry symbols match `patch_lk_init_boot.py`.
2. All 5 fastboot variable strings (`has-slot:init_boot`, `partition-size:init_boot_{a,b}`, `partition-type:init_boot_{a,b}`) exist in the stub.
3. Patching succeeds on a temporary copy and `--verify` passes.
4. Re-patching an already-patched image is rejected.
5. Stock (non-Fenrir) images are rejected.
6. Tachikoma's fastboot-key region (`lk+0x00a678..0x00a698`) is byte-identical.
7. Disassembly of the stub contains no `udf`/`<unknown>` instructions and every external branch target is in the 17-symbol allowlist.
8. Disassembly of Hook #1 (`0x00ccd0`), Hook #2 (`0x00cee4..0x00cefc`), and Hook #3 (`0x0059e8`) is valid and branches to the expected entry points.

---

## Porting to Other MediaTek LK2 Devices

To add another device key to `DEVICES` in `patch_lk_init_boot.py`:

1. Confirm the device uses AArch64 LK2 and locate an aligned zero-filled cave inside an executable RX `.text` page.
2. Verify all 17 LK2 function offsets for that bootloader binary in `src/stub.ld`.
3. Locate the three hook sites:
   - `site_fb_off`: call to `publish_attributes()` inside `fastboot_init()`.
   - `site_size_off`: call to `get_ramdisk_size()` inside `boot_linux_from_storage()`.
   - `site_copy_off`: generic ramdisk `memcpy()` block inside `boot_linux_from_storage()`.
4. Confirm the `bdev->total_size` field offset (`0x20` on KJ7) and `LK_RAMDISK_SIZE` cap (`0x4000000` on KJ7).
5. Rebuild with `src/build_stub.py`, add the device entry to `patch_lk_init_boot.py`, and run `tests/test_patcher.py`.

---

## Credits & License

- [Fenrir](https://github.com/RapliVx/fenrir.git) — Transsion MediaTek LK signature & `cert2` bypass.
- [Tachikoma](https://github.com/RapliVx/Tachikoma.git) — LK2 fastboot-key helper and safety model reference.

Licensed under the **Apache License, Version 2.0**. See [`LICENSE`](LICENSE).
