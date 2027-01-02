/*
 * Zero-dependency sentry.dll replacement for MuMuPlayer 6.8.x that:
 *   1. Exports all 169 sentry_* symbols as no-op stubs (10 return "", 159 return 0).
 *   2. Adds a "Mouse buttons (Mouse4/5/Middle) & multiple shortcuts" toggle in
 *      Settings -> Shortcuts, extra-binding chips + capture UI in ModifyShortcutDialog,
 *      and Win32 mouse/keyboard dispatch into ShellWindow::onTriggerShortcut.
 *
 * Config persisted at <MuMuRoot>\configs\main\mumu_shortcuts_ext.json.
 * Zero hardcoded MuMu binary offsets — resolves Qt5 exports dynamically.
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stddef.h>

/* ---- Minimal freestanding helpers (no CRT DLL dependency) ---- */

static size_t s_len(const char *s) {
    size_t n = 0;
    while (s && s[n]) n++;
    return n;
}

static int s_eq(const char *a, const char *b) {
    while (*a && *b && *a == *b) { a++; b++; }
    return *a == *b;
}

static char c_low(char c) {
    return (c >= 'A' && c <= 'Z') ? (char)(c + 32) : c;
}

static int s_ieq(const char *a, const char *b) {
    while (*a && *b && c_low(*a) == c_low(*b)) { a++; b++; }
    return *a == *b;
}

static int s_icontains(const char *hay, const char *needle) {
    if (!hay || !needle || !*needle) return 0;
    for (; *hay; hay++) {
        const char *h = hay, *n = needle;
        while (*h && *n && c_low(*h) == c_low(*n)) { h++; n++; }
        if (!*n) return 1;
    }
    return 0;
}

static int s_endswith(const char *s, const char *suf) {
    size_t ls = s_len(s), lf = s_len(suf);
    return (ls >= lf) && s_eq(s + ls - lf, suf);
}

static void s_copy(char *dst, size_t cap, const char *src) {
    if (!cap) return;
    size_t i = 0;
    while (src && src[i] && i + 1 < cap) { dst[i] = src[i]; i++; }
    dst[i] = '\0';
}

static void s_cat(char *dst, size_t cap, const char *src) {
    size_t n = s_len(dst);
    if (n >= cap) return;
    s_copy(dst + n, cap - n, src);
}

static void m_zero(void *dst, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    while (n--) *d++ = 0;
}

/* ---- Config model ---- */

#define MAX_ACTIONS 45
#define MAX_EXTRA   4
#define BIND_LEN    48

typedef struct {
    const char *name;
    int value;
    const char *title;
} ActionDef;

static const ActionDef ACTIONS[] = {
    { "BossKey", 1, "Boss key" },
    { "ReturnBack", 2, "Go back" },
    { "GoHome", 3, "Home page or home" },
    { "SwitchTab", 4, "Switch tab" },
    { "SwitchToTargetTab", 5, "Switch to target tab" },
    { "LockScreen", 6, "Lock screen" },
    { "ZoomInScreen", 7, "Zoom in" },
    { "ZoomOutScreen", 8, "Zoom out" },
    { "ZoomScreen", 9, "Zoom screen" },
    { "FullScreenMode", 10, "Full screen mode" },
    { "WindowTop", 11, "Window top" },
    { "MiniMode", 12, "Mini mode" },
    { "RotateScreen", 13, "Rotate screen" },
    { "Keymap", 14, "Keymap" },
    { "KeymapTip", 15, "Keymap tip" },
    { "KeymapConfigPrevious", 16, "Switch previous keymap scheme" },
    { "KeymapConfigNext", 17, "Switch next keymap scheme" },
    { "Joystick", 18, "Joystick" },
    { "OperateRecord", 19, "Operate record" },
    { "StartOrEndOperateRecord", 20, "Operate record start or end" },
    { "PauseOrContinueOperateRecord", 21, "Operate record pause or continue" },
    { "StopOperateRecordScript", 22, "Stop operate record script" },
    { "PauseOrContinueOperateScript", 23, "Pause or continue operate record script" },
    { "MultiPlayer", 24, "Multi player" },
    { "StartOrEndSync", 25, "Synchronizer start or end" },
    { "PauseOrContinueSync", 26, "Synchronizer pause or continue" },
    { "ApkInstall", 27, "APK install" },
    { "FileTransfer", 28, "File transfer" },
    { "Shake", 29, "Shake" },
    { "Mute", 30, "Mute/Cancel Mute" },
    { "VolumeUp", 31, "Volume up" },
    { "VolumeDown", 32, "Volume down" },
    { "OverseasAcceleration", 33, "Game boost" },
    { "GameTools", 34, "Game Zone" },
    { "Screenshot", 35, "Screenshot" },
    { "Gps", 36, "Virtual location" },
    { "ScreenRecorder", 37, "Screen recorder" },
    { "StartOrEndScreenRecorder", 38, "Start or end screen recorder" },
    { "PauseOrContinueScreenRecorder", 39, "Pause or continue screen recorder" },
    { "MultiTask", 40, "Multi task" },
    { "SyncWndShowOrHide", 41, "Synchronizer" },
    { "SyncStartOrStop", 42, "Synchronizer start or stop" },
    { "SyncPauseOrContinue", 43, "Synchronizer pause or continue" },
    { "RestoreDefaultWinSize", 44, "Restore default window size" },
};
#define NUM_ACTIONS ((int)(sizeof(ACTIONS) / sizeof(ACTIONS[0])))

static WCHAR g_cfg_path[MAX_PATH];
static WCHAR g_theme_path[MAX_PATH];
static WCHAR g_dbg_path[MAX_PATH];
static int g_dbg_on = 0;
static FILETIME g_cfg_mtime;
static ULONGLONG g_cfg_tick = 0;
static int g_total_extra = 0;
static int g_enabled = 0;
static char g_extra[MAX_ACTIONS][MAX_EXTRA][BIND_LEN];
static int g_extra_cnt[MAX_ACTIONS];
static int g_is_device_proc = 0;

static void u64_hex(uint64_t v, char *out) {
    static const char H[] = "0123456789abcdef";
    out[0] = '0';
    out[1] = 'x';
    int started = 0;
    int k = 2;
    for (int s = 60; s >= 0; s -= 4) {
        unsigned d = (unsigned)((v >> s) & 0xf);
        if (d || started || s == 0) {
            started = 1;
            out[k++] = H[d];
        }
    }
    out[k] = 0;
}

static void dbg_log(const char *tag, const char *a, const char *b) {
    if (!g_dbg_on || !g_dbg_path[0]) return;
    char line[512];
    char ph[24];
    u64_hex((uint64_t)GetCurrentProcessId(), ph);
    s_copy(line, sizeof(line), "[PID=");
    s_cat(line, sizeof(line), ph);
    s_cat(line, sizeof(line), "][");
    s_cat(line, sizeof(line), tag ? tag : "");
    s_cat(line, sizeof(line), "] ");
    if (a) s_cat(line, sizeof(line), a);
    if (b && b[0]) {
        s_cat(line, sizeof(line), " ");
        s_cat(line, sizeof(line), b);
    }
    s_cat(line, sizeof(line), "\r\n");
    HANDLE h = CreateFileW(g_dbg_path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h != INVALID_HANDLE_VALUE) {
        SetFilePointer(h, 0, NULL, FILE_END);
        DWORD wr = 0;
        WriteFile(h, line, (DWORD)s_len(line), &wr, NULL);
        CloseHandle(h);
    }
}

