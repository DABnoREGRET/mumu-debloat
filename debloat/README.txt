MuMuPlayer debloat & KernelSU quick reference
============================================
See ..\README.md for the full fresh-PC walkthrough.
Needs Python 3.8+ and MuMuPlayer closed (VM shut down + exited from tray).

  debloat.bat            debloat + VIP Theme + nolog + Virtual Location hook + delete remote svc
  debloat.bat --purge    apply and permanently delete bloat (non-restorable)
  debloat.bat purge      permanently delete bloat and debloat_backup (non-restorable)
  debloat.bat status     show state without changing anything
  debloat.bat restore    restore stock files, configs, logs, and deleted service

  kernelsu.bat           patch base system.vdi to KernelSU 3.3.2 (32767) LKM
  kernelsu.bat --purge   apply and delete stock VDI backup (non-restorable)
  kernelsu.bat purge     permanently delete system.vdi.ksu325.bak (non-restorable)
  kernelsu.bat status    show which KernelSU is in the base image
  kernelsu.bat restore   restore system.vdi.ksu325.bak
  kernelsu.bat app       upgrade KernelSU Manager APK in running VMs

  location.bat           open standalone Virtual Location map window (zero CefViewWing RAM)
  location.bat -v 0      pre-select VM index 0

  cleanup.bat            delete logs, telemetry and ad caches (debloat.bat runs it at the end)
  cleanup.bat status     only show what would be deleted

  vm_debloat.bat         remove MuMu bloat from running VMs via ADB (optional)
  vm_debloat.bat --system  complete system VM debloat (MuMu + AOSP/Google/telemetry)
  vm_debloat.bat --system --system-disk  also remove system APKs via root/KernelSU module
  vm_debloat.bat --no-gms  also remove Play Store, GMS, and GSF (opt-in)
  vm_debloat.bat status --system  show in-VM package states without changing anything
  vm_debloat.bat restore --system  re-enable / reinstall removed system packages
  vm_debloat.bat fixboot  fix new VMs that hang on first boot (debloat.bat repairs their defaults too)

Add  --root "D:\MuMuPlayer"  after any command if MuMu is not auto-detected.
Run debloat.bat as Administrator to stop/kill remote processes and delete MuMuPlayerRemoteService.

Supported versions
  6.8.9.0   tested (debloat + VIP Theme + KernelSU 3.3.2)
  6.8.24.0  tested (debloat + VIP Theme + KernelSU 3.3.2)
  Any other version is refused without changing anything.
