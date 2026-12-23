package lt.vaidotas.deskpad;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattServer;
import android.bluetooth.BluetoothGattServerCallback;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.le.AdvertiseCallback;
import android.bluetooth.le.AdvertiseData;
import android.bluetooth.le.AdvertiseSettings;
import android.bluetooth.le.BluetoothLeAdvertiser;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Base64;
import android.view.HapticFeedbackConstants;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebSettings;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.zip.Inflater;

/**
 * DeskPad phone app.
 *
 * The phone advertises a Bluetooth LE service and waits. The Mac (deskpad.py) connects,
 * sends the button page, pushes status every few seconds, and receives button presses.
 * No network involved, so it works while the Mac is on the work VPN.
 */
public class MainActivity extends Activity {

    static final UUID SERVICE = UUID.fromString("6e1a0001-7b5c-4c1e-9d2a-1f3b5d7c9a01");
    static final UUID COMMAND = UUID.fromString("6e1a0002-7b5c-4c1e-9d2a-1f3b5d7c9a01"); // phone -> Mac
    static final UUID INBOX = UUID.fromString("6e1a0003-7b5c-4c1e-9d2a-1f3b5d7c9a01");   // Mac -> phone
    static final UUID CCCD = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");
    static final String UTF8 = "UTF-8";

    private final Handler main = new Handler(Looper.getMainLooper());
    private WebView web;
    private SharedPreferences prefs;

    private BluetoothManager manager;
    private BluetoothAdapter adapter;
    private BluetoothGattServer server;
    private BluetoothLeAdvertiser advertiser;
    private BluetoothGattCharacteristic commandChar;
    private boolean advertising = false;

    private final Set<BluetoothDevice> subscribed = new HashSet<>();
    private final ByteArrayOutputStream inbox = new ByteArrayOutputStream();
    private final Map<String, ByteArrayOutputStream> prepared = new HashMap<>();
    private boolean pageShown = false;

