# DeskPad

An old phone (Samsung Galaxy J5) as a button pad for my Mac.

| File | What |
|---|---|
| `deskpad.py` | Mac side: button actions, Bluetooth link to the phone app, and a web version (USB / Wi-Fi). |
| `android/` | Phone app. Built by GitHub Actions on every change, published as release `android-latest`. |
| `DeskPadApp.swift` | Old iPhone experiment (not in use). |

## Run on the Mac

```
# first run sets up .venv with bleak automatically
cd ~/deskpad && python3 deskpad.py
```

The script pulls from GitHub every 10 s and restarts itself when `deskpad.py` changes.
Over Bluetooth it re-sends the page on reconnect, so design changes reach the phone automatically.

## Install / update the phone app (phone plugged in)

```
curl -L -o /tmp/deskpad.apk https://github.com/vmayhem/deskpad/releases/download/android-latest/deskpad.apk && adb install -r /tmp/deskpad.apk
```

The access key for the web version lives in `~/.deskpad_token` and is never committed.

## Music widget (YouTube Music)

Reads the YouTube Music app installed from Chrome (or a music.youtube.com tab). One-time setup in Chrome: **View › Developer › Allow JavaScript from Apple Events**,
and allow Terminal to control Chrome when macOS asks. Controls fall back to the system media keys.