static void init_cfg_path(void) {
    static int inited = 0;
    if (inited) return;
    inited = 1;
    WCHAR exe[MAX_PATH];
    DWORD n = GetModuleFileNameW(NULL, exe, MAX_PATH);
    if (!n || n >= MAX_PATH) return;
    /* Detect MuMuNxDevice.exe vs MuMuNxMain.exe */
    for (int i = (int)n - 1; i >= 0; i--) {
        if (exe[i] == L'\\' || exe[i] == L'/') {
            WCHAR *base = exe + i + 1;
            /* Check if name contains "Device" */
            for (WCHAR *p = base; *p; p++) {
                if ((p[0] == L'D' || p[0] == L'd') && (p[1] == L'e' || p[1] == L'E') &&
                    (p[2] == L'v' || p[2] == L'V') && (p[3] == L'i' || p[3] == L'I')) {
                    g_is_device_proc = 1;
                    break;
                }
            }
            exe[i] = 0;
            break;
        }
    }
    /* Walk up until we find \configs\main directory or hit drive root */
    WCHAR dir[MAX_PATH];
    for (int i = 0; i < MAX_PATH; i++) { dir[i] = exe[i]; if (!exe[i]) break; }
    for (int depth = 0; depth < 5; depth++) {
        WCHAR test[MAX_PATH];
        int p = 0;
        while (dir[p] && p < MAX_PATH - 40) { test[p] = dir[p]; p++; }
        const WCHAR *suf = L"\\configs\\main";
        for (int j = 0; suf[j]; j++) test[p++] = suf[j];
        test[p] = 0;
        DWORD attr = GetFileAttributesW(test);
        if (attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY)) {
            int bp = p;
            const WCHAR *fn = L"\\mumu_shortcuts_ext.json";
            for (int j = 0; fn[j] && p < MAX_PATH - 1; j++) test[p++] = fn[j];
            test[p] = 0;
            for (int j = 0; j <= p; j++) g_cfg_path[j] = test[j];

            int tp = 0;
            for (int j = 0; j < bp; j++) g_theme_path[tp++] = test[j];
            const WCHAR *thn = L"\\nx_main.json";
            for (int j = 0; thn[j] && tp < MAX_PATH - 1; j++) g_theme_path[tp++] = thn[j];
            g_theme_path[tp] = 0;

            WCHAR flag[MAX_PATH];
            int fp = 0;
            for (int j = 0; j < bp; j++) flag[fp++] = test[j];
            const WCHAR *fln = L"\\mumu_ext_debug.flag";
            for (int j = 0; fln[j] && fp < MAX_PATH - 1; j++) flag[fp++] = fln[j];
            flag[fp] = 0;
            if (GetFileAttributesW(flag) != INVALID_FILE_ATTRIBUTES) {
                g_dbg_on = 1;
                int lp = 0;
                for (int j = 0; j < bp; j++) g_dbg_path[lp++] = test[j];
                const WCHAR *lgn = L"\\mumu_ext_debug.log";
                for (int j = 0; lgn[j] && lp < MAX_PATH - 1; j++) g_dbg_path[lp++] = lgn[j];
                g_dbg_path[lp] = 0;
            }
            return;
        }
        int last = -1;
        for (int j = 0; dir[j]; j++) if (dir[j] == L'\\' || dir[j] == L'/') last = j;
        if (last <= 2) break;
        dir[last] = 0;
    }
}

static int find_action_by_name(const char *name) {
    if (!name || !*name) return -1;
    char norm[64];
    size_t k = 0;
    for (size_t i = 0; name[i] && k + 1 < sizeof(norm); i++) {
        if (name[i] != '_' && name[i] != ' ' && name[i] != '-') norm[k++] = c_low(name[i]);
    }
    norm[k] = 0;
    if (s_ieq(norm, "back")) return find_action_by_name("ReturnBack");
    if (s_ieq(norm, "home")) return find_action_by_name("GoHome");
    for (int i = 0; i < NUM_ACTIONS; i++) {
        if (s_ieq(ACTIONS[i].name, norm) || s_ieq(ACTIONS[i].title, name)) return i;
    }
    return -1;
}

static void skip_ws(const char **p) {
    while (**p == ' ' || **p == '\t' || **p == '\r' || **p == '\n') (*p)++;
}

static int parse_jstr(const char **p, char *out, size_t cap) {
    skip_ws(p);
    if (**p != '"') return 0;
    (*p)++;
    size_t k = 0;
    while (**p && **p != '"') {
        if (**p == '\\' && (*p)[1]) (*p)++;
        if (k + 1 < cap) out[k++] = **p;
        (*p)++;
    }
    if (**p == '"') (*p)++;
    out[k] = 0;
    return 1;
}

static void load_config(int force) {
    if (!g_cfg_path[0]) return;
    ULONGLONG now = GetTickCount64();
    if (!force && g_cfg_tick != 0 && (now - g_cfg_tick) < 1000) {
        return;
    }
    g_cfg_tick = now;
    WIN32_FILE_ATTRIBUTE_DATA fad;
    if (!GetFileAttributesExW(g_cfg_path, GetFileExInfoStandard, &fad)) {
        if (force) {
            g_enabled = 0;
            g_total_extra = 0;
            m_zero(g_extra_cnt, sizeof(g_extra_cnt));
        }
        return;
    }
    if (!force && fad.ftLastWriteTime.dwLowDateTime == g_cfg_mtime.dwLowDateTime &&
        fad.ftLastWriteTime.dwHighDateTime == g_cfg_mtime.dwHighDateTime) {
        return;
    }
    HANDLE h = CreateFileW(g_cfg_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD sz = GetFileSize(h, NULL);
    if (sz == INVALID_FILE_SIZE || sz > 65536) { CloseHandle(h); return; }
    char *buf = (char *)HeapAlloc(GetProcessHeap(), 0, sz + 1);
    if (!buf) { CloseHandle(h); return; }
    DWORD got = 0;
    BOOL ok = ReadFile(h, buf, sz, &got, NULL);
    CloseHandle(h);
    if (!ok) { HeapFree(GetProcessHeap(), 0, buf); return; }
    buf[got] = 0;
    g_cfg_mtime = fad.ftLastWriteTime;

    g_enabled = 0;
    g_total_extra = 0;
    m_zero(g_extra_cnt, sizeof(g_extra_cnt));

    const char *p = buf;
    skip_ws(&p);
    if (*p != '{') { HeapFree(GetProcessHeap(), 0, buf); return; }
    p++;
    char key[64], val[BIND_LEN];
    while (*p) {
        skip_ws(&p);
        if (*p == '}' || !*p) break;
        if (*p == ',') { p++; continue; }
        if (!parse_jstr(&p, key, sizeof(key))) break;
        skip_ws(&p);
        if (*p == ':') p++;
        skip_ws(&p);
        if (s_eq(key, "enabled")) {
            if (p[0] == 't' && p[1] == 'r' && p[2] == 'u' && p[3] == 'e') { g_enabled = 1; p += 4; }
            else if (p[0] == '1') { g_enabled = 1; p += 1; }
            else if (p[0] == 'f') { g_enabled = 0; while (*p && *p != ',' && *p != '}') p++; }
            else { while (*p && *p != ',' && *p != '}') p++; }
        } else if (s_eq(key, "extra") && *p == '{') {
            p++;
            while (*p) {
                skip_ws(&p);
                if (*p == '}' || !*p) { if (*p == '}') p++; break; }
                if (*p == ',') { p++; continue; }
                char aname[64];
                if (!parse_jstr(&p, aname, sizeof(aname))) break;
                int ai = find_action_by_name(aname);
                skip_ws(&p);
                if (*p == ':') p++;
                skip_ws(&p);
                if (*p == '[') {
                    p++;
                    while (*p) {
                        skip_ws(&p);
                        if (*p == ']' || !*p) { if (*p == ']') p++; break; }
                        if (*p == ',') { p++; continue; }
                        if (parse_jstr(&p, val, sizeof(val))) {
                            if (ai >= 0 && val[0] && g_extra_cnt[ai] < MAX_EXTRA) {
                                int dup = 0;
                                for (int e = 0; e < g_extra_cnt[ai]; e++) if (s_ieq(g_extra[ai][e], val)) dup = 1;
                                if (!dup) s_copy(g_extra[ai][g_extra_cnt[ai]++], BIND_LEN, val);
                            }
                        } else break;
                    }
                }
            }
        } else {
            int depth = 0;
            while (*p) {
                if (*p == '{' || *p == '[') depth++;
                else if (*p == '}' || *p == ']') { if (!depth) break; depth--; }
                else if (*p == ',' && !depth) break;
                p++;
            }
        }
    }
    HeapFree(GetProcessHeap(), 0, buf);
    int tot = 0;
    for (int i = 0; i < NUM_ACTIONS; i++) tot += g_extra_cnt[i];
    g_total_extra = tot;
}

static void save_config(void) {
    if (!g_cfg_path[0]) return;
    g_cfg_tick = GetTickCount64();
    char *buf = (char *)HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, 16384);
    if (!buf) return;
    size_t cap = 16384;
    s_copy(buf, cap, "{\n  \"enabled\": ");
    s_cat(buf, cap, g_enabled ? "true" : "false");
    s_cat(buf, cap, ",\n  \"extra\": {\n");
    int first_act = 1;
    for (int i = 0; i < NUM_ACTIONS; i++) {
        if (!g_extra_cnt[i]) continue;
        if (!first_act) s_cat(buf, cap, ",\n");
        first_act = 0;
        s_cat(buf, cap, "    \"");
        s_cat(buf, cap, ACTIONS[i].name);
        s_cat(buf, cap, "\": [");
        for (int e = 0; e < g_extra_cnt[i]; e++) {
            if (e) s_cat(buf, cap, ", ");
            s_cat(buf, cap, "\"");
            s_cat(buf, cap, g_extra[i][e]);
            s_cat(buf, cap, "\"");
        }
        s_cat(buf, cap, "]");
    }
    s_cat(buf, cap, "\n  }\n}\n");
    HANDLE h = CreateFileW(g_cfg_path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD wr = 0;
        WriteFile(h, buf, (DWORD)s_len(buf), &wr, NULL);
        CloseHandle(h);
        WIN32_FILE_ATTRIBUTE_DATA fad;
        if (GetFileAttributesExW(g_cfg_path, GetFileExInfoStandard, &fad)) {
            g_cfg_mtime = fad.ftLastWriteTime;
        }
    }
    HeapFree(GetProcessHeap(), 0, buf);
    int tot = 0;
    for (int i = 0; i < NUM_ACTIONS; i++) tot += g_extra_cnt[i];
    g_total_extra = tot;
}

/* ---- Qt5 minimal ABI definitions (MSVC x64) ---- */

