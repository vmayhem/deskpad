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


def screenshot():
    """Like ⌘⇧4: drag to select an area (Space to switch to a window, Esc to cancel).
    The capture is saved to the Desktop and copied to the clipboard."""
    path = os.path.expanduser(time.strftime("~/Desktop/DeskPad %Y-%m-%d at %H.%M.%S.png"))
    r = subprocess.run(["screencapture", "-i", "-x", path], capture_output=True, text=True)
    if os.path.exists(path):
        osa('set the clipboard to (read (POSIX file "%s") as «class PNGf»)' % path)
        print(f"  saved {path} (also on the clipboard)")
    elif r.returncode == 0:
        print("  capture cancelled")
    else:
        msg = (r.stderr or "").strip() or "no file was created"
        print(f"  ! capture failed ({msg}). Allow Terminal in System Settings › Privacy & Security › "
              "Screen & System Audio Recording, then restart Terminal.")
        raise RuntimeError("screen recording permission")


def toggle_dark_mode():
    osa('tell application "System Events" to tell appearance preferences '
        'to set dark mode to not dark mode')


# ---------------------------------------------------------------- buttons
# Each button: (id, label, icon, group, action). Edit freely.
# icon = a name from LINE_ICONS below.
# Groups become sections on the phone screen.

BUTTONS = [
    ("love",       "Jurgita",      "heart", "Personal", lambda: send_love()),
    ("fact",       "Fun fact",     "bulb",  "Personal", lambda: send_fact()),
    ("soundboard", "Soundboard",   "music", "Fun",      lambda: None),  # opens on the phone, plays there
    ("xmas",       "Christmas",    "tree",  "Fun",      lambda: None),  # songs play in YouTube Music on the phone
    ("bless_lt",   "Į sveikatą!",  "sneeze", "Fun",     lambda: None),  # spoken by the phone
    ("bless_en",   "Bless you!",   "sneeze", "Fun",     lambda: None),
    ("ear",        "Auto sveikatą", "ear", "Fun",      lambda: None),  # phone listens for sneezes
    ("shot",       "Capture",      "shot", "System", screenshot),
]

# Parked buttons: move a line back into BUTTONS to bring it back.
PARKED = [
    ("vol_up",     "Vol +",        "vup", "Audio",  lambda: change_volume(+10)),
    ("vol_down",   "Vol −",        "vdown", "Audio",  lambda: change_volume(-10)),
    ("prev",       "Prev",         "prev", "Audio",  lambda: media("previous track")),
    ("mic",        "Mic",          "mic", "Calls",  toggle_mic),
    ("zoom_mute",  "Zoom",         "micoff", "Calls",  lambda: (osa('tell application "zoom.us" to activate'),
                                                          keystroke("a", "command", "shift"))),
    ("meet_mute",  "Meet",         "micoff", "Calls",  lambda: keystroke("d", "command")),
    ("cam_meet",   "Camera",       "video", "Calls",  lambda: keystroke("e", "command")),
    ("play",       "Play/Pause",   "play", "Audio",  lambda: media("playpause")),
    ("next",       "Next",         "next", "Audio",  lambda: media("next track")),
    ("mute",       "Mute",         "vmute", "Audio",  toggle_mute),
    ("slack",      "Slack",        "chat", "Apps",   lambda: sh("open -a Slack")),
    ("chrome",     "Chrome",       "globe", "Apps",   lambda: sh("open -a 'Google Chrome'")),
    ("claude",     "Claude",       "spark", "Apps",   lambda: sh("open -a Claude")),
    ("terminal",   "Terminal",     "term", "Apps",   lambda: sh("open -a Terminal")),
    ("calendar",   "Calendar",     "cal", "Apps",   lambda: sh("open -a Calendar")),
    ("spotify",    "Spotify",      "music", "Apps",   lambda: sh("open -a Spotify")),
    ("mission",    "Spaces",       "grid", "System", lambda: sh("open -a 'Mission Control'")),
    ("left",       "Left",         "left", "System", lambda: keycode(123, "control")),
    ("right",      "Right",        "right", "System", lambda: keycode(124, "control")),
    ("dark",       "Theme",        "dark", "System", toggle_dark_mode),
    ("lock",       "Lock",         "lock", "System", lambda: keystroke("q", "control", "command")),
]

ACTIONS = {b[0]: b[4] for b in BUTTONS}
# Buttons that must be pressed and held (~0.8 s) so a stray tap does nothing.
HOLD_BUTTONS = set()
# (widget actions are added further down, after the music section)

# Line icons (24×24, stroke). Add your own SVG paths here.
LINE_ICONS = {
 "ear": "<path d=\"M7 9a5.5 5.5 0 0 1 11 0c0 4.5-4 4.8-4 8.5a3.2 3.2 0 0 1-6.2 1.1\"/><path d=\"M10 9.5a2.5 2.5 0 0 1 5 0c0 2-2 2.2-2 3.8\"/>",
 "sneeze": "<circle cx=\"10\" cy=\"11\" r=\"8\"/><path d=\"M5.8 8.6l2.6 1.2-2.6 1.2M14.2 8.6l-2.6 1.2 2.6 1.2M8.5 15h3M17.5 17.5l3 1M16 19.5l2 2.2M19 14.5h2.5\"/>",
 "tree": "<path d=\"M12 2.5l5 6h-2.5l4 5H15l4.5 5h-15L9 13.5H5.5l4-5H7z\"/><path d=\"M12 18.5V22\"/>",
 "bulb": "<path d=\"M9 18h6M10 21h4M12 3a6 6 0 0 0-3.6 10.8c.7.5 1.1 1.3 1.1 2.2h5c0-.9.4-1.7 1.1-2.2A6 6 0 0 0 12 3z\"/>",
 "heart": "<path d=\"M12 20.5S3 15 3 9.2C3 6.3 5.2 4 8 4c1.7 0 3.1.9 4 2.2C12.9 4.9 14.3 4 16 4c2.8 0 5 2.3 5 5.2C21 15 12 20.5 12 20.5z\"/>",
 "playf": "<path d=\"M7 4.5v15l12-7.5z\" fill=\"currentColor\"/>",
 "pausef": "<rect x=\"6\" y=\"4.5\" width=\"4\" height=\"15\" rx=\"1\" fill=\"currentColor\"/><rect x=\"14\" y=\"4.5\" width=\"4\" height=\"15\" rx=\"1\" fill=\"currentColor\"/>",
 "mic": "<rect x=\"9\" y=\"2\" width=\"6\" height=\"12\" rx=\"3\"/><path d=\"M5 10a7 7 0 0 0 14 0M12 17v5\"/>",
 "micoff": "<rect x=\"9\" y=\"2\" width=\"6\" height=\"12\" rx=\"3\"/><path d=\"M5 10a7 7 0 0 0 14 0M12 17v5M3 3l18 18\"/>",
 "video": "<rect x=\"2\" y=\"6\" width=\"14\" height=\"12\" rx=\"2\"/><path d=\"M16 10l6-3v10l-6-3\"/>",
 "prev": "<path d=\"M19 5L9 12l10 7V5zM5 5v14\"/>",
 "play": "<path d=\"M5 5v14l8-7zM16 5v14M20 5v14\"/>",
 "next": "<path d=\"M5 5l10 7-10 7V5zM19 5v14\"/>",
 "vdown": "<path d=\"M11 5L6 9H3v6h3l5 4z\"/><path d=\"M15.5 9.5a3.5 3.5 0 0 1 0 5\"/>",
 "vmute": "<path d=\"M11 5L6 9H3v6h3l5 4z\"/><path d=\"M16 9l5 6M21 9l-5 6\"/>",
 "vup": "<path d=\"M11 5L6 9H3v6h3l5 4z\"/><path d=\"M15.5 9.5a3.5 3.5 0 0 1 0 5M18.5 6.5a8 8 0 0 1 0 11\"/>",
 "chat": "<path d=\"M21 12a8 8 0 0 1-11.8 7L4 20l1.2-4.6A8 8 0 1 1 21 12z\"/>",
 "globe": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18\"/>",
 "spark": "<path d=\"M12 3v18M3 12h18M5.6 5.6l12.8 12.8M18.4 5.6L5.6 18.4\"/>",
 "term": "<rect x=\"3\" y=\"4\" width=\"18\" height=\"16\" rx=\"2\"/><path d=\"M7 9l3 3-3 3M13 15h4\"/>",
 "cal": "<rect x=\"3\" y=\"5\" width=\"18\" height=\"16\" rx=\"2\"/><path d=\"M3 10h18M8 3v4M16 3v4\"/>",
 "music": "<path d=\"M9 18V5l11-2v13\"/><circle cx=\"6\" cy=\"18\" r=\"3\"/><circle cx=\"17\" cy=\"16\" r=\"3\"/>",
 "grid": "<rect x=\"3\" y=\"3\" width=\"8\" height=\"8\" rx=\"1.5\"/><rect x=\"13\" y=\"3\" width=\"8\" height=\"8\" rx=\"1.5\"/><rect x=\"3\" y=\"13\" width=\"8\" height=\"8\" rx=\"1.5\"/><rect x=\"13\" y=\"13\" width=\"8\" height=\"8\" rx=\"1.5\"/>",
 "left": "<path d=\"M15 6l-6 6 6 6\"/>",
 "right": "<path d=\"M9 6l6 6-6 6\"/>",
 "shot": "<path d=\"M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/>",
 "dark": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"M12 3a9 9 0 0 0 0 18z\" fill=\"currentColor\"/>",
 "lock": "<rect x=\"4\" y=\"11\" width=\"16\" height=\"10\" rx=\"2\"/><path d=\"M8 11V7a4 4 0 0 1 8 0v4\"/>"
}


# ---------------------------------------------------------------- music (YouTube Music in Chrome)
# Reads the YouTube Music tab through Chrome's AppleScript bridge. Needs, once:
#   Chrome › View › Developer › Allow JavaScript from Apple Events
# Controls fall back to the system media keys if the tab can't be scripted.

CHROME_JXA = r"""
function run(argv) {
  var js = argv[0];
  var match = argv[1] || 'music.youtube.com';
  var c = Application('Google Chrome');
  if (!c.running()) return JSON.stringify({error: 'not_running'});
  // One Apple Event for all URLs (fast even with 100+ tabs), then script just the music tab.
  var urls = c.windows.tabs.url();
  for (var i = 0; i < urls.length; i++) {
    for (var j = 0; j < urls[i].length; j++) {
      if (String(urls[i][j]).indexOf(match) >= 0) {
        var t = c.windows[i].tabs[j];
        try { return t.execute({javascript: js}) || ''; }
        catch (e) {
          var m = String(e), title = '';
          try { title = t.title(); } catch (e2) {}
          return JSON.stringify({error: m.indexOf('JavaScript') >= 0 ? 'js_off' : 'error', detail: m, tab_title: title});
        }
      }
    }
  }
  return JSON.stringify({error: 'no_tab'});
}
"""

YTM_HOOK = r"""
  if (navigator.mediaSession && !window.__dpHooked) {
    window.__dpHooked = true; window.__dp = window.__dp || {};
    const orig = navigator.mediaSession.setActionHandler.bind(navigator.mediaSession);
    navigator.mediaSession.setActionHandler = function (action, handler) { window.__dp[action] = handler; return orig(action, handler); };
  }
"""

