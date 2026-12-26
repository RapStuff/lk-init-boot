/* Linker script for TECNO KJ7 LK2 multi-format kernel decompress code-cave stub */
OUTPUT_ARCH(aarch64)
ENTRY(hook_decompress_kernel)

/* Verified LK2 function offsets relative to lk payload base (0x0) */
lk_decompress_kernel    = 0x0af68;
lk_current_time         = 0x0d698;
lk_dprintf              = 0x6780c;
lk_memcpy               = 0x68188;

SECTIONS
{
    . = 0x001880;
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