typedef struct { void *d; } QStr;   /* QString (8 bytes) */
typedef struct { void *d; } QBA;    /* QByteArray (8 bytes) */

typedef void *(*fn_malloc_t)(size_t);

static fn_malloc_t q_malloc;

static void **p_qapp_self;
static void (*qstr_from_utf8)(QStr *out, const char *s, int len);
static void (*qstr_to_utf8)(const QStr *self, QBA *out);
static void (*qstr_dtor)(QStr *self);
static void (*qba_dtor)(QBA *self);
static void (*qobj_objname)(const void *self, QStr *out);
static void (*qobj_set_objname)(void *self, const QStr *name);
static void *(*qobj_parent)(const void *self);
static void (*qapp_install_nef)(void *self, void *filter);
static void *(*qobj_thread)(const void *self);
static void *(*qthread_current)(void);
static int (*qev_type)(const void *ev);
static const char *(*qmo_classname)(const void *mo);
static int (*qmo_index_of_method)(const void *mo, const char *sig);
static void *(*qwidget_window)(const void *w);
static void *(*qapp_active_window)(void);
static void *(*qapp_active_modal)(void);
static void (*qwidget_ctor)(void *self, void *parent, int flags);
static void (*qwidget_set_qss)(void *self, const QStr *qss);
static void (*qwidget_set_fh)(void *self, int h);
static void (*qwidget_set_fsize)(void *self, int w, int h);
static void (*qwidget_set_maxh)(void *self, int h);
static void (*qwidget_move)(void *self, int x, int y);
static void (*qwidget_set_attr)(void *self, int attr, int on);
static void (*qwidget_adjust_size)(void *self);
static void (*qwidget_show)(void *self);
static void *(*qwidget_layout)(const void *self);
static void (*qhbox_ctor)(void *self, void *parent);
static void (*qvbox_ctor)(void *self, void *parent);
static void (*qlayout_set_margins)(void *self, int l, int t, int r, int b);
static void (*qlayout_remove_widget)(void *self, void *w);
static void (*qbox_set_spacing)(void *self, int s);
static void (*qbox_add_widget)(void *self, void *w, int stretch, int align);
static void (*qlabel_ctor)(void *self, const QStr *text, void *parent, int flags);
static void (*qlabel_set_text)(void *self, const QStr *text);
static void (*qlabel_text)(const void *self, QStr *out);
static void (*qlabel_set_wrap)(void *self, int on);
static void (*qbtn_ctor)(void *self, const QStr *text, void *parent);
static void (*qabtn_set_text)(void *self, const QStr *text);
static void (*qobj_delete_later)(void *self);
static void (*qwidget_set_visible)(void *self, int on);

/* QArrayData header offset to UTF-8 char data on Qt5 (offset 16 = ptrdiff_t offset field) */
static const char *qba_cstr(const QBA *ba) {
    const unsigned char *d = (const unsigned char *)ba->d;
    if (!d) return "";
    ptrdiff_t off = *(const ptrdiff_t *)(d + 16);
    return (const char *)(d + off);
}

static void get_obj_name(void *obj, char *out, size_t cap) {
    out[0] = 0;
    if (!obj) return;
    QStr s = {0};
    QBA ba = {0};
    qobj_objname(obj, &s);
    qstr_to_utf8(&s, &ba);
    s_copy(out, cap, qba_cstr(&ba));
    qba_dtor(&ba);
    qstr_dtor(&s);
}

static void get_label_text(void *lbl, char *out, size_t cap) {
    out[0] = 0;
    if (!lbl) return;
    QStr s = {0};
    QBA ba = {0};
    qlabel_text(lbl, &s);
    qstr_to_utf8(&s, &ba);
    s_copy(out, cap, qba_cstr(&ba));
    qba_dtor(&ba);
    qstr_dtor(&s);
}

static void set_obj_name(void *obj, const char *name) {
    QStr s = {0};
    qstr_from_utf8(&s, name, (int)s_len(name));
    qobj_set_objname(obj, &s);
    qstr_dtor(&s);
}

static void set_qss(void *w, const char *qss) {
    QStr s = {0};
    qstr_from_utf8(&s, qss, (int)s_len(qss));
    qwidget_set_qss(w, &s);
    qstr_dtor(&s);
}

static const char *get_class_name(void *obj) {
    if (!obj) return "";
    void **vt = *(void ***)obj;
    typedef const void *(*mo_fn)(void *);
    const void *mo = ((mo_fn)vt[0])(obj);
    return mo ? qmo_classname(mo) : "";
}

static void *qt_alloc(size_t sz) {
    void *p = q_malloc(sz);
    if (p) m_zero(p, sz);
    return p;
}

static void *make_widget(void *parent) {
    void *w = qt_alloc(0x80);
    if (w) qwidget_ctor(w, parent, 0);
    return w;
}

static void *make_label(const char *txt, void *parent) {
    void *l = qt_alloc(0x80);
    if (l) {
        QStr s = {0};
        qstr_from_utf8(&s, txt, (int)s_len(txt));
        qlabel_ctor(l, &s, parent, 0);
        qstr_dtor(&s);
    }
    return l;
}

static void *make_button(const char *txt, void *parent) {
    void *b = qt_alloc(0x80);
    if (b) {
        QStr s = {0};
        qstr_from_utf8(&s, txt, (int)s_len(txt));
        qbtn_ctor(b, &s, parent);
        qstr_dtor(&s);
    }
    return b;
}

static void set_btn_text(void *b, const char *txt) {
    QStr s = {0};
    qstr_from_utf8(&s, txt, (int)s_len(txt));
    qabtn_set_text(b, &s);
    qstr_dtor(&s);
}

/* ---- Binding string formatting & matching ---- */

static void format_win_key(UINT vk, int ctrl, int alt, int shift, char *out, size_t cap) {
    out[0] = 0;
    if (vk == VK_CONTROL || vk == VK_LCONTROL || vk == VK_RCONTROL ||
        vk == VK_MENU || vk == VK_LMENU || vk == VK_RMENU ||
        vk == VK_SHIFT || vk == VK_LSHIFT || vk == VK_RSHIFT ||
        vk == VK_LWIN || vk == VK_RWIN) {
        return;
    }
    char kname[24];
    kname[0] = 0;
    if ((vk >= 'A' && vk <= 'Z') || (vk >= '0' && vk <= '9')) {
        kname[0] = (char)vk; kname[1] = 0;
    } else if (vk >= VK_F1 && vk <= VK_F24) {
        int f = (int)(vk - VK_F1 + 1);
        kname[0] = 'F';
        if (f >= 10) { kname[1] = (char)('0' + f / 10); kname[2] = (char)('0' + f % 10); kname[3] = 0; }
        else { kname[1] = (char)('0' + f); kname[2] = 0; }
    } else {
        switch (vk) {
            case VK_BACK: s_copy(kname, sizeof(kname), "Backspace"); break;
            case VK_TAB: s_copy(kname, sizeof(kname), "Tab"); break;
            case VK_RETURN: s_copy(kname, sizeof(kname), "Return"); break;
            case VK_SPACE: s_copy(kname, sizeof(kname), "Space"); break;
            case VK_INSERT: s_copy(kname, sizeof(kname), "Insert"); break;
            case VK_DELETE: s_copy(kname, sizeof(kname), "Delete"); break;
            case VK_HOME: s_copy(kname, sizeof(kname), "Home"); break;
            case VK_END: s_copy(kname, sizeof(kname), "End"); break;
            case VK_PRIOR: s_copy(kname, sizeof(kname), "PgUp"); break;
            case VK_NEXT: s_copy(kname, sizeof(kname), "PgDown"); break;
            case VK_LEFT: s_copy(kname, sizeof(kname), "Left"); break;
            case VK_RIGHT: s_copy(kname, sizeof(kname), "Right"); break;
            case VK_UP: s_copy(kname, sizeof(kname), "Up"); break;
            case VK_DOWN: s_copy(kname, sizeof(kname), "Down"); break;
            case VK_OEM_3: s_copy(kname, sizeof(kname), "`"); break;
            case VK_OEM_MINUS: s_copy(kname, sizeof(kname), "-"); break;
            case VK_OEM_PLUS: s_copy(kname, sizeof(kname), "="); break;
            case VK_OEM_4: s_copy(kname, sizeof(kname), "["); break;
            case VK_OEM_6: s_copy(kname, sizeof(kname), "]"); break;
            case VK_OEM_5: s_copy(kname, sizeof(kname), "\\"); break;
            case VK_OEM_1: s_copy(kname, sizeof(kname), ";"); break;
            case VK_OEM_7: s_copy(kname, sizeof(kname), "'"); break;
            case VK_OEM_COMMA: s_copy(kname, sizeof(kname), ","); break;
            case VK_OEM_PERIOD: s_copy(kname, sizeof(kname), "."); break;
            case VK_OEM_2: s_copy(kname, sizeof(kname), "/"); break;
            default: return;
        }
    }
    if (ctrl) s_cat(out, cap, "Ctrl+");
    if (alt) s_cat(out, cap, "Alt+");
    if (shift) s_cat(out, cap, "Shift+");
    s_cat(out, cap, kname);
}

