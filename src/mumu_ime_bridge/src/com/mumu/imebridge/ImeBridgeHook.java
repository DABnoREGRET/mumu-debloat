package com.mumu.imebridge;

import android.inputmethodservice.InputMethodService;
import android.os.Binder;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Parcel;
import android.os.RemoteException;
import android.util.Log;
import android.view.KeyEvent;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.lang.ref.WeakReference;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

import de.robv.android.xposed.IXposedHookLoadPackage;
import de.robv.android.xposed.XC_MethodHook;
import de.robv.android.xposed.XposedBridge;
import de.robv.android.xposed.XposedHelpers;
import de.robv.android.xposed.callbacks.XC_LoadPackage;

public class ImeBridgeHook implements IXposedHookLoadPackage {
    private static final String TAG = "MuMuImeBridge";
    private static final String TARGET_PKG = "rocks.pkb.plektra";
    private static final String NEMU_INIT_DESC = "android.INemuInit";
    private static final String NEMU_CB_DESC = "android.INemuInitIMECallback";
    private static final int TXN_SEND_MSG = 1;
    private static final int TXN_SET_CB = 2;
    private static final int CB_TXN_ON_INPUT = 1;

    private static final String K_X = "nemu.vinput.editor.location.onscreen.x";
    private static final String K_Y = "nemu.vinput.editor.location.onscreen.y";
    private static final String K_W = "nemu.vinput.editor.location.onscreen.width";
    private static final String K_H = "nemu.vinput.editor.location.onscreen.height";
    private static final String K_T = "nemu.vinput.editor.type";

    private static final class ConfigRule {
        final Pattern pattern;
        final String flag;

        ConfigRule(Pattern pattern, String flag) {
            this.pattern = pattern;
            this.flag = flag;
        }
    }

    private static volatile boolean sHooked = false;
    private static String sLastStatus = null;
    private static List<ConfigRule> sRules = null;
    private static Method sGetService = null;
    private static Method sGetProp = null;
    private static WeakReference<InputMethodService> sActiveIms = new WeakReference<>(null);
    private static volatile Handler sMain = null;

