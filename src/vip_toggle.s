.intel_syntax noprefix
.text

# Fixed virtual addresses in MuMuNxMain.exe (ImageBase = 0x140000000)
# Cave placed at 0x141f9de00 (strictly past .pdata max end 0x141f9dd97, inside .text tail padding)

# External VAs provided to ld via --defsym (linked at 0x141f9de00)

.globl build_vip_theme_card
build_vip_theme_card:
    # Entry from 0x1403d15bd (via call):
    #   rdi = NX::NxSettingsExpander* ("Theme setting")
    #   r14 = QWidget* (GeneralSettings this)
    #   r12 = 0
    #   [rbp - 0x39] = live NxLabel1::WidgetData (0x28 bytes)
    push rbx
    push rsi
    push r13
    push r15
    sub rsp, 0x98

    # 1. card = new NxSettingsCard(r14)
    mov ecx, 0x48
    call OP_NEW
    mov rbx, rax
    test rax, rax
    je .L_done_expand
    mov rdx, r14
    mov rcx, rbx
    call qword ptr [rip + IAT_CARD_CTOR]
    mov rdx, rbx
    mov rcx, rdi
    call qword ptr [rip + IAT_EXP_ADDCARD]

    # 2. content = new QWidget(r14, 0)
    mov ecx, 0x30
    call OP_NEW
    mov rsi, rax
    test rax, rax
    je .L_done_expand
    xor r8d, r8d
    mov rdx, r14
    mov rcx, rsi
    call qword ptr [rip + IAT_QWIDGET_CTOR]
    mov edx, 52
    mov rcx, rsi
    call qword ptr [rip + IAT_QWIDGET_SETH]
    mov rdx, rsi
    mov rcx, rbx
    call qword ptr [rip + IAT_CARD_SETCONT]

    # content->setStyleSheet("background-color:transparent")
    mov edx, 0x1c
    lea rcx, [rip + STR_TRANSPARENT]
    call qword ptr [rip + IAT_QSTR_FROMASCII]
    mov qword ptr [rsp + 0x50], rax
    lea rdx, [rsp + 0x50]
    mov rcx, rsi
    call qword ptr [rip + IAT_QWIDGET_SETQSS]
    lea rcx, [rsp + 0x50]
    call qword ptr [rip + IAT_QSTR_DTOR]

    # 3. layout = new QHBoxLayout(content)
    mov ecx, 0x20
    call OP_NEW
    mov r15, rax
    test rax, rax
    je .L_done_expand
    mov rdx, rsi
    mov rcx, r15
    call qword ptr [rip + IAT_QHBOX_CTOR]
    mov dword ptr [rsp + 0x20], 0
    mov r9d, 24
    xor r8d, r8d
    mov edx, 24
    mov rcx, r15
    call qword ptr [rip + IAT_LAY_SETMARG]
    xor edx, edx
    mov rcx, r15
    call qword ptr [rip + IAT_BOX_SETSPACING]

    # 4. Update WidgetData.text ([rbp - 0x29]) to "VIP Theme" and create NxLabel1
    mov edx, 9
    lea rcx, [rip + str_vip_theme]
    call qword ptr [rip + IAT_QSTR_FROMASCII]
    mov qword ptr [rsp + 0x50], rax
    lea rdx, [rsp + 0x50]
    lea rcx, [rbp - 0x29]
    call qword ptr [rip + IAT_QSTR_MOVEASSIGN]
    lea rcx, [rsp + 0x50]
    call qword ptr [rip + IAT_QSTR_DTOR]

    mov ecx, 0x70
    call OP_NEW
    mov rbx, rax
    test rax, rax
    je .L_skip_label
    lea rdx, [rbp - 0x39]
    lea rcx, [rsp + 0x68]
    call WDATA_COPY_CTOR
    mov r8, rsi
    mov rdx, rax
    mov rcx, rbx
    call qword ptr [rip + IAT_NXLABEL1_CTOR]

    # lbl->setObjectName("VipThemeLabel")
    mov edx, 13
    lea rcx, [rip + str_vip_theme_label]
    call qword ptr [rip + IAT_QSTR_FROMASCII]
    mov qword ptr [rsp + 0x50], rax
    lea rdx, [rsp + 0x50]
    mov rcx, rbx
    call qword ptr [rip + IAT_QOBJ_SETOBJNAME]
    lea rcx, [rsp + 0x50]
    call qword ptr [rip + IAT_QSTR_DTOR]

    # layout->addWidget(lbl, 0, Qt::AlignLeft | Qt::AlignVCenter = 0x81)
    mov r9d, 0x81
    xor r8d, r8d
    mov rdx, rbx
    mov rcx, r15
    call qword ptr [rip + IAT_BOX_ADDWIDGET]
