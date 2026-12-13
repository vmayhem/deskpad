# DeskPad

An old phone (Samsung Galaxy J5) as a button pad for my Mac.

| File | What |
|---|---|
| `deskpad.py` | Mac side: button actions, Bluetooth link to the phone app, and a web version (USB / Wi-Fi). |
| `android/` | Phone app. Built by GitHub Actions on every change, published as release `android-latest`. |
| `DeskPadApp.swift` | Old iPhone experiment (not in use). |

## Run on the Mac

```
python3 -m pip install --user bleak   # once, for Bluetooth
cd ~/deskpad && python3 deskpad.py
```

The script pulls from GitHub every 10 s and restarts itself when `deskpad.py` changes.
Over Bluetooth it re-sends the page on reconnect, so design changes reach the phone automatically.

## Install / update the phone app (phone plugged in)

```
curl -L -o /tmp/deskpad.apk https://github.com/vmayhem/deskpad/releases/download/android-latest/deskpad.apk && adb install -r /tmp/deskpad.apk
```

The access key for the web version lives in `~/.deskpad_token` and is never committed.
