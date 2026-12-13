# DeskPad

An old phone as a button pad for my Mac.

- `deskpad.py`: web server and button actions (macOS). Samsung connects over USB with `adb reverse`, so it works with the VPN on.
- `deskpad_ble.py` + `DeskPadApp.swift`: Bluetooth variant for an iPhone (not in use).

## Run

```
adb reverse tcp:8765 tcp:8765 && python3 deskpad.py
```

Phone: `http://localhost:8765/?t=<key>`. The key is in `~/.deskpad_token` (never committed).

The script pulls from GitHub every 10 s and restarts itself when `deskpad.py` changes; the phone page reloads on its own.