YTM_READ = r"""(() => {""" + YTM_HOOK + r"""
  const v = document.querySelector('video');
  const m = navigator.mediaSession && navigator.mediaSession.metadata;
  const art = m && m.artwork && m.artwork.length ? m.artwork[m.artwork.length - 1].src : '';
  const secs = t => t.split(':').reduce((a, x) => a * 60 + (+x), 0);
  let pos = null, dur = null, src = 'video';
  // 1) The "0:12 / 3:41" time display (matches what YouTube Music shows; the <video> clock can run
  //    on across tracks). Searched inside shadow roots too.
  const els = [];
  (function walk(r) { for (const e of r.querySelectorAll('*')) { els.push(e); if (e.shadowRoot) walk(e.shadowRoot); } })(document);
  for (const e of els) {
    if (e.children.length > 3) continue;
    const t = (e.textContent || '').trim();
    const mm = /^(\d{1,2}(?::\d{2}){1,2})\s*\/\s*(\d{1,2}(?::\d{2}){1,2})$/.exec(t);
    if (mm) { pos = secs(mm[1]); dur = secs(mm[2]); src = 'time-text'; break; }
  }
  // 2) A progress slider with values in seconds.
  if (dur === null) {
    for (const e of els) {
      if (e.getAttribute && e.getAttribute('role') === 'slider') {
        const max = +e.getAttribute('aria-valuemax'), now = +e.getAttribute('aria-valuenow');
        if (max > 5 && max < 7200 && now >= 0 && now <= max) { pos = now; dur = max; src = 'slider'; break; }
      }
    }
  }
  // 3) The <video> element.
  if (dur === null && v) { pos = v.currentTime || 0; dur = v.duration || 0; }
  return JSON.stringify({title: m ? m.title : '', artist: m ? m.artist : '', album: m ? m.album : '', art: art,
    playing: v ? !v.paused : false, pos: pos || 0, dur: dur || 0, src: src});
})()"""

YTM_ACTION = r"""(() => {
  const act = '%s';
  // Collect every element, including inside shadow roots (YouTube Music changes its markup often).
  // Only look inside the player bar: the home page has carousel arrows with the same names.
  const bar = document.querySelector('ytmusic-player-bar') || document;
  const all = [];
  (function walk(root) { for (const el of root.querySelectorAll('*')) { all.push(el); if (el.shadowRoot) walk(el.shadowRoot); } })(bar);
  const has = (el, name) => el.id === name || (el.classList && el.classList.contains(name));
  const label = el => ((el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('title'))) || '').toLowerCase();
  const pick = (names, labels) => all.find(el => names.some(n => has(el, n))) ||
    all.find(el => /button/i.test(el.tagName) && labels.some(l => label(el).startsWith(l)));
  const v = document.querySelector('video');
  if (act === 'toggle') {
    if (v && (v.currentSrc || v.src)) { if (v.paused) v.play(); else v.pause(); return 'ok:video'; }
    const b = pick(['play-pause-button'], ['play', 'pause']);
    if (b) { b.click(); return 'ok:button'; }
    return 'missing';
  }
  const next = act === 'next';
  const h = (window.__dp || {})[next ? 'nexttrack' : 'previoustrack'];
  if (typeof h === 'function') { h({action: next ? 'nexttrack' : 'previoustrack'}); return 'ok:media-session'; }
  // A visible next/previous button near the bottom of the window (the player controls).
  const words = next ? ['next', 'skip'] : ['previous', 'prev', 'back'];
  const cands = all.filter(el => (/button/i.test(el.tagName) || el.getAttribute && el.getAttribute('role') === 'button') &&
      (has(el, next ? 'next-button' : 'previous-button') || words.some(w => label(el).startsWith(w))))
    .map(el => ({el: el, r: el.getBoundingClientRect()}))
    .filter(c => c.r.width > 0 && c.r.top >= 0 && c.r.bottom <= window.innerHeight && c.r.top > window.innerHeight * 0.6);
  cands.sort((a, b) => b.r.bottom - a.r.bottom);
  if (cands.length) { cands[0].el.click(); return 'ok:button "' + label(cands[0].el) + '"'; }
  if (v && v.duration) {
    if (next) { v.currentTime = Math.max(0, v.duration - 0.3); if (v.paused) v.play(); return 'ok:seek-to-end'; }
    v.currentTime = 0; return 'ok:restart';
  }
  // YouTube Music keyboard shortcuts: J = next, K = previous.
  const key = next ? 'j' : 'k';
  document.dispatchEvent(new KeyboardEvent('keydown', {key: key, code: 'Key' + key.toUpperCase(),
    keyCode: key.toUpperCase().charCodeAt(0), which: key.toUpperCase().charCodeAt(0), bubbles: true}));
  return 'ok:key';
})()"""

YTM_BUTTONS = r"""(() => {
  const out = [];
  (function walk(root) { for (const el of root.querySelectorAll('*')) {
    if (/button/i.test(el.tagName) || el.getAttribute('role') === 'button')
      out.push([el.tagName.toLowerCase(), el.id, String(el.className).slice(0, 60), el.getAttribute('aria-label') || el.getAttribute('title') || ''].join(' | '));
    if (el.shadowRoot) walk(el.shadowRoot); } })(document.querySelector('ytmusic-player-bar') || document);
  return out.slice(0, 40).join('\n');
})()"""


def chrome_js(js, match="music.youtube.com"):
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", CHROME_JXA, js, match],
                           capture_output=True, text=True, timeout=10)
        if r.returncode != 0 and r.stderr.strip():
            print("  music: chrome script error: " + r.stderr.strip().splitlines()[-1])
        return r.stdout.strip()
    except subprocess.TimeoutExpired:
        print("  music: chrome didn't answer within 10 s")
        return ""
    except Exception as e:
        print(f"  music: {e}")
        return ""


def media_key(code):
    """System media key: 16 = play/pause, 17 = next, 18 = previous (needs Accessibility)."""
    js = ("ObjC.import('Cocoa'); ObjC.import('CoreGraphics');"
          "function post(down){var ev=$.NSEvent.otherEventWithTypeLocationModifierFlagsTimestampWindowNumberContextSubtypeData1Data2("
          "14,$.NSMakePoint(0,0),down?0xa00:0xb00,0,0,null,8,(%d<<16)|((down?0xa:0xb)<<8),-1);"
          "$.CGEventPost(0,ev.CGEvent);} post(true); post(false);" % code)
    subprocess.run(["osascript", "-l", "JavaScript", "-e", js], capture_output=True, timeout=5)


def music_control(action, key):
    r = chrome_js(YTM_ACTION % action)
    if r.startswith("ok"):
        print(f"  music: {action} via {r[3:]}")
    else:
        print(f"  music: {action} failed in the page ({r[:80] or 'no answer'}), sending media key instead")
        media_key(key)


# The YouTube Music web app installed from Chrome (Dock). Its window is a Chrome window,
# so the same scripting reads and controls it.
MUSIC_APP = "YouTube Music"

# What "play" starts when nothing is loaded: your Liked music on YouTube Music.
# Swap in any YouTube Music playlist/mix link you prefer.
MUSIC_START_URL = "https://music.youtube.com/watch?list=LM"

YTM_ENSURE_PLAYING = r"""(() => {
  const v = document.querySelector('video');
  if (v && (v.currentSrc || v.src) && !v.paused) return 'playing';
  if (v && (v.currentSrc || v.src)) {
    v.play();
    return 'tried';
  }
  return location.href.indexOf('list=') >= 0 ? 'wait' : 'empty';
})()"""


def _ensure_playing(tries=12):
    import threading

    def loop():
        empty = 0
        for _ in range(tries):
            time.sleep(1.5)
            r = chrome_js(YTM_ENSURE_PLAYING)
            if r == "playing":
                return
            if r == "empty":
                empty += 1
                if empty == 2:  # app opened on its home page: load the start playlist
                    chrome_js("location.href = %s; 'ok'" % json.dumps(MUSIC_START_URL))
    threading.Thread(target=loop, daemon=True).start()


LAST_MUSIC = {}


def music_toggle():
    st = LAST_MUSIC or {"error": "error"}
    err = st.get("error")
    print(f"  music: play pressed (state: {err or ('playing' if st.get('playing') else 'paused')})")
    if err in ("not_running", "no_tab"):
        # Nothing open: launch the YouTube Music app (or a Chrome tab if it isn't installed).
        r = subprocess.run(["open", "-a", MUSIC_APP], capture_output=True)
        if r.returncode != 0:
            sh(f'open -a "Google Chrome" "{MUSIC_START_URL}"')
        _ensure_playing(tries=16)
    elif err:
        media_key(16)  # can't script the tab: use the play/pause media key
    elif not st.get("title"):
        # Tab open but nothing loaded: load the start playlist in that tab.
        chrome_js("location.href = %s; 'ok'" % json.dumps(MUSIC_START_URL))
        _ensure_playing()
    else:
        music_control("toggle", 16)


ART = {"url": None, "id": None, "jpeg": None, "busy": False}


def _fetch_art(url):
    import hashlib
    import tempfile
    import urllib.request
    try:
        data = urllib.request.urlopen(url, timeout=10).read()
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "in"), os.path.join(d, "out.jpg")
            open(src, "wb").write(data)
            # Small JPEG so it travels over Bluetooth quickly.
            subprocess.run(["sips", "-Z", "192", "-s", "format", "jpeg", "-s", "formatOptions", "70",
                            src, "--out", dst], capture_output=True, timeout=15)
            jpeg = open(dst, "rb").read() if os.path.exists(dst) else data
        ART.update(url=url, id=hashlib.sha1(url.encode()).hexdigest()[:10], jpeg=jpeg)
    except Exception:
        ART.update(url=url, id=None, jpeg=None)
    finally:
        ART["busy"] = False


def music_state():
    raw = chrome_js(YTM_READ)
    try:
        st = json.loads(raw) if raw else {"error": "error"}
    except ValueError:
        st = {"error": "error"}
    if st.get("error") == "js_off":
        # Fallback: Chrome won't run scripts, but the tab title still names the song.
        t = (st.get("tab_title") or "").strip()
        for suffix in (" - YouTube Music", " – YouTube Music"):
            if t.endswith(suffix):
                t = t[: -len(suffix)]
        if t and t != "YouTube Music":
            st = {"title": t, "artist": "", "album": "", "art": "", "playing": True, "pos": 0, "dur": 0,
                  "limited": True}
    LAST_MUSIC.clear()
    LAST_MUSIC.update(st)
    url = st.get("art")
    if url and url != ART["url"] and not ART["busy"]:
        import threading
        ART["busy"] = True
        threading.Thread(target=_fetch_art, args=(url,), daemon=True).start()
    st.pop("art", None)
    st["art_id"] = ART["id"] if url and url == ART["url"] else None
    return st


def set_volume(v):
    v = max(0, min(100, int(float(v))))
    osa(f"set volume output volume {v}")
    if v > 0:
        osa("set volume output muted false")