/* ---- Dispatch into ShellWindow::onTriggerShortcut ---- */

static const void *g_cached_mo = NULL;
static int g_cached_slot = -1;

static int dispatch_binding(const char *bind) {
    load_config(0);
    if (!g_enabled || !g_is_device_proc || !bind[0]) return 0;
    if (qapp_active_modal && qapp_active_modal()) return 0;
    void *win = qapp_active_window ? qapp_active_window() : NULL;
    if (!win) return 0;
    const char *cn = get_class_name(win);
    if (!s_eq(cn, "ShellWindow") && !s_eq(cn, "SubShellWindow")) return 0;

    int fired = 0;
    void **vt = *(void ***)win;
    typedef const void *(*mo_fn)(void *);
    typedef int (*mc_fn)(void *, int, int, void **);
    const void *mo = ((mo_fn)vt[0])(win);
    if (mo != g_cached_mo) {
        g_cached_mo = mo;
        g_cached_slot = qmo_index_of_method(mo, "onTriggerShortcut(ShortcutManager::ShortcutType,QString)");
    }
    if (g_cached_slot < 0) return 0;

    for (int i = 0; i < NUM_ACTIONS; i++) {
        for (int e = 0; e < g_extra_cnt[i]; e++) {
            if (s_ieq(g_extra[i][e], bind)) {
                int st = ACTIONS[i].value;
                QStr qs = {0};
                qstr_from_utf8(&qs, bind, (int)s_len(bind));
                void *args[3] = { NULL, &st, &qs };
                ((mc_fn)vt[2])(win, 0 /* InvokeMetaMethod */, g_cached_slot, args);
                qstr_dtor(&qs);
                fired = 1;
                break;
            }
        }
    }
    return fired;
}

/* ---- Native event filter (global Win32 mouse/key hook inside Qt) ---- */

static void *g_nef_vtable[2];
typedef struct { void **vt; } NefObj;
static NefObj g_nef;

static void *g_cur_dialog = NULL;
static void *g_cur_host = NULL;
static void *g_cur_host_lay = NULL;
static int g_cur_action = -1;
static int g_capturing = 0;
static void *g_add_btn = NULL;
static void *g_chips_box = NULL;
static void *g_chips_layout = NULL;
static void *g_chip_widgets[MAX_EXTRA + 1];
static int g_chip_widget_cnt = 0;
static void *g_chip_rows[2];
static int g_chip_row_cnt = 0;
static void *g_ext_section = NULL;
static void *g_ext_divider = NULL;
static void *g_ext_body = NULL;
static void *g_toggle_sw = NULL;
static void *g_toggle_knob = NULL;
static void *g_toggle_lbl = NULL;
static void *g_dlg_sw = NULL;
static void *g_dlg_knob = NULL;
static void *g_dlg_lbl = NULL;
static void *g_toggle_page = NULL;
static int g_last_clicked_action = -1;

static void refresh_chips(void);

static void resize_cur_dialog(void) {
    if (g_cur_host) {
        if (qwidget_set_maxh) qwidget_set_maxh(g_cur_host, 16777215);
        if (qwidget_adjust_size) qwidget_adjust_size(g_cur_host);
    }
    if (g_cur_dialog) {
        if (qwidget_set_maxh) qwidget_set_maxh(g_cur_dialog, 16777215);
        if (qwidget_adjust_size) qwidget_adjust_size(g_cur_dialog);
    }
}

static void add_binding_to_cur(const char *bind) {
    if (g_cur_action < 0 || !bind[0]) return;
    int ai = g_cur_action;
    if (g_extra_cnt[ai] >= MAX_EXTRA) return;
    for (int e = 0; e < g_extra_cnt[ai]; e++) {
        if (s_ieq(g_extra[ai][e], bind)) return;
    }
    /* Remove from any other action to prevent cross-action duplicates */
    for (int o = 0; o < NUM_ACTIONS; o++) {
        if (o == ai) continue;
        for (int e = 0; e < g_extra_cnt[o]; ) {
            if (s_ieq(g_extra[o][e], bind)) {
                for (int j = e; j + 1 < g_extra_cnt[o]; j++) {
                    s_copy(g_extra[o][j], BIND_LEN, g_extra[o][j + 1]);
                }
                g_extra_cnt[o]--;
            } else {
                e++;
            }
        }
    }
    s_copy(g_extra[ai][g_extra_cnt[ai]++], BIND_LEN, bind);
    int tot = 0;
    for (int i = 0; i < NUM_ACTIONS; i++) tot += g_extra_cnt[i];
    g_total_extra = tot;
    save_config();
    refresh_chips();
    resize_cur_dialog();
}

static void remove_binding_from_cur(int idx) {
    if (g_cur_action < 0) return;
    int ai = g_cur_action;
    if (idx < 0 || idx >= g_extra_cnt[ai]) return;
    for (int j = idx; j + 1 < g_extra_cnt[ai]; j++) {
        s_copy(g_extra[ai][j], BIND_LEN, g_extra[ai][j + 1]);
    }
    g_extra_cnt[ai]--;
    if (g_total_extra > 0) g_total_extra--;
    save_config();
    refresh_chips();
}

static int find_json_digit(const char *buf, const char *key, int fallback) {
    size_t klen = s_len(key);
    const char *p = buf;
    while (*p) {
        if (*p == '"') {
            p++;
            size_t i = 0;
            while (i < klen && p[i] == key[i]) i++;
            if (i == klen && p[i] == '"') {
                p += klen + 1;
                while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
                if (*p == ':') p++;
                while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
                if (*p == '"') p++;
                if (*p >= '0' && *p <= '9') return *p - '0';
                return fallback;
            }
        }
        p++;
    }
    return fallback;
}

/* Returns: 0 = Light, 1 = Dark, 2 = VIP Gold Dark (cached for 2s) */
static int get_theme_mode(void) {
    static int g_cached_theme = -1;
    static ULONGLONG g_theme_tick = 0;
    ULONGLONG now = GetTickCount64();
    if (g_cached_theme >= 0 && (now - g_theme_tick) < 2000) {
        return g_cached_theme;
    }
    g_theme_tick = now;
    if (!g_theme_path[0]) { g_cached_theme = 1; return 1; }
    HANDLE h = CreateFileW(g_theme_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) { g_cached_theme = 1; return 1; }
    char buf[4096];
    DWORD got = 0;
    BOOL ok = ReadFile(h, buf, sizeof(buf) - 1, &got, NULL);
    CloseHandle(h);
    if (!ok || got == 0) { g_cached_theme = 1; return 1; }
    buf[got] = 0;
    int vip = find_json_digit(buf, "is_member_theme", 0);
    if (vip == 1) { g_cached_theme = 2; return 2; }
    int theme = find_json_digit(buf, "theme", 1);
    g_cached_theme = (theme == 0) ? 0 : 1;
    return g_cached_theme;
}

static void qss_card(int mode, const char *obj_name, char *out, size_t cap) {
    s_copy(out, cap, "QWidget#");
    s_cat(out, cap, obj_name);
    if (mode >= 1) {
        s_cat(out, cap, "{background-color:#3d3d3d;border:1px solid #484848;border-radius:6px;}");
    } else {
        s_cat(out, cap, "{background-color:#ffffff;border:1px solid #e0e2e6;border-radius:6px;}");
    }
}

static void update_pill_switch(void *track, void *knob, void *state_lbl, int on) {
    if (!track) return;
    int mode = get_theme_mode();
    if (on) {
        set_qss(track, mode == 2
            ? "QPushButton{background-color:#f1ca74;border:none;border-radius:10px;}"
              "QPushButton:hover{background-color:#f6d68e;}"
            : "QPushButton{background-color:#2d7aff;border:none;border-radius:10px;}"
              "QPushButton:hover{background-color:#4188ff;}");
    } else {
        set_qss(track, mode >= 1
            ? "QPushButton{background-color:#2d2d2d;border:1px solid #7a7a7a;border-radius:10px;}"
              "QPushButton:hover{border-color:#a0a0a0;}"
            : "QPushButton{background-color:#c8cdd6;border:none;border-radius:10px;}"
              "QPushButton:hover{background-color:#b6bcc7;}");
    }
    if (knob) {
        if (on) {
            set_qss(knob, mode == 2
                ? "background-color:#4a443b;border:none;border-radius:7px;"
                : "background-color:#ffffff;border:none;border-radius:7px;");
        } else {
            set_qss(knob, mode >= 1
                ? "background-color:#b0b0b0;border:none;border-radius:7px;"
                : "background-color:#ffffff;border:none;border-radius:7px;");
        }
        if (qwidget_move) {
            qwidget_move(knob, on ? 23 : 3, 3);
        }
    }
    if (state_lbl) {
        if (qlabel_set_text) {
            QStr s = {0};
            const char *txt = on ? "On" : "Off";
            qstr_from_utf8(&s, txt, (int)s_len(txt));
            qlabel_set_text(state_lbl, &s);
            qstr_dtor(&s);
        }
        if (mode >= 1) {
            set_qss(state_lbl, on
                ? "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;font-size:13px;color:#f0f0f0;background:transparent;border:none;}"
                : "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;font-size:13px;color:#9e9e9e;background:transparent;border:none;}");
        } else {
            set_qss(state_lbl, on
                ? "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;font-size:13px;color:#1f2329;background:transparent;border:none;}"
                : "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;font-size:13px;color:#6e747e;background:transparent;border:none;}");
        }
    }
}