.L_skip_label:

    # 5. layout->addStretch(1)
    mov edx, 1
    mov rcx, r15
    call qword ptr [rip + IAT_BOX_ADDSTRETCH]

    # 6. sw = new NxSwitch(content)
    mov ecx, 0x68
    call OP_NEW
    mov r13, rax
    test rax, rax
    je .L_done_expand
    mov rdx, rsi
    mov rcx, r13
    call qword ptr [rip + IAT_NXSWITCH_CTOR]

    # sw->setObjectName("VipThemeSwitch")
    mov edx, 14
    lea rcx, [rip + str_vip_theme_switch]
    call qword ptr [rip + IAT_QSTR_FROMASCII]
    mov qword ptr [rsp + 0x50], rax
    lea rdx, [rsp + 0x50]
    mov rcx, r13
    call qword ptr [rip + IAT_QOBJ_SETOBJNAME]
    lea rcx, [rsp + 0x50]
    call qword ptr [rip + IAT_QSTR_DTOR]

    # sw->setOn(g_themeMonitor ? ThemeMonitor::isMemberTheme_(g_themeMonitor) : false)
    xor eax, eax
    mov rcx, qword ptr [rip + G_THEME_MONITOR]
    test rcx, rcx
    je .L_set_on
    call THEME_IS_MEMBER
.L_set_on:
    movzx edx, al
    mov rcx, r13
    call qword ptr [rip + IAT_NXSWITCH_SETON]

    # layout->addWidget(sw, 0, Qt::AlignRight | Qt::AlignVCenter = 0x82)
    mov r9d, 0x82
    xor r8d, r8d
    mov rdx, r13
    mov rcx, r15
    call qword ptr [rip + IAT_BOX_ADDWIDGET]

    # 7. Connect NxSwitch::valueChanged(bool) -> vip_switch_slot_impl
    mov ecx, 0x18
    call OP_NEW
    test rax, rax
    je .L_done_expand
    mov dword ptr [rax], 1
    lea rcx, [rip + vip_switch_slot_impl]
    mov qword ptr [rax + 8], rcx
    mov qword ptr [rax + 0x10], 0

    mov rcx, qword ptr [rip + IAT_NXSWITCH_SIG]
    mov qword ptr [rsp + 0x58], rcx
    mov qword ptr [rsp + 0x60], 0

    mov rcx, qword ptr [rip + IAT_NXSWITCH_META]
    mov qword ptr [rsp + 0x40], rcx
    mov qword ptr [rsp + 0x38], 0
    mov dword ptr [rsp + 0x30], 0
    mov qword ptr [rsp + 0x28], rax
    mov qword ptr [rsp + 0x20], 0
    mov r9, r14
    lea r8, [rsp + 0x58]
    mov rdx, r13
    lea rcx, [rsp + 0x50]
    call qword ptr [rip + IAT_CONNECT_IMPL]
    lea rcx, [rsp + 0x50]
    call qword ptr [rip + IAT_CONN_DTOR]

.L_done_expand:
    # Displaced instruction: expander->setExpand(false)
    xor edx, edx
    mov rcx, rdi
    call qword ptr [rip + IAT_EXP_SETEXPAND]

    add rsp, 0x98
    pop r15
    pop r13
    pop rsi
    pop rbx
    ret

.p2align 4
.globl vip_switch_slot_impl
vip_switch_slot_impl:
    # void impl(int which, QSlotObjectBase* self, QObject* recv, void** args, bool* ret)
    #   ecx = which, rdx = self, r8 = recv, r9 = args, [rsp+0x28] = ret
    test ecx, ecx
    je .L_slot_destroy
    cmp ecx, 1
    je .L_slot_call
    cmp ecx, 2
    je .L_slot_compare
    ret

.L_slot_destroy:
    test rdx, rdx
    je .L_slot_ret
    mov rcx, rdx
    mov edx, 0x18
    jmp OP_DELETE