# ---------------------------------------------------------------- message to Jurgita (Messenger in Chrome)
# Leave empty: the first press learns the open chat and saves it in ~/.deskpad.json (not in git).
# To change it later, delete ~/.deskpad.json (or set a link here).
MESSENGER_THREAD = ""
# Each tap sends one of these at random (English and Lithuanian, short). Sent ones are remembered in ~/.deskpad.json,
# so none repeats (even across restarts) until every one has been used.
LOVE_QUOTES = [
    # Every line is a different idea: no translations of each other, no near-duplicates.
    # English
    "I love you more than yesterday, less than tomorrow.",
    "My heart is, and always will be, yours.",
    "Whatever our souls are made of, yours and mine are the same.",
    "Grow old along with me — the best is yet to be.",
    "How do I love thee? Let me count the ways.",
    "I'd choose you. Again and again.",
    "You are my today and all of my tomorrows.",
    "I love you to the moon and back.",
    "Every love story is beautiful, but ours is my favourite.",
    "I'd share my last slice of pizza with you.",
    "I love you. That's it, that's the message.",
    "I'm yours. No refunds.",
    "I love you more than coffee. And that says a lot.",
    "You + me = my favourite equation.",
    "Life's a lot more fun with you in it.",
    "Every song I hear is somehow about you.",
    "Urgent message: you're amazing.",
    "You had me at hello.",
    "You're my favourite notification.",
    "Can't stop smiling. Your fault.",
    "If you were a vegetable, you'd be a cute-cumber.",
    "Ranking of my favourite things: 1. You. 2. Everything else.",
    "You're the cheese to my macaroni.",
    "You're cuter than a puppy. Sorry, puppies.",
    "If kisses were snowflakes, I'd send you a blizzard.",
    # Lietuviškai
    "Aš tave labai myliu!",
    "Tu – mano mėgstamiausias žmogus.",
    "Su tavimi visur jaučiuosi kaip namie.",
    "Tu – geriausia, kas man kada nors nutiko.",
    "Kiekvieną dieną įsimyliu tave iš naujo.",
    "Kartu – mano mėgstamiausia vieta.",
    "Man tavęs reikia kaip oro.",
    "Tavo šypsena – mano mėgstamiausia dienos dalis.",
    "Esu laimingas, kad esi mano.",
    "Galvoju apie tave. Vėl.",
    "Primenu: aš tavęs niekur nepaleisiu. ❤️",
    "Pasiilgau tavęs. Labai.",
    "Tu – mano saulė net ir pačią niūriausią dieną.",
    "Tavo apkabinimas – geriausi vaistai.",
    "Su tavimi net pirmadieniai gražūs.",
    "Tu – mano laimingas bilietas.",
    "Mano širdis plaka greičiau, kai galvoju apie tave.",
    "Tu – mano ramybė.",
    "Kiekviena diena su tavimi – dovana.",
    "Su tavimi tampu geresniu žmogumi.",
    "Ačiū, kad esi.",
    "Tavo juokas – mano mėgstamiausia melodija.",
    "Tu – mano mėgstamiausias nuotykis.",
    "Su tavimi laikas bėga per greitai.",
    "Mes – komanda, kuriai nėra lygių.",
]


# Random facts for Jurgita (English and Lithuanian). Same no-repeat rule as the love messages.
FACTS = [
    "Fun fact: octopuses have three hearts and blue blood.",
    "Fun fact: bananas are berries, but strawberries aren't.",
    "Fun fact: a day on Venus is longer than its whole year.",
    "Fun fact: wombat poop is cube-shaped.",
    "Fun fact: sea otters hold hands while they sleep so they don't drift apart.",
    "Fun fact: there are more possible chess games than atoms in the observable universe.",
    "Fun fact: the Eiffel Tower grows about 15 cm taller in summer, because the iron expands in the heat.",
    "Fun fact: a group of flamingos is called a flamboyance.",
    "Fun fact: butterflies taste with their feet.",
    "Fun fact: sharks existed before trees did.",
    "Fun fact: Oxford University is older than the Aztec Empire.",
    "Fun fact: Cleopatra lived closer in time to the Moon landing than to the building of the Great Pyramid.",
    "Fun fact: a blue whale's heart weighs about as much as a grand piano.",
    "Fun fact: koalas sleep up to 22 hours a day.",
    "Fun fact: lightning is about five times hotter than the surface of the Sun.",
    "Fun fact: a pineapple takes about two years to grow.",
    "Fun fact: Scotland's national animal is the unicorn.",
    "Fun fact: gentoo penguins 'propose' by giving their partner a pebble.",
    "Fun fact: the Moon drifts about 3.8 cm further away from Earth every year.",
    "Fun fact: hummingbirds can fly backwards.",
    "Fun fact: a teaspoon of neutron star would weigh about a billion tonnes.",
    "Fun fact: crows can recognise human faces and remember them for years.",
    "Fun fact: Saturn is less dense than water, so it would float in a big enough bathtub.",
    "Fun fact: honey never spoils; edible honey has been found in ancient Egyptian tombs.",
    "Fun fact: Venus spins the opposite way to most planets, so the Sun rises in the west there.",
    "Ar žinojai? Geografinis Europos centras yra Lietuvoje, netoli Vilniaus.",
    "Ar žinojai? Lietuvių kalba – viena archajiškiausių gyvų indoeuropiečių kalbų, išlaikiusi daug senovinių formų.",
    "Ar žinojai? 1989 m. Baltijos kelyje apie 2 milijonai žmonių susikibo rankomis per tris šalis.",
    "Ar žinojai? Lietuva pirmoji iš sovietinių respublikų paskelbė nepriklausomybę – 1990 m. kovo 11 d.",
    "Ar žinojai? Užupio konstitucijoje parašyta, kad katė neprivalo mylėti savo šeimininko.",
    "Ar žinojai? Pirmoji lietuviška knyga – Martyno Mažvydo „Katekizmas“, išleista 1547 m.",
    "Ar žinojai? Per spaudos draudimą 1864–1904 m. knygnešiai slapta gabeno lietuviškas knygas iš Prūsijos.",
    "Ar žinojai? Trakų salos pilis – vienintelė salos pilis Rytų Europoje.",
    "Ar žinojai? Baltasis gandras – Lietuvos nacionalinis paukštis.",
    "Ar žinojai? Vilniaus senamiestis – vienas didžiausių išlikusių senamiesčių Rytų ir Vidurio Europoje.",
    "Ar žinojai? Kuršių nerijos kopos – vienos aukščiausių judančių smėlio kopų Europoje.",
    "Ar žinojai? Vilniuje stovi Frankio Zappos paminklas – vienas pirmųjų pasaulyje.",
    "Ar žinojai? Lietuvos krepšininkai tris olimpiadas iš eilės – 1992, 1996 ir 2000 m. – iškovojo bronzą.",
    "Ar žinojai? Lietuva tapo Europos krepšinio čempione 1937 ir 1939 metais.",
    "Ar žinojai? Tarpukariu, 1920–1939 m., Kaunas buvo laikinoji Lietuvos sostinė.",
    "Ar žinojai? Lietuvoje yra beveik 3000 ežerų.",
    "Ar žinojai? Aukščiausia Lietuvos vieta – Aukštojo kalnas, vos 294 m virš jūros lygio.",
    "Ar žinojai? Šakotis kepamas ant besisukančio volo, ant kurio pamažu pilama tešla.",
    "Ar žinojai? Lietuva eurą įsivedė 2015 m. sausio 1 d.",
    "Ar žinojai? Lietuva į NATO ir Europos Sąjungą įstojo 2004 metais.",
    "Ar žinojai? Vilniaus universitetas įkurtas 1579 m. – vienas seniausių Rytų Europoje.",
    "Ar žinojai? Kryžių kalne prie Šiaulių stovi šimtai tūkstančių kryžių.",
    "Ar žinojai? Joninių naktį ieškomas paparčio žiedas, nors paparčiai iš tikrųjų nežydi.",
    "Ar žinojai? Kaziuko mugė Vilniuje vyksta jau daugiau nei keturis šimtmečius.",
    "Ar žinojai? Gintaras vadinamas Baltijos auksu, o Palangoje veikia Gintaro muziejus.",
]


try:  # extra lines live in messages.py (same folder)
    import messages as _messages
    LOVE_QUOTES += _messages.LOVE_EXTRA
    FACTS += _messages.FACTS_EXTRA
except ImportError:
    pass


def next_message(pool, key):
    """A random line from pool that hasn't been sent yet; a new round starts only when all are used."""
    import random
    used = local_config().get(key, [])
    left = [q for q in pool if q not in used]
    if not left:
        print(f"  all {len(pool)} messages used, starting a new round")
        last = used[-1] if used else None
        used = []
        left = [q for q in pool if q != last]
    pick = random.choice(left)
    save_local_config(**{key: used + [pick]})
    return pick
import threading as _th
_love = {"waiting": 0, "front": None}
_sent_at = {}  # kind -> last successful send time
_love_send_lock = _th.Lock()   # one message at a time; rapid taps queue up
_love_count_lock = _th.Lock()

CHROME_OPEN_TAB = r"""
function run(argv) {
  var url = argv[0], id = argv[1];
  var c = Application('Google Chrome');
  c.activate();
  var urls = c.windows.tabs.url();
  for (var i = 0; i < urls.length; i++)
    for (var j = 0; j < urls[i].length; j++)
      if (String(urls[i][j]).indexOf('/t/' + id) >= 0) {
        c.windows[i].activeTabIndex = j + 1; c.windows[i].index = 1; return 'found';
      }
  // Open it in a normal browser window (not the YouTube Music app window).
  for (var k = 0; k < urls.length; k++)
    if (urls[k].length && String(urls[k][0]).indexOf('music.youtube.com') < 0) {
      c.windows[k].tabs.push(c.Tab({url: url})); c.windows[k].index = 1; return 'opened';
    }
  var w = c.Window().make(); w.tabs[0].url = url; return 'opened';
}
"""

MSG_TYPE = r"""(() => {
  const box = document.querySelector('[role="textbox"][contenteditable="true"]');
  if (!box) return 'wait';
  if ((box.innerText || '').trim() && (box.innerText || '').indexOf(%s) < 0) return 'draft';
  if (!(box.innerText || '').trim()) { box.focus(); document.execCommand('insertText', false, %s); }
  return (box.innerText || '').indexOf(%s) >= 0 ? 'typed' : 'wait';
})()"""

MSG_SEND = r"""(() => {
  const box = document.querySelector('[role="textbox"][contenteditable="true"]');
  if (!box) return 'nobox';
  // Look for the send button only around the message box (never the like / sticker / gif buttons).
  let area = box;
  for (let i = 0; i < 7 && area.parentElement; i++) area = area.parentElement;
  const label = e => ((e.getAttribute('aria-label') || e.getAttribute('title') || '') + '').trim();
  const btns = Array.from(area.querySelectorAll('[role="button"],button')).filter(e => e.offsetParent !== null);
  const send = btns.find(e => /(press enter to send|^send\b|siųs|išsiųs|enviar|senden)/i.test(label(e)) &&
                              !/(like|patinka|sticker|gif|emoji|voice|audio|attach|photo)/i.test(label(e)));
  if (send) { send.click(); return 'button "' + label(send) + '"'; }
  // Simulated Enter inside the page.
  box.focus();
  for (const type of ['keydown', 'keypress', 'keyup'])
    box.dispatchEvent(new KeyboardEvent(type, {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true}));
  return 'enter (buttons near the box: ' + btns.map(label).filter(Boolean).slice(0, 12).join(' | ') + ')';
})()"""

MSG_FOCUS = r"""(() => {
  const box = document.querySelector('[role="textbox"][contenteditable="true"]');
  if (!box) return 'nobox';
  box.focus();
  const r = document.createRange(); r.selectNodeContents(box); r.collapse(false);
  const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
  return 'ok';
})()"""

MSG_CHECK = r"""(() => {
  const box = document.querySelector('[role="textbox"][contenteditable="true"]');
  return box && !(box.innerText || '').trim() ? 'empty' : 'still';
})()"""


LOCAL_CONFIG = os.path.expanduser("~/.deskpad.json")  # per-Mac settings, never committed


def local_config():
    try:
        return json.load(open(LOCAL_CONFIG))
    except Exception:
        return {}


def save_local_config(**kw):
    cfg = local_config()
    cfg.update(kw)
    with open(LOCAL_CONFIG, "w") as f:
        json.dump(cfg, f, indent=1)
    os.chmod(LOCAL_CONFIG, 0o600)


