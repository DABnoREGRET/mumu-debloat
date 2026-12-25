.intel_syntax noprefix
.text
.global _start

_start:
    sub     rsp, 0x268
    xor     ecx, ecx
    lea     rdx, [rsp + 0x30]
    mov     r8d, 260
    call    qword ptr [rip + IAT_GET_MOD_FILE]
    test    eax, eax
    jz      .L_done
    cmp     eax, 260
    jae     .L_done

    mov     r8d, eax
    lea     r9, [rsp + 0x30]
.L_find_slash:
    dec     r8d
    js      .L_done
    cmp     word ptr [r9 + r8*2], 0x5c
    jne     .L_find_slash

    lea     r9, [r9 + r8*2 + 2]
    lea     r10, [rip + .L_bat]
    mov     rax, [r10]
    mov     [r9], rax
    mov     rax, [r10 + 8]
    mov     [r9 + 8], rax
    mov     rax, [r10 + 16]
    mov     [r9 + 16], rax
    mov     ax, [r10 + 24]
    mov     [r9 + 24], ax

    xor     ecx, ecx
    lea     rdx, [rip + .L_open]
    lea     r8, [rsp + 0x30]
    xor     r9d, r9d
    mov     qword ptr [rsp + 0x20], 0
    mov     dword ptr [rsp + 0x28], 0
    call    qword ptr [rip + IAT_SHELL_EXEC]

.L_done:
    add     rsp, 0x268
    ret

.align 2
.L_open:
    .short 'o', 'p', 'e', 'n', 0
.L_bat:
    .short 'l', 'o', 'c', 'a', 't', 'i', 'o', 'n', '.', 'b', 'a', 't', 0