static void *make_pill_switch(void *parent, const char *obj_name, void **out_knob, void *state_lbl, int on) {
    void *track = make_button("", parent);
    if (!track) return NULL;
    set_obj_name(track, obj_name);
    qwidget_set_fsize(track, 40, 20);
    void *knob = make_widget(track);
    if (knob) {
        qwidget_set_fsize(knob, 14, 14);
        qwidget_set_attr(knob, 51 /* Qt::WA_TransparentForMouseEvents */, 1);
        qwidget_show(knob);
    }
    if (out_knob) *out_knob = knob;
    update_pill_switch(track, knob, state_lbl, on);
    return track;
}

static void *make_toggle_row(void *parent, const char *sw_name, void **out_sw, void **out_knob,
                             void **out_lbl, int on, int mode) {
    void *row = make_widget(parent);
    if (!row) return NULL;
    set_qss(row, "background:transparent;border:none;");
    void *hlay = qt_alloc(0x80);
    if (!hlay) return NULL;
    qhbox_ctor(hlay, row);
    qlayout_set_margins(hlay, 14, 12, 14, 12);
    qbox_set_spacing(hlay, 10);

    void *title = make_label("Mouse & multi-key shortcuts", row);
    if (title) {
        if (qlabel_set_wrap) qlabel_set_wrap(title, 1);
        set_qss(title, mode >= 1
            ? "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;font-size:13px;color:#f0f0f0;background:transparent;border:none;}"
            : "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;font-size:13px;color:#1f2329;background:transparent;border:none;}");
        qbox_add_widget(hlay, title, 1, 0x80 /* Qt::AlignVCenter */);
    }

    void *state_lbl = make_label(on ? "On" : "Off", row);
    if (out_lbl) *out_lbl = state_lbl;
    if (state_lbl) {
        qbox_add_widget(hlay, state_lbl, 0, 0x80 /* Qt::AlignVCenter */);
    }

    void *sw = make_pill_switch(row, sw_name, out_knob, state_lbl, on);
    if (out_sw) *out_sw = sw;
    if (sw) qbox_add_widget(hlay, sw, 0, 0x80 /* Qt::AlignVCenter */);
    return row;
}

static void *make_toggle_card(void *parent, const char *card_name, const char *sw_name,
                              void **out_sw, void **out_knob, void **out_lbl, int on) {
    int mode = get_theme_mode();
    char card_qss[160];
    qss_card(mode, card_name, card_qss, sizeof(card_qss));
    void *card = make_widget(parent);
    if (!card) return NULL;
    set_obj_name(card, card_name);
    set_qss(card, card_qss);
    void *vlay = qt_alloc(0x80);
    if (!vlay) return NULL;
    qvbox_ctor(vlay, card);
    qlayout_set_margins(vlay, 0, 0, 0, 0);
    qbox_set_spacing(vlay, 0);
    void *row = make_toggle_row(card, sw_name, out_sw, out_knob, out_lbl, on, mode);
    if (row) qbox_add_widget(vlay, row, 0, 0);
    return card;
}

static void set_add_btn_state(int capturing) {
    if (!g_add_btn) return;
    int mode = get_theme_mode();
    if (capturing) {
        set_btn_text(g_add_btn, "Listening\xe2\x80\xa6");
        set_qss(g_add_btn, mode == 2
            ? "QPushButton{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;background:#f1ca74;color:#2b2620;"
              "border:1px solid #f6d68e;border-radius:4px;padding:0 8px;font-size:12px;font-weight:500;}"
            : "QPushButton{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;background:#2d7aff;color:#ffffff;"
              "border:1px solid #4a8cff;border-radius:4px;padding:0 8px;font-size:12px;font-weight:500;}");
    } else {
        set_btn_text(g_add_btn, "+ Add");
        if (mode == 2) {
            set_qss(g_add_btn,
                "QPushButton{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;background:#323232;color:#f0f0f0;"
                "border:1px solid #555555;border-radius:4px;padding:0 8px;font-size:12px;}"
                "QPushButton:hover{background:#3a3a3a;border-color:#f1ca74;color:#f1ca74;}");
        } else if (mode == 1) {
            set_qss(g_add_btn,
                "QPushButton{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;background:#323232;color:#f0f0f0;"
                "border:1px solid #555555;border-radius:4px;padding:0 8px;font-size:12px;}"
                "QPushButton:hover{background:#3a3a3a;border-color:#7a7a7a;}");
        } else {
            set_qss(g_add_btn,
                "QPushButton{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;background:#f5f6f8;color:#1f2329;"
                "border:1px solid #d0d4dc;border-radius:4px;padding:0 8px;font-size:12px;}"
                "QPushButton:hover{background:#ebedf0;border-color:#b4bac4;}");
        }
    }
}

static void nef_dtor(void *self, int flags) { (void)self; (void)flags; }

static char nef_filter(void *self, const QBA *eventType, void *message, long *result) {
    (void)self;
    (void)eventType;
    if (!message) return 0;
    MSG *msg = (MSG *)message;
    UINT u = msg->message;
    if (u != WM_XBUTTONDOWN && u != WM_MBUTTONDOWN && u != WM_KEYDOWN && u != WM_SYSKEYDOWN) {
        return 0;
    }
    int capturing = (g_capturing && g_cur_dialog);
    if (!capturing) {
        load_config(0);
        if (!g_enabled || !g_is_device_proc || g_total_extra == 0) {
            return 0;
        }
    }

    if (u == WM_XBUTTONDOWN) {
        WORD xb = HIWORD(msg->wParam);
        const char *bind = (xb == XBUTTON1) ? "Mouse4" : (xb == XBUTTON2) ? "Mouse5" : NULL;
        if (!bind) return 0;
        if (g_capturing && g_cur_dialog) {
            g_capturing = 0;
            set_add_btn_state(0);
            add_binding_to_cur(bind);
            if (result) *result = 1;
            return 1;
        }
        if (dispatch_binding(bind)) {
            if (result) *result = 1;
            return 1;
        }
    } else if (u == WM_MBUTTONDOWN) {
        const char *bind = "Middle";
        if (g_capturing && g_cur_dialog) {
            g_capturing = 0;
            set_add_btn_state(0);
            add_binding_to_cur(bind);
            if (result) *result = 0;
            return 1;
        }
        if (dispatch_binding(bind)) {
            if (result) *result = 0;
            return 1;
        }
    } else if ((u == WM_KEYDOWN || u == WM_SYSKEYDOWN) && !(msg->lParam & (1L << 30))) {
        UINT vk = (UINT)msg->wParam;
        int ctrl = (GetKeyState(VK_CONTROL) & 0x8000) != 0;
        int alt = (GetKeyState(VK_MENU) & 0x8000) != 0;
        int shift = (GetKeyState(VK_SHIFT) & 0x8000) != 0;
        if (g_capturing && g_cur_dialog) {
            if (vk == VK_ESCAPE && !ctrl && !alt && !shift) {
                g_capturing = 0;
                set_add_btn_state(0);
                if (result) *result = 0;
                return 1;
            }
            char bind[BIND_LEN];
            format_win_key(vk, ctrl, alt, shift, bind, sizeof(bind));
            if (bind[0]) {
                g_capturing = 0;
                set_add_btn_state(0);
                add_binding_to_cur(bind);
                if (result) *result = 0;
                return 1;
            }
        } else {
            char bind[BIND_LEN];
            format_win_key(vk, ctrl, alt, shift, bind, sizeof(bind));
            if (bind[0] && dispatch_binding(bind)) {
                if (result) *result = 0;
                return 1;
            }
        }
    }
    return 0;
}

/* ---- Settings & ModifyShortcutDialog UI injection ---- */

static void clear_chips(void) {
    for (int i = 0; i < g_chip_row_cnt; i++) {
        void *row = g_chip_rows[i];
        if (!row) continue;
        if (qlayout_remove_widget && g_chips_layout) {
            qlayout_remove_widget(g_chips_layout, row);
        }
        qwidget_set_visible(row, 0);
        qobj_delete_later(row);
        g_chip_rows[i] = NULL;
    }
    g_chip_row_cnt = 0;
    for (int i = 0; i < g_chip_widget_cnt; i++) {
        void *w = g_chip_widgets[i];
        if (!w) continue;
        if (qlayout_remove_widget && g_chips_layout) {
            qlayout_remove_widget(g_chips_layout, w);
        }
        qwidget_set_visible(w, 0);
        qobj_delete_later(w);
        g_chip_widgets[i] = NULL;
    }
    g_chip_widget_cnt = 0;
}

