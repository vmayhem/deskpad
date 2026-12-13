#!/usr/bin/env python3
"""
DeskPad — turn an old iPhone into a button pad + status display for your Mac.

Run on the Mac:   python3 deskpad.py
Then open the printed URL in Safari on the iPhone (same Wi-Fi).
No installs needed (standard library only). macOS only.

Edit BUTTONS below to add your own actions.
"""

import http.server
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import urlparse, parse_qs

PORT = 8765
BOOT_ID = str(time.time())
TOKEN_FILE = os.path.expanduser("~/.deskpad_token")


# ---------------------------------------------------------------- helpers

def sh(cmd):
    """Run a shell command, return stdout (stripped). Never raises."""
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10)
        return r.stdout.strip()
    except Exception:
        return ""


def osa(script):
    return sh("osascript -e " + json.dumps(script))


def keystroke(key, *mods):
    """Send a keystroke via System Events (needs Accessibility permission)."""
    using = ""
    if mods:
        using = " using {" + ", ".join(f"{m} down" for m in mods) + "}"
    return osa(f'tell application "System Events" to keystroke "{key}"{using}')


def keycode(code, *mods):
    using = ""
    if mods:
        using = " using {" + ", ".join(f"{m} down" for m in mods) + "}"
    return osa(f'tell application "System Events" to key code {code}{using}')


# ---------------------------------------------------------------- state

_saved_mic = {"level": 75}


def mic_level():
    v = osa("input volume of (get volume settings)")
    return int(v) if v.isdigit() else None


def toggle_mic():
    lvl = mic_level()
    if lvl and lvl > 0:
        _saved_mic["level"] = lvl
        osa("set volume input volume 0")
    else:
        osa(f"set volume input volume {_saved_mic['level']}")


def change_volume(delta):
    v = osa("output volume of (get volume settings)")
    cur = int(v) if v.isdigit() else 50
    osa(f"set volume output volume {max(0, min(100, cur + delta))}")


def toggle_mute():
    muted = osa("output muted of (get volume settings)") == "true"
    osa(f"set volume output muted {'false' if muted else 'true'}")


def media(cmd):
    """Control whichever of Spotify / Music is running."""
    for app in ("Spotify", "Music"):
        running = osa(f'application "{app}" is running') == "true"
        if running:
            osa(f'tell application "{app}" to {cmd}')
            return


def toggle_dark_mode():
    osa('tell application "System Events" to tell appearance preferences '
        'to set dark mode to not dark mode')


# ---------------------------------------------------------------- buttons
# Each button: (id, label, emoji, group, action). Edit freely.
# Groups become sections on the phone screen.

BUTTONS = [
    # Calls
    ("mic",        "Mic",          "🎙️", "Calls",  toggle_mic),
    ("zoom_mute",  "Zoom mute",    "🔇", "Calls",  lambda: (osa('tell application "zoom.us" to activate'),
                                                          keystroke("a", "command", "shift"))),
    ("meet_mute",  "Meet mute",    "🟢", "Calls",  lambda: keystroke("d", "command")),
    ("cam_meet",   "Meet camera",  "📷", "Calls",  lambda: keystroke("e", "command")),

    # Audio
    ("prev",       "Prev",         "⏮️", "Audio",  lambda: media("previous track")),
    ("play",       "Play/Pause",   "⏯️", "Audio",  lambda: media("playpause")),
    ("next",       "Next",         "⏭️", "Audio",  lambda: media("next track")),
    ("vol_down",   "Vol −",        "🔉", "Audio",  lambda: change_volume(-10)),
    ("mute",       "Mute",         "🔈", "Audio",  toggle_mute),
    ("vol_up",     "Vol +",        "🔊", "Audio",  lambda: change_volume(+10)),

    # Apps
    ("slack",      "Slack",        "💬", "Apps",   lambda: sh("open -a Slack")),
    ("chrome",     "Chrome",       "🌐", "Apps",   lambda: sh("open -a 'Google Chrome'")),
    ("claude",     "Claude",       "✳️", "Apps",   lambda: sh("open -a Claude")),
    ("terminal",   "Terminal",     "⌨️", "Apps",   lambda: sh("open -a Terminal")),
    ("calendar",   "Calendar",     "📅", "Apps",   lambda: sh("open -a Calendar")),
    ("spotify",    "Spotify",      "🎵", "Apps",   lambda: sh("open -a Spotify")),

    # System
    ("mission",    "Mission Ctrl", "🪟", "System", lambda: sh("open -a 'Mission Control'")),
    ("left",       "Space ←",      "◀️", "System", lambda: keycode(123, "control")),
    ("right",      "Space →",      "▶️", "System", lambda: keycode(124, "control")),
    ("shot",       "Screenshot",   "📸", "System", lambda: sh("screencapture -x ~/Desktop/DeskPad-$(date +%H%M%S).png")),
    ("dark",       "Dark mode",    "🌗", "System", toggle_dark_mode),
    ("lock",       "Lock",         "🔒", "System", lambda: keystroke("q", "control", "command")),
]