.L_slot_compare:
    mov rax, qword ptr [rsp + 0x28]
    test rax, rax
    je .L_slot_ret
    mov byte ptr [rax], 0
.L_slot_ret:
    ret

.L_slot_call:
    push rbx
    push rsi
    push rdi
    push r15
    sub rsp, 0x68

    # on = *(bool*)args[1]
    mov rax, qword ptr [r9 + 8]
    movzx ebx, byte ptr [rax]

    mov rsi, qword ptr [rip + G_THEME_MONITOR]
    test rsi, rsi
    je .L_slot_done

    mov r15, qword ptr [rsi + 0x18]
    test r15, r15
    je .L_slot_apply

    # key_str = cfg_keys->get_is_member_theme_key() ([r15 + 0x50] vtable + 0xfe8)
    lea rcx, [r15 + 0x50]
    mov rax, qword ptr [rcx]
    lea rdx, [rsp + 0x20]
    call qword ptr [rax + 0xfe8]

    # val_str = std::string(on ? "1" : "0") (inline MSVC SSO)
    xorps xmm0, xmm0
    movups xmmword ptr [rsp + 0x40], xmm0
    movups xmmword ptr [rsp + 0x50], xmm0
    lea eax, [rbx + 0x30]
    mov byte ptr [rsp + 0x40], al
    mov qword ptr [rsp + 0x50], 1
    mov qword ptr [rsp + 0x58], 15

    # config_service->setValue(&key_str, &val_str) (vtable + 0x90)
    mov rcx, r15
    mov rax, qword ptr [rcx]
    lea rdx, [rsp + 0x20]
    lea r8, [rsp + 0x40]
    call qword ptr [rax + 0x90]

    # Free key_str if heap-allocated (cap > 15)
    mov rdx, qword ptr [rsp + 0x38]
    cmp rdx, 15
    jbe .L_slot_save
    inc rdx
    mov rcx, qword ptr [rsp + 0x20]
    cmp rdx, 0x1000
    jb .L_key_free
    add rdx, 0x27
    mov rcx, qword ptr [rcx - 8]
.L_key_free:
    call OP_DELETE

.L_slot_save:
    # config_service->save("nx_main.json") (vtable + 0xa8) so ThemeMonitor::isMemberTheme_ sees the updated value on reload
    xorps xmm0, xmm0
    movups xmmword ptr [rsp + 0x40], xmm0
    movups xmmword ptr [rsp + 0x50], xmm0
    mov rax, qword ptr [rip + STR_NXMAIN_JSON]
    mov qword ptr [rsp + 0x40], rax
    mov eax, dword ptr [rip + STR_NXMAIN_JSON8]
    mov dword ptr [rsp + 0x48], eax
    mov qword ptr [rsp + 0x50], 12
    mov qword ptr [rsp + 0x58], 15
    mov rcx, r15
    mov rax, qword ptr [rcx]
    lea rdx, [rsp + 0x40]
    call qword ptr [rax + 0xa8]

.L_slot_apply:
    # Immediately apply theme using the just-toggled value (ebx = 0/1)
    # without racing config_service's cached reload (~100-300ms lag).
    # Theme enum: 0=Normal Light, 1=VIP Light, 2=VIP Dark, 3=Normal Dark
    call qword ptr [rip + IAT_SKIN_INST]
    test rax, rax
    je .L_slot_done
    mov rdi, rax
    mov rcx, rdi
    call qword ptr [rip + IAT_SKIN_GET]
    # dark iff current theme is 2 or 3
    sub eax, 2
    cmp eax, 1
    jbe .L_apply_dark
    # Light: normal=0, vip=1
    movzx edx, bl
    jmp .L_do_set_theme
.L_apply_dark:
    # Dark: normal=3, vip=2
    mov edx, 3
    sub edx, ebx
.L_do_set_theme:
    mov rcx, rdi
    call qword ptr [rip + IAT_SKIN_SET]

.L_slot_done:
    add rsp, 0x68
    pop r15
    pop rdi
    pop rsi
    pop rbx
    ret

.p2align 3
str_vip_theme:
    .asciz "VIP Theme"
str_vip_theme_label:
    .asciz "VipThemeLabel"
str_vip_theme_switch:
    .asciz "VipThemeSwitch"
