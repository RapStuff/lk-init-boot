/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Position-independent AArch64 multi-format kernel decompressor stub for
 * TECNO Spark 20 Pro+ (KJ7 / MT6789) LK2.
 * Injected into the RX .text zero cave at lk+0x001880..0x002400 (2944 bytes max).
 *
 * Replaces the single call site `bl decompress_kernel` at lk+0x00c36c.
 * Signature: int hook_decompress_kernel(const u8 *in, u8 *out, u32 inlen, u32 outlen)
 *
 * Supported formats:
 *   - Gzip (1f 8b)                         -> tail-calls stock decompress_kernel()
 *   - LZ4 Legacy (0x184C2102 LE)           -> concatenated streams + size_append trailer
 *   - LZ4 Standard Frame (0x184D2204 LE)   -> independent/dependent, block/content checksum,
 *                                             uncompressed blocks, skippable frames
 *                                             (0x184D2A50..0x184D2A5F), concatenated frames
 *   - Raw uncompressed ARM64 Image         -> "ARM\x64" magic at +0x38
 */

    .macro READ_U32_LE dst_w, ptr_x
    ldrb    \dst_w, [\ptr_x, #0]
    ldrb    w16, [\ptr_x, #1]
    orr     \dst_w, \dst_w, w16, lsl #8
    ldrb    w16, [\ptr_x, #2]
    orr     \dst_w, \dst_w, w16, lsl #16
    ldrb    w16, [\ptr_x, #3]
    orr     \dst_w, \dst_w, w16, lsl #24
    .endm

    .section .text.entry, "ax", %progbits
    .align 2
    .global hook_decompress_kernel
    .type hook_decompress_kernel, %function
hook_decompress_kernel:
    /* Sanity checks before allocating a stack frame */
    cbz     x0, .Lfast_err
    cbz     x1, .Lfast_err
    cmp     w2, #4
    b.lo    .Lfast_err
    cbz     w3, .Lfast_err

    /* Gzip fast path (1f 8b, inlen >= 10): tail-call stock decompress_kernel() */
    ldrb    w8, [x0, #0]
    cmp     w8, #0x1f
    b.ne    .Lnot_gzip
    ldrb    w8, [x0, #1]
    cmp     w8, #0x8b
    b.ne    .Lnot_gzip
    cmp     w2, #10
    b.lo    .Lfast_err
    b       lk_decompress_kernel

.Lfast_err:
    mov     w0, #-1
    ret

.Lnot_gzip:
    stp     x29, x30, [sp, #-0x60]!
    mov     x29, sp
    stp     x19, x20, [sp, #0x10]
    stp     x21, x22, [sp, #0x20]
    stp     x23, x24, [sp, #0x30]
    stp     x25, x26, [sp, #0x40]
    str     x27, [sp, #0x50]

    mov     x19, x0                 /* src = in */
    mov     w24, w2                 /* inlen (zero-extended) */
    add     x20, x19, x24           /* src_end = in + inlen */
    mov     x21, x1                 /* dst = out */
    mov     w8, w3                  /* outlen (zero-extended) */
    add     x22, x21, x8            /* out_end = out + outlen */
    mov     x23, x1                 /* dst_base = out */

    bl      lk_current_time
    mov     w25, w0                 /* t0 */

    /* Read first 4-byte LE magic */
    READ_U32_LE w8, x19

    /* LZ4 Legacy: 0x184C2102 */
    mov     w9, #0x2102
    movk    w9, #0x184c, lsl #16
    cmp     w8, w9
    b.eq    .Llz4_legacy

    /* LZ4 Standard Frame: 0x184D2204 */
    mov     w9, #0x2204
    movk    w9, #0x184d, lsl #16
    cmp     w8, w9
    b.eq    .Llz4_frame_outer

    /* LZ4 Skippable Frame: 0x184D2A50..0x184D2A5F */
    and     w10, w8, #0xfffffff0
    mov     w9, #0x2a50
    movk    w9, #0x184d, lsl #16
    cmp     w10, w9
    b.eq    .Llz4_frame_outer

    /* Raw ARM64 Image: inlen >= 0x40 && *(u32_le*)(in + 0x38) == "ARM\x64" */
    cmp     w24, #0x40
    b.lo    .Lret_err
    add     x10, x19, #0x38
    READ_U32_LE w8, x10
    mov     w9, #0x5241             /* 'A','R' */
    movk    w9, #0x644d, lsl #16    /* 'M',0x64 */
    cmp     w8, w9
    b.ne    .Lret_err
    sub     x10, x22, x23           /* outlen */
    cmp     x24, x10
    b.hi    .Lret_err
    cmp     x19, x23
    b.eq    .Lraw_done
    mov     x0, x23
    mov     x1, x19
    mov     x2, x24
    bl      lk_memcpy
.Lraw_done:
    bl      lk_current_time
    sub     w3, w0, w25
    adr     x0, str_raw
    mov     w1, w24
    mov     w2, w24
    bl      lk_dprintf
    b       .Lret_ok

/* ---------------- LZ4 Legacy (0x184C2102) ---------------- */
.Llz4_legacy:
    add     x19, x19, #4            /* skip initial magic */

.Llz4_legacy_loop:
    sub     x9, x20, x19
    cmp     x9, #4
    b.lo    .Llz4_legacy_done

    READ_U32_LE w26, x19            /* blk_sz */
    add     x19, x19, #4
    cbz     w26, .Llz4_legacy_done

    /* Concatenated legacy magic? */
    mov     w9, #0x2102
    movk    w9, #0x184c, lsl #16
    cmp     w26, w9
    b.eq    .Llz4_legacy_loop

    sub     x9, x20, x19
    cmp     x26, x9
    b.ls    .Llz4_legacy_blk
    /* If at exact EOF and we already emitted output, allow 4-byte size_append trailer */
    cbnz    x9, .Lret_err
    cmp     x21, x23
    b.hi    .Llz4_legacy_done
    b       .Lret_err

.Llz4_legacy_blk:
    add     x27, x19, x26           /* block end */
    mov     x0, x19
    mov     x1, x27
    mov     x2, x21
    mov     x3, x22
    mov     x4, x23
    bl      lz4_decode_block
    cbz     x0, .Lret_err
    mov     x21, x0
    mov     x19, x27
    b       .Llz4_legacy_loop

.Llz4_legacy_done:
    cmp     x21, x23
    b.ls    .Lret_err
    bl      lk_current_time
    sub     w3, w0, w25
    adr     x0, str_legacy
    mov     w1, w24
    sub     x2, x21, x23
    bl      lk_dprintf
    b       .Lret_ok

/* ---------------- LZ4 Standard / Skippable Frame ---------------- */
.Llz4_frame_outer:
    sub     x9, x20, x19
    cmp     x9, #4
    b.lo    .Llz4_frame_done

    READ_U32_LE w8, x19
    add     x19, x19, #4

    /* Skippable frame: 0x184D2A50..0x184D2A5F */
    and     w10, w8, #0xfffffff0
    mov     w9, #0x2a50
    movk    w9, #0x184d, lsl #16
    cmp     w10, w9
    b.ne    .Llz4_check_std_magic

    sub     x9, x20, x19
    cmp     x9, #4
    b.lo    .Lret_err
    READ_U32_LE w10, x19
    add     x19, x19, #4
    sub     x9, x20, x19
    cmp     x10, x9
    b.hi    .Lret_err
    add     x19, x19, x10
    b       .Llz4_frame_outer

.Llz4_check_std_magic:
    mov     w9, #0x2204
    movk    w9, #0x184d, lsl #16
    cmp     w8, w9
    b.eq    .Llz4_frame_hdr

    /* Allow trailing zero padding or 4-byte size_append trailer after valid output */
    cmp     x21, x23
    b.ls    .Lret_err
    cbz     w8, .Llz4_frame_done
    cmp     x19, x20
    b.eq    .Llz4_frame_done
    b       .Lret_err

.Llz4_frame_hdr:
    /* Need FLG + BD + HC (minimum 3 bytes) */
    sub     x9, x20, x19
    cmp     x9, #3
    b.lo    .Lret_err

    ldrb    w26, [x19, #0]          /* w26 = FLG */
    /* Version bits [7:6] must be 01, reserved bit [1] must be 0 */
    and     w9, w26, #0xc0
    cmp     w9, #0x40
    b.ne    .Lret_err
    tbnz    w26, #1, .Lret_err

    mov     w10, #3                 /* FLG + BD + HC */
    tbz     w26, #3, .Lno_csize     /* C.Size (bit 3): +8 bytes */
    add     w10, w10, #8
.Lno_csize:
    tbz     w26, #0, .Lno_dictid    /* DictID (bit 0): +4 bytes */
    add     w10, w10, #4
.Lno_dictid:
    sub     x9, x20, x19
    cmp     x10, x9
    b.hi    .Lret_err
    add     x19, x19, x10

.Llz4_frame_blk_loop:
    sub     x9, x20, x19
    cmp     x9, #4
    b.lo    .Lret_err

    READ_U32_LE w8, x19
    add     x19, x19, #4

    /* EndMark (0x00000000) */
    cbnz    w8, .Llz4_frame_blk_data
    tbz     w26, #2, .Llz4_frame_outer  /* C.Checksum (bit 2): skip 4 bytes */
    sub     x9, x20, x19
    cmp     x9, #4
    b.lo    .Lret_err
    add     x19, x19, #4
    b       .Llz4_frame_outer

.Llz4_frame_blk_data:
    and     w10, w8, #0x7fffffff    /* bsz (zero-extended into x10) */
    sub     x9, x20, x19
    cmp     x10, x9
    b.hi    .Lret_err
    add     x27, x19, x10           /* block payload end */

    tbz     w8, #31, .Llz4_frame_blk_comp

    /* Uncompressed block */
    sub     x9, x22, x21
    cmp     x10, x9
    b.hi    .Lret_err
    cbz     w10, .Llz4_frame_blk_next
    mov     x0, x21
    mov     x1, x19
    mov     x2, x10
    add     x21, x21, x10
    bl      lk_memcpy
    b       .Llz4_frame_blk_next

.Llz4_frame_blk_comp:
    mov     x0, x19
    mov     x1, x27
    mov     x2, x21
    mov     x3, x22
    mov     x4, x23                 /* dst_base = out (supports -BI and -BD) */
    bl      lz4_decode_block
    cbz     x0, .Lret_err
    mov     x21, x0

.Llz4_frame_blk_next:
    mov     x19, x27
    tbz     w26, #4, .Llz4_frame_blk_loop   /* B.Checksum (bit 4): skip 4 bytes */
    sub     x9, x20, x19
    cmp     x9, #4
    b.lo    .Lret_err
    add     x19, x19, #4
    b       .Llz4_frame_blk_loop

.Llz4_frame_done:
    cmp     x21, x23
    b.ls    .Lret_err
    bl      lk_current_time
    sub     w3, w0, w25
    adr     x0, str_frame
    mov     w1, w24
    sub     x2, x21, x23
    bl      lk_dprintf

.Lret_ok:
    mov     w0, wzr
    b       .Lret_common

.Lret_err:
    mov     w0, #-1

.Lret_common:
    ldr     x27, [sp, #0x50]
    ldp     x25, x26, [sp, #0x40]
    ldp     x23, x24, [sp, #0x30]
    ldp     x21, x22, [sp, #0x20]
    ldp     x19, x20, [sp, #0x10]
    ldp     x29, x30, [sp], #0x60
    ret
    .size hook_decompress_kernel, .-hook_decompress_kernel


/*
 * Leaf function:
 *   u8 *lz4_decode_block(const u8 *src, const u8 *src_end,
 *                        u8 *dst, const u8 *dst_end, const u8 *dst_base)
 * Returns updated dst on success, or NULL (0) on error.
 */
    .align 2
    .type lz4_decode_block, %function
lz4_decode_block:
    /* x0=src, x1=src_end, x2=dst, x3=dst_end, x4=dst_base */
.Lblk_loop:
    cmp     x0, x1
    b.hs    .Lblk_done

    ldrb    w5, [x0], #1            /* token */
    lsr     w6, w5, #4              /* lit_len = token >> 4 */
    cmp     w6, #15
    b.ne    .Lblk_lit_copy

.Lblk_lit_ext:
    cmp     x0, x1
    b.hs    .Lblk_err
    ldrb    w7, [x0], #1
    add     x6, x6, x7
    cmp     w7, #255
    b.eq    .Lblk_lit_ext

.Lblk_lit_copy:
    /* Bounds check literals against src_end and dst_end */
    sub     x8, x1, x0
    cmp     x6, x8
    b.hi    .Lblk_err
    sub     x8, x3, x2
    cmp     x6, x8
    b.hi    .Lblk_err

    /* Copy lit_len bytes (fast 8-byte loop when both pointers are 8-byte aligned) */
    cbz     x6, .Lblk_after_lit
    orr     x8, x0, x2
    tst     x8, #7
    b.ne    .Llit_bloop
.Llit_qloop:
    cmp     x6, #8
    b.lo    .Llit_bloop
    ldr     x9, [x0], #8
    str     x9, [x2], #8
    sub     x6, x6, #8
    b       .Llit_qloop
.Llit_bloop:
    cbz     x6, .Lblk_after_lit
    ldrb    w9, [x0], #1
    strb    w9, [x2], #1
    sub     x6, x6, #1
    b       .Llit_bloop

.Lblk_after_lit:
    /* Valid LZ4 blocks always end immediately after the last literal run */
    cmp     x0, x1
    b.eq    .Lblk_done

    /* Need 2-byte LE match offset */
    sub     x8, x1, x0
    cmp     x8, #2
    b.lo    .Lblk_err
    ldrb    w7, [x0], #1
    ldrb    w9, [x0], #1
    orr     w7, w7, w9, lsl #8      /* offset (zero-extended into x7) */
    cbz     w7, .Lblk_err

    /* Ensure offset does not cross before dst_base */
    sub     x8, x2, x4
    cmp     x7, x8
    b.hi    .Lblk_err
    sub     x10, x2, x7             /* match_src = dst - offset */

    /* match_len = (token & 0xf) + 4 */
    and     w6, w5, #0xf
    cmp     w6, #15
    b.ne    .Lblk_match_add4

.Lblk_match_ext:
    cmp     x0, x1
    b.hs    .Lblk_err
    ldrb    w9, [x0], #1
    add     x6, x6, x9
    cmp     w9, #255
    b.eq    .Lblk_match_ext

.Lblk_match_add4:
    add     x6, x6, #4

    /* Bounds check match_len against dst_end */
    sub     x8, x3, x2
    cmp     x6, x8
    b.hi    .Lblk_err

    /* Byte-by-byte match copy for full overlap / RLE (offset == 1) safety */
.Lmatch_copy:
    ldrb    w9, [x10], #1
    strb    w9, [x2], #1
    subs    x6, x6, #1
    b.ne    .Lmatch_copy
    b       .Lblk_loop

.Lblk_done:
    mov     x0, x2
    ret

.Lblk_err:
    mov     x0, xzr
    ret
    .size lz4_decode_block, .-lz4_decode_block


    .section .rodata, "a", %progbits
str_legacy:
    .asciz  "[decomp] lz4-legacy: 0x%x -> 0x%x (%u ms)\n"
str_frame:
    .asciz  "[decomp] lz4-frame: 0x%x -> 0x%x (%u ms)\n"
str_raw:
    .asciz  "[decomp] raw: 0x%x -> 0x%x (%u ms)\n"
