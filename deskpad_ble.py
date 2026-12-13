#!/usr/bin/env python3
"""
DeskPad over Bluetooth: the Mac side.

Works with the work VPN on, because nothing goes over the network.
Reuses the buttons and actions from deskpad.py (keep both files in one folder).

One-time setup:   python3 -m pip install --user bleak
Run:              python3 deskpad_ble.py
Then open the DeskPad app on the iPhone. It connects by itself.
"""

import asyncio
import json
import time

try:
    from bleak import BleakScanner, BleakClient
except ImportError:
    raise SystemExit("Missing bleak. Run:  python3 -m pip install --user bleak")

import deskpad  # BUTTONS, ACTIONS, status()

SERVICE = "6e1a0001-7b5c-4c1e-9d2a-1f3b5d7c9a01"
COMMAND = "6e1a0002-7b5c-4c1e-9d2a-1f3b5d7c9a01"  # iPhone -> Mac (notify): button id
INBOX = "6e1a0003-7b5c-4c1e-9d2a-1f3b5d7c9a01"    # Mac -> iPhone (write): JSON lines
CHUNK = 180
STATUS_EVERY = 3  # seconds

LAYOUT = [{"id": b[0], "label": b[1], "emoji": b[2], "group": b[3]} for b in deskpad.BUTTONS]


def has_service(device, adv):
    return SERVICE in [u.lower() for u in (adv.service_uuids or [])]


async def send(client, obj):
    data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    for i in range(0, len(data), CHUNK):
        await client.write_gatt_char(INBOX, data[i:i + CHUNK], response=True)


def run_action(name):
    fn = deskpad.ACTIONS.get(name)
    if not fn:
        print(f"  ? unknown button: {name}")
        return
    try:
        fn()
        print(f"{time.strftime('%H:%M:%S')}  ▶ {name}")
    except Exception as e:
        print(f"  ! {name} failed: {e}")


async def session(device):
    loop = asyncio.get_running_loop()
    disconnected = asyncio.Event()

    def on_disconnect(_client):
        loop.call_soon_threadsafe(disconnected.set)

    async with BleakClient(device, disconnected_callback=on_disconnect) as client:
        print(f"Connected to {device.name or 'iPhone'} ✔")

        def on_command(_char, data):
            name = bytes(data).decode("utf-8", "ignore").strip()
            if name:
                loop.run_in_executor(None, run_action, name)

        await client.start_notify(COMMAND, on_command)
        await send(client, {"type": "layout", "buttons": LAYOUT})

        while not disconnected.is_set():
            st = await loop.run_in_executor(None, deskpad.status)
            await send(client, {"type": "status", "status": st})
            try:
                await asyncio.wait_for(disconnected.wait(), timeout=STATUS_EVERY)
            except asyncio.TimeoutError:
                pass
    print("iPhone disconnected.")


async def main():
    print("DeskPad (Bluetooth). Open the DeskPad app on the iPhone. Ctrl+C to stop.\n")
    while True:
        print("Looking for the iPhone…")
        device = await BleakScanner.find_device_by_filter(has_service, timeout=15)
        if not device:
            continue
        try:
            await session(device)
        except Exception as e:
            print(f"Connection dropped ({e.__class__.__name__}: {e}). Retrying…")
        await asyncio.sleep(2)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
