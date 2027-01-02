# MuMuPlayer Setup, Debloat & KernelSU Kit

Reproducible Windows kit to install **MuMuPlayer 12 (Android 15, overseas)** silently, remove bloat/remote services, unlock the **VIP Theme** toggle, fix Virtual Location map tiles, and upgrade the shared base image to **KernelSU 3.3.2 (32767) LKM**.

## Supported Versions

| Version | Debloat + VIP Theme | KernelSU 3.3.2 LKM |
| --- | --- | --- |
| `6.8.9.0` | Tested | Tested |
| `6.8.24.0` | Tested | Tested |

Any other version is refused before modifying any files.

## Prerequisites

- Windows 10/11 x64
- **Python 3.8+** (`py.exe` or `python.exe` in `PATH`, standard library only)
- **~2.4 GB free disk space** on the MuMuPlayer drive (for the stock `system.vdi.ksu325.bak` backup)
- **Administrator rights** for `install_mumu.bat` and for stopping/deleting `MuMuPlayerRemoteService`

## Fresh PC / Upgrade Walkthrough

### 1. Clone this repository

```bat
git clone https://github.com/DABnoREGRET/mumu-debloat.git MumuSetup
cd MumuSetup
```

### 2. Download the offline installers

Download the **6.8.24** overseas installers from [LOVECHEN/mumu-release (`win-6.8.24`)](https://github.com/LOVECHEN/mumu-release/releases#release-win-6.8.24) into the repo root (next to `install_mumu.bat`):

| File | SHA-256 |
| --- | --- |
| `MuMu-setup-nxmain-V1.8.24.6331-overseas-1216224210.exe` | `f3390c9d36b42a453b84a62cc0cff0b6c128b43e67374473c08901e99586238c` |
| `MuMu-setup-mumu15-V15.8.24.6330-overseas-1216224517.exe` | `45db690c9ba83893ec8832f45150f281789dfff6e81dd48e13e38c05a437c05f` |
| `MuMu-setup-nemux-V12.8.24.6329-overseas-1216224454.exe` *(optional, Android 12)* | `ebfcd1a2dc93dc4c7aaa9d19424b4811ebbd3e87054bf404f9be5cb06796a649` |

If `MuMu-setup-nemux-V12.8.24.6329-overseas-1216224454.exe` is placed next to `install_mumu.bat`, it is installed automatically alongside Android 15.

Optional checksum check in PowerShell:

```powershell
Get-FileHash .\MuMu-setup-*.exe -Algorithm SHA256
```

### 3. Install MuMuPlayer 6.8.24.0 silently

Right-click **`install_mumu.bat`** → **Run as administrator**.

- Default target: `C:\Program Files\Netease\MuMuPlayer`
- No arguments: prompts for install folder (press **Enter** for default)
- Unattended custom target: `install_mumu.bat "D:\MuMuPlayer"`
- Clears read-only flags on previously locked config/core binaries before running `install_prepare` and `commit`.
- Wait until it prints `ALL_OK`.

### 4. Close MuMuPlayer completely

Close any running VM window and exit MuMuPlayer from the Windows system tray.

### 5. Run the debloat script

Right-click **`debloat\debloat.bat`** → **Run as administrator** (safe to run multiple times).

Order of operations:
1. Stops `MuMuPlayerRemoteService`.
2. Kills any running `MuMuPlayerRemoteService.exe`, `MuMuPlayerRemoteBackend.exe`, `MuMuPlayerRemoteHealthd.exe`, and `StreamerCodecDetector.exe` processes.
3. **Deletes** `MuMuPlayerRemoteService` via `sc.exe delete` (and optional `MuMuPlayerRemoteHealthd` if ever registered), saving metadata to `debloat_backup\<version>\service.json` for restore.
4. Patches Manager (`MuMuNxMainCore.dll` / `MuMuNxMain.exe`) and VM (`MuMuNxDevice.exe`).
5. Moves remote, updater, desktop ads, telemetry, WeChat games, and `CefView` browser directories (`nx_main/CefView` and `nx_device/15.0/shell/CefView`, plus `nx_device/12.0/shell/CefView` when Android 12 is installed, ~229 MB each) into `<MuMu>\debloat_backup\<version>\` (keeps `QCefView.dll` for static import).
6. Blanks helper entries in `install_config.json` (kept writable so additional engines such as Android 12 can still be installed).
7. Disables MuMu & CEF application logging (`spdlog` file sinks, `CefCrashDiagnostics::configure`, and `MuMuManager.exe log off`).
8. Deploys standalone `location.bat` + `location.py` into `nx_device\15.0\shell\` (and `nx_device\12.0\shell\` when Android 12 is installed) and hooks the built-in Virtual Location button to launch it.

### 6. Update KernelSU to v3.3.2 (LKM)

Run **`debloat\kernelsu.bat`** (takes ~10 seconds, safe to run again).

- Patches the shared Android 15 base image (`nx_device\15.0\vms\MuMuPlayerGlobal-15.0-base\system.vdi`) in place via an atomic swap.
- Keeps the original image beside it as `system.vdi.ksu325.bak`.

### 7. Upgrade the KernelSU app in existing VMs

New VMs automatically install KernelSU 3.3.2 when root permission is enabled in VM settings. For **existing** VMs that already have the older KernelSU app:

1. Start the VM(s).
2. Run:

```bat
debloat\kernelsu.bat app
```

## Command Reference

```bat
debloat\debloat.bat               :: apply debloat + VIP Theme + service delete, then cleanup (idempotent)
debloat\debloat.bat --purge       :: apply and permanently delete bloat (non-restorable)
debloat\debloat.bat purge         :: permanently delete bloat and debloat_backup (non-restorable)
debloat\debloat.bat status        :: inspect state without changing anything
debloat\debloat.bat restore       :: revert files, configs, and recreate deleted service

debloat\kernelsu.bat              :: patch base system.vdi to KernelSU 3.3.2 (32767)
debloat\kernelsu.bat --purge      :: apply and delete stock VDI backup (non-restorable)
debloat\kernelsu.bat purge        :: permanently delete system.vdi.ksu325.bak (non-restorable)
debloat\kernelsu.bat status       :: show current KernelSU status in base image
debloat\kernelsu.bat restore      :: restore system.vdi.ksu325.bak
debloat\kernelsu.bat app          :: upgrade KernelSU Manager APK in running VMs

debloat\cleanup.bat               :: delete logs, crash reports, telemetry and ad caches (install folder + AppData)
debloat\cleanup.bat status        :: only show what cleanup would delete

debloat\location.bat              :: open standalone Virtual Location map window
debloat\location.bat -v 0         :: pre-select VM index 0

debloat\vm_debloat.bat            :: remove MuMu bloat from running VMs via ADB
debloat\vm_debloat.bat --system   :: complete system VM debloat (MuMu + AOSP/Google/telemetry)
debloat\vm_debloat.bat --system --system-disk :: also remove system APKs via root/KernelSU module
debloat\vm_debloat.bat --keyboard     :: replace Sogou with Plektra 26.12, set up from debloat\plektra.zip
debloat\vm_debloat.bat --browser      :: install Cromite (Chromium, x86_64) as the default browser
debloat\vm_debloat.bat --ksu-modules  :: install KernelSU module stack from debloat\ksu_modules.json
debloat\vm_debloat.bat --hosts        :: block telemetry/ads (bindhosts or KernelSU overlay)
debloat\vm_debloat.bat --sw-avc       :: force software H.264 decode via KernelSU (fixes in-game video err 0xe/14)
debloat\vm_debloat.bat --all          :: --system --keyboard --browser --ksu-modules --hosts
debloat\vm_debloat.bat --base --all   :: patch base system.vdi so new VMs default to everything
debloat\vm_debloat.bat status --base  :: inspect base system.vdi provisioning payload
debloat\vm_debloat.bat restore --base :: clear base system.vdi provisioning payload
debloat\vm_debloat.bat fixboot       :: fix new VMs that hang on first boot, and the bad defaults they inherit
debloat\vm_debloat.bat --no-gms       :: also remove Play Store, GMS, and GSF (opt-in)
debloat\vm_debloat.bat status --system :: inspect in-VM package states without changing anything
debloat\vm_debloat.bat restore --system :: re-enable / reinstall removed system packages
debloat\vm_debloat.bat restore --hosts :: remove hosts blocklist / bindhosts block
```

Add `--root "D:\MuMuPlayer"` after any command if MuMuPlayer is not auto-detected from the Windows registry. Permanent deletion (`purge` / `--purge` / `--perma-delete`) prompts for confirmation unless `--yes` (`-y`) is passed and **cannot be undone** — only reinstalling or repairing MuMuPlayer restores deleted files.

## What Gets Changed

- **Manager:** removes login/account prompts, avatar button, Remote Play, mobile app menu item, Feedback, FAQ, Message Center, Game Boost/Zone shortcuts, and the left sidebar; adds **Quit** at the bottom of the ☰ menu (same full exit as the tray icon); widens VM rows (`788` → `860`).
- **Optional in-VM ADB debloat (`debloat\vm_debloat.bat`):** optional helper for running Android 15 VMs. Every apply also removes the grey Chrome/Amaze download icons. With `--base`, new VMs start with a 5-place dock (Play Store, Cromite, Files, Plektra, Settings) and no "Gadget" folder: the first boot mounts a copy of MuMu's launcher patched from `debloat\launcher.json` (built by `src/build_launcher_edits.py`; another launcher version is left unpatched). With `--all`, Cromite and Plektra are built-in apps on those VMs: they can be disabled, not uninstalled. Add `--all` to apply `--system --keyboard --browser --ksu-modules --hosts` together (`--no-gms` and `--sw-avc` remain opt-in). Add `--base` to write the selected provisioning payload directly into the shared base `system.vdi` (partition 8, requires `debloat\kernelsu.bat` applied and MuMu closed) so newly created VMs automatically apply debloat, Plektra, Cromite, hosts, and KernelSU modules on first boot (KernelSU modules activate on the VM's second boot). Default mode removes MuMu/NetEase bloat (`com.mumu.store`, `com.mumu.acc`, `com.mumu.shared.sdk`, `com.netease.mumu.cloner`, `com.nemu.oaidmanager`, `com.nemu.nlp`, `com.android.chromium`). Add `--system` (`--full`) for a complete system VM debloat (AOSP/Google/telemetry apps, falling back to `pm disable-user` for APEX packages), `--no-gms` to opt in to removing Play Store/GMS/GSF, `--pkg <name>` for custom packages (core keyboard/launcher/WebView/root packages are protected), `--system-disk` (`--root-purge`) to remove system APK dirs via root (deletes validated dirs on writable `/system`, or creates a reversible KernelSU whiteout module at `/data/adb/modules/mumu_vm_debloat` on read-only shared `system.vdi`), `--browser` to install Cromite as the default browser, `--keyboard` to install Plektra 26.12 with the settings in `debloat\plektra.zip`, install and enable the LSPosed host-IME bridge (`debloat\mumu_ime_bridge.apk`, built by `src/mumu_ime_bridge/build.py`) so game keybinds suspend automatically during text input, set `show_ime_with_hard_keyboard=0`, and disable `com.sohu.inputmethod.sogou.chuizi` (`--keyboard-apk` for a local file; requires LSPosed from `--ksu-modules` / `--all` and a VM reboot to activate the hook), `--ksu-modules` to install the KernelSU module stack templated in [debloat/ksu_modules.json](debloat/ksu_modules.json) (Zygisk Next, LSPosed-Irena, Play Integrity Fix [INJECT], Tricky Store, `bindhosts`; override with `--ksu-template`, reinstall with `--force`), or `--hosts` to block 22 MuMu/NetEase telemetry & ad domains (auto-integrates a marked block inside `/data/adb/bindhosts/blacklist.txt` when `bindhosts` is installed, or falls back to a reversible `/data/adb/modules/mumu_vm_hosts` overlay), or opt-in `--sw-avc` to install the `mumu_sw_avc` KernelSU `system.prop` module (`ro.vendor.nemu.hwcodec.avcdec=0`, disabling MuMu's `c2.qti.avc.decoder` so Android uses `c2.android.avc.decoder` while keeping Vulkan and HEVC/VP9 HW codecs untouched).
- **VM window:** removes Remote Control, Game Boost, Game Zone, Feedback, FAQ, and login/purchase pop-ups; replaces the nested Help Center submenu with a top-level **Problem diagnosis** item. Lightning Boost (fast start) stays enabled. Skips post-boot CEF warmup, removes `nx_device/15.0/shell/CefView` (~229 MB; keeps `QCefView.dll` for static import, so the Lua script editor / `BackWebQCefView` degrade cleanly), and hooks the built-in **Virtual Location** button ([src/open_location.s](src/open_location.s)) to launch the standalone `location.bat` window.
- **Startup promo carousel removed (`startup-carousel`):** disables `StartupImageManager::fetchImageInfos_` (`v2/campaign/launcher/launching`) in Manager and VM, skips the VM startup image copy loop (`ShellWindow::updateStartupImage`), and forces `StartupBkWidget::updateCarouselBkImages` to use the clean default logo fallback.
- **Manager promo/banners & TopNotice removed (`promo-banner`):** disables Manager `deviceBannerBtn` / `onBannerClicked`, `MembershipMarketingDialog`, and `MembershipMarketingEntryButton`; turns off `TopNotice` (`0x3a`) in both Manager and VM and skips `v2/top_notification` polling in VM.
- **Logging disabled (`nolog`):** disables `spdlog` file sinks (`file_helper::open`/`size`, `rotating_file_sink::sink_it_`/`flush_`) in both Manager and VM, disables `CefCrashDiagnostics::configure`, sets CEF `--log-severity=disable` without `--log-file`, and runs `MuMuManager.exe log off` on `apply` (`log on` on `restore`).
- **Anti-tamper disabled & wiped (`anti-tamper`):** keeps `c3` (`ret`) on the 5 void entrypoints (`start1`, `start2`, `start3`, `AntiDebug::start`, `dispatchPenalty`) and overwrites all 25 dead anti-tamper/anti-debug/CPU-burn/input-filter function bodies with `0xcc` (`int3`) in place in both Manager and VM.
- **Crash reporter wiped & stubbed (`crash-reporter`):** wipes the 1,762-byte Sentry init function body (`c3` + `0xcc` fill) in both Manager and VM, replaces both `sentry.dll` files with a zero-dependency 169-export stub DLL (`debloat/sentry_stub.dll`, built by [src/shortcut_ext/build.py](src/shortcut_ext/build.py), with [src/build_sentry_stub.py](src/build_sentry_stub.py) as the minimal stub builder), and removes `nx_main/crashpad_handler.exe`, `nx_device/15.0/shell/crashpad_handler.exe`, and `nx_device/15.0/shell/MuMuNxCrashReporter.exe` (~27 MB).
- **VIP Theme toggle:** adds a **VIP Theme** switch in **Settings → General → Theme setting** (implemented via [src/vip_toggle.s](src/vip_toggle.s)); persists across Light/Dark switches and VM windows without overwriting `nxmain.is_member_theme`.
- **Mouse buttons & multiple shortcuts toggle:** adds a **Mouse & multi-key shortcuts** toggle card + **Extra bindings** section inside the shortcut edit dialog in **Settings → Shortcuts** (implemented inside `debloat/sentry_stub.dll`, built by [src/shortcut_ext/build.py](src/shortcut_ext/build.py) — zero hardcoded MuMu offsets). Styled to match MuMu's Light, Dark, and VIP themes, supporting `Mouse4` (`XButton1`), `Mouse5` (`XButton2`), `Middle`, and up to 4 extra key combos per action with cross-action deduplication (stored in `configs/main/mumu_shortcuts_ext.json`).
- **Standalone Virtual Location window (`debloat\location.bat`):** deployed automatically into `nx_device\15.0\shell\` and launched by MuMu's built-in Virtual Location button (or directly via `debloat\location.bat`). Uses a separate chromeless Edge/Chrome map picker calling `MuMuManager.exe control tool location` (OpenFreeMap / Esri Satellite toggle, search, paste `lat, lon`, saved favorites, optional save-as-default). Closing the window frees 100% of its RAM with **zero** `CefViewWing.exe` processes spawned inside `MuMuNxDevice.exe`.
- **New-VM toolbar:** `debloat.bat` and `vm_debloat.bat --base` add a default set of toolbar buttons (mini mode, volume, recents, home, back) to the settings that new VMs inherit. A toolbar already set there is kept.
- **Remote service cleanup:** stops/kills lingering remote & healthd processes (including orphan `MuMuPlayerRemoteHealthd.exe` instances) and deletes `MuMuPlayerRemoteService`.
- **KernelSU 3.3.2 LKM:** replaces MuMu's built-in 3.2.5 (`32525`) with a custom-built `kernelsu.ko` LKM matching MuMu's kernel struct layout.

## Notes & Caveats

- Edited executables no longer match NetEase's digital signature (the certificate table is kept intact so MuMu's loader accepts them, but AV software may flag modified binaries).
- **32-bit x86 apps** cannot get root on KernelSU 3.3.2 (upstream removed ia32 syscall hooks); MuMu's built-in 3.2.5 allowed it.
- **Windows double-click `.apk` installs under KernelSU 3.3.2:** `Package installer` (`com.android.packageinstaller`, UID 1000) calls `su` to mount the Windows APK folder before staging and fails with *"There was a problem parsing the package"* if denied root. `debloat\kernelsu.bat` now restores MuMu's stock UID 1000 root allowlist automatically for all new and existing VMs — if you patched with an older 3.3.2 build, re-run `debloat\kernelsu.bat` to upgrade in place (or grant Superuser manually via **KernelSU → Superuser → ⋮ → Show system apps → Package installer**). `adb install` works regardless.
- Server-backed paid features (Remote Play, UU Game Booster, cloud translation) are unavailable.
- Not included in this kit: Windows `hosts` file rules or Windows firewall rules (in-VM app debloating and optional Android `/system/etc/hosts` blocking are available via `debloat\vm_debloat.bat` / `--hosts`).
- Standalone Virtual Location uses OpenFreeMap vector tiles + Esri World Imagery satellite + OpenStreetMap Nominatim (no API key required).
- **Android 12 instances:** creating Android 12 VMs in MuMu Manager works post-debloat (`install_config.json` is kept writable; if you debloated with an earlier version, re-run `debloat\debloat.bat` to clear the read-only flag and avoid `Error code: 14`). On `6.8.24.0`, `debloat\debloat.bat` automatically applies the same `MuMuNxDevice.exe` binary patches (76 edits), removes `nx_device/12.0/shell/CefView`, `crashpad_handler.exe`, and `MuMuNxCrashReporter.exe`, stubs `nx_device/12.0/shell/sentry.dll`, and deploys standalone `location.bat`/`location.py` when Android 12 is installed (skipping cleanly on Android 15-only installs). `debloat\vm_debloat.bat` live ADB mode (`--system`, `--keyboard`, `--browser`, plus `--hosts` and `--system-disk` with Writable system disk + Root enabled) and `fixboot` work on Android 12 VMs; `debloat\kernelsu.bat`, `--ksu-modules`, and `--base` are Android 15-only (Android 12 runs non-GKI Linux 5.4.32 with classic `/system/xbin/su`, which KernelSU 3.3.2 LKM does not support).
- Running a MuMu repair or update restores stock binaries and `system.vdi` — re-run `debloat\debloat.bat` and `debloat\kernelsu.bat` afterwards.

## Verification & Rollback

Check live state anytime:

```bat
debloat\debloat.bat status
debloat\kernelsu.bat status
```

Run the automated scenario test suites (uses isolated temp fake installs — does not touch your live MuMuPlayer):

```bat
python tests\tests.py debloat %TEMP%\mumu-test-debloat
python tests\tests_ksu.py debloat %TEMP%\mumu-test-ksu
```

Rollback everything to stock:

```bat
debloat\kernelsu.bat restore
debloat\debloat.bat restore
```

## Repository Layout

```text
install_mumu.bat             Silent installer wrapper for MuMuPlayer 6.8.24.0
debloat/
  debloat.bat / debloat.py   Service delete, process kill, binary/RCC patcher, file mover, config cleanup
  kernelsu.bat / kernelsu.py Dynamic VDI sector patcher & APK updater for KernelSU 3.3.2 LKM
  cleanup.bat / cleanup.py   Log, telemetry and ad-cache cleanup; keeps keymaps, gamepad profiles and scripts
  location.bat / location.py Standalone Virtual Location map window (zero CefViewWing footprint)
  mumu_ime_bridge.apk        LSPosed host-IME bridge for Plektra (forwards IME events to nemuinit)
  vm_debloat.bat / vm_debloat.py Optional ADB helper for in-VM and full system VM debloating
  profiles/
    6.8.9.0.json             Exact byte-patch profile for 6.8.9.0
    6.8.24.0.json            Exact byte-patch profile for 6.8.24.0
  kernelsu/
    6.8.9.0.xz               Compressed VDI sector delta for 6.8.9.0
    6.8.24.0.xz              Compressed VDI sector delta for 6.8.24.0
  README.txt                 Short offline quick-reference
src/
  vip_toggle.s               x86-64 assembly source for the Settings "VIP Theme" toggle cave
  open_location.s            x86-64 assembly source for hooking Virtual Location to location.bat
  build_sentry_stub.py       Pure-Python PE32+ builder for debloat/sentry_stub.dll
  shortcut_ext/              C source & builder for sentry_stub.dll (169 stubs + mouse/multi-shortcut ext)
  mumu_ime_bridge/           Java source & builder for debloat/mumu_ime_bridge.apk
tests/
  tests.py                   Debloat scenario & crash-recovery test suite (21 tests)
  tests_ksu.py               KernelSU VDI patch & crash-recovery test suite (8 tests)
  tests_vm.py                ADB VM debloat helper unit test suite (25 tests)
  tests_cleanup.py           Cleanup unit test suite (4 tests)
```

## License

MIT — see [LICENSE](LICENSE).