ACTIONS = {b[0]: b[4] for b in BUTTONS}


# ---------------------------------------------------------------- status

def battery():
    out = sh("pmset -g batt")
    pct, charging = None, False
    for part in out.replace(";", "\n").splitlines():
        part = part.strip()
        if part.endswith("%") or "%" in part:
            digits = "".join(c for c in part.split("%")[0][-3:] if c.isdigit())
            if digits:
                pct = int(digits)
        if "AC Power" in out or "charging" in part and "discharging" not in part:
            charging = True
    return pct, charging


def status():
    pct, charging = battery()
    try:
        load = os.getloadavg()[0]
        cpu = min(100, round(load / (os.cpu_count() or 1) * 100))
    except OSError:
        cpu = None
    vol = osa("output volume of (get volume settings)")
    return {
        "battery": pct,
        "charging": charging,
        "cpu": cpu,
        "mic_on": (mic_level() or 0) > 0,
        "volume": int(vol) if vol.isdigit() else None,
        "muted": osa("output muted of (get volume settings)") == "true",
        "front_app": osa('tell application "System Events" to get name of first '
                         'application process whose frontmost is true'),
        "host": socket.gethostname().split(".")[0],
        "boot": BOOT_ID,
    }


# ---------------------------------------------------------------- page

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="DeskPad">
<meta name="theme-color" content="#0b0c0f">
<meta name="mobile-web-app-capable" content="yes">
<link rel="manifest" href="/manifest.json?t=__TOKEN__">
<link rel="icon" href="/icon-192.png">
<title>DeskPad</title>
<style>
:root{--bg:#0b0c0f;--card:#17191f;--card2:#1f222a;--fg:#eef0f4;--mut:#8a90a0;--acc:#7cf29a;--warn:#ff6b6b}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent;-webkit-user-select:none;user-select:none}
html,body{margin:0;background:var(--bg);color:var(--fg);font:15px -apple-system,system-ui,sans-serif;height:100%}
body{padding:calc(env(safe-area-inset-top) + 10px) 12px calc(env(safe-area-inset-bottom) + 12px);overflow-y:auto}
h2:first-child{margin-top:4px}
h2{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--mut);margin:16px 6px 8px;font-weight:600}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
button{background:var(--card);color:var(--fg);border:0;border-radius:18px;aspect-ratio:1.15;
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;
  font:500 13px -apple-system,system-ui,sans-serif;min-height:88px;transition:transform .08s,background .15s}
