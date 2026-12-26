/* Linker script for TECNO KJ7 LK2 init_boot code-cave stub */
OUTPUT_ARCH(aarch64)
ENTRY(hook_get_ramdisk_size)

/* Verified LK2 function offsets relative to lk payload base (0x0) */
lk_fastboot_publish       = 0x04d44;
lk_publish_attributes     = 0x06460;
lk_get_header_version     = 0x09b6c;
lk_get_boot_ramdisk_addr  = 0x09fe4;
lk_get_boot_ramdisk_size  = 0x0a13c;
lk_get_vendor_ramdisk_size = 0x0a1c8;
lk_get_ramdisk_size       = 0x0a338;
lk_get_suffix             = 0x14dbc;
lk_bio_close              = 0x651c4;
lk_bio_open_by_label      = 0x65234;
lk_bio_read               = 0x652c0;
lk_malloc                 = 0x6646c;
lk_free                   = 0x6659c;
lk_snprintf               = 0x66b58;
lk_dprintf                = 0x6780c;
lk_memcpy                 = 0x68188;
lk_memcmp                 = 0x68638;

SECTIONS
{
    . = 0x89940;
    .text : ALIGN(4) {
        *(.text.entry)
        *(.text*)
        . = ALIGN(4);
        *(.rodata*)
    }
    /DISCARD/ : {
        *(.comment*)
        *(.note*)
        *(.eh_frame*)
    }
}