def love_thread():
    """The conversation link: deskpad.py setting, else ~/.deskpad.json, else learn it from the
    Messenger chat that is open in Chrome's front window right now."""
    if MESSENGER_THREAD:
        return MESSENGER_THREAD
    url = local_config().get("messenger_thread")
    if url:
        return url
    import re
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e",
                        "var c=Application('Google Chrome'); c.running() ? JSON.stringify({all: c.windows.tabs.url(), "
                        "active: c.windows.activeTab.url()}) : '{}'"],
                       capture_output=True, text=True, timeout=10)
    try:
        data = json.loads(r.stdout.strip() or "{}")
    except ValueError:
        data = {}
    pat = re.compile(r"https://(www\.)?(messenger\.com/(e2ee/)?t/|facebook\.com/messages/(e2ee/)?t/)[^/?#]+")
    def threads(urls):
        out = []
        for u in urls:
            m = pat.match(str(u))
            if m and m.group(0) not in out:
                out.append(m.group(0))
        return out
    open_chats = threads(u for w in data.get("all", []) for u in w)
    active_chats = threads(data.get("active", []))
    pick = active_chats[0] if len(active_chats) == 1 else (open_chats[0] if len(open_chats) == 1 else None)
    if pick:
        save_local_config(messenger_thread=pick)
        print(f"  love: remembered this conversation: {pick}")
        return pick
    if open_chats:
        print("  ! love: several Messenger chats are open; close all except Jurgita's and hold again:")
        for u in open_chats:
            print("      " + u)
    else:
        print("  ! love: no Messenger chat is open in Chrome. Open the chat with Jurgita "
              "(facebook.com/messages or messenger.com) and hold the button again.")
        msgs = [u for w in data.get("all", []) for u in w if "messenger.com" in str(u) or "facebook.com/messages" in str(u)]
        if msgs:
            print("      (found these Messenger pages, but none is a conversation: " + ", ".join(msgs[:3]) + ")")
    raise RuntimeError("no conversation set")


# ---------------------------------------------------------------- fresh messages from Claude
# If the Claude Code CLI (`claude`) is installed and signed in on this Mac, DeskPad asks it for
# new messages in batches and keeps a ready queue, so there is no practical limit and nothing
# repeats. Without it, the curated lists above are used.
GEN_PROMPTS = {
    "love": (
        "Write {n} new short messages that Vaidotas sends to his wife Jurgita from his desk during the day. "
        "Mix of Lithuanian and English, roughly half each. Styles: romantic, sweet, playful, a famous romantic line "
        "now and then (no attribution). Each under 15 words, natural to send as a text. Lithuanian must be natural "
        "and grammatical (Vaidotas is male). Every message must be a different idea: never repeat, rephrase or "
        "translate an idea from the list of already-sent messages below, or from each other. "
        "Output only the messages, one per line, no numbering, no quotes.\n\nAlready sent:\n{history}"),
    "fact": (
        "Write {n} new surprising, fun and TRUE facts that Vaidotas sends to his wife Jurgita. Only well-established, "
        "verifiable facts (no myths, no 'studies say'). Mix: half in Lithuanian starting with 'Ar žinojai? ', half in "
        "English starting with 'Fun fact: '. Varied topics: animals, space, history, food, language, Lithuania, the body, "
        "inventions. Each under 30 words. Every fact must be different: never repeat or translate a fact from the list "
        "below or from each other. Output only the facts, one per line, no numbering.\n\nAlready sent:\n{history}"),
}
GEN_BATCH = 20
GEN_KEEP = 15  # refill when fewer are ready
_gen_lock = __import__("threading").Lock()


