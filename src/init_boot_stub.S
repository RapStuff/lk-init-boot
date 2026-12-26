/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Position-independent AArch64 stub for TECNO Spark 20 Pro+ (KJ7 / MT6789) LK2.
 * Injected into the RX .text cave at lk+0x089940..0x08a000 (1724 bytes max).
 *
 * Probes init_boot_a / init_boot_b for a valid Android boot header v3/v4 image
 * with a non-empty generic ramdisk. When present and within LK_RAMDISK_SIZE,
 * overrides get_ramdisk_size() and generic ramdisk copy in boot_linux_from_storage().
 * When empty or invalid, falls back cleanly to stock boot.img ramdisk behavior.
 */

    .section .text.entry, "ax", %progbits
    .align 2
    .global hook_get_ramdisk_size
    .type hook_get_ramdisk_size, %function
hook_get_ramdisk_size:
    stp     x29, x30, [sp, #-0x30]!
    mov     x29, sp
    str     x19, [sp, #0x10]

    /* sp+0x20: u32 rd_off, sp+0x24: u32 rd_size */
    add     x0, sp, #0x20
    add     x1, sp, #0x24
    bl      init_boot_probe
    cbz     x0, .Lfallback_size

    /* bdev != NULL: close it and return vendor_ramdisk_size + rd_size */
    bl      lk_bio_close
    bl      lk_get_vendor_ramdisk_size
    ldr     w1, [sp, #0x24]         /* rd_size */
    add     w19, w0, w1             /* total */

    adr     x0, str_active
    mov     w2, w19
    bl      lk_dprintf

    mov     w0, w19
    ldr     x19, [sp, #0x10]
    ldp     x29, x30, [sp], #0x30
    ret

.Lfallback_size:
    ldr     x19, [sp, #0x10]
    ldp     x29, x30, [sp], #0x30
    b       lk_get_ramdisk_size
    .size hook_get_ramdisk_size, .-hook_get_ramdisk_size


    .section .text, "ax", %progbits
    .align 2
    .global hook_copy_generic_ramdisk
    .type hook_copy_generic_ramdisk, %function
/* void hook_copy_generic_ramdisk(void *dst) */
hook_copy_generic_ramdisk:
    stp     x29, x30, [sp, #-0x60]!
    mov     x29, sp
    stp     x19, x20, [sp, #0x10]
    stp     x21, x22, [sp, #0x20]
    stp     x23, x24, [sp, #0x30]
    str     x25, [sp, #0x40]

    mov     x19, x0                 /* x19 = dst */

    /* sp+0x50: u32 rd_off, sp+0x54: u32 rd_size */
    add     x0, sp, #0x50
    add     x1, sp, #0x54
    bl      init_boot_probe
    cbz     x0, .Lfallback_copy

    mov     x20, x0                 /* x20 = bdev */
    ldr     w21, [sp, #0x50]        /* x21 = cur_off (u32 zero-extended) */
    ldr     w22, [sp, #0x54]        /* x22 = remaining (u32 zero-extended) */

    /* Allocate 64 KiB DMA-safe bounce buffer */
    mov     x0, #0x10000
    bl      lk_malloc
    cbz     x0, .Lclose_only
    mov     x23, x0                 /* x23 = bounce buf */

.Lcopy_loop:
    cbz     w22, .Lcopy_done
    mov     w24, #0x10000           /* chunk = min(remaining, 0x10000) */
    cmp     w22, w24
    csel    w24, w22, w24, lo

    /* bio_read(bdev, buf, cur_off, chunk) */
    mov     x0, x20
    mov     x1, x23
    mov     x2, x21
    mov     x3, x24
    bl      lk_bio_read
    cmp     x0, x24
    b.ne    .Lfree_close            /* short read / I/O error: abort cleanly */

    /* memcpy(dst, buf, chunk) */
    mov     x0, x19
    mov     x1, x23
    mov     x2, x24
    bl      lk_memcpy

    add     x19, x19, x24
    add     x21, x21, x24
    sub     w22, w22, w24
    b       .Lcopy_loop

.Lcopy_done:
.Lfree_close:
    mov     x0, x23
    bl      lk_free
.Lclose_only:
    mov     x0, x20
    bl      lk_bio_close
    b       .Lcopy_ret

.Lfallback_copy:
    bl      lk_get_boot_ramdisk_addr
    mov     x20, x0                 /* src */
    bl      lk_get_boot_ramdisk_size
    cbz     x20, .Lcopy_ret
    cbz     w0, .Lcopy_ret
    mov     w2, w0
    mov     x1, x20
    mov     x0, x19
    bl      lk_memcpy

.Lcopy_ret:
    ldr     x25, [sp, #0x40]
    ldp     x23, x24, [sp, #0x30]
    ldp     x21, x22, [sp, #0x20]
    ldp     x19, x20, [sp, #0x10]
    ldp     x29, x30, [sp], #0x60
    ret
    .size hook_copy_generic_ramdisk, .-hook_copy_generic_ramdisk


    .align 2
    .type init_boot_probe, %function
/* bdev_t *init_boot_probe(u32 *out_rd_off, u32 *out_rd_size) */
init_boot_probe:
    stp     x29, x30, [sp, #-0x70]!
    mov     x29, sp
    stp     x19, x20, [sp, #0x10]
    stp     x21, x22, [sp, #0x20]
    stp     x23, x24, [sp, #0x30]
    /* sp+0x40..0x5f: char part_name[32] */

    mov     x19, x0                 /* out_rd_off */
    mov     x20, x1                 /* out_rd_size */

    /* Only apply to boot header v3+ */
    bl      lk_get_header_version
    cmp     w0, #3
    b.lo    .Lprobe_fail

    /* Format "init_boot%s" using current A/B slot suffix */
    bl      lk_get_suffix
    cbz     x0, .Lprobe_fail
    mov     x3, x0
    add     x0, sp, #0x40
    mov     x1, #32
    adr     x2, str_part_fmt
    bl      lk_snprintf

    /* Open init_boot_<slot> */
    add     x0, sp, #0x40
    bl      lk_bio_open_by_label
    cbz     x0, .Lprobe_fail
    mov     x21, x0                 /* x21 = bdev */

    /* part_size = *(u64 *)(bdev + 0x20); require >= 0x2000 */
    ldr     x22, [x21, #0x20]
    cmp     x22, #0x2, lsl #12      /* 0x2000 */
    b.lo    .Lprobe_close

    /* Allocate 4096-byte header buffer */
    mov     x0, #0x1000
    bl      lk_malloc
    cbz     x0, .Lprobe_close
    mov     x23, x0                 /* x23 = hdr */

    /* Read header page (offset 0, length 0x1000) */
    mov     x0, x21
    mov     x1, x23
    mov     x2, xzr
    mov     x3, #0x1000
    bl      lk_bio_read
    cmp     x0, #0x1000
    b.ne    .Lprobe_free_close

    /* Check magic "ANDROID!" */
    mov     x0, x23
    adr     x1, str_magic
    mov     x2, #8
    bl      lk_memcmp
    cbnz    w0, .Lprobe_free_close

    /* Check header_version == 3 || header_version == 4 */
    ldr     w8, [x23, #0x28]
    cmp     w8, #3
    b.eq    .Lhdr_ok
    cmp     w8, #4
    b.ne    .Lprobe_free_close
.Lhdr_ok:

    /* rd_off = 0x1000 + align_up(kernel_size, 0x1000) */
    ldr     w8, [x23, #0x08]        /* kernel_size */
    add     x8, x8, #0xfff
    and     x8, x8, #~0xfff
    add     x8, x8, #0x1000         /* x8 = rd_off (64-bit) */

    /* rd_size = *(u32 *)(hdr + 0x0c); require > 0 */
    ldr     w24, [x23, #0x0c]       /* x24 = rd_size (zero-extended) */
    cbz     w24, .Lprobe_free_close

    /* Check rd_off + rd_size <= part_size (64-bit safe) */
    adds    x9, x8, x24
    b.cs    .Lprobe_free_close
    cmp     x9, x22
    b.hi    .Lprobe_free_close

    /* Check vendor_ramdisk_size + rd_size + 0x400 < 0x4000000 (LK_RAMDISK_SIZE) */
    str     x8, [sp, #0x60]         /* save rd_off */
    bl      lk_get_vendor_ramdisk_size
    mov     w10, w0                 /* x10 = vendor_sz (zero-extended) */
    add     x10, x10, x24
    add     x10, x10, #0x400
    mov     x11, #0x4000000
    cmp     x10, x11
    b.hs    .Lprobe_free_close

    /* Free header buffer, store outputs, return bdev */
    mov     x0, x23
    bl      lk_free
    ldr     x8, [sp, #0x60]
    str     w8, [x19]
    str     w24, [x20]
    mov     x0, x21
    b       .Lprobe_ret

.Lprobe_free_close:
    mov     x0, x23
    bl      lk_free
.Lprobe_close:
    mov     x0, x21
    bl      lk_bio_close
.Lprobe_fail:
    mov     x0, xzr
.Lprobe_ret:
    ldp     x23, x24, [sp, #0x30]
    ldp     x21, x22, [sp, #0x20]
    ldp     x19, x20, [sp, #0x10]
    ldp     x29, x30, [sp], #0x70
    ret
    .size init_boot_probe, .-init_boot_probe


    .align 2
    .global hook_fastboot_publish
    .type hook_fastboot_publish, %function
/*
 * Wraps publish_attributes() called from fastboot_init() at lk+0x0059e8.
 * Publishes has-slot:init_boot, partition-size:init_boot_{a,b}, and
 * partition-type:init_boot_{a,b} dynamically from GPT so host `fastboot flash
 * init_boot <img.img>`, `--slot=all`, `erase init_boot`, and `getvar` work.
 */
hook_fastboot_publish:
    stp     x29, x30, [sp, #-0x50]!
    mov     x29, sp
    stp     x19, x20, [sp, #0x10]
    /* sp+0x20..0x3f: char sz_buf[32] */

    bl      lk_publish_attributes

    /* Probe init_boot_a */
    adr     x0, str_ib_a
    bl      lk_bio_open_by_label
    cbz     x0, .Lfb_ret
    ldr     x19, [x0, #0x20]        /* x19 = init_boot_a total_size */
    bl      lk_bio_close

    /* fastboot_publish("has-slot:init_boot", "yes") */
    adr     x0, str_fb_has_slot
    adr     x1, str_fb_yes
    bl      lk_fastboot_publish

    /* snprintf(sz_buf, 32, "%llx", x19) */
    add     x0, sp, #0x20
    mov     x1, #32
    adr     x2, str_fb_hex
    mov     x3, x19
    bl      lk_snprintf

    adr     x0, str_fb_sz_a
    add     x1, sp, #0x20
    bl      lk_fastboot_publish

    adr     x0, str_fb_type_a
    adr     x1, str_fb_raw
    bl      lk_fastboot_publish

    /* Probe init_boot_b */
    adr     x0, str_ib_b
    bl      lk_bio_open_by_label
    cbz     x0, .Lfb_log
    ldr     x20, [x0, #0x20]        /* x20 = init_boot_b total_size */
    bl      lk_bio_close

    add     x0, sp, #0x20
    mov     x1, #32
    adr     x2, str_fb_hex
    mov     x3, x20
    bl      lk_snprintf

    adr     x0, str_fb_sz_b
    add     x1, sp, #0x20
    bl      lk_fastboot_publish

    adr     x0, str_fb_type_b
    adr     x1, str_fb_raw
    bl      lk_fastboot_publish

.Lfb_log:
    adr     x0, str_fb_active
    mov     x1, x19
    bl      lk_dprintf

.Lfb_ret:
    ldp     x19, x20, [sp, #0x10]
    ldp     x29, x30, [sp], #0x50
    ret
    .size hook_fastboot_publish, .-hook_fastboot_publish


    .section .rodata, "a", %progbits
str_part_fmt:
    .asciz  "init_boot%s"
str_magic:
    .ascii  "ANDROID!"
str_active:
    .asciz  "[init_boot] active: rd=0x%x total=0x%x\n"
str_ib_a:
    .asciz  "init_boot_a"
str_ib_b:
    .asciz  "init_boot_b"
str_fb_has_slot:
    .asciz  "has-slot:init_boot"
str_fb_sz_a:
    .asciz  "partition-size:init_boot_a"
str_fb_sz_b:
    .asciz  "partition-size:init_boot_b"
str_fb_type_a:
    .asciz  "partition-type:init_boot_a"
str_fb_type_b:
    .asciz  "partition-type:init_boot_b"
str_fb_yes:
    .asciz  "yes"
str_fb_raw:
    .asciz  "raw"
str_fb_hex:
    .asciz  "%llx"
str_fb_active:
    .asciz  "[init_boot] fastboot published (sz=0x%llx)\n"