button .e{font-size:30px;line-height:1}
button:active{transform:scale(.94);background:var(--card2)}
button.ok{background:#123d22} button.err{background:#3d1414}
button.live{box-shadow:inset 0 0 0 2px var(--acc)}
button.dead{box-shadow:inset 0 0 0 2px var(--warn)}
.foot{color:var(--mut);font-size:11px;text-align:center;margin-top:18px}
.offline #pad{opacity:.35}
</style></head><body>
<div id="pad"></div>
<div class="foot" id="foot"></div>
<script>
const TOKEN = new URLSearchParams(location.search).get("t") || "";
const BUTTONS = __BUTTONS__;
const pad = document.getElementById("pad");
let group = null, grid = null;
for (const b of BUTTONS) {
  if (b.group !== group) {
    group = b.group;
    const h = document.createElement("h2"); h.textContent = group; pad.appendChild(h);
    grid = document.createElement("div"); grid.className = "grid"; pad.appendChild(grid);
  }
  const el = document.createElement("button");
  el.id = "b_" + b.id;
  el.innerHTML = `<span class="e">${b.emoji}</span><span>${b.label}</span>`;
  el.addEventListener("click", () => fire(b.id, el));
  grid.appendChild(el);
}
// Two transports: the Android app (Bluetooth bridge) or plain HTTP (USB / Wi-Fi).
const BRIDGE = window.DeskPad || null;

async function fire(id, el) {
  if (BRIDGE) {
    if (document.body.classList.contains("offline")) { flash(el, "err"); return; }
    BRIDGE.press(id); flash(el, "ok"); return;
  }
  try {
    const r = await fetch(`/action/${id}?t=${TOKEN}`, {method: "POST"});
    flash(el, r.ok ? "ok" : "err");
    setTimeout(poll, 250);
  } catch (e) { flash(el, "err"); }
}
function flash(el, cls) { el.classList.add(cls); setTimeout(() => el.classList.remove(cls), 350); }

// Apply a status update from the Mac; null means the Mac is not connected.
function apply(s) {
  if (!s) { document.body.classList.add("offline"); return; }
  document.body.classList.remove("offline");
  document.getElementById("foot").textContent = s.front_app ? "Front app: " + s.front_app : "";
  const mic = document.getElementById("b_mic");
  if (mic) { mic.classList.toggle("live", s.mic_on); mic.classList.toggle("dead", !s.mic_on); }
}
window.onDeskpadStatus = apply;

async function poll() {
  if (BRIDGE) return;
  try {
    const s = await (await fetch(`/status?t=${TOKEN}`)).json();
    if (window.BOOT && s.boot && s.boot !== window.BOOT) { location.reload(); return; }
    window.BOOT = s.boot;
    apply(s);
  } catch (e) { apply(null); }
}

if (BRIDGE) {
  document.body.classList.add("offline");  // until the first status arrives
} else {
  async function wake() { try { await navigator.wakeLock.request("screen"); } catch (e) {} }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { wake(); poll(); } });
  document.addEventListener("click", function goFull() {
    const el = document.documentElement;
    if (document.fullscreenElement || document.webkitFullscreenElement) return;
    const req = el.requestFullscreen || el.webkitRequestFullscreen;
    if (req) { try { const r = req.call(el); if (r && r.catch) r.catch(function(){}); } catch (e) {} }
  });
  wake(); poll();
  setInterval(poll, 3000);
}
</script></body></html>"""


def render_page():
    meta = [{"id": b[0], "label": b[1], "emoji": b[2], "group": b[3]} for b in BUTTONS]
    return (PAGE.replace("__BUTTONS__", json.dumps(meta, ensure_ascii=False))
                .replace("__TOKEN__", TOKEN))


# ---------------------------------------------------------------- app icon + manifest

def make_icon(size):
    """Dark rounded square with a green dot, as a PNG (no libraries needed)."""
    import struct, zlib
    bg, fg = (11, 12, 15), (124, 242, 154)
    r_dot = size * 0.22
    c = (size - 1) / 2
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            px = fg if (x - c) ** 2 + (y - c) ** 2 <= r_dot ** 2 else bg
            row += bytes(px) + b"\xff"
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


ICONS = {}


def icon(size):
    if size not in ICONS:
        ICONS[size] = make_icon(size)
    return ICONS[size]


def manifest():
    return json.dumps({
        "name": "DeskPad",
        "short_name": "DeskPad",
        "start_url": f"/?t={TOKEN}",
        "scope": "/",
        "display": "fullscreen",
        "orientation": "portrait",
        "background_color": "#0b0c0f",
        "theme_color": "#0b0c0f",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    })


# ---------------------------------------------------------------- server

def load_token():
    if os.path.exists(TOKEN_FILE):
        t = open(TOKEN_FILE).read().strip()
        if t:
            return t
    t = secrets.token_urlsafe(8)
    with open(TOKEN_FILE, "w") as f:
        f.write(t)
    os.chmod(TOKEN_FILE, 0o600)
    return t


TOKEN = load_token()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet

    def _authed(self):
        q = parse_qs(urlparse(self.path).query)
        return secrets.compare_digest(q.get("t", [""])[0], TOKEN)

    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/icon-192.png", "/icon-512.png"):
            return self._send(200, icon(192 if "192" in path else 512), "image/png")
        if not self._authed():
            return self._send(403, "Forbidden — open the URL with ?t=… printed in the terminal", "text/plain")
        if path == "/":
            return self._send(200, render_page(), "text/html")
        if path == "/manifest.json":
            return self._send(200, manifest(), "application/manifest+json")
        if path == "/status":
            return self._send(200, json.dumps(status()))
        self._send(404, "{}")

    def do_POST(self):
        path = urlparse(self.path).path
        if not self._authed():
            return self._send(403, "{}")
        if path.startswith("/action/"):
            name = path.split("/action/", 1)[1]
            if name not in ACTIONS:
                return self._send(404, '{"error":"unknown action"}')
            ok = run_action(name)
            return self._send(200 if ok else 500, '{"ok":%s}' % ("true" if ok else "false"))
        self._send(404, "{}")


# ---------------------------------------------------------------- Bluetooth (Android app)
# The phone app advertises a BLE service; the Mac connects, sends it the page,
# pushes status every few seconds and receives button presses. Works with the VPN on.

BLE_SERVICE = "6e1a0001-7b5c-4c1e-9d2a-1f3b5d7c9a01"
BLE_COMMAND = "6e1a0002-7b5c-4c1e-9d2a-1f3b5d7c9a01"  # phone -> Mac (notify): button id
BLE_INBOX = "6e1a0003-7b5c-4c1e-9d2a-1f3b5d7c9a01"    # Mac -> phone (write): JSON lines
BLE_CHUNK = 180


def run_action(name):
    fn = ACTIONS.get(name)
    if not fn:
        print(f"  ? unknown button: {name}")
        return False
    try:
        fn()
        print(f"{time.strftime('%H:%M:%S')}  ▶ {name}")
        return True
    except Exception as e:
        print(f"  ! {name} failed: {e}")
        return False


async def ble_main():
    import asyncio
    import base64
    import zlib
    from bleak import BleakScanner, BleakClient

    async def send(client, obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        for i in range(0, len(data), BLE_CHUNK):
            await client.write_gatt_char(BLE_INBOX, data[i:i + BLE_CHUNK], response=True)

    def is_pad(device, adv):
        return BLE_SERVICE in [u.lower() for u in (adv.service_uuids or [])]

    loop = asyncio.get_running_loop()
    said_looking = False
    while True:
        if not said_looking:
            print("  Bluetooth: looking for the phone…")
            said_looking = True
        try:
            device = await BleakScanner.find_device_by_filter(is_pad, timeout=10)
        except Exception as e:
            if said_looking != "error":
                print(f"  Bluetooth: can't scan ({e.__class__.__name__}: {e}). Is Bluetooth on and "
                      "allowed for Terminal? Retrying quietly…")
                said_looking = "error"
            await asyncio.sleep(10)
            continue
        if not device:
            continue
        disconnected = asyncio.Event()
        try:
            async with BleakClient(device, disconnected_callback=lambda c: loop.call_soon_threadsafe(disconnected.set)) as client:
                print(f"  Bluetooth: connected to {device.name or 'phone'} ✔")
                said_looking = False

                def on_press(_char, data):
                    name = bytes(data).decode("utf-8", "ignore").strip()
                    if name:
                        loop.run_in_executor(None, run_action, name)

                await client.start_notify(BLE_COMMAND, on_press)
                page = base64.b64encode(zlib.compress(render_page().encode("utf-8"), 9)).decode()
                await send(client, {"type": "page", "z": page})
                while not disconnected.is_set():
                    st = await loop.run_in_executor(None, status)
                    await send(client, {"type": "status", "status": st})
                    try:
                        await asyncio.wait_for(disconnected.wait(), timeout=3)
                    except asyncio.TimeoutError:
                        pass
        except Exception as e:
            print(f"  Bluetooth: connection dropped ({e.__class__.__name__}). Retrying…")
        print("  Bluetooth: phone disconnected.")
        await asyncio.sleep(2)


def lan_ip():
    # Prefer the Wi-Fi address (a VPN can otherwise hijack the guess)
    for iface in ("en0", "en1"):
        ip = sh(f"ipconfig getifaddr {iface}")
        if ip:
            return ip
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


import shutil
ADB = shutil.which("adb") or next((p for p in ("/opt/homebrew/bin/adb", "/usr/local/bin/adb")
                                    if os.path.exists(p)), None)


def watch_and_restart():
    """Restart the server when this file changes (the page then reloads itself)."""
    import threading
    path = os.path.abspath(__file__)

    repo = os.path.dirname(path)
    has_git = os.path.isdir(os.path.join(repo, ".git"))
    PULL_EVERY = 10  # seconds

    def loop():
        last = os.path.getmtime(path)
        last_pull = 0
        last_adb = 0
        while True:
            time.sleep(1)
            if ADB and time.time() - last_adb > 5:
                last_adb = time.time()
                subprocess.run([ADB, "reverse", f"tcp:{PORT}", f"tcp:{PORT}"],
                               capture_output=True, timeout=10)
            if has_git and time.time() - last_pull > PULL_EVERY:
                last_pull = time.time()
                r = subprocess.run(["git", "-C", repo, "pull", "--ff-only", "--quiet"],
                                   capture_output=True, text=True, timeout=30)
                if r.returncode != 0 and r.stderr.strip():
                    print("  ! git pull: " + r.stderr.strip().splitlines()[-1])
            try:
                m = os.path.getmtime(path)
            except OSError:
                continue
            if m == last:
                continue
            time.sleep(0.5)  # let the write finish
            last = os.path.getmtime(path)
            try:
                compile(open(path, encoding="utf-8").read(), path, "exec")
            except SyntaxError as e:
                print(f"  ! deskpad.py has an error, keeping the old version running: {e}")
                continue
            print("\n  ↻ deskpad.py changed, restarting…\n")
            os.execv(sys.executable, [sys.executable, path] + sys.argv[1:])

    threading.Thread(target=loop, daemon=True).start()


def ensure_bluetooth_env():
    """Use a private virtualenv (./.venv) with bleak, creating it on first run.
    Homebrew's Python refuses global pip installs, so this keeps everything self-contained."""
    if sys.platform != "darwin":
        return
    try:
        import bleak  # noqa: F401
        return
    except ImportError:
        pass
    here = os.path.dirname(os.path.abspath(__file__))
    venv = os.path.join(here, ".venv")
    py = os.path.join(venv, "bin", "python3")
    if os.path.abspath(sys.executable) == os.path.abspath(py):
        return  # already in the venv and bleak still missing: give up quietly
    if not os.path.exists(py):
        print("  First run: setting up Bluetooth support (about a minute)…")
        r = subprocess.run([sys.executable, "-m", "venv", venv])
        if r.returncode != 0:
            print("  ! Couldn't create the virtual environment; Bluetooth stays off.")
            return
    r = subprocess.run([py, "-c", "import bleak"], capture_output=True)
    if r.returncode != 0:
        r = subprocess.run([py, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "bleak"])
        if r.returncode != 0:
            print("  ! Couldn't install bleak; Bluetooth stays off.")
            return
    os.execv(py, [py, os.path.abspath(__file__)] + sys.argv[1:])


def main():
    ensure_bluetooth_env()
    if sys.platform != "darwin":
        print("Note: actions are written for macOS; the page and server will still run.")
    print("\n  DeskPad running.\n")
    print("  Phone app over Bluetooth:  connects by itself (works with the VPN on)")
    print(f"  Phone over USB (Samsung):  http://localhost:{PORT}/?t={TOKEN}")
    print(f"  Same Wi-Fi, no VPN:        http://{lan_ip()}:{PORT}/?t={TOKEN}")
    if ADB:
        print("\n  USB link (adb reverse) is kept alive automatically, also after re-plugging.")
    else:
        print("\n  adb not found: install with  brew install android-platform-tools")
    print("  Ctrl+C to stop.\n")
    watch_and_restart()
    if os.path.isdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".git")):
        print("  Auto-update is on: pulls from GitHub every 10 s; the phone refreshes by itself.\n")
    else:
        print("  Auto-reload is on: save a new deskpad.py and the phone updates by itself.\n")
    import threading
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        try:
            import bleak  # noqa: F401
        except ImportError:
            print("  Bluetooth: off (bleak not available).\n")
            while True:
                time.sleep(3600)
        import asyncio
        asyncio.run(ble_main())
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
