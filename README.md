# lk-init-boot

Binary patcher for Fenrir-patched Transsion MediaTek AArch64 LK2 bootloader images to add native Android 13+ **`init_boot`** (`init_boot_a` / `init_boot_b`) generic ramdisk loading support.

Currently supported target: `kj7` (**TECNO Spark 20 Pro+**, `MT6789`).

> [!WARNING]
> **DWYOR (Do With Your Own Risk).** Modifying and flashing bootloader (`lk`) partitions can brick your device if flashed to the wrong slot or used on an incompatible build. Always keep a verified backup of `lk_a` and `lk_b` before flashing.
>
> You **must** patch your `lk` image with [Fenrir](https://github.com/RapliVx/fenrir.git) first before using this tool. Stock RSA-signed `lk` images are rejected automatically. Compatible with [Tachikoma](https://github.com/RapliVx/Tachikoma.git) (`lk+0x00a68c` fastboot hook is untouched).

## Why This Exists

Some MT6789 devices like the TECNO Spark 20 Pro+ (`KJ7`) ship with empty 8 MiB `init_boot_a` / `init_boot_b` GPT partitions, while their stock LK2 bootloader only loads `boot` and `vendor_boot`.

`patch_lk_init_boot.py` injects a 1,080-byte position-independent AArch64 stub into LK2's executable `.text` padding cave (`lk+0x089940 .. lk+0x089d78`) and hooks `boot_linux_from_storage()` and `fastboot_init()` so LK2:
1. Probes `init_boot_<slot>` (`init_boot_a` / `init_boot_b`) for a valid Android boot header v3/v4 (`ANDROID!`) with a non-empty ramdisk that fits within both the partition and `LK_RAMDISK_SIZE` (`64 MiB`).
2. When valid, streams the generic ramdisk from `init_boot_<slot>` in 64 KiB DMA-safe chunks immediately after `vendor_ramdisk` in RAM.
3. When empty, missing, or invalid, **falls back automatically** to the stock `boot.img` ramdisk behavior.
4. Publishes `has-slot:init_boot`, `partition-size:init_boot_{a,b}`, and `partition-type:init_boot_{a,b}` dynamically from GPT during `fastboot_init()`, enabling native `fastboot flash init_boot`, `fastboot flash --slot=all init_boot`, `fastboot erase init_boot`, and `fastboot getvar` support.

```mermaid
flowchart LR
    BOOT["boot_linux_from_storage()"] --> PROBE["init_boot_probe()"]
    PROBE -- "Valid v3/v4 init_boot" --> STREAM["Read init_boot ramdisk\n(64 KiB chunks after vendor_ramdisk)"]
    PROBE -- "Empty / invalid init_boot" --> FALLBACK["Fallback: stock boot.img ramdisk"]
    STREAM --> LINUX["Boot Linux kernel"]
    FALLBACK --> LINUX
```

## Usage

```bash
# Patch a Fenrir-patched (and optionally Tachikoma-patched) lk.img
python3 patch_lk_init_boot.py kj7 lk.img -o lk-initboot.img

# Verify an already-patched image
python3 patch_lk_init_boot.py --verify lk-initboot.img
```

Before flashing (recommended: test one slot or keep `lk_a`/`lk_b` backup):

```bash
# Back up from rooted Android shell
dd if=/dev/block/by-name/lk_a of=/sdcard/lk_a_backup.img
dd if=/dev/block/by-name/lk_b of=/sdcard/lk_b_backup.img

# Flash via fastboot
fastboot flash lk_a lk-initboot.img

# After rebooting into patched LK2 fastboot:
fastboot getvar has-slot:init_boot
fastboot flash init_boot init_boot.img
fastboot flash --slot=all init_boot init_boot.img
fastboot erase init_boot
```

## KJ7 LK2 Hook Table

| Address (relative to `lk`) | Purpose |
| --- | --- |
| `0x0059e8` | Hook #3 (`bl hook_fastboot_publish`, originally `bl 0x06460`) |
| `0x00ccd0` | Hook #1 (`bl hook_get_ramdisk_size`, originally `bl 0x0a338`) |
| `0x00cee4 .. 0x00cefc` | Hook #2 (`mov x0, x19; bl hook_copy_generic_ramdisk; 5x nop`) |
| `0x089940 .. 0x089d78` | Injected RX stub (`1080` / `1728` bytes inside `.text` padding) |

## Verified LK2 Symbols Used

| Offset | Function |
| --- | --- |
| `0x04d44` | `fastboot_publish()` |
| `0x06460` | `publish_attributes()` |
| `0x09b6c` | `get_header_version()` |
| `0x09fe4` | `get_boot_ramdisk_addr()` |
| `0x0a13c` | `get_boot_ramdisk_size()` |
| `0x0a1c8` | `get_vendor_ramdisk_size()` |
| `0x0a338` | `get_ramdisk_size()` |
| `0x14dbc` | `get_suffix()` |
| `0x651c4` | `bio_close()` |
| `0x65234` | `bio_open_by_label()` |
| `0x652c0` | `bio_read()` |
| `0x6646c` | `malloc()` |
| `0x6659c` | `free()` |
| `0x66b58` | `snprintf()` |
| `0x6780c` | `dprintf()` |
| `0x68188` | `memcpy()` |
| `0x68638` | `memcmp()` |

## Rebuilding the Stub & Running Tests

Requires `clang`, `ld.lld`, `llvm-objcopy`, `llvm-objdump`, and `python3`:

```bash
python3 src/build_stub.py
python3 tests/test_patcher.py /path/to/fenrir-lk.img
```

## License

Licensed under the Apache License, Version 2.0. See [`LICENSE`](LICENSE).
