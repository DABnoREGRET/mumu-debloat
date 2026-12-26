.intel_syntax noprefix
.text
.global _start

_start:
    push    rbx
    push    rsi
    sub     rsp, 0x48
    mov     rsi, rcx
    call    qword ptr [rip + IAT_ADD_SPACER]

    mov     ecx, 0x30
    call    OP_NEW
    test    rax, rax
    jz      .L_done
    mov     rbx, rax

    mov     rcx, rbx
    xor     edx, edx
    xor     r8d, r8d
    call    qword ptr [rip + IAT_QLABEL_CTOR0]

    lea     rcx, [rsp + 0x20]
    lea     rdx, [rip + .L_text]
    mov     r8d, 31
    call    qword ptr [rip + IAT_QSTR_FROMASCII]

    mov     rcx, rbx
    lea     rdx, [rsp + 0x20]
    call    qword ptr [rip + IAT_QLABEL_SETTEXT]

    lea     rcx, [rsp + 0x20]
    call    qword ptr [rip + IAT_QSTR_DTOR]

    mov     rcx, rbx
    mov     edx, 0x84
    call    qword ptr [rip + IAT_QLABEL_SETALIGN]

    lea     rcx, [rsp + 0x20]
    lea     rdx, [rip + .L_qss]
    mov     r8d, 52
    call    qword ptr [rip + IAT_QSTR_FROMASCII]

    mov     rcx, rbx
    lea     rdx, [rsp + 0x20]
    call    qword ptr [rip + IAT_QWIDGET_SETQSS]

    lea     rcx, [rsp + 0x20]
    call    qword ptr [rip + IAT_QSTR_DTOR]

    mov     rcx, rsi
    mov     rdx, rbx
    xor     r8d, r8d
    mov     r9d, 4
    call    qword ptr [rip + IAT_ADD_WIDGET]

.L_done:
    add     rsp, 0x48
    pop     rsi
    pop     rbx
    ret

.L_text:
    .ascii "Modded by The Bay Habour Dabber\0"
.L_qss:
    .ascii "color:#888888;font-size:12px;background:transparent;\0"