def claude_cli():
    import shutil
    for c in (shutil.which("claude"), os.path.expanduser("~/.claude/local/claude"),
              os.path.expanduser("~/.local/bin/claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        if c and os.path.exists(c):
            return c
    return None


def _norm(t):
    import re
    return re.sub(r"[^\w]+", " ", t.lower()).strip()


def generate_batch(kind):
    cli = claude_cli()
    if not cli:
        return 0
    cfg = local_config()
    history = cfg.get(f"{kind}_history", [])
    queue = cfg.get(f"{kind}_queue", [])
    recent = (history + queue)[-400:]
    prompt = GEN_PROMPTS[kind].format(n=GEN_BATCH, history="\n".join(recent) or "(none yet)")
    try:
        r = subprocess.run([cli, "-p", prompt], capture_output=True, text=True, timeout=180)
    except Exception as e:
        print(f"  {kind}: claude failed ({e})")
        return 0
    if r.returncode != 0:
        print(f"  {kind}: claude failed ({(r.stderr or r.stdout).strip()[-120:]})")
        return 0
    seen = {_norm(t) for t in history + queue}
    fresh = []
    for line in r.stdout.splitlines():
        t = line.strip().lstrip("-•*0123456789.) ").strip().strip('"').strip()
        if 3 < len(t) < 200 and _norm(t) not in seen:
            seen.add(_norm(t))
            fresh.append(t)
    with _gen_lock:
        cfg = local_config()
        save_local_config(**{f"{kind}_queue": cfg.get(f"{kind}_queue", []) + fresh})
    print(f"  {kind}: {len(fresh)} new messages ready (from Claude)")
    return len(fresh)


def pop_generated(kind):
    with _gen_lock:
        cfg = local_config()
        q = cfg.get(f"{kind}_queue", [])
        if not q:
            return None
        msg = q.pop(0)
        hist = (cfg.get(f"{kind}_history", []) + [msg])[-3000:]
        save_local_config(**{f"{kind}_queue": q, f"{kind}_history": hist})
    return msg


def start_generator():
    import threading
    # Off unless explicitly enabled in ~/.deskpad.json ("generator": "claude-cli"), so a work
    # Claude account on this Mac is never used for personal messages by accident.
    if local_config().get("generator") != "claude-cli":
        print("  messages: using the built-in lists (Claude generation is off)")
        return
    if not claude_cli():
        print("  messages: Claude Code CLI not found, using the built-in lists")
        return

    def loop():
        while True:
            failed = False
            for kind in ("love", "fact"):
                if len(local_config().get(f"{kind}_queue", [])) < GEN_KEEP:
                    failed |= generate_batch(kind) == 0
            time.sleep(600 if failed else 20)  # back off if Claude isn't available
    threading.Thread(target=loop, daemon=True).start()
    print("  messages: generating fresh ones with Claude")


def send_love():
    send_to_jurgita(LOVE_QUOTES, "love_used_v2", "love")


def send_fact():
    send_to_jurgita(FACTS, "fact_used_v2", "fact")


def send_to_jurgita(pool, key, kind):
    """Every tap sends one message. Taps queue and go out in order."""
    thread = love_thread()
    with _love_count_lock:
        if _love["waiting"] == 0:
            _love["front"] = osa('tell application "System Events" to get name of first application process '
                                 'whose frontmost is true')
        _love["waiting"] += 1
    try:
        with _love_send_lock:
            msg = pop_generated(kind) or next_message(pool, key)
            if _send_love_once(thread, msg):
                _sent_at[kind] = time.time()
    finally:
        with _love_count_lock:
            _love["waiting"] -= 1
            done = _love["waiting"] == 0
            front = _love["front"]
        if done and front and front != "Google Chrome":
            osa(f'tell application "{front}" to activate')


def _send_love_once(thread, message):
    thread_id = thread.rstrip("/").split("/")[-1]
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e", CHROME_OPEN_TAB, thread, thread_id],
                       capture_output=True, text=True, timeout=15)
    if r.stdout.strip() != "found":
        print(f"  love: conversation {r.stdout.strip() or r.stderr.strip()[-80:]}")
    q = json.dumps(message)
    match = "/t/" + thread_id
    state = "wait"
    t0 = time.time()
    while time.time() - t0 < 30:  # encrypted chats can take a while to open
        state = chrome_js(MSG_TYPE % (q, q, q), match)
        if state in ("typed", "draft"):
            break
        time.sleep(0.3)
    if state == "draft":
        print("  ! love: there is an unsent draft in that chat; not touching it")
        raise RuntimeError("draft in the way")
    if state != "typed":
        print(f"  ! love: couldn't type the message after {time.time() - t0:.0f} s ({state[:80]})")
        raise RuntimeError("couldn't type")
    time.sleep(0.25)

    def went():
        for _ in range(10):  # wait until the box is empty again (message went)
            time.sleep(0.2)
            if chrome_js(MSG_CHECK, match) == "empty":
                return True
        return False

    how = chrome_js(MSG_SEND, match)
    if not went():
        # Last resort: a real Enter keypress from macOS into the focused chat box (Chrome is in front).
        chrome_js(MSG_FOCUS, match)
        time.sleep(0.15)
        osa('tell application "System Events" to key code 36')
        how = f"real Enter key (page attempt was: {how[:160]})"
        if not went():
            print(f"  ! love: still not sent. Tried: {how}")
            print("    (for the real Enter key, Terminal needs Accessibility permission: System Settings › "
                  "Privacy & Security › Accessibility)")
            raise RuntimeError("not sent")
    print(f"  sent \"{message}\" (via {how[:120]})")
    return True



# Actions used by the widgets (music, volume bar), not shown as grid buttons.
WIDGET_ACTIONS = {
    "vol_set": set_volume,
    "vol_down": lambda: change_volume(-6),
    "vol_up": lambda: change_volume(+6),
    "vol_mute": toggle_mute,
    "music_toggle": music_toggle,
    "music_next": lambda: music_control("next", 17),
    "music_prev": lambda: music_control("prev", 18),
}


ACTIONS.update(WIDGET_ACTIONS)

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
    vol = osa("output volume of (get volume settings)")
    return {
        "mic_on": (mic_level() or 0) > 0,
        "volume": int(vol) if vol.isdigit() else None,
        "muted": osa("output muted of (get volume settings)") == "true",
        "music": music_state(),
        "sent_ago": {k: int(time.time() - t) for k, t in _sent_at.items()},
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
<meta name="theme-color" content="#05060a">
<meta name="mobile-web-app-capable" content="yes">
<link rel="manifest" href="/manifest.json?t=__TOKEN__">
<link rel="icon" href="/icon-192.png">
<title>DeskPad</title>
<style>
@font-face{font-family:"Space Grotesk";font-weight:500;src:url(/fonts/space-grotesk-latin-500-normal.woff2) format("woff2")}
@font-face{font-family:"Space Grotesk";font-weight:600;src:url(/fonts/space-grotesk-latin-600-normal.woff2) format("woff2")}
@font-face{font-family:"JetBrains Mono";font-weight:500;src:url(/fonts/jetbrains-mono-latin-500-normal.woff2) format("woff2")}
:root{--fg:#eef0f4;--acc:#7cf29a;--warn:#ff6b6b;--mono:"JetBrains Mono",ui-monospace,monospace;--sans:"Space Grotesk",system-ui,sans-serif}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent;-webkit-user-select:none;user-select:none}
html,body{margin:0;background:#05060a;color:var(--fg);font:500 15px var(--sans);min-height:100%}
.bg{position:fixed;inset:0;overflow:hidden;pointer-events:none;
  background-image:linear-gradient(rgba(255,255,255,.035) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.035) 1px,transparent 1px);background-size:24px 24px}
.bg i{position:absolute;border-radius:50%;filter:blur(24px)}
.bg i:nth-child(1){width:300px;height:300px;left:-110px;top:-70px;background:radial-gradient(circle,rgba(109,93,252,.6),rgba(109,93,252,0) 70%)}
.bg i:nth-child(2){width:320px;height:320px;right:-140px;top:250px;background:radial-gradient(circle,rgba(34,211,238,.42),rgba(34,211,238,0) 70%)}
.bg i:nth-child(3){width:220px;height:220px;left:-40px;bottom:-60px;background:radial-gradient(circle,rgba(124,242,154,.28),rgba(124,242,154,0) 70%)}
#pad{position:relative;padding:calc(env(safe-area-inset-top) + 4px) 12px calc(env(safe-area-inset-bottom) + 12px);transition:opacity .3s}
h2{margin:14px 4px 7px;display:flex;justify-content:space-between;font:500 11px var(--mono);letter-spacing:.08em;text-transform:lowercase;color:rgba(255,255,255,.55)}
.grid{display:grid;gap:8px;grid-template-columns:repeat(3,minmax(0,1fr))}
.grid.c4{grid-template-columns:repeat(4,minmax(0,1fr))}
button{height:60px;border-radius:16px;color:var(--fg);padding:0;
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:5px;font:500 11px var(--sans);
  background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.14);
  -webkit-backdrop-filter:blur(20px) saturate(180%);backdrop-filter:blur(20px) saturate(180%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.22),0 10px 30px rgba(0,0,0,.35);transition:transform .08s,background .15s}
button svg{width:20px;height:20px}
button:active{transform:scale(.96);background:rgba(255,255,255,.14)}
button.live{color:var(--acc);font-weight:600;background:rgba(124,242,154,.12);border-color:rgba(124,242,154,.45);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.25),0 0 28px rgba(124,242,154,.22)}
button.dead{color:#ff8a8a;font-weight:600;background:rgba(255,107,107,.12);border-color:rgba(255,107,107,.45)}
button.ok{background:rgba(124,242,154,.22)} button.err{background:rgba(255,107,107,.25)}
.music{position:relative;margin-top:10px;padding:8px 10px;border-radius:16px;display:flex;flex-direction:column;justify-content:space-between;gap:6px;min-height:0;
  background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.14);
  -webkit-backdrop-filter:blur(20px) saturate(180%);backdrop-filter:blur(20px) saturate(180%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.22),0 10px 30px rgba(0,0,0,.35)}
.m-top{display:flex;gap:9px;align-items:center;min-width:0}
.m-art{width:36px;height:36px;flex-shrink:0;border-radius:8px;background:rgba(255,255,255,.08) center/cover no-repeat;
  border:1px solid rgba(255,255,255,.12);display:flex;align-items:center;justify-content:center;color:rgba(255,255,255,.45)}
.m-art svg{width:16px;height:16px}
.m-art.has svg{display:none}
.m-txt{min-width:0;display:flex;flex-direction:column;gap:2px}
.m-title{font:600 13px/1.2 var(--sans);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.m-artist{font:500 11px/1.3 var(--mono);color:rgba(255,255,255,.6);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.m-artist.hint{white-space:normal;color:#ffb4b4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.m-bar{height:3px;border-radius:2px;background:rgba(255,255,255,.12);overflow:hidden}
.m-fill{height:100%;width:0;background:var(--acc);border-radius:2px;box-shadow:0 0 10px rgba(124,242,154,.6)}
.m-times{display:none}
.m-ctl{display:flex;justify-content:center;align-items:center;gap:12px}
.m-ctl button{height:30px;width:30px;border-radius:15px;gap:0}
.m-ctl button svg{width:15px;height:15px}
.m-ctl button.big{height:34px;width:34px;border-radius:17px;color:var(--acc);background:rgba(124,242,154,.12);border-color:rgba(124,242,154,.45);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.25),0 0 18px rgba(124,242,154,.2)}
.m-ctl button.big svg{width:16px;height:16px}
.vbar{display:flex;align-items:center;gap:6px;height:34px;padding:0 6px;border-radius:17px;margin-top:6px;
  background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.12);
  -webkit-backdrop-filter:blur(20px) saturate(180%);backdrop-filter:blur(20px) saturate(180%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.18)}
.vbar button{height:26px;width:26px;border-radius:13px;flex-shrink:0;gap:0;background:transparent;border:0;box-shadow:none;color:rgba(255,255,255,.8)}
.vbar button svg{width:15px;height:15px}
.vbar button:active{background:rgba(255,255,255,.12)}
.vbar button.muted{color:#ff8a8a}
.v-track{position:relative;flex:1;height:26px;touch-action:none;cursor:pointer}
.v-track::before{content:"";position:absolute;left:0;right:0;top:12px;height:3px;border-radius:2px;background:rgba(255,255,255,.14)}
.v-fill{position:absolute;left:0;top:12px;height:3px;border-radius:2px;background:var(--acc);box-shadow:0 0 10px rgba(124,242,154,.5)}
.v-knob{position:absolute;top:6px;width:14px;height:14px;margin-left:-7px;border-radius:7px;background:#eef0f4;box-shadow:0 0 0 3px rgba(124,242,154,.25)}
.vbar.muted .v-fill{background:rgba(255,255,255,.3);box-shadow:none}
.v-num{width:26px;text-align:center;flex-shrink:0;font:500 11px var(--mono);color:rgba(255,255,255,.6)}
button.hold{position:relative;overflow:hidden;color:#ffb3c7}
button.love{color:#ffb3c7}
button.fact{color:#ffd48a}
button.fact.sent{border-color:rgba(255,212,138,.45);box-shadow:inset 0 1px 0 rgba(255,255,255,.22),0 0 22px rgba(255,212,138,.18)}
button.fact.sent .sub{color:#ffd48a}
button.msg .sub,button.hold .sub{font:500 10px var(--mono);color:rgba(255,255,255,.5);letter-spacing:.04em}
button.hold::after{content:"";position:absolute;left:0;bottom:0;height:3px;width:0;background:#ff7aa2;box-shadow:0 0 10px rgba(255,122,162,.7)}
button.hold.holding::after{width:100%;transition:width .8s linear}
button.hold.holding{background:rgba(255,122,162,.14)}
button.love.sent{border-color:rgba(255,122,162,.45);box-shadow:inset 0 1px 0 rgba(255,255,255,.22),0 0 22px rgba(255,122,162,.2)}
button.love.sent .sub{color:#ffb3c7}
.sb{position:fixed;inset:0;z-index:20;display:none;flex-direction:column;gap:10px;padding:calc(env(safe-area-inset-top) + 10px) 10px 10px;
  background:rgba(5,6,10,.82);-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px)}
.sb.open{display:flex}
.sb-head{display:flex;justify-content:space-between;align-items:center;font:500 11px var(--mono);letter-spacing:.08em;color:rgba(255,255,255,.55);padding:0 4px}
.sb-head button{height:30px;width:auto;padding:0 12px;border-radius:15px;flex-direction:row;gap:6px;font:500 11px var(--mono)}
.sb-grid{flex:1;min-height:0;display:grid;gap:8px;grid-template-columns:repeat(3,minmax(0,1fr));grid-auto-rows:minmax(0,1fr)}
.sb-grid button{height:auto;min-height:60px}
.sb-grid .em{font-size:24px;line-height:1}
.sb-grid button.playing{background:rgba(124,242,154,.18);border-color:rgba(124,242,154,.45)}
@media (orientation: landscape){ .sb-grid{grid-template-columns:repeat(6,minmax(0,1fr));gap:6px} .sb.xm .sb-grid{grid-template-columns:repeat(5,minmax(0,1fr))} .sb-grid button{min-height:0;font-size:11px;gap:3px} .sb-grid .em{font-size:20px} }
.sb-grid button:first-child{color:#ffd48a;border-color:rgba(255,212,138,.4)}
.sb-grid button:nth-child(2){color:#9be7b0;border-color:rgba(124,242,154,.35)}
.sb-grid button:nth-child(3){color:#b9c4ff;border-color:rgba(140,155,255,.35)}
button.bless{color:#b9c4ff}
button.ear .sub{font:500 10px var(--mono);color:rgba(255,255,255,.55);letter-spacing:.04em}
button.ear.live .sub{color:var(--acc)}
.sb-head .ctl{display:flex;gap:8px}
.sb.xm .sb-grid button:nth-child(n+2){color:var(--fg);border-color:rgba(255,255,255,.14)}
.sb.xm .sb-grid button.playing{background:rgba(124,242,154,.18);border-color:rgba(124,242,154,.5)}
.sb.xm .sb-grid .t{font-weight:600;line-height:1.2;padding:0 6px}
.sb.xm .sb-grid .a{font:500 10px var(--mono);color:rgba(255,255,255,.6);padding:0 6px}
#xm_msg{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-right:10px}
button.xmas{color:#9be7b0}
/* Landscape (phone on its side): 3 × 3 tiles; music sits in the top-left cell, buttons fill the rest */
@media (orientation: landscape){
  #pad{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));grid-template-rows:auto repeat(3,minmax(0,1fr));
    grid-auto-rows:minmax(0,1fr);gap:10px;height:100vh;padding:calc(env(safe-area-inset-top) + 8px) 10px 10px}
  .vbar{grid-column:1 / -1;margin-top:0}
  .grp,.grp .grid{display:contents}
  .grp h2{display:none}
  .music{margin-top:0}
  button{height:auto;min-height:0;gap:6px;font-size:12px}
  button svg{width:22px;height:22px}
}
.offline #pad{opacity:.35}
.offline::after{content:"\25CB  mac offline \00B7  waiting";position:fixed;left:50%;bottom:calc(env(safe-area-inset-bottom) + 14px);
  transform:translateX(-50%);padding:8px 14px;border-radius:99px;white-space:nowrap;font:500 11px var(--mono);letter-spacing:.06em;color:#ffb4b4;
  background:rgba(255,107,107,.14);border:1px solid rgba(255,107,107,.4);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px)}
</style></head><body>
<div class="bg" aria-hidden="true"><i></i><i></i><i></i></div>
<div id="pad"></div>
<script>
const TOKEN = new URLSearchParams(location.search).get("t") || "";
const BUTTONS = __BUTTONS__;
const ICONS = __ICONS__;
const pad = document.getElementById("pad");
function svg(name) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || "") + '</svg>';
}
const groups = [];
for (const b of BUTTONS) {
  let g = groups.find(x => x.name === b.group);
  if (!g) { g = {name: b.group, items: []}; groups.push(g); }
  g.items.push(b);
}

// ---- soundboard: sounds are synthesised on the phone (no files, works offline)
const SB = (() => {
  let AC = null, OUT = null;
  function ctx() {
    if (!AC) {
      AC = new (window.AudioContext || window.webkitAudioContext)();
      OUT = AC.createDynamicsCompressor(); OUT.connect(AC.destination);
    }
    if (AC.state === "suspended") AC.resume();
    return AC;
  }
  function noiseBuf(c, dur) {
    const b = c.createBuffer(1, Math.ceil(c.sampleRate * dur), c.sampleRate), d = b.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    return b;
  }
  // percussive: quick attack, exponential decay
  function hit(g, t, peak, dec) {
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(peak, t + 0.005);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.005 + dec);
  }
  // held: attack, sustain, release
  function hold(g, t, peak, len) {
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(peak, t + 0.02);
    g.gain.setValueAtTime(peak, t + Math.max(0.03, len - 0.06)); g.gain.exponentialRampToValueAtTime(0.0001, t + len);
  }
  function osc(c, type, f, t, len, vol, opts) {
    opts = opts || {};
    const o = c.createOscillator(), g = c.createGain();
    o.type = type; o.frequency.setValueAtTime(f, t);
    if (opts.to) o.frequency.exponentialRampToValueAtTime(opts.to, t + (opts.glide || len));
    let node = o;
    if (opts.lp) { const f2 = c.createBiquadFilter(); f2.type = "lowpass"; f2.frequency.value = opts.lp; o.connect(f2); node = f2; }
    (opts.perc ? hit : hold)(g, t, vol, len);
    node.connect(g); g.connect(OUT); o.start(t); o.stop(t + len + 0.1);
    return o;
  }
  function noise(c, t, len, vol, type, freq, q) {
    const s = c.createBufferSource(), f = c.createBiquadFilter(), g = c.createGain();
    s.buffer = noiseBuf(c, len + 0.1); f.type = type; f.frequency.value = freq; if (q) f.Q.value = q;
    hit(g, t, vol, len); s.connect(f); f.connect(g); g.connect(OUT); s.start(t); s.stop(t + len + 0.1);
  }
  const R = Math.random;
  const sounds = {
    airhorn(c, t) {
      for (const [st, len] of [[0, 0.16], [0.22, 0.16], [0.44, 1.0]])
        for (const f of [466, 470, 699]) osc(c, "sawtooth", f, t + st, len, 0.16, {lp: 2800});
    },
    rimshot(c, t) {
      osc(c, "sine", 190, t, 0.22, 0.9, {to: 80, perc: true}); noise(c, t, 0.1, 0.4, "bandpass", 1800, 1);
      osc(c, "sine", 150, t + 0.2, 0.28, 0.9, {to: 65, perc: true}); noise(c, t + 0.2, 0.1, 0.4, "bandpass", 1600, 1);
      noise(c, t + 0.45, 1.1, 0.5, "highpass", 6500); osc(c, "sine", 120, t + 0.45, 0.25, 0.7, {to: 50, perc: true});
    },
    trombone(c, t) {
      const notes = [[293.7, 0.42], [277.2, 0.42], [261.6, 0.42], [246.9, 1.3]];
      let at = t;
      notes.forEach(([f, len], i) => {
        const o = osc(c, "sawtooth", f, at, len, 0.22, {lp: 1100});
        if (i === 3) { const l = c.createOscillator(), lg = c.createGain(); l.frequency.value = 6; lg.gain.value = 7;
          l.connect(lg); lg.connect(o.frequency); l.start(at + 0.15); l.stop(at + len); }
        at += len + 0.04;
      });
    },
    applause(c, t) {
      for (let i = 0; i < 160; i++) {
        const at = t + R() * 2.4, fade = 1 - (at - t) / 2.8;
        noise(c, at, 0.02 + R() * 0.04, (0.12 + R() * 0.2) * fade, "bandpass", 1200 + R() * 2600, 1.2);
      }
    },
    laser(c, t) {
      osc(c, "square", 1900, t, 0.2, 0.18, {to: 120, perc: true});
      osc(c, "square", 1700, t + 0.24, 0.2, 0.18, {to: 110, perc: true});
    },
    boing(c, t) {
      const o = osc(c, "sine", 140, t, 0.9, 0.5, {to: 420, glide: 0.08, perc: true});
      const l = c.createOscillator(), lg = c.createGain();
      l.frequency.value = 16; lg.gain.setValueAtTime(90, t); lg.gain.exponentialRampToValueAtTime(1, t + 0.9);
      l.connect(lg); lg.connect(o.frequency); l.start(t); l.stop(t + 0.95);
    },
    drumroll(c, t) {
      let at = t, gap = 0.09, i = 0;
      while (at < t + 1.7) { noise(c, at, 0.06, 0.15 + 0.35 * (at - t) / 1.7, "bandpass", 1900, 0.9); at += gap; gap = Math.max(0.035, gap * 0.96); i++; }
      osc(c, "sine", 110, at, 0.4, 0.9, {to: 45, perc: true}); noise(c, at, 1.6, 0.6, "highpass", 5000);
    },
    tada(c, t) {
      osc(c, "sawtooth", 392, t, 0.14, 0.18, {lp: 2500});
      for (const f of [523.3, 659.3, 784.0, 1046.5]) osc(c, "sawtooth", f, t + 0.17, 1.1, 0.11, {lp: 3000});
    },
    crickets(c, t) {
      for (let g = 0; g < 5; g++) for (let p = 0; p < 3; p++)
        osc(c, "sine", 4300 + R() * 300, t + g * 0.5 + p * 0.06, 0.035, 0.12, {perc: true});
    },
    kaching(c, t) {
      noise(c, t, 0.08, 0.5, "bandpass", 2500, 2); osc(c, "square", 180, t, 0.08, 0.2, {perc: true, lp: 1200});
      for (const f of [2093, 2637, 3136]) { osc(c, "sine", f, t + 0.1, 1.2, 0.18, {perc: true}); osc(c, "sine", f * 1.002, t + 0.28, 1.2, 0.14, {perc: true}); }
    },
    wrong(c, t) {
      for (const f of [146, 151]) osc(c, "square", f, t, 0.75, 0.16, {lp: 1400});
    },
    whoopee(c, t) {
      const o = osc(c, "sawtooth", 95, t, 0.9, 0.35, {lp: 520});
      const curve = new Float32Array(40); for (let i = 0; i < 40; i++) curve[i] = 70 + R() * 70 - i;
      o.frequency.setValueCurveAtTime(curve, t, 0.85);
    },
  };
  function synth(name) { const c = ctx(); sounds[name](c, c.currentTime + 0.02); }
  // Real recordings (bundled in the app / served by the Mac), decoded once and cached.
  const BUF = {}, LOADING = {};
  function load(file) {
    if (BUF[file]) return Promise.resolve(BUF[file]);
    if (LOADING[file]) return LOADING[file];
    LOADING[file] = fetch("/sounds/" + file + ".mp3").then(r => { if (!r.ok) throw new Error(r.status); return r.arrayBuffer(); })
      .then(ab => new Promise((res, rej) => ctx().decodeAudioData(ab, res, rej)))
      .then(b => (BUF[file] = b)).catch(e => { delete LOADING[file]; throw e; });
    return LOADING[file];
  }
  function playFile(file, maxLen, fallback) {
    const c = ctx();
    load(file).then(b => {
      const src = c.createBufferSource(); src.buffer = b; src.connect(OUT);
      src.start(); if (maxLen) src.stop(c.currentTime + maxLen);
    }).catch(() => { if (fallback && sounds[fallback]) synth(fallback); });
  }
  function preload(files) { files.forEach(f => load(f).catch(() => {})); }
  // Surprise: a random clip from the rnd01…rnd80 pool; tries others if one is missing.
  // Random clip from a pool numbered <prefix>01…; the pool may be smaller than `count`,
  // so a missing number lowers the upper bound and we try again.
  const POOL_MAX = {};
  function playRandom(count, prefix, speak) {
    prefix = prefix || "rnd";
    if (!(prefix in POOL_MAX)) POOL_MAX[prefix] = count;
    let tries = 8;
    const attempt = () => {
      const max = POOL_MAX[prefix];
      if (max < 1 || tries-- <= 0) {
        if (speak && window.speechSynthesis) {  // no recording: let the phone's own voice say it
          const u = new SpeechSynthesisUtterance(speak[0]); u.lang = speak[1]; speechSynthesis.speak(u);
        } else synth(["boing", "laser", "whoopee", "wrong"][Math.floor(Math.random() * 4)]);
        return;
      }
      const i = 1 + Math.floor(Math.random() * max);
      load(prefix + String(i).padStart(2, "0")).then(b => {
        const c = ctx(), src = c.createBufferSource(); src.buffer = b; src.connect(OUT);
        src.start(); src.stop(c.currentTime + 8);
      }).catch(() => { POOL_MAX[prefix] = Math.min(POOL_MAX[prefix], i - 1); attempt(); });
    };
    attempt();
  }
  return {play: synth, playFile, preload, playRandom};
})();

// [file, emoji, label, generated fallback, max seconds]
const SOUNDS = [
  ["surprise", "🎲", "Surprise!"], ["animals", "🐾", "Animals"], ["awkward", "😬", "Awkward"],

  ["rimshot", "🥁", "Ba-dum-tss", "rimshot"], ["trombone", "🎺", "Sad trombone", "trombone"], ["laugh", "😂", "Laugh"],
  ["applause", "👏", "Applause", "applause"], ["tada", "🎉", "Ta-da", "tada"], ["partyhorn", "🥳", "Party horn"],
  ["boing", "🌀", "Boing", "boing"], ["honk", "🤡", "Honk"], ["fart", "💨", "Fart", "whoopee"],
  ["kaching", "💰", "Ka-ching", "kaching"], ["crickets", "🦗", "Crickets", "crickets", 3],
  ["wrong", "❌", "Wrong", "wrong"], ["falling", "📉", "Falling"], ["boom", "💥", "Boom", "drumroll"],
];
const sb = document.createElement("div");
sb.className = "sb";
sb.innerHTML = `<div class="sb-head"><span>// soundboard · plays on this phone</span><button id="sb_close" aria-label="Close soundboard">✕ close</button></div>
  <div class="sb-grid">${SOUNDS.map(([id, em, l], i) => `<button data-i="${i}"><span class="em">${em}</span><span>${l}</span></button>`).join("")}</div>`;
document.body.appendChild(sb);
sb.querySelectorAll("[data-i]").forEach(el => el.addEventListener("click", () => {
  const [file, , , fallback, maxLen] = SOUNDS[+el.dataset.i];
  try {
    if (file === "surprise") SB.playRandom(80, "rnd");
    else if (file === "animals") SB.playRandom(80, "ani");
    else if (file === "awkward") SB.playRandom(60, "awk");
    else SB.playFile(file, maxLen, fallback);
  } catch (e) {}
  el.classList.add("playing"); setTimeout(() => el.classList.remove("playing"), 400);
}));
document.getElementById("sb_close").addEventListener("click", () => sb.classList.remove("open"));

// ---- Christmas songs: played by the YouTube Music app on this phone
const XMAS = [
  ["yXQViqx6GMY", "All I Want for Christmas Is You", "Mariah Carey"], ["E8gmARGvPlI", "Last Christmas", "Wham!"],
  ["1qYz7rfgLWE", "Rockin' Around the Christmas Tree", "Brenda Lee"], ["ZnDmmiiFSUU", "Jingle Bell Rock", "Bobby Helms"],
  ["N8NcQzMQN_U", "Feliz Navidad", "José Feliciano"], ["Rnil5LyK_B0", "Let It Snow!", "Dean Martin"],
  ["AN_R4pR1hck", "Most Wonderful Time of the Year", "Andy Williams"], ["uSjq7x67kzM", "Driving Home for Christmas", "Chris Rea"],
  ["N-PyWfVkjZc", "Merry Christmas Everyone", "Shakin' Stevens"], ["QJ5DOWPGxwg", "Beginning to Look a Lot Like Christmas", "Michael Bublé"],
  ["nlR0MkrRklg", "Santa Tell Me", "Ariana Grande"], ["94Ye-3C1FC8", "Wonderful Christmastime", "Paul McCartney"],
  ["yZGbRrLrb0g", "Happy Xmas (War Is Over)", "John Lennon"], ["XsCbFpn7fDo", "Do They Know It's Christmas?", "Band Aid"],
  ["z1rYmzQ8C9Q", "Christmas Lights", "Coldplay"], ["cglLJJ0Czo8", "Don't Shoot Me Santa", "The Killers"],
  ["w-nse84xIpE", "A Great Big Sled", "The Killers"], ["UymN_kjYeFk", "Boots", "The Killers"],
  ["938GYJjxBeU", "Christmas in L.A.", "The Killers"],
];
const xm = document.createElement("div");
xm.className = "sb xm";
xm.innerHTML = `<div class="sb-head"><span id="xm_msg">// christmas · plays on this phone</span><span class="ctl">
  <button id="xm_pause" aria-label="Play or pause">⏯ play/pause</button><button id="xm_close" aria-label="Close Christmas songs">✕ close</button></span></div>
  <div class="sb-grid"><button data-x="-1"><span class="em">🎲</span><span>Random</span></button>${XMAS.map(([id, t, a], i) =>
    `<button data-x="${i}"><span class="t">${t}</span><span class="a">${a}</span></button>`).join("")}</div>`;
document.body.appendChild(xm);
let xmBag = [], xmLast = -1;
function xmPlay(i) {
  if (i < 0) {  // random: every song once before any repeats
    if (!xmBag.length) xmBag = XMAS.map((_, k) => k).filter(k => k !== xmLast).sort(() => Math.random() - 0.5);
    i = xmBag.pop();
  }
  xmLast = i; xmBag = xmBag.filter(k => k !== i);
  const [id, title] = XMAS[i], app = window.DeskPad, msg = document.getElementById("xm_msg");
  if (app && !app.playMusic) { msg.textContent = "// update the phone app first"; return; }
  xm.querySelectorAll("[data-x]").forEach(el => el.classList.toggle("playing", +el.dataset.x === i));
  msg.textContent = "// " + title.toLowerCase();
  if (app && app.canFollowSongs) {
    if (!app.canFollowSongs()) msg.textContent = "// needs notification access to play on";
    app.playMusic(id, title);
  } else if (app) app.playMusic(id);
  else location.href = "https://music.youtube.com/watch?v=" + id;
}
window.xmNext = () => xmPlay(-1);  // called by the phone app when a song ends
xm.querySelectorAll("[data-x]").forEach(el => el.addEventListener("click", () => xmPlay(+el.dataset.x)));
document.getElementById("xm_pause").addEventListener("click", () => { if (window.DeskPad && window.DeskPad.musicPause) window.DeskPad.musicPause(); });
document.getElementById("xm_close").addEventListener("click", () => xm.classList.remove("open"));

// ---- volume bar (thin strip along the top)
const vbar = document.createElement("section");
vbar.className = "vbar";
vbar.innerHTML = `<button id="v_down" aria-label="Volume down">${svg("vdown")}</button>
  <div class="v-track" id="v_track" role="slider" aria-label="Volume" aria-valuemin="0" aria-valuemax="100">
    <div class="v-fill" id="v_fill"></div><div class="v-knob" id="v_knob"></div></div>
  <button id="v_up" aria-label="Volume up">${svg("vup")}</button>
  <span class="v-num" id="v_num">–</span>
  <button id="v_mute" aria-label="Mute">${svg("vmute")}</button>`;
pad.appendChild(vbar);
const V = {vol: null, muted: false, touchedAt: 0, lastSent: 0, timer: null};
function drawVol() {
  const v = V.vol == null ? 0 : V.vol;
  document.getElementById("v_fill").style.width = v + "%";
  document.getElementById("v_knob").style.left = v + "%";
  document.getElementById("v_num").textContent = V.vol == null ? "–" : (V.muted ? "off" : String(v));
  document.getElementById("v_track").setAttribute("aria-valuenow", v);
  vbar.classList.toggle("muted", V.muted);
  const m = document.getElementById("v_mute");
  m.classList.toggle("muted", V.muted);
}
function sendVol(force) {
  const now = Date.now();
  clearTimeout(V.timer);
  if (force || now - V.lastSent > 150) { V.lastSent = now; send("vol_set:" + V.vol); }
  else V.timer = setTimeout(() => sendVol(true), 150);
}
const track = document.getElementById("v_track");
function volFromEvent(e) {
  const r = track.getBoundingClientRect();
  const x = (e.touches ? e.touches[0].clientX : e.clientX) - r.left;
  V.vol = Math.round(Math.max(0, Math.min(1, x / r.width)) * 100);
  V.muted = false; V.touchedAt = Date.now(); drawVol(); sendVol(false);
}
let dragging = false;
track.addEventListener("pointerdown", e => { dragging = true; try { track.setPointerCapture(e.pointerId); } catch (x) {} volFromEvent(e); });
track.addEventListener("pointermove", e => { if (dragging) volFromEvent(e); });
track.addEventListener("pointerup", e => { dragging = false; sendVol(true); });
track.addEventListener("pointercancel", () => { dragging = false; });
for (const [id, action, delta] of [["v_down", "vol_down", -6], ["v_up", "vol_up", 6], ["v_mute", "vol_mute", 0]]) {
  const el = document.getElementById(id);
  el.addEventListener("click", () => {
    V.touchedAt = Date.now();
    if (delta) { V.vol = Math.max(0, Math.min(100, (V.vol || 0) + delta)); V.muted = false; } else V.muted = !V.muted;
    drawVol(); send(action);
  });
}
function applyVol(s) {
  if (Date.now() - V.touchedAt < 2000) return;  // don't fight the finger
  if (s.volume != null) V.vol = s.volume;
  V.muted = !!s.muted; drawVol();
}

// ---- music widget
const music = document.createElement("section");
music.className = "music";
music.innerHTML = `<div class="m-top"><div class="m-art" id="m_art">${svg("music")}</div>
    <div class="m-txt"><div class="m-title" id="m_title">Nothing playing</div><div class="m-artist" id="m_artist">press play to open youtube music</div></div></div>
  <div><div class="m-bar"><div class="m-fill" id="m_fill"></div></div>
    <div class="m-times"><span id="m_pos">0:00</span><span id="m_dur">0:00</span></div></div>
  <div class="m-ctl">
    <button id="m_prev" aria-label="Previous">${svg("prev")}</button>
    <button id="m_toggle" class="big" aria-label="Play or pause">${svg("playf")}</button>
    <button id="m_next" aria-label="Next">${svg("next")}</button></div>`;
pad.appendChild(music);
for (const [id, action] of [["m_prev", "music_prev"], ["m_toggle", "music_toggle"], ["m_next", "music_next"]]) {
  const el = document.getElementById(id);
  el.addEventListener("click", () => { fire(action, el); if (action === "music_toggle") { M.playing = !M.playing; M.at = Date.now(); drawMusic(); } });
}
const M = {title: "", playing: false, pos: 0, dur: 0, at: Date.now(), art: null};
function fmt(t) { t = Math.max(0, Math.floor(t || 0)); return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0"); }
function drawMusic() {
  const pos = Math.min(M.dur || 0, M.pos + (M.playing ? (Date.now() - M.at) / 1000 : 0));
  document.getElementById("m_fill").style.width = (M.dur ? pos / M.dur * 100 : 0) + "%";
  document.getElementById("m_pos").textContent = fmt(pos);
  document.getElementById("m_dur").textContent = fmt(M.dur);
  document.getElementById("m_toggle").innerHTML = svg(M.playing ? "pausef" : "playf");
}
const HINTS = {not_running: "press play to open youtube music", no_tab: "press play to open youtube music",
  js_off: "in chrome: view › developer › allow javascript from apple events", error: "can't read chrome"};
function applyMusic(m, artData) {
  if (!m) return;
  const t = document.getElementById("m_title"), a = document.getElementById("m_artist"), art = document.getElementById("m_art");
  if (m.error || !m.title) {
    t.textContent = m.error === "js_off" ? "Needs one Chrome setting" : "Nothing playing";
    a.textContent = HINTS[m.error] || HINTS.no_tab;
    a.classList.toggle("hint", m.error === "js_off");
    M.playing = false; M.pos = 0; M.dur = 0;
  } else {
    a.classList.remove("hint");
    t.textContent = m.title;
    a.textContent = m.limited ? "basic mode · chrome blocks scripting" : [m.artist, m.album].filter(Boolean).join(" · ").toLowerCase();
    M.playing = !!m.playing; M.pos = m.pos || 0; M.dur = isFinite(m.dur) ? m.dur : 0;
  }
  M.at = Date.now();
  if (artData) { M.art = artData; }
  else if (!BRIDGE && m.art_id && m.art_id !== M.artId) { M.art = `/art?t=${TOKEN}&id=${m.art_id}`; }
  if (!m.art_id) M.art = null;
  M.artId = m.art_id;
  art.style.backgroundImage = M.art ? `url("${M.art}")` : "";
  art.classList.toggle("has", !!M.art);
  drawMusic();
}
setInterval(drawMusic, 500);

// ---- automatic "Į sveikatą!": the phone app calls these
window.showEar = on => {
  const el = document.getElementById("b_ear"); if (!el) return;
  el.classList.toggle("live", on); el.querySelector(".sub").textContent = on ? "listening" : "off";
};
window.onSneeze = () => {
  try { SB.playRandom(4, "bless_lt", ["Į sveikatą!", "lt-LT"]); } catch (e) {}
  const el = document.getElementById("b_bless_lt"); if (el) flash(el, "ok");
};
pad.style.setProperty("--groups", groups.length + 2);
for (const g of groups) {
  const box = document.createElement("section");
  box.className = "grp";
  pad.appendChild(box);
  const h = document.createElement("h2");
  h.innerHTML = `<span>// ${g.name}</span><span>${String(g.items.length).padStart(2, "0")}</span>`;
  box.appendChild(h);
  const grid = document.createElement("div");
  grid.className = "grid" + (g.items.length === 4 ? " c4" : "");
  box.appendChild(grid);
  const cols = g.items.length <= 3 ? 1 : 2;  // landscape: 1 column for small groups
  grid.style.setProperty("--cols", cols);
  grid.style.setProperty("--rows", Math.ceil(g.items.length / cols));
  for (const b of g.items) {
    const el = document.createElement("button");
    el.id = "b_" + b.id;
    el.innerHTML = svg(b.icon) + `<span class="l">${b.label}</span>`;
    if (b.id === "ear") {
      el.classList.add("ear");
      el.insertAdjacentHTML("beforeend", '<span class="sub">off</span>');
      el.addEventListener("click", () => {
        const app = window.DeskPad;
        if (!app || !app.setSneezeEar) { el.querySelector(".sub").textContent = app ? "update phone app" : "phone app only"; return; }
        app.setSneezeEar(!app.sneezeEar());
      });
      grid.appendChild(el);
      continue;
    }
    if (b.id === "bless_lt" || b.id === "bless_en") {
      el.classList.add("bless");
      const say = b.id === "bless_lt" ? ["Į sveikatą!", "lt-LT"] : ["Bless you!", "en-GB"];
      el.addEventListener("click", () => { try { SB.playRandom(4, b.id, say); } catch (e) {} flash(el, "ok"); });
      grid.appendChild(el);
      continue;
    }
    if (b.id === "xmas") {
      el.classList.add("xmas");
      el.addEventListener("click", () => xm.classList.add("open"));
      grid.appendChild(el);
      continue;
    }
    if (b.id === "soundboard") {
      el.addEventListener("click", () => { sb.classList.add("open"); SB.preload(SOUNDS.map(x => x[0]).filter(f => !["surprise", "animals", "awkward"].includes(f))); });
      grid.appendChild(el);
      continue;
    }
    if (b.id === "love" || b.id === "fact") {
      el.classList.add("msg", b.id);
      el.insertAdjacentHTML("beforeend", '<span class="sub">tap to send</span>');
    }
    if (b.hold) {
      el.classList.add("hold");
      let t = null;
      const stop = () => { clearTimeout(t); t = null; el.classList.remove("holding"); };
      el.addEventListener("pointerdown", () => { stop(); el.classList.add("holding"); t = setTimeout(() => { stop(); fire(b.id, el); }, 800); });
      for (const ev of ["pointerup", "pointerleave", "pointercancel"]) el.addEventListener(ev, stop);
      el.addEventListener("contextmenu", e => e.preventDefault());
    } else {
      el.addEventListener("click", () => fire(b.id, el));
    }
    grid.appendChild(el);
  }
}
// Two transports: the Android app (Bluetooth bridge) or plain HTTP (USB / Wi-Fi).
const BRIDGE = window.DeskPad || null;

async function send(id) {
  if (BRIDGE) { if (!document.body.classList.contains("offline")) BRIDGE.press(id); return; }
  try { await fetch(`/action/${encodeURIComponent(id)}?t=${TOKEN}`, {method: "POST"}); } catch (e) {}
}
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
let offlineTimer = null;
function apply(s) {
  if (!s) {  // link dropped: give it 15 s to come back before dimming (restarts, short Bluetooth blips)
    if (!offlineTimer) offlineTimer = setTimeout(() => document.body.classList.add("offline"), 15000);
    return;
  }
  clearTimeout(offlineTimer); offlineTimer = null;
  document.body.classList.remove("offline");
  applyMusic(s.music, s.art);
  applyVol(s);
  for (const id of ["love", "fact"]) {
    const el = document.getElementById("b_" + id);
    if (!el) continue;
    const ago = (s.sent_ago || {})[id];
    const fresh = ago != null && ago < 120;
    el.querySelector(".sub").textContent = fresh ? (ago < 60 ? `sent ${ago}s ago` : "sent 1 min ago") : "tap to send";
    el.classList.toggle("sent", fresh);
  }
  const mic = document.getElementById("b_mic");
  if (mic) {
    mic.classList.toggle("live", !!s.mic_on); mic.classList.toggle("dead", !s.mic_on);
    mic.querySelector(".l").textContent = s.mic_on ? "Mic live" : "Mic off";
    mic.querySelector("svg").innerHTML = ICONS[s.mic_on ? "mic" : "micoff"];
  }
}
window.onDeskpadStatus = apply;
if (window.DeskPad && window.DeskPad.sneezeEar) showEar(window.DeskPad.sneezeEar());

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
    meta = [{"id": b[0], "label": b[1], "icon": b[2], "group": b[3], "hold": b[0] in HOLD_BUTTONS} for b in BUTTONS]
    return (PAGE.replace("__BUTTONS__", json.dumps(meta, ensure_ascii=False))
                .replace("__ICONS__", json.dumps(LINE_ICONS))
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
        "background_color": "#05060a",
        "theme_color": "#05060a",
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
        if path.startswith("/sounds/") and path.endswith(".mp3"):
            f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds", os.path.basename(path))
            if os.path.isfile(f):
                with open(f, "rb") as fh:
                    return self._send(200, fh.read(), "audio/mpeg")
            return self._send(404, "{}")
        if path.startswith("/fonts/") and path.endswith(".woff2"):
            f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", os.path.basename(path))
            if os.path.isfile(f):
                with open(f, "rb") as fh:
                    return self._send(200, fh.read(), "font/woff2")
            return self._send(404, "{}")
        if path in ("/icon-192.png", "/icon-512.png"):
            return self._send(200, icon(192 if "192" in path else 512), "image/png")
        if not self._authed():
            return self._send(403, "Forbidden — open the URL with ?t=… printed in the terminal", "text/plain")
        if path == "/":
            return self._send(200, render_page(), "text/html")
        if path == "/art":
            if ART["jpeg"]:
                return self._send(200, ART["jpeg"], "image/jpeg")
            return self._send(404, "{}")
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
            from urllib.parse import unquote
            name = unquote(name)
            if name.partition(":")[0] not in ACTIONS:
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
    base, _, arg = name.partition(":")
    fn = ACTIONS.get(base)
    if not fn:
        print(f"  ? unknown button: {name}")
        return False
    try:
        fn(arg) if arg else fn()
        if base != "vol_set":  # the slider sends many of these; keep the log readable
            print(f"{time.strftime('%H:%M:%S')}  ▶ {name}")
        return True
    except Exception as e:
        print(f"  ! {name} failed: {e}")
        return False


BT = {"beat": time.time(), "seen": time.time()}  # last sign of life / last time the phone was connected


def bluetooth_watchdog(tick=5, stuck=75, asleep=45, unseen=300):
    """Restart DeskPad when Bluetooth can no longer be trusted: after the Mac slept, when a Bluetooth
    call hangs, or when the phone hasn't been found for a while (5 min, then 10, 20 … up to 60)."""
    tries = int(os.environ.get("DESKPAD_BT_TRIES", "0"))
    unseen = min(unseen * 2 ** tries, 3600)
    last = time.time()
    while True:
        time.sleep(tick)
        now = time.time()
        why = None
        if now - last > tick + asleep:
            why, tries = "the Mac was asleep", -1
        elif now - BT["beat"] > stuck:
            why = "Bluetooth stopped responding"
        elif now - BT["seen"] > unseen:
            why = "phone not found for a while"
        if BT.get("connected_once"):
            tries = -1 if why != "phone not found for a while" else 0
        last = now
        if why:
            print(f"{time.strftime('%H:%M:%S')}  ↻ {why}: restarting to reconnect…", flush=True)
            os.environ["DESKPAD_BT_TRIES"] = str(min(tries + 1, 5))
            path = os.path.abspath(__file__)
            os.execv(sys.executable, [sys.executable, path] + sys.argv[1:])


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
        BT["beat"] = time.time()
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
            async with BleakClient(device, timeout=15, disconnected_callback=lambda c: loop.call_soon_threadsafe(disconnected.set)) as client:
                print(f"{time.strftime('%H:%M:%S')}  Bluetooth: connected to {device.name or 'phone'} ✔")
                said_looking = False

                def on_press(_char, data):
                    name = bytes(data).decode("utf-8", "ignore").strip()
                    if name:
                        loop.run_in_executor(None, run_action, name)

                await asyncio.wait_for(client.start_notify(BLE_COMMAND, on_press), timeout=15)
                page = base64.b64encode(zlib.compress(render_page().encode("utf-8"), 9)).decode()
                await asyncio.wait_for(send(client, {"type": "page", "z": page}), timeout=30)
                art_sent = None
                while not disconnected.is_set() and client.is_connected:
                    BT["beat"] = BT["seen"] = time.time()
                    BT["connected_once"] = True
                    t0 = time.time()
                    st = await loop.run_in_executor(None, status)
                    if time.time() - t0 > 6:
                        print(f"{time.strftime('%H:%M:%S')}  (slow: reading Mac status took {time.time() - t0:.0f} s)")
                    aid = (st.get("music") or {}).get("art_id")
                    if aid and aid != art_sent and ART["jpeg"] and ART["id"] == aid:
                        st["art"] = "data:image/jpeg;base64," + base64.b64encode(ART["jpeg"]).decode()
                        art_sent = aid
                    # A stale link (phone app restarted, out of range) can hang writes: give up and rescan.
                    await asyncio.wait_for(send(client, {"type": "status", "status": st}), timeout=10)
                    try:
                        await asyncio.wait_for(disconnected.wait(), timeout=3)
                    except asyncio.TimeoutError:
                        pass
        except Exception as e:
            print(f"{time.strftime('%H:%M:%S')}  Bluetooth: connection dropped ({e.__class__.__name__}: {str(e)[:80]}). Retrying…")
        print(f"{time.strftime('%H:%M:%S')}  Bluetooth: phone disconnected.")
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

    watched = [path, os.path.join(repo, "messages.py"), os.path.join(repo, "tools", "sounds.py")]

    def mtimes():
        out = []
        for f in watched:
            try:
                out.append(os.path.getmtime(f))
            except OSError:
                out.append(0)
        return out

    def loop():
        last = mtimes()
        last_pull = 0
        last_adb = 0
        while True:
            time.sleep(1)
            # Every step is guarded: one hung or failed command must never stop auto-update.
            if ADB and time.time() - last_adb > 5:
                last_adb = time.time()
                try:
                    subprocess.run([ADB, "reverse", f"tcp:{PORT}", f"tcp:{PORT}"], capture_output=True, timeout=10)
                except Exception:
                    pass
            if has_git and time.time() - last_pull > PULL_EVERY:
                last_pull = time.time()
                try:
                    r = subprocess.run(["git", "-C", repo, "pull", "--ff-only", "--quiet"],
                                       capture_output=True, text=True, timeout=60)
                    if r.returncode != 0 and r.stderr.strip():
                        print("  ! git pull: " + r.stderr.strip().splitlines()[-1])
                except subprocess.TimeoutExpired:
                    print("  ! git pull took over 60 s (slow network?), will try again")
                except Exception as e:
                    print(f"  ! git pull failed: {e}")
            now = mtimes()
            if now == last:
                continue
            time.sleep(0.5)  # let the write finish
            last = mtimes()
            try:
                for f in watched:
                    if os.path.exists(f):
                        compile(open(f, encoding="utf-8").read(), f, "exec")
            except SyntaxError as e:
                print(f"  ! an updated file has an error, keeping the old version running: {e}")
                continue
            print("\n  ↻ DeskPad updated, restarting…\n")
            os.execv(sys.executable, [sys.executable, path] + sys.argv[1:])

    threading.Thread(target=loop, daemon=True).start()



def music_test():
    """python3 deskpad.py --music-test : explains what the music widget can see."""
    print("1) Chrome running / windows and their URLs:")
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e",
        "var c=Application('Google Chrome'); if(!c.running()) 'Chrome is NOT running'; else "
        "JSON.stringify(c.windows().map(function(w){try{return {title:w.title(), mode:w.mode(), "
        "urls:w.tabs().map(function(t){return t.url()})}}catch(e){return String(e)}}), null, 1)"],
        capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip())
    print("\n2) Raw read of the YouTube Music page:")
    raw = chrome_js(YTM_READ)
    print(raw or "(empty)")
    print("\n3) Processes named like YouTube Music:")
    print(osa('tell application "System Events" to get {name, bundle identifier} of '
              '(every process whose name contains "YouTube")') or "(none)")
    print("\n3b) Buttons in the YouTube Music player bar:")
    print(chrome_js(YTM_BUTTONS) or "(none found)")
    print("\n4) What the widget gets:")
    print(json.dumps(music_state(), indent=1))
    print("\n5) Sending the play/pause media key now (music should start or stop)…")
    try:
        media_key(16)
        print("   sent. Did the music react? If not, Terminal needs Accessibility permission.")
    except Exception as e:
        print("   failed:", e)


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


def keep_awake():
    """Ask macOS not to App-Nap / throttle this process (timers stay on time, Bluetooth stays alive).
    Doesn't stop the Mac itself from sleeping."""
    try:
        from Foundation import NSProcessInfo
        opts = 0x00FFFFFF & ~(1 << 20)  # NSActivityUserInitiated without "prevent idle system sleep"
        opts |= 0xFF00000000            # NSActivityLatencyCritical
        keep_awake.token = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(opts, "DeskPad")
        return True
    except Exception:
        return False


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
    if keep_awake():
        print("  macOS: background throttling off for DeskPad")
    def _sounds():
        try:
            here = os.path.dirname(os.path.abspath(__file__))
            sys.path.insert(0, os.path.join(here, "tools"))
            import sounds as _snd
            _snd.fetch(os.path.join(here, "sounds"), verbose=True)
            _snd.fetch_random(os.path.join(here, "sounds"), verbose=True)
            _snd.fetch_animals(os.path.join(here, "sounds"), verbose=True)
            _snd.fetch_awkward(os.path.join(here, "sounds"), verbose=True)
            try:
                import edge_tts  # noqa: F401
            except ImportError:
                if sys.prefix != getattr(sys, "base_prefix", sys.prefix):  # only inside DeskPad's .venv
                    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "edge-tts"], capture_output=True)
            _snd.fetch_tts(os.path.join(here, "sounds"), verbose=True)
        except Exception as e:
            print(f"  sounds: {e}")
    import threading as _t
    _t.Thread(target=_sounds, daemon=True).start()
    start_generator()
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
        threading.Thread(target=bluetooth_watchdog, daemon=True).start()
        asyncio.run(ble_main())
    except KeyboardInterrupt:
        print("\nStopped.")


def autostart(on=True):
    """python3 deskpad.py --autostart (or --no-autostart): open DeskPad in Terminal at every login.
    It runs inside Terminal on purpose: Terminal already has the Bluetooth, Accessibility and
    Screen Recording permissions. If DeskPad crashes, it is started again."""
    import plistlib
    here = os.path.dirname(os.path.abspath(__file__))
    starter = os.path.expanduser("~/.deskpad-start.command")
    agent = os.path.expanduser("~/Library/LaunchAgents/lt.vaidotas.deskpad.plist")
    if not on:
        for f in (agent, starter):
            if os.path.exists(f):
                os.remove(f)
        print("  DeskPad will no longer start at login.")
        return
    import shlex
    with open(starter, "w") as f:
        f.write("#!/bin/zsh -l\n"
                f"cd {shlex.quote(here)} || exit 1\n"
                "until python3 deskpad.py; do echo '  DeskPad stopped unexpectedly, restarting in 5 s...'; sleep 5; done\n")
    os.chmod(starter, 0o755)
    os.makedirs(os.path.dirname(agent), exist_ok=True)
    with open(agent, "wb") as f:
        plistlib.dump({"Label": "lt.vaidotas.deskpad", "RunAtLoad": True,
                       "ProgramArguments": ["/usr/bin/open", "-a", "Terminal", starter]}, f)
    print("  DeskPad will now start by itself every time you log in.")


def already_running():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as c:
        c.settimeout(1)
        return c.connect_ex(("127.0.0.1", PORT)) == 0


if __name__ == "__main__":
    if "--no-autostart" in sys.argv:
        autostart(False)
        sys.exit()
    if "--autostart" in sys.argv:
        autostart()
        sys.argv.remove("--autostart")
    if "--music-test" not in sys.argv and already_running():
        print("  DeskPad is already running in another Terminal window.")
        sys.exit()
    if "--music-test" in sys.argv:
        music_test()
    else:
        main()