static void refresh_chips(void) {
    if (!g_chips_box || !g_chips_layout || g_cur_action < 0) return;
    clear_chips();
    int mode = get_theme_mode();
    int ai = g_cur_action;
    if (g_extra_cnt[ai] == 0) {
        void *hint = make_label("No extra bindings yet", g_chips_box);
        if (hint) {
            if (qlabel_set_wrap) qlabel_set_wrap(hint, 1);
            set_qss(hint, mode == 2
                ? "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;color:#8c8272;font-size:11px;background:transparent;}"
                : (mode == 1
                    ? "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;color:#787e89;font-size:11px;background:transparent;}"
                    : "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;color:#8c929c;font-size:11px;background:transparent;}"));
            qbox_add_widget(g_chips_layout, hint, 0, 0);
            if (g_chip_widget_cnt < MAX_EXTRA + 1) g_chip_widgets[g_chip_widget_cnt++] = hint;
        }
        return;
    }
    void *cur_row = NULL;
    void *cur_rlay = NULL;
    for (int e = 0; e < g_extra_cnt[ai]; e++) {
        if ((e % 2) == 0) {
            cur_row = make_widget(g_chips_box);
            cur_rlay = cur_row ? qt_alloc(0x80) : NULL;
            if (cur_row && cur_rlay) {
                set_qss(cur_row, "background:transparent;border:none;");
                qhbox_ctor(cur_rlay, cur_row);
                qlayout_set_margins(cur_rlay, 0, 0, 0, 0);
                qbox_set_spacing(cur_rlay, 6);
                qbox_add_widget(g_chips_layout, cur_row, 0, 1 /* Qt::AlignLeft */);
                if (g_chip_row_cnt < 2) g_chip_rows[g_chip_row_cnt++] = cur_row;
            }
        }
        if (!cur_row || !cur_rlay) continue;
        char lbl[BIND_LEN + 8];
        s_copy(lbl, sizeof(lbl), g_extra[ai][e]);
        s_cat(lbl, sizeof(lbl), " \xc3\x97");
        void *chip = make_button(lbl, cur_row);
        if (!chip) continue;
        char oname[32];
        s_copy(oname, sizeof(oname), "mumuExtChip_0");
        oname[12] = (char)('0' + e);
        set_obj_name(chip, oname);
        qwidget_set_fh(chip, 24);
        if (mode >= 1) {
            set_qss(chip,
                "QPushButton{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;background:#2d2d2d;color:#f0f0f0;"
                "border:1px solid #525252;border-radius:4px;padding:0 8px;font-size:12px;}"
                "QPushButton:hover{background:rgba(235,87,87,0.18);border-color:#eb5757;color:#ff8a8a;}");
        } else {
            set_qss(chip,
                "QPushButton{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;background:#f5f6f8;color:#1f2329;"
                "border:1px solid #d0d4dc;border-radius:4px;padding:0 8px;font-size:12px;}"
                "QPushButton:hover{background:rgba(235,87,87,0.12);border-color:#e04848;color:#cf222e;}");
        }
        qbox_add_widget(cur_rlay, chip, 0, 0);
        if (g_chip_widget_cnt < MAX_EXTRA + 1) g_chip_widgets[g_chip_widget_cnt++] = chip;
    }
}

static void inject_settings_toggle(void *expander) {
    void *page = qobj_parent(expander);
    void *lay = page ? qwidget_layout(page) : NULL;
    if (g_dbg_on) {
        char hp[24], hl[24], info[256];
        u64_hex((uint64_t)(uintptr_t)page, hp);
        u64_hex((uint64_t)(uintptr_t)lay, hl);
        s_copy(info, sizeof(info), "page=");
        s_cat(info, sizeof(info), hp);
        s_cat(info, sizeof(info), " lay=");
        s_cat(info, sizeof(info), hl);
        s_cat(info, sizeof(info), " layClass=");
        s_cat(info, sizeof(info), lay ? get_class_name(lay) : "null");
        dbg_log("inject_toggle", "enter", info);
    }
    if (!page || !lay) return;
    if (g_toggle_sw) {
        load_config(0);
        update_pill_switch(g_toggle_sw, g_toggle_knob, g_toggle_lbl, g_enabled);
        dbg_log("inject_toggle", "reused existing toggle", NULL);
        return;
    }
    load_config(0);
    void *row = make_toggle_card(page, "mumuExtToggleRow", "mumuExtSw", &g_toggle_sw, &g_toggle_knob, &g_toggle_lbl, g_enabled);
    if (!row) return;
    qbox_add_widget(lay, row, 0, 0);
    qwidget_show(row);
    dbg_log("inject_toggle", "done", g_enabled ? "enabled=1" : "enabled=0");
}

static void inject_dialog_ui(void *dlg, void *content_widget) {
    load_config(0);
    void *host = content_widget ? content_widget : dlg;
    void *lay = qwidget_layout(host);
    if (!lay || !s_eq(get_class_name(lay), "QVBoxLayout")) {
        lay = qwidget_layout(dlg);
        host = dlg;
    }
    int ai = -1;
    if (g_last_clicked_action >= 0) {
        ai = g_last_clicked_action;
        g_last_clicked_action = -1;
    }
    if (g_dbg_on) {
        char ha[24], hl[24], info[256];
        u64_hex((uint64_t)(int64_t)ai, ha);
        u64_hex((uint64_t)(uintptr_t)lay, hl);
        s_copy(info, sizeof(info), "enabled=");
        s_cat(info, sizeof(info), g_enabled ? "1" : "0");
        s_cat(info, sizeof(info), " ai=");
        s_cat(info, sizeof(info), ha);
        s_cat(info, sizeof(info), " lay=");
        s_cat(info, sizeof(info), hl);
        s_cat(info, sizeof(info), " lcn=");
        s_cat(info, sizeof(info), lay ? get_class_name(lay) : "null");
        dbg_log("inject_dlg", "enter", info);
    }
    if (!lay || ai < 0) return;

    g_cur_dialog = dlg;
    g_cur_host = host;
    g_cur_host_lay = lay;
    g_cur_action = ai;
    g_capturing = 0;

    int mode = get_theme_mode();
    char card_qss[160];
    qss_card(mode, "mumuExtSection", card_qss, sizeof(card_qss));
    void *sec = make_widget(host);
    if (!sec) return;
    set_obj_name(sec, "mumuExtSection");
    set_qss(sec, card_qss);
    void *vlay = qt_alloc(0x80);
    if (!vlay) return;
    qvbox_ctor(vlay, sec);
    qlayout_set_margins(vlay, 0, 0, 0, 0);
    qbox_set_spacing(vlay, 0);

    void *toggle_row = make_toggle_row(sec, "mumuExtDlgSw", &g_dlg_sw, &g_dlg_knob, &g_dlg_lbl, g_enabled, mode);
    if (toggle_row) {
        qbox_add_widget(vlay, toggle_row, 0, 0);
    }

    void *div = make_widget(sec);
    if (div) {
        qwidget_set_fh(div, 1);
        set_qss(div, mode >= 1
            ? "background-color:#4a4a4a;border:none;"
            : "background-color:#e5e7eb;border:none;");
        qbox_add_widget(vlay, div, 0, 0);
        qwidget_set_visible(div, g_enabled);
        g_ext_divider = div;
    }

    void *body = make_widget(sec);
    void *blay = qt_alloc(0x80);
    void *chips_w = NULL;
    void *chips_lay = NULL;
    void *btn = NULL;
    if (body && blay) {
        set_qss(body, "background:transparent;border:none;");
        qvbox_ctor(blay, body);
        qlayout_set_margins(blay, 14, 10, 14, 12);
        qbox_set_spacing(blay, 6);

        void *hdr_w = make_widget(body);
        void *hdr_lay = qt_alloc(0x80);
        if (hdr_w && hdr_lay) {
            qhbox_ctor(hdr_lay, hdr_w);
            qlayout_set_margins(hdr_lay, 0, 0, 0, 0);
            qbox_set_spacing(hdr_lay, 8);

            void *hdr = make_label("Extra bindings", hdr_w);
            if (hdr) {
                set_qss(hdr, mode >= 1
                    ? "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;color:#bdbdbd;font-size:12px;background:transparent;border:none;}"
                    : "QLabel{font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;color:#646a73;font-size:12px;background:transparent;border:none;}");
                qbox_add_widget(hdr_lay, hdr, 1, 0x80 /* Qt::AlignVCenter */);
            }

            btn = make_button("+ Add", hdr_w);
            if (btn) {
                set_obj_name(btn, "mumuExtAddBtn");
                qwidget_set_fh(btn, 24);
                qbox_add_widget(hdr_lay, btn, 0, 0x80 /* Qt::AlignVCenter */);
            }
            qbox_add_widget(blay, hdr_w, 0, 0);
        }

        chips_w = make_widget(body);
        chips_lay = qt_alloc(0x80);
        if (chips_w && chips_lay) {
            qvbox_ctor(chips_lay, chips_w);
            qlayout_set_margins(chips_lay, 0, 0, 0, 0);
            qbox_set_spacing(chips_lay, 4);
            qbox_add_widget(blay, chips_w, 0, 0);
        }

        qbox_add_widget(vlay, body, 0, 0);
        qwidget_set_visible(body, g_enabled);
        g_ext_body = body;
    }

    g_ext_section = sec;
    g_chips_box = chips_w;
    g_chips_layout = chips_lay;
    g_add_btn = btn;
    set_add_btn_state(0);
    refresh_chips();
    qbox_add_widget(lay, sec, 0, 0);
    qwidget_show(sec);
    resize_cur_dialog();
    dbg_log("inject_dlg", "done", ACTIONS[ai].name);
}