    // ------------------------------------------------------------------ lifecycle

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                | WindowManager.LayoutParams.FLAG_DISMISS_KEYGUARD
                | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);

        prefs = getSharedPreferences("deskpad", Context.MODE_PRIVATE);

        web = new WebView(this);
        web.setBackgroundColor(0xff0b0c0f);
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        web.addJavascriptInterface(new Bridge(), "DeskPad");
        // Serve bundled fonts (assets/fonts) for https://deskpad.local/fonts/... — works offline.
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, String url) {
                String[][] dirs = {{"fonts", "woff2", "font/woff2"}, {"sounds", "mp3", "audio/mpeg"}};
                for (String[] d : dirs) {
                    String prefix = "https://deskpad.local/" + d[0] + "/";
                    if (url != null && url.startsWith(prefix)) {
                        String name = url.substring(prefix.length());
                        if (name.matches("[A-Za-z0-9._-]+\\." + d[1])) {
                            try {
                                return new WebResourceResponse(d[2], null, getAssets().open(d[0] + "/" + name));
                            } catch (Exception ignored) { }
                        }
                    }
                }
                return super.shouldInterceptRequest(view, url);
            }
        });
        setContentView(web);
        hideSystemUi();

        // Show the last page we got (dimmed until the Mac connects), or a waiting screen.
        String saved = prefs.getString("page", null);
        if (saved != null) showPage(saved); else showMessage("Starting Bluetooth…");

        startBluetooth();
        if (prefs.getBoolean("ear", false) && micAllowed()) startEar();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) hideSystemUi();
    }

    @Override
    protected void onDestroy() {
        main.removeCallbacks(refreshAdvertising);
        stopEar();
        try {
            if (advertiser != null && advertising) advertiser.stopAdvertising(advertiseCallback);
            if (server != null) server.close();
        } catch (Exception ignored) { }
        super.onDestroy();
    }

    private void hideSystemUi() {
        web.setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
    }

    // ------------------------------------------------------------------ screen

    private void showMessage(String msg) {
        pageShown = false;
        String html = "<html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;"
                + "background:#0b0c0f;color:#8a90a0;font:16px sans-serif;text-align:center;padding:24px;"
                + "box-sizing:border-box}b{color:#eef0f4;display:block;font-size:20px;margin-bottom:8px}"
                + "</style></head><body><div><b>DeskPad</b>" + msg + "</div></body></html>";
        web.loadDataWithBaseURL("https://deskpad.local/", html, "text/html", UTF8, null);
    }

    private void showPage(String html) {
        pageShown = true;
        web.loadDataWithBaseURL("https://deskpad.local/", html, "text/html", UTF8, null);
    }

    private void pushStatus(String json) {
        if (!pageShown) return;
        web.evaluateJavascript("window.onDeskpadStatus && onDeskpadStatus(" + json + ")", null);
    }

    private void markOffline() {
        if (pageShown) pushStatus("null");
        else showMessage("Waiting for the Mac…<br><br>Open the laptop with deskpad.py running.");
    }

    // ------------------------------------------------------------------ Bluetooth setup

    private void startBluetooth() {
        manager = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
        adapter = manager == null ? null : manager.getAdapter();
        if (adapter == null) { showMessage("This phone has no Bluetooth."); return; }

        if (!adapter.isEnabled()) {
            if (!pageShown) showMessage("Turning on Bluetooth…");
            try { adapter.enable(); } catch (Exception ignored) { }
            main.postDelayed(new Runnable() { public void run() { startBluetooth(); } }, 2000);
            return;
        }

        advertiser = adapter.getBluetoothLeAdvertiser();
        if (advertiser == null) {
            showMessage("This phone's Bluetooth chip can't act as a peripheral (no LE advertising).<br><br>"
                    + "Tell Claude: we'll flip the roles so the Mac advertises instead.");
            return;
        }

        server = manager.openGattServer(this, gattCallback);
        if (server == null) {
            showMessage("Couldn't open the Bluetooth server. Try turning Bluetooth off and on.");
            return;
        }

        BluetoothGattService service = new BluetoothGattService(SERVICE, BluetoothGattService.SERVICE_TYPE_PRIMARY);
        commandChar = new BluetoothGattCharacteristic(COMMAND,
                BluetoothGattCharacteristic.PROPERTY_NOTIFY | BluetoothGattCharacteristic.PROPERTY_READ,
                BluetoothGattCharacteristic.PERMISSION_READ);
        commandChar.addDescriptor(new BluetoothGattDescriptor(CCCD,
                BluetoothGattDescriptor.PERMISSION_READ | BluetoothGattDescriptor.PERMISSION_WRITE));
        BluetoothGattCharacteristic inboxChar = new BluetoothGattCharacteristic(INBOX,
                BluetoothGattCharacteristic.PROPERTY_WRITE,
                BluetoothGattCharacteristic.PERMISSION_WRITE);
        service.addCharacteristic(commandChar);
        service.addCharacteristic(inboxChar);
        server.addService(service); // advertising starts in onServiceAdded
        main.postDelayed(refreshAdvertising, 60000);
    }

    /** While no Mac is connected, renew the advertisement every minute in case Android dropped it. */
    private final Runnable refreshAdvertising = new Runnable() {
        public void run() {
            if (subscribedCount() == 0 && adapter != null && adapter.isEnabled()) startAdvertising();
            main.postDelayed(this, 60000);
        }
    };

    private void startAdvertising() {
        if (advertiser == null) return;
        try { if (advertising) advertiser.stopAdvertising(advertiseCallback); } catch (Exception ignored) { }
        AdvertiseSettings settings = new AdvertiseSettings.Builder()
                .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_LATENCY)
                .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_MEDIUM)
                .setConnectable(true)
                .setTimeout(0)
                .build();
        AdvertiseData data = new AdvertiseData.Builder()
                .setIncludeDeviceName(false)
                .addServiceUuid(new ParcelUuid(SERVICE))
                .build();
        AdvertiseData scanResponse = new AdvertiseData.Builder()
                .setIncludeDeviceName(true)
                .build();
        try {
            advertiser.startAdvertising(settings, data, scanResponse, advertiseCallback);
        } catch (Exception e) {
            // Name may not fit in the scan response; retry without it.
            advertiser.startAdvertising(settings, data, advertiseCallback);
        }
    }

    private final AdvertiseCallback advertiseCallback = new AdvertiseCallback() {
        @Override
        public void onStartSuccess(AdvertiseSettings settingsInEffect) {
            advertising = true;
            main.post(new Runnable() { public void run() { if (subscribedCount() == 0) markOffline(); } });
        }

        @Override
        public void onStartFailure(final int errorCode) {
            advertising = false;
            if (errorCode == ADVERTISE_FAILED_ALREADY_STARTED) { advertising = true; return; }
            main.post(new Runnable() {
                public void run() {
                    if (errorCode == ADVERTISE_FAILED_FEATURE_UNSUPPORTED) {
                        showMessage("This phone's Bluetooth chip can't act as a peripheral.<br><br>"
                                + "Tell Claude: we'll flip the roles so the Mac advertises instead.");
                    } else {
                        showMessage("Bluetooth advertising failed (code " + errorCode + "). Retrying…");
                        main.postDelayed(new Runnable() { public void run() { startAdvertising(); } }, 3000);
                    }
                }
            });
        }
    };

    private int subscribedCount() {
        synchronized (subscribed) { return subscribed.size(); }
    }

    // ------------------------------------------------------------------ GATT server

    private final BluetoothGattServerCallback gattCallback = new BluetoothGattServerCallback() {

        @Override
        public void onServiceAdded(int status, BluetoothGattService service) {
            main.post(new Runnable() { public void run() { startAdvertising(); } });
        }

        @Override
        public void onConnectionStateChange(BluetoothDevice device, int status, int newState) {
            if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                synchronized (subscribed) { subscribed.remove(device); }
                synchronized (inbox) { inbox.reset(); prepared.remove(device.getAddress()); }
                main.post(new Runnable() {
                    public void run() {
                        if (subscribedCount() == 0) markOffline();
                        startAdvertising(); // be findable again for the next time the laptop opens
                    }
                });
            }
        }

        @Override
        public void onCharacteristicReadRequest(BluetoothDevice device, int requestId, int offset,
                                                BluetoothGattCharacteristic characteristic) {
            server.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, offset, new byte[0]);
        }

        @Override
        public void onDescriptorReadRequest(BluetoothDevice device, int requestId, int offset,
                                            BluetoothGattDescriptor descriptor) {
            boolean on;
            synchronized (subscribed) { on = subscribed.contains(device); }
            server.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, offset,
                    on ? BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                       : BluetoothGattDescriptor.DISABLE_NOTIFICATION_VALUE);
        }

        @Override
        public void onDescriptorWriteRequest(BluetoothDevice device, int requestId,
                                             BluetoothGattDescriptor descriptor, boolean preparedWrite,
                                             boolean responseNeeded, int offset, byte[] value) {
            if (CCCD.equals(descriptor.getUuid())) {
                boolean enable = value != null && value.length > 0 && value[0] != 0;
                synchronized (subscribed) {
                    if (enable) subscribed.add(device); else subscribed.remove(device);
                }
            }
            if (responseNeeded) server.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, offset, value);
        }

        @Override
        public void onCharacteristicWriteRequest(BluetoothDevice device, int requestId,
                                                 BluetoothGattCharacteristic characteristic,
                                                 boolean preparedWrite, boolean responseNeeded,
                                                 int offset, byte[] value) {
            if (INBOX.equals(characteristic.getUuid()) && value != null) {
                synchronized (inbox) {
                    if (preparedWrite) {
                        ByteArrayOutputStream p = prepared.get(device.getAddress());
                        if (p == null) { p = new ByteArrayOutputStream(); prepared.put(device.getAddress(), p); }
                        p.write(value, 0, value.length);
                    } else {
                        inbox.write(value, 0, value.length);
                    }
                }
                if (!preparedWrite) drainInbox();
            }
            if (responseNeeded) server.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, offset, value);
        }

        @Override
        public void onExecuteWrite(BluetoothDevice device, int requestId, boolean execute) {
            synchronized (inbox) {
                ByteArrayOutputStream p = prepared.remove(device.getAddress());
                if (execute && p != null) {
                    byte[] b = p.toByteArray();
                    inbox.write(b, 0, b.length);
                }
            }
            server.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, 0, null);
            drainInbox();
        }
    };

    /** Split the incoming byte stream into newline-terminated JSON messages. */
    private void drainInbox() {
        List<String> lines = new ArrayList<>();
        synchronized (inbox) {
            byte[] all = inbox.toByteArray();
            int start = 0;
            for (int i = 0; i < all.length; i++) {
                if (all[i] == '\n') {
                    try { lines.add(new String(all, start, i - start, UTF8)); } catch (Exception ignored) { }
                    start = i + 1;
                }
            }
            inbox.reset();
            inbox.write(all, start, all.length - start);
        }
        for (String line : lines) handleMessage(line);
    }

    private void handleMessage(String line) {
        try {
            JSONObject msg = new JSONObject(line);
            String type = msg.optString("type");
            if ("page".equals(type)) {
                final String html = inflate(Base64.decode(msg.getString("z"), Base64.DEFAULT));
                prefs.edit().putString("page", html).apply();
                main.post(new Runnable() { public void run() { showPage(html); } });
            } else if ("status".equals(type)) {
                final String status = msg.getJSONObject("status").toString();
                main.post(new Runnable() { public void run() { pushStatus(status); } });
            }
        } catch (Exception ignored) { }
    }

    private static String inflate(byte[] data) throws Exception {
        Inflater inflater = new Inflater();
        inflater.setInput(data);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        while (!inflater.finished()) {
            int n = inflater.inflate(buf);
            if (n == 0 && (inflater.needsInput() || inflater.needsDictionary())) break;
            out.write(buf, 0, n);
        }
        inflater.end();
        return out.toString(UTF8);
    }

    // ------------------------------------------------------------------ button presses

    private void sendPress(String id) {
        if (server == null || commandChar == null) return;
        List<BluetoothDevice> targets;
        synchronized (subscribed) { targets = new ArrayList<>(subscribed); }
        try {
            commandChar.setValue(id.getBytes(UTF8));
        } catch (Exception e) { return; }
        for (BluetoothDevice d : targets) {
            try { server.notifyCharacteristicChanged(d, commandChar, false); } catch (Exception ignored) { }
        }
    }

    // ------------------------------------------------------------------ automatic "Į sveikatą!"

    private SneezeEar ear;

    private boolean micAllowed() {
        return Build.VERSION.SDK_INT < 23
                || checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    private void setEar(boolean on) {
        prefs.edit().putBoolean("ear", on).apply();
        if (!on) stopEar();
        else if (micAllowed()) startEar();
        else if (Build.VERSION.SDK_INT >= 23) requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, 7);
        showEar();
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] names, int[] results) {
        if (code != 7) return;
        boolean ok = results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED;
        prefs.edit().putBoolean("ear", ok).apply();
        if (ok) startEar();
        showEar();
    }

    private void startEar() {
        if (ear != null) return;
        ear = new SneezeEar(getAssets(), new SneezeEar.Callback() {
            public void onSneeze() {
                main.post(new Runnable() { public void run() {
                    if (ear != null) web.evaluateJavascript("window.onSneeze && onSneeze()", null);
                } });
            }
            public void onError(final String why) {
                main.post(new Runnable() { public void run() {
                    ear = null;
                    Toast.makeText(MainActivity.this, "Sneeze listening stopped: " + why, Toast.LENGTH_LONG).show();
                    showEar();
                } });
            }
        });
        ear.start();
    }

    private void stopEar() {
        if (ear != null) ear.stopListening();
        ear = null;
    }

    private void showEar() {
        web.evaluateJavascript("window.showEar && showEar(" + (ear != null) + ")", null);
    }

    // ------------------------------------------------------------------ songs in YouTube Music

    private static final String YTM = "com.google.android.apps.youtube.music";
    private int playSeq = 0;               // cancels pending checks when something newer happens
    private boolean stayInMusicApp = false; // set if music stops in the background (no Premium)

    private AudioManager audio() { return (AudioManager) getSystemService(Context.AUDIO_SERVICE); }

    private void mediaKey(int code) {
        audio().dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, code));
        audio().dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, code));
    }

    private int checkSeq = 0;              // cancels only the "still playing?" check (e.g. on pause)

    private boolean canFollow() {
        String on = Settings.Secure.getString(getContentResolver(), "enabled_notification_listeners");
        return on != null && on.contains(getPackageName() + "/");
    }

    private MediaController ytm() {
        try {
            MediaSessionManager m = (MediaSessionManager) getSystemService(Context.MEDIA_SESSION_SERVICE);
            for (MediaController c : m.getActiveSessions(new ComponentName(this, MediaListener.class)))
                if (YTM.equals(c.getPackageName())) return c;
        } catch (Exception ignored) { }
        return null;
    }

    private void bringBack(final int seq) {
        Intent back = new Intent(this, MainActivity.class);
        back.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
        startActivity(back);
        final int check = ++checkSeq;
        main.postDelayed(new Runnable() { public void run() { checkStillPlaying(seq, check, 0); } }, 1500);
    }

    /** Watch the song; when it ends, ask the page for the next one from the Christmas list. */
    private void follow(final int seq, final SongWatch watch, final boolean started, final int tries) {
        if (seq != playSeq) return;
        MediaController c = ytm();
        MediaMetadata m = c == null ? null : c.getMetadata();
        PlaybackState st = c == null ? null : c.getPlaybackState();
        boolean now = started;
        if (m != null && st != null) {
            boolean playing = st.getState() == PlaybackState.STATE_PLAYING;
            long pos = st.getPosition();
            if (playing) pos += (long) ((SystemClock.elapsedRealtime() - st.getLastPositionUpdateTime()) * st.getPlaybackSpeed());
            int r = watch.update(m.getString(MediaMetadata.METADATA_KEY_TITLE), m.getString(MediaMetadata.METADATA_KEY_ARTIST),
                    pos, m.getLong(MediaMetadata.METADATA_KEY_DURATION), playing);
            if (r == SongWatch.LEFT) return; // something else was picked by hand: leave it alone
            if (r == SongWatch.ENDED) {
                checkSeq++;
                c.getTransportControls().pause(); // silence YouTube Music's own next pick
                web.evaluateJavascript("window.xmNext && xmNext()", null);
                return;
            }
            if (r == SongWatch.STARTED) {
                now = true;
                if (!stayInMusicApp) main.postDelayed(new Runnable() {
                    public void run() { if (seq == playSeq) bringBack(seq); }
                }, 1000);
            }
        }
        if (!now && tries > 60) { if (!stayInMusicApp) bringBack(seq); return; }
        final boolean s = now;
        main.postDelayed(new Runnable() {
            public void run() { follow(seq, watch, s, tries + 1); }
        }, now ? 1000 : 500);
    }

    private void playSong(String id, final String title) {
        final int seq = ++playSeq;
        Intent song = new Intent(Intent.ACTION_VIEW, Uri.parse("https://music.youtube.com/watch?v=" + id));
        song.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        song.setPackage(YTM);
        try {
            startActivity(song);
        } catch (Exception e) {
            Toast.makeText(this, "Install the YouTube Music app on this phone first", Toast.LENGTH_LONG).show();
            return;
        }
        if (title != null && canFollow()) {
            main.postDelayed(new Runnable() {
                public void run() { follow(seq, new SongWatch(title), false, 0); }
            }, 1000);
            return;
        }
        if (!stayInMusicApp) main.postDelayed(new Runnable() {
            public void run() { returnWhenPlaying(seq, 0, 0); }
        }, 5000);
    }

    /** Come back to DeskPad after the song has been audible for ~2 s; give up after ~25 s. */
    private void returnWhenPlaying(final int seq, final int heard, final int tries) {
        if (seq != playSeq || tries > 40) return;
        final int h = audio().isMusicActive() ? heard + 1 : 0;
        if (h >= 4) {
            bringBack(seq);
            return;
        }
        main.postDelayed(new Runnable() {
            public void run() { returnWhenPlaying(seq, h, tries + 1); }
        }, 500);
    }

    /** Silent for ~4 s after returning: background play isn't available, so stay in YouTube Music. */
    private void checkStillPlaying(final int seq, final int check, final int silent) {
        if (seq != playSeq || check != checkSeq || audio().isMusicActive()) return;
        if (silent < 8) {
            main.postDelayed(new Runnable() { public void run() { checkStillPlaying(seq, check, silent + 1); } }, 500);
            return;
        }
        stayInMusicApp = true;
        Intent app = getPackageManager().getLaunchIntentForPackage(YTM);
        if (app == null) return;
        startActivity(app);
        main.postDelayed(new Runnable() {
            public void run() { if (seq == playSeq) mediaKey(KeyEvent.KEYCODE_MEDIA_PLAY); }
        }, 1500);
    }

    /** Called from the page's JavaScript as window.DeskPad.press(id). */
    public class Bridge {
        @JavascriptInterface
        public void press(final String id) {
            main.post(new Runnable() {
                public void run() {
                    web.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY,
                            HapticFeedbackConstants.FLAG_IGNORE_GLOBAL_SETTING);
                    sendPress(id);
                }
            });
        }

        @JavascriptInterface
        public void setSneezeEar(final boolean on) {
            main.post(new Runnable() { public void run() { setEar(on); } });
        }

        @JavascriptInterface
        public boolean sneezeEar() { return ear != null; }

        @JavascriptInterface
        public void playMusic(final String id) {
            if (id == null || !id.matches("[A-Za-z0-9_-]{11}")) return;
            main.post(new Runnable() { public void run() { playSong(id, null); } });
        }

        @JavascriptInterface
        public void playMusic(final String id, final String title) {
            if (id == null || !id.matches("[A-Za-z0-9_-]{11}")) return;
            main.post(new Runnable() { public void run() { playSong(id, title); } });
        }

        @JavascriptInterface
        public boolean canFollowSongs() { return canFollow(); }

        @JavascriptInterface
        public void musicPause() {
            main.post(new Runnable() {
                public void run() { checkSeq++; mediaKey(KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE); }
            });
        }

        @JavascriptInterface
        public boolean connected() {
            return subscribedCount() > 0;
        }
    }
}