    private static final Binder sCallback = new Binder() {
        @Override
        protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
            if (code == CB_TXN_ON_INPUT) {
                data.enforceInterface(NEMU_CB_DESC);
                final String cmd = data.readString();
                if (reply != null) {
                    reply.writeNoException();
                }
                if (cmd != null) {
                    handleHostCommand(cmd);
                }
                return true;
            }
            if (code == INTERFACE_TRANSACTION && reply != null) {
                reply.writeString(NEMU_CB_DESC);
                return true;
            }
            return super.onTransact(code, data, reply, flags);
        }
    };

    @Override
    public void handleLoadPackage(XC_LoadPackage.LoadPackageParam lpparam) {
        if (!TARGET_PKG.equals(lpparam.packageName) || sHooked) {
            return;
        }
        sHooked = true;
        XposedBridge.log(TAG + ": hooking InputMethodService in " + lpparam.packageName);

        XposedHelpers.findAndHookMethod(InputMethodService.class, "onCreate", new XC_MethodHook() {
            @Override
            protected void afterHookedMethod(MethodHookParam param) {
                InputMethodService ims = (InputMethodService) param.thisObject;
                sActiveIms = new WeakReference<>(ims);
                setHostCallback(sCallback);
                debug("onCreate: callback registered");
            }
        });

        XposedHelpers.findAndHookMethod(InputMethodService.class, "onDestroy", new XC_MethodHook() {
            @Override
            protected void beforeHookedMethod(MethodHookParam param) {
                sendImeInfo("close", null);
                setHostCallback(null);
                InputMethodService cur = sActiveIms.get();
                if (cur == param.thisObject) {
                    sActiveIms = new WeakReference<>(null);
                }
                debug("onDestroy: callback cleared");
            }
        });

        XposedHelpers.findAndHookMethod(
                InputMethodService.class, "onStartInput",
                EditorInfo.class, boolean.class,
                new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        InputMethodService ims = (InputMethodService) param.thisObject;
                        sActiveIms = new WeakReference<>(ims);
                        EditorInfo info = (EditorInfo) param.args[0];
                        if (info == null || info.inputType == 0) {
                            debug("onStartInput: null/zero inputType -> close");
                            sendImeInfo("close", null);
                            return;
                        }
                        String pkg = info.packageName;
                        if (hasRule(pkg, "close_on_start_null") && info.extras == null) {
                            sendImeInfo("close", null);
                            return;
                        }
                        if (hasRule(pkg, "ignore_start_input")) {
                            debug("onStartInput: ignored by vinput.config for " + pkg);
                            return;
                        }
                        debug("onStartInput: pkg=" + pkg + " inputType=" + info.inputType);
                        sendOpenIfValid(info);
                    }
                });

        XposedHelpers.findAndHookMethod(
                InputMethodService.class, "onStartInputView",
                EditorInfo.class, boolean.class,
                new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        InputMethodService ims = (InputMethodService) param.thisObject;
                        sActiveIms = new WeakReference<>(ims);
                        EditorInfo info = (EditorInfo) param.args[0];
                        if (info == null || info.inputType == 0) {
                            return;
                        }
                        debug("onStartInputView: pkg=" + info.packageName + " inputType=" + info.inputType);
                        sendOpenIfValid(info);
                    }
                });

        XposedHelpers.findAndHookMethod(InputMethodService.class, "onFinishInput", new XC_MethodHook() {
            @Override
            protected void afterHookedMethod(MethodHookParam param) {
                debug("onFinishInput -> close");
                sendImeInfo("close", null);
            }
        });

        XposedHelpers.findAndHookMethod(
                InputMethodService.class, "onFinishInputView",
                boolean.class,
                new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        InputMethodService ims = (InputMethodService) param.thisObject;
                        EditorInfo info = ims.getCurrentInputEditorInfo();
                        String pkg = info != null ? info.packageName : null;
                        if (hasRule(pkg, "ignore_finish_input_view")) {
                            debug("onFinishInputView: ignored by vinput.config for " + pkg);
                            return;
                        }
                        debug("onFinishInputView -> close");
                        sendImeInfo("close", null);
                    }
                });
    }

    private static void sendOpenIfValid(EditorInfo info) {
        Bundle extras = info.extras;
        if (isFakeEditor(extras)) {
            debug("fake editor rect -> close");
            sendImeInfo("close", null);
            return;
        }
        sendImeInfo("open", extras);
    }

    private static boolean isFakeEditor(Bundle extras) {
        if (extras == null) {
            return false;
        }
        if (!extras.containsKey(K_X) || !extras.containsKey(K_Y)
                || !extras.containsKey(K_W) || !extras.containsKey(K_H)) {
            return false;
        }
        return extras.getInt(K_W) <= 1 || extras.getInt(K_H) <= 1;
    }

    private static JSONObject createPositionInfo(Bundle extras) {
        if (extras == null) {
            return null;
        }
        if (!extras.containsKey(K_X) || !extras.containsKey(K_Y)
                || !extras.containsKey(K_W) || !extras.containsKey(K_H)
                || !extras.containsKey(K_T)) {
            return null;
        }
        try {
            JSONObject pos = new JSONObject();
            pos.put("onscreen_x", extras.getInt(K_X));
            pos.put("onscreen_y", extras.getInt(K_Y));
            pos.put("width", extras.getInt(K_W));
            pos.put("height", extras.getInt(K_H));
            pos.put("type", extras.getString(K_T));
            return pos;
        } catch (Throwable t) {
            Log.e(TAG, "createPositionInfo failed", t);
            return null;
        }
    }

    private static synchronized void sendImeInfo(String action, Bundle extras) {
        if (action == null || action.equalsIgnoreCase(sLastStatus)) {
            return;
        }
        try {
            JSONObject payload = new JSONObject();
            payload.put("action", action);
            JSONObject pos = createPositionInfo(extras);
            if (pos != null) {
                payload.put("position", pos);
            }
            boolean ok = sendMessageToHost("ime", payload.toString());

            JSONObject wrapper = new JSONObject();
            wrapper.put("uri", "player/ime");
            wrapper.put("need_response", false);
            wrapper.put("params", payload);
            boolean ok2 = sendMessageToHost("rom_to_shell", wrapper.toString());

            if (ok || ok2) {
                sLastStatus = action;
                debug("sent IME action=" + action + " ok=" + ok + "/" + ok2);
            }
        } catch (Throwable t) {
            Log.e(TAG, "sendImeInfo failed", t);
        }
    }

    private static IBinder getNemuInit() {
        try {
            if (sGetService == null) {
                Class<?> sm = Class.forName("android.os.ServiceManager");
                sGetService = sm.getMethod("getService", String.class);
            }
            return (IBinder) sGetService.invoke(null, "nemuinit");
        } catch (Throwable t) {
            Log.e(TAG, "ServiceManager.getService(nemuinit) failed", t);
            return null;
        }
    }

    private static boolean sendMessageToHost(String tag, String msg) {
        IBinder binder = getNemuInit();
        if (binder == null) {
            return false;
        }
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(NEMU_INIT_DESC);
            data.writeString(tag);
            data.writeString(msg);
            binder.transact(TXN_SEND_MSG, data, reply, 0);
            reply.readException();
            return true;
        } catch (Throwable t) {
            Log.e(TAG, "sendMessageToHost(" + tag + ") failed", t);
            return false;
        } finally {
            reply.recycle();
            data.recycle();
        }
    }

    private static void setHostCallback(IBinder cb) {
        IBinder binder = getNemuInit();
        if (binder == null) {
            return;
        }
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(NEMU_INIT_DESC);
            data.writeStrongBinder(cb);
            binder.transact(TXN_SET_CB, data, reply, 0);
            reply.readException();
        } catch (Throwable t) {
            Log.e(TAG, "setInputMethodCallback failed", t);
        } finally {
            reply.recycle();
            data.recycle();
        }
    }

    private static void handleHostCommand(final String cmd) {
        Handler h = sMain;
        if (h == null) {
            Looper main = Looper.getMainLooper();
            if (main == null) {
                return;
            }
            h = new Handler(main);
            sMain = h;
        }
        h.post(new Runnable() {
            @Override
            public void run() {
                InputMethodService ims = sActiveIms.get();
                if (ims == null) {
                    return;
                }
                if ("HIDESELF".equals(cmd) || "TEXT_CONTROL:HIDESELF".equals(cmd)) {
                    ims.requestHideSelf(0);
                    return;
                }
                InputConnection ic = ims.getCurrentInputConnection();
                if (ic == null) {
                    return;
                }
                if (cmd.startsWith("TEXT_CONTROL:")) {
                    String ctrl = cmd.substring("TEXT_CONTROL:".length());
                    if ("BACKSPACE".equals(ctrl) || "DELETE".equals(ctrl)) {
                        sendKeyDownUp(ic, KeyEvent.KEYCODE_DEL);
                    } else if ("ENTER".equals(ctrl)) {
                        handleEnter(ic, ims.getCurrentInputEditorInfo());
                    } else if ("UP".equals(ctrl)) {
                        sendKeyDownUp(ic, KeyEvent.KEYCODE_DPAD_UP);
                    } else if ("DOWN".equals(ctrl)) {
                        sendKeyDownUp(ic, KeyEvent.KEYCODE_DPAD_DOWN);
                    } else if ("LEFT".equals(ctrl)) {
                        sendKeyDownUp(ic, KeyEvent.KEYCODE_DPAD_LEFT);
                    } else if ("RIGHT".equals(ctrl)) {
                        sendKeyDownUp(ic, KeyEvent.KEYCODE_DPAD_RIGHT);
                    } else if ("COPY".equals(ctrl)) {
                        ic.performContextMenuAction(android.R.id.copy);
                    } else if ("CUT".equals(ctrl)) {
                        ic.performContextMenuAction(android.R.id.cut);
                    } else if ("SELECTALL".equals(ctrl)) {
                        ic.performContextMenuAction(android.R.id.selectAll);
                    }
                } else if (cmd.startsWith("PREEDIT:")) {
                    ic.setComposingText(cmd.substring("PREEDIT:".length()), 1);
                } else if (cmd.startsWith("TEXT_INJECTION:")) {
                    ic.commitText(cmd.substring("TEXT_INJECTION:".length()), 1);
                } else if (cmd.startsWith("TEXT:")) {
                    ic.commitText(cmd.substring("TEXT:".length()), 1);
                }
            }
        });
    }

    private static void sendKeyDownUp(InputConnection ic, int keyCode) {
        ic.sendKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, keyCode));
        ic.sendKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, keyCode));
    }

    private static void handleEnter(InputConnection ic, EditorInfo info) {
        if (info == null || (info.imeOptions & EditorInfo.IME_FLAG_NO_ENTER_ACTION) != 0) {
            sendKeyDownUp(ic, KeyEvent.KEYCODE_ENTER);
            return;
        }
        int action = info.imeOptions & EditorInfo.IME_MASK_ACTION;
        if (action == EditorInfo.IME_ACTION_GO
                || action == EditorInfo.IME_ACTION_SEARCH
                || action == EditorInfo.IME_ACTION_SEND
                || action == EditorInfo.IME_ACTION_NEXT
                || action == EditorInfo.IME_ACTION_DONE
                || action == EditorInfo.IME_ACTION_PREVIOUS) {
            ic.performEditorAction(action);
        } else {
            sendKeyDownUp(ic, KeyEvent.KEYCODE_ENTER);
        }
    }

    private static synchronized List<ConfigRule> getRules() {
        if (sRules != null) {
            return sRules;
        }
        List<ConfigRule> list = new ArrayList<>();
        String[] paths = {
                "/data/system/etc/mumu-configs/vinput.config",
                "/system/etc/mumu-configs/vinput.config"
        };
        for (String path : paths) {
            File f = new File(path);
            if (!f.exists() || !f.canRead()) {
                continue;
            }
            try (BufferedReader br = new BufferedReader(new FileReader(f))) {
                String line;
                while ((line = br.readLine()) != null) {
                    int hash = line.indexOf('#');
                    if (hash >= 0) {
                        line = line.substring(0, hash);
                    }
                    line = line.trim();
                    if (line.isEmpty()) {
                        continue;
                    }
                    String[] parts = line.split("\\s+");
                    if (parts.length >= 2) {
                        list.add(new ConfigRule(Pattern.compile(parts[0]), parts[1]));
                    }
                }
            } catch (Throwable t) {
                Log.w(TAG, "failed reading " + path, t);
            }
        }
        sRules = list;
        return list;
    }

    private static boolean hasRule(String pkg, String flag) {
        if (pkg == null || pkg.isEmpty()) {
            return false;
        }
        for (ConfigRule r : getRules()) {
            if (flag.equals(r.flag) && r.pattern.matcher(pkg).matches()) {
                return true;
            }
        }
        return false;
    }

    private static void debug(String msg) {
        try {
            if (sGetProp == null) {
                Class<?> sp = Class.forName("android.os.SystemProperties");
                sGetProp = sp.getMethod("get", String.class, String.class);
            }
            String val = (String) sGetProp.invoke(null, "persist.input.log_ime", "0");
            if ("1".equals(val) || "true".equalsIgnoreCase(val)) {
                Log.d(TAG, msg);
            }
        } catch (Throwable ignored) {
        }
    }
}