/* ---- QApplication::notify vtable hook (slot 11 in Qt5Widgets) ---- */

static void *g_gui_thread = NULL;
static int g_nef_installed = 0;

static void inject_toggle_from_edit_btn(void *btn) {
    void *p = qobj_parent(btn);
    for (int depth = 0; depth < 8 && p; depth++) {
        if (s_eq(get_class_name(p), "NX::NxSettingsExpander")) {
            void *page = qobj_parent(p);
            void *lay = page ? qwidget_layout(page) : NULL;
            if (lay && s_eq(get_class_name(lay), "QVBoxLayout")) {
                if (page == g_toggle_page && g_toggle_sw) {
                    load_config(0);
                    update_pill_switch(g_toggle_sw, g_toggle_knob, g_toggle_lbl, g_enabled);
                    return;
                }
                g_toggle_page = page;
                g_toggle_sw = NULL;
                g_toggle_knob = NULL;
                g_toggle_lbl = NULL;
                inject_settings_toggle(p);
            }
            return;
        }
        p = qobj_parent(p);
    }
}

static void track_edit_btn_click(void *receiver) {
    void *p = receiver;
    for (int depth = 0; depth < 4 && p; depth++) {
        if (s_eq(get_class_name(p), "ShortcutEditButton")) {
            char nm[96];
            get_obj_name(p, nm, sizeof(nm));
            if (s_endswith(nm, "ShortcutEditBtn")) {
                size_t pl = s_len(nm) - s_len("ShortcutEditBtn");
                if (pl < 64) {
                    nm[pl] = 0;
                    int ai = find_action_by_name(nm);
                    if (ai >= 0) {
                        g_last_clicked_action = ai;
                        dbg_log("edit_click", nm, ACTIONS[ai].name);
                    }
                }
            }
            return;
        }
        p = qobj_parent(p);
    }
}

typedef char (*qapp_notify_fn)(void *self, void *receiver, void *ev);
static qapp_notify_fn g_orig_notify = NULL;
static int g_in_notify_hook = 0;

static char my_notify(void *self, void *receiver, void *ev) {
    if (!receiver || !ev || g_in_notify_hook || !g_gui_thread || qthread_current() != g_gui_thread) {
        return g_orig_notify(self, receiver, ev);
    }
    if (!g_nef_installed) {
        g_nef_installed = 1;
        g_nef_vtable[0] = (void *)nef_dtor;
        g_nef_vtable[1] = (void *)nef_filter;
        g_nef.vt = g_nef_vtable;
        qapp_install_nef(self, &g_nef);
        dbg_log("notify_first", "hook+nef active", g_is_device_proc ? "proc=device" : "proc=main");
    }
    int t = qev_type(ev);
    if (t != 2 && t != 3 && t != 16 && t != 17 && t != 18) {
        return g_orig_notify(self, receiver, ev);
    }

    if (t == 18 /* QEvent::Hide */ || t == 16 /* QEvent::Destroy */) {
        if (receiver == g_cur_dialog) {
            if (t == 18 && g_ext_section) {
                g_in_notify_hook = 1;
                if (qlayout_remove_widget && g_cur_host_lay) {
                    qlayout_remove_widget(g_cur_host_lay, g_ext_section);
                }
                qwidget_set_visible(g_ext_section, 0);
                qobj_delete_later(g_ext_section);
                g_in_notify_hook = 0;
            }
            g_cur_dialog = NULL;
            g_cur_host = NULL;
            g_cur_host_lay = NULL;
            g_cur_action = -1;
            g_capturing = 0;
            g_add_btn = NULL;
            g_chips_box = NULL;
            g_chips_layout = NULL;
            g_chip_widget_cnt = 0;
            g_chip_row_cnt = 0;
            g_ext_section = NULL;
            g_ext_divider = NULL;
            g_ext_body = NULL;
            g_dlg_sw = NULL;
            g_dlg_knob = NULL;
            g_dlg_lbl = NULL;
        }
        if (receiver == g_toggle_sw) {
            g_toggle_sw = NULL;
            g_toggle_knob = NULL;
            g_toggle_lbl = NULL;
            g_toggle_page = NULL;
        }
        return g_orig_notify(self, receiver, ev);
    }

    if (t == 3 /* QEvent::MouseButtonRelease */) {
        if (receiver == g_toggle_sw || receiver == g_dlg_sw) {
            char r = g_orig_notify(self, receiver, ev);
            g_enabled = !g_enabled;
            if (!g_enabled) g_capturing = 0;
            save_config();
            g_in_notify_hook = 1;
            if (g_toggle_sw) update_pill_switch(g_toggle_sw, g_toggle_knob, g_toggle_lbl, g_enabled);
            if (g_dlg_sw) update_pill_switch(g_dlg_sw, g_dlg_knob, g_dlg_lbl, g_enabled);
            if (!g_enabled) set_add_btn_state(0);
            if (g_ext_divider) qwidget_set_visible(g_ext_divider, g_enabled);
            if (g_ext_body) qwidget_set_visible(g_ext_body, g_enabled);
            resize_cur_dialog();
            g_in_notify_hook = 0;
            dbg_log("sw_toggle", g_enabled ? "enabled=1" : "enabled=0", NULL);
            return r;
        }
        if (receiver == g_add_btn) {
            g_capturing = !g_capturing;
            set_add_btn_state(g_capturing);
            return g_orig_notify(self, receiver, ev);
        }
        if (g_cur_action >= 0 && g_extra_cnt[g_cur_action] > 0) {
            for (int i = 0; i < g_chip_widget_cnt; i++) {
                if (receiver == g_chip_widgets[i]) {
                    g_in_notify_hook = 1;
                    remove_binding_from_cur(i);
                    resize_cur_dialog();
                    g_in_notify_hook = 0;
                    return 1;
                }
            }
        }
        track_edit_btn_click(receiver);
        return g_orig_notify(self, receiver, ev);
    }

    if (t == 2 /* QEvent::MouseButtonPress */) {
        track_edit_btn_click(receiver);
        return g_orig_notify(self, receiver, ev);
    }

    /* t == 17 (QEvent::Show) */
    char r = g_orig_notify(self, receiver, ev);
    g_in_notify_hook = 1;
    const char *cn = get_class_name(receiver);
    char nm[96];
    nm[0] = 0;
    if (g_dbg_on) {
        get_obj_name(receiver, nm, sizeof(nm));
        if (s_icontains(nm, "shortcut") || s_icontains(cn, "shortcut") ||
            s_icontains(nm, "setting") || s_icontains(cn, "setting")) {
            void *par = qobj_parent(receiver);
            char pnm[96];
            pnm[0] = 0;
            const char *pcn = par ? get_class_name(par) : "null";
            void *play = par ? qwidget_layout(par) : NULL;
            const char *plcn = play ? get_class_name(play) : "null";
            if (par) get_obj_name(par, pnm, sizeof(pnm));
            char msg[384];
            s_copy(msg, sizeof(msg), "cn=");
            s_cat(msg, sizeof(msg), cn);
            s_cat(msg, sizeof(msg), " nm=");
            s_cat(msg, sizeof(msg), nm);
            s_cat(msg, sizeof(msg), " pcn=");
            s_cat(msg, sizeof(msg), pcn);
            s_cat(msg, sizeof(msg), " pnm=");
            s_cat(msg, sizeof(msg), pnm);
            s_cat(msg, sizeof(msg), " play=");
            s_cat(msg, sizeof(msg), plcn);
            dbg_log("show", msg, NULL);
        }
    }
    if (s_eq(cn, "ShortcutEditButton")) {
        inject_toggle_from_edit_btn(receiver);
    } else if (s_eq(cn, "NX::NxLabel1")) {
        if (!nm[0]) get_obj_name(receiver, nm, sizeof(nm));
        if (s_eq(nm, "shortcutDialogTitleLabel")) {
            char txt[128];
            get_label_text(receiver, txt, sizeof(txt));
            dbg_log("dlg_title", txt, NULL);
            int ai = find_action_by_name(txt);
            if (ai >= 0) g_last_clicked_action = ai;
            void *content = qobj_parent(receiver);
            void *win = qwidget_window ? qwidget_window(receiver) : NULL;
            if (win && s_eq(get_class_name(win), "ModifyShortcutDialog") && win != g_cur_dialog) {
                inject_dialog_ui(win, content);
            }
        }
    }
    g_in_notify_hook = 0;
    return r;
}

