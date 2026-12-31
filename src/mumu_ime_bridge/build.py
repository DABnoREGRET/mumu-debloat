"""Reproducible builder for debloat/mumu_ime_bridge.apk (LSPosed bridge for Plektra).

Requires:
  - javac, keytool (JDK 8+)
  - Android SDK build-tools (aapt2, d8, zipalign, apksigner) and android.jar platform
    (auto-detected under $ANDROID_SDK_ROOT / %LOCALAPPDATA%\\Android\\Sdk).
"""
import glob, os, shutil, subprocess, sys, tempfile, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
OUT_APK = os.path.join(ROOT, 'debloat', 'mumu_ime_bridge.apk')


def win_path(p):
    if os.name == 'nt' or not p.startswith('/mnt/'):
        return p
    return subprocess.check_output(['wslpath', '-w', p], text=True).strip()


def find_sdk():
    cands = [
        os.environ.get('ANDROID_SDK_ROOT'),
        os.environ.get('ANDROID_HOME'),
        '/mnt/c/Users/Admin/AppData/Local/Android/Sdk',
        os.path.expandvars(r'%LOCALAPPDATA%\Android\Sdk'),
    ]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, 'build-tools')) and os.path.isdir(os.path.join(c, 'platforms')):
            return c
    raise SystemExit('Android SDK not found. Set ANDROID_SDK_ROOT.')


def pick_latest(pattern):
    items = sorted(glob.glob(pattern))
    if not items:
        raise SystemExit('Missing SDK component matching: %s' % pattern)
    return items[-1]


def run(cmd):
    print('+', ' '.join(os.path.basename(x) if os.sep in x else x for x in cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit(r.returncode)
    return r.stdout


def main():
    sdk = find_sdk()
    bt = pick_latest(os.path.join(sdk, 'build-tools', '*'))
    plat = pick_latest(os.path.join(sdk, 'platforms', 'android-*'))
    android_jar = os.path.join(plat, 'android.jar')
    ext = '.exe' if os.path.isfile(os.path.join(bt, 'aapt2.exe')) else ''
    bat = '.bat' if os.path.isfile(os.path.join(bt, 'd8.bat')) else ''
    aapt2 = os.path.join(bt, 'aapt2' + ext)
    zipalign = os.path.join(bt, 'zipalign' + ext)
    d8 = os.path.join(bt, 'd8' + bat)
    apksigner = os.path.join(bt, 'apksigner' + bat)

    is_wsl_win_bt = (os.name != 'nt' and ext == '.exe')
    tmp_base = '/mnt/c/Users/Admin/AppData/Local/Temp' if is_wsl_win_bt else None
    tmp = tempfile.mkdtemp(prefix='mumu-ime-bridge-', dir=tmp_base)
    try:
        classes_dir = os.path.join(tmp, 'classes')
        dex_dir = os.path.join(tmp, 'dex')
        res_zip = os.path.join(tmp, 'res.zip')
        unsigned = os.path.join(tmp, 'unsigned.apk')
        aligned = os.path.join(tmp, 'aligned.apk')
        keystore = os.path.join(tmp, 'debug.keystore')
        os.makedirs(classes_dir)
        os.makedirs(dex_dir)

        stubs = sorted(glob.glob(os.path.join(HERE, 'stubs', '**', '*.java'), recursive=True))
        srcs = sorted(glob.glob(os.path.join(HERE, 'src', '**', '*.java'), recursive=True))
        run(['javac', '-source', '1.8', '-target', '1.8', '-Xlint:-options',
             '-cp', android_jar, '-d', classes_dir, *stubs, *srcs])

        # Package ONLY com/mumu/imebridge classes (Xposed stubs are provided by LSPosed at runtime)
        bridge_classes = sorted(glob.glob(os.path.join(classes_dir, 'com', 'mumu', 'imebridge', '*.class')))
        if not bridge_classes:
            raise SystemExit('No compiled bridge classes found')

        if is_wsl_win_bt:
            d8_jar = os.path.join(bt, 'lib', 'd8.jar')
            run(['java', '-cp', d8_jar, 'com.android.tools.r8.D8', '--min-api', '26', '--lib', android_jar,
                 '--output', dex_dir, *bridge_classes])
        else:
            run([d8, '--min-api', '26', '--lib', android_jar, '--output', dex_dir, *bridge_classes])

        # Compile resources and link manifest + assets
        res_args = [aapt2, 'compile', '--dir', win_path(os.path.join(HERE, 'res')) if is_wsl_win_bt else os.path.join(HERE, 'res'),
                    '-o', win_path(res_zip) if is_wsl_win_bt else res_zip]
        run(res_args)
        link_args = [
            aapt2, 'link',
            '-I', win_path(android_jar) if is_wsl_win_bt else android_jar,
            '--manifest', win_path(os.path.join(HERE, 'AndroidManifest.xml')) if is_wsl_win_bt else os.path.join(HERE, 'AndroidManifest.xml'),
            '-A', win_path(os.path.join(HERE, 'assets')) if is_wsl_win_bt else os.path.join(HERE, 'assets'),
            '-o', win_path(unsigned) if is_wsl_win_bt else unsigned,
            win_path(res_zip) if is_wsl_win_bt else res_zip,
        ]
        run(link_args)

        # Add classes.dex into unsigned APK
        dex_path = os.path.join(dex_dir, 'classes.dex')
        with zipfile.ZipFile(unsigned, 'a', compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(dex_path, 'classes.dex')

        # Align & sign
        run([zipalign, '-f', '-p', '4',
             win_path(unsigned) if is_wsl_win_bt else unsigned,
             win_path(aligned) if is_wsl_win_bt else aligned])

        run(['keytool', '-genkeypair', '-v', '-keystore', keystore,
             '-storepass', 'android', '-alias', 'androiddebugkey', '-keypass', 'android',
             '-keyalg', 'RSA', '-keysize', '2048', '-validity', '10000',
             '-dname', 'CN=MuMuImeBridge,O=mumu-debloat,C=US'])

        if is_wsl_win_bt:
            apksigner_jar = os.path.join(bt, 'lib', 'apksigner.jar')
            run(['java', '-jar', apksigner_jar, 'sign',
                 '--ks', keystore, '--ks-pass', 'pass:android',
                 '--ks-key-alias', 'androiddebugkey', '--key-pass', 'pass:android',
                 '--v4-signing-enabled', 'false', '--out', OUT_APK, aligned])
        else:
            run([apksigner, 'sign',
                 '--ks', keystore, '--ks-pass', 'pass:android',
                 '--ks-key-alias', 'androiddebugkey', '--key-pass', 'pass:android',
                 '--v4-signing-enabled', 'false', '--out', OUT_APK, aligned])

        print('Built %s (%d bytes)' % (OUT_APK, os.path.getsize(OUT_APK)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
