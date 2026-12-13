#!/usr/bin/env python3
"""
Downloads the Mixkit soundboard sounds (Mixkit Sound Effects Free License: free to use in
projects and apps; not committed to this repo, fetched at build/run time instead).

    python3 tools/sounds.py <destination folder>

Used by the GitHub Actions app build (bundled into the phone app) and by deskpad.py on the Mac
(for the USB / Wi-Fi web version). Already-downloaded files are skipped.
"""

import os
import re
import sys
import urllib.request

FUNNY = "https://mixkit.co/free-sound-effects/funny/"
FUNNY2 = "https://mixkit.co/free-sound-effects/funny/?page=2"
UNDU = "https://mixkit.co/r/undu-sfx"
PARTY = "https://mixkit.co/free-sound-effects/party/"
INSECT = "https://mixkit.co/free-sound-effects/insect/"

# (file name, exact Mixkit title, page that lists it)
MIXKIT = [
    ("rimshot.mp3", "Drum joke accent", FUNNY),
    ("trombone.mp3", "Sad game over trombone", FUNNY),
    ("laugh.mp3", "Crowd laugh", FUNNY),
    ("fart.mp3", "Cartoon strong fart", FUNNY),
    ("boing.mp3", "Boing hit sound", FUNNY),
    ("honk.mp3", "Clown horn at circus", FUNNY),
    ("falling.mp3", "Cartoon falling whistle", FUNNY),
    ("wrong.mp3", "Funny fail low tone", FUNNY),
    ("kiss.mp3", "Cartoon friendly kiss", FUNNY),
    ("tada.mp3", "Trumpet fanfare", UNDU),
    ("crickets.mp3", "Crickets singing in a jungle at night", INSECT),
    ("applause.mp3", "Small group cheer and applause", UNDU),
    ("boom.mp3", "Movie trailer epic impact", UNDU),
    ("partyhorn.mp3", "Happy party horn sound", PARTY),
]

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"}
SFX_ID = re.compile(r"active_storage/sfx/(\d+)/")


def get(url, timeout=20):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def find_id(html, title):
    """The sound id nearest to where the title appears on the page."""
    best = None
    for m in re.finditer(re.escape(title), html, flags=re.I):
        lo, hi = max(0, m.start() - 4000), m.end() + 4000
        for s in SFX_ID.finditer(html, lo, hi):
            d = abs(s.start() - m.start())
            # prefer ids that come after the title (cards put the title above the player)
            d += 0 if s.start() > m.start() else 500
            if best is None or d < best[0]:
                best = (d, s.group(1))
    return best[1] if best else None


def fetch(dest, verbose=True):
    os.makedirs(dest, exist_ok=True)
    pages, ok, missing = {}, 0, []
    for name, title, page in MIXKIT:
        path = os.path.join(dest, name)
        src = path + ".src"  # remembers which Mixkit title the file came from
        same = os.path.exists(src) and open(src).read().strip() == title
        if os.path.exists(path) and os.path.getsize(path) > 1000 and same:
            ok += 1
            continue
        try:
            if page not in pages:
                pages[page] = get(page).decode("utf-8", "ignore")
            sid = find_id(pages[page], title)
            if not sid:
                missing.append(f"{name} (no id for '{title}')")
                continue
            data = get(f"https://assets.mixkit.co/active_storage/sfx/{sid}/{sid}-preview.mp3")
            with open(path, "wb") as f:
                f.write(data)
            with open(src, "w") as f:
                f.write(title)
            ok += 1
            if verbose:
                print(f"  sounds: {name} <- '{title}' (#{sid}, {len(data) // 1024} KB)")
        except Exception as e:
            missing.append(f"{name} ({e.__class__.__name__}: {e})")
    if verbose and missing:
        print("  sounds: could not get " + "; ".join(missing))
    return ok, missing


if __name__ == "__main__":
    n, miss = fetch(sys.argv[1] if len(sys.argv) > 1 else "sounds")
    print(f"{n}/{len(MIXKIT)} Mixkit sounds ready")
    sys.exit(1 if miss else 0)