static void install_qt_hooks_on_main_thread(void) {
    static int installed = 0;
    if (installed) return;
    void *app = p_qapp_self ? *p_qapp_self : NULL;
    if (!app) return;
    installed = 1;

    init_cfg_path();
    load_config(1);

    g_gui_thread = qobj_thread(app);

    /* QApplication::notify (vtable slot 11 in Qt5Widgets) */
    void **vt = *(void ***)app;
    DWORD old_prot = 0;
    int vp_ok = 0;
    void *orig_v11 = vt ? vt[11] : NULL;
    if (vt && vt[11] && VirtualProtect(&vt[11], sizeof(void *), PAGE_READWRITE, &old_prot)) {
        g_orig_notify = (qapp_notify_fn)vt[11];
        vt[11] = (void *)my_notify;
        VirtualProtect(&vt[11], sizeof(void *), old_prot, &old_prot);
        vp_ok = 1;
    }
    if (g_dbg_on) {
        char ha[24], hvt[24], h11[24], hth[24], info[256];
        u64_hex((uint64_t)(uintptr_t)app, ha);
        u64_hex((uint64_t)(uintptr_t)vt, hvt);
        u64_hex((uint64_t)(uintptr_t)orig_v11, h11);
        u64_hex((uint64_t)(uintptr_t)g_gui_thread, hth);
        s_copy(info, sizeof(info), "app=");
        s_cat(info, sizeof(info), ha);
        s_cat(info, sizeof(info), " vt=");
        s_cat(info, sizeof(info), hvt);
        s_cat(info, sizeof(info), " vt11=");
        s_cat(info, sizeof(info), h11);
        s_cat(info, sizeof(info), " th=");
        s_cat(info, sizeof(info), hth);
        s_cat(info, sizeof(info), vp_ok ? " vp=ok" : " vp=fail");
        s_cat(info, sizeof(info), g_is_device_proc ? " proc=device" : " proc=main");
        dbg_log("install_hooks", info, NULL);
    }
}

static int resolve_qt(void) {
    HMODULE qc = GetModuleHandleA("Qt5Core.dll");
    HMODULE qg = GetModuleHandleA("Qt5Gui.dll");
    HMODULE qw = GetModuleHandleA("Qt5Widgets.dll");
    HMODULE uc = GetModuleHandleA("ucrtbase.dll");
    if (!qc || !qg || !qw || !uc) return 0;

    q_malloc = (fn_malloc_t)(void *)GetProcAddress(uc, "malloc");

    p_qapp_self = (void **)GetProcAddress(qc, "?self@QCoreApplication@@0PEAV1@EA");
    qstr_from_utf8 = (void *)GetProcAddress(qc, "?fromUtf8@QString@@SA?AV1@PEBDH@Z");
    qstr_to_utf8 = (void *)GetProcAddress(qc, "?toUtf8@QString@@QEBA?AVQByteArray@@XZ");
    qstr_dtor = (void *)GetProcAddress(qc, "??1QString@@QEAA@XZ");
    qba_dtor = (void *)GetProcAddress(qc, "??1QByteArray@@QEAA@XZ");
    qobj_objname = (void *)GetProcAddress(qc, "?objectName@QObject@@QEBA?AVQString@@XZ");
    qobj_set_objname = (void *)GetProcAddress(qc, "?setObjectName@QObject@@QEAAXAEBVQString@@@Z");
    qobj_parent = (void *)GetProcAddress(qc, "?parent@QObject@@QEBAPEAV1@XZ");
    qobj_delete_later = (void *)GetProcAddress(qc, "?deleteLater@QObject@@QEAAXXZ");
    qapp_install_nef = (void *)GetProcAddress(qc, "?installNativeEventFilter@QCoreApplication@@QEAAXPEAVQAbstractNativeEventFilter@@@Z");
    qobj_thread = (void *)GetProcAddress(qc, "?thread@QObject@@QEBAPEAVQThread@@XZ");
    qthread_current = (void *)GetProcAddress(qc, "?currentThread@QThread@@SAPEAV1@XZ");
    qev_type = (void *)GetProcAddress(qc, "?type@QEvent@@QEBA?AW4Type@1@XZ");
    qmo_classname = (void *)GetProcAddress(qc, "?className@QMetaObject@@QEBAPEBDXZ");
    qmo_index_of_method = (void *)GetProcAddress(qc, "?indexOfMethod@QMetaObject@@QEBAHPEBD@Z");

    qwidget_window = (void *)GetProcAddress(qw, "?window@QWidget@@QEBAPEAV1@XZ");
    qapp_active_window = (void *)GetProcAddress(qw, "?activeWindow@QApplication@@SAPEAVQWidget@@XZ");
    qapp_active_modal = (void *)GetProcAddress(qw, "?activeModalWidget@QApplication@@SAPEAVQWidget@@XZ");
    qwidget_ctor = (void *)GetProcAddress(qw, "??0QWidget@@QEAA@PEAV0@V?$QFlags@W4WindowType@Qt@@@@@Z");
    qwidget_set_qss = (void *)GetProcAddress(qw, "?setStyleSheet@QWidget@@QEAAXAEBVQString@@@Z");
    qwidget_set_fh = (void *)GetProcAddress(qw, "?setFixedHeight@QWidget@@QEAAXH@Z");
    qwidget_set_fsize = (void *)GetProcAddress(qw, "?setFixedSize@QWidget@@QEAAXHH@Z");
    qwidget_set_maxh = (void *)GetProcAddress(qw, "?setMaximumHeight@QWidget@@QEAAXH@Z");
    qwidget_move = (void *)GetProcAddress(qw, "?move@QWidget@@QEAAXHH@Z");
    qwidget_set_attr = (void *)GetProcAddress(qw, "?setAttribute@QWidget@@QEAAXW4WidgetAttribute@Qt@@_N@Z");
    qwidget_adjust_size = (void *)GetProcAddress(qw, "?adjustSize@QWidget@@QEAAXXZ");
    qwidget_show = (void *)GetProcAddress(qw, "?show@QWidget@@QEAAXXZ");
    qwidget_layout = (void *)GetProcAddress(qw, "?layout@QWidget@@QEBAPEAVQLayout@@XZ");
    qwidget_set_visible = (void *)GetProcAddress(qw, "?setVisible@QWidget@@UEAAX_N@Z");
    qhbox_ctor = (void *)GetProcAddress(qw, "??0QHBoxLayout@@QEAA@PEAVQWidget@@@Z");
    qvbox_ctor = (void *)GetProcAddress(qw, "??0QVBoxLayout@@QEAA@PEAVQWidget@@@Z");
    qlayout_set_margins = (void *)GetProcAddress(qw, "?setContentsMargins@QLayout@@QEAAXHHHH@Z");
    qlayout_remove_widget = (void *)GetProcAddress(qw, "?removeWidget@QLayout@@QEAAXPEAVQWidget@@@Z");
    qbox_set_spacing = (void *)GetProcAddress(qw, "?setSpacing@QBoxLayout@@QEAAXH@Z");
    qbox_add_widget = (void *)GetProcAddress(qw, "?addWidget@QBoxLayout@@QEAAXPEAVQWidget@@HV?$QFlags@W4AlignmentFlag@Qt@@@@@Z");
    qlabel_ctor = (void *)GetProcAddress(qw, "??0QLabel@@QEAA@AEBVQString@@PEAVQWidget@@V?$QFlags@W4WindowType@Qt@@@@@Z");
    qlabel_set_text = (void *)GetProcAddress(qw, "?setText@QLabel@@QEAAXAEBVQString@@@Z");
    qlabel_text = (void *)GetProcAddress(qw, "?text@QLabel@@QEBA?AVQString@@XZ");
    qlabel_set_wrap = (void *)GetProcAddress(qw, "?setWordWrap@QLabel@@QEAAX_N@Z");
    qbtn_ctor = (void *)GetProcAddress(qw, "??0QPushButton@@QEAA@AEBVQString@@PEAVQWidget@@@Z");
    qabtn_set_text = (void *)GetProcAddress(qw, "?setText@QAbstractButton@@QEAAXAEBVQString@@@Z");

    return q_malloc && p_qapp_self && qstr_from_utf8 && qstr_to_utf8 && qstr_dtor && qba_dtor &&
           qobj_objname && qapp_install_nef && qobj_thread && qthread_current && qev_type &&
           qmo_classname && qmo_index_of_method && qapp_active_window && qwidget_ctor &&
           qwidget_set_fsize && qwidget_move && qwidget_set_attr &&
           qhbox_ctor && qvbox_ctor && qlabel_ctor && qbtn_ctor;
}

static DWORD WINAPI init_thread(LPVOID param) {
    (void)param;
    init_cfg_path();
    dbg_log("init_thread", "start", g_is_device_proc ? "proc=device" : "proc=main");
    for (int i = 0; i < 200; i++) {
        if (resolve_qt() && *p_qapp_self) {
            install_qt_hooks_on_main_thread();
            return 0;
        }
        Sleep(100);
    }
    dbg_log("init_thread", "timeout waiting for qt", NULL);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hinst);
        /* Only spawn Qt hook thread inside MuMu processes (not python.exe smoke tests) */
        if (GetModuleHandleA("Qt5Core.dll") || GetModuleHandleA("MuMuNxMain.exe") || GetModuleHandleA("MuMuNxDevice.exe")) {
            HANDLE h = CreateThread(NULL, 0, init_thread, NULL, 0, NULL);
            if (h) CloseHandle(h);
        }
    }
    return TRUE;
}

/* ---- 169 sentry_* stub exports (generated includes below) ---- */
#include "sentry_exports.inc"
