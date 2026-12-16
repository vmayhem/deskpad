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
import urllib.error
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
    ("tada.mp3", "Trumpet fanfare", UNDU),
    ("crickets.mp3", "Crickets singing in a jungle at night", INSECT),
    ("applause.mp3", "Small group cheer and applause", UNDU),
    ("boom.mp3", "Movie trailer epic impact", UNDU),
    ("partyhorn.mp3", "Happy party horn sound", PARTY),
]

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"}
SFX_ID = re.compile(r"active_storage/sfx/(\d+)/")


def get(url, timeout=20, tries=4):
    """GET with retries and gentle pacing (Mixkit throttles rapid bursts)."""
    import time
    for i in range(tries):
        try:
            time.sleep(0.3)
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()
        except urllib.error.HTTPError as e:
            if e.code == 404 or i == tries - 1:
                raise
            time.sleep(3 * (i + 1))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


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


# ---------------------------------------------------------------- "Surprise" pool
# A random mix of short sounds from many Mixkit categories, saved as rnd01.mp3 … rndNN.mp3.
# No alarms or sirens: surprising, not panic-inducing. Missing categories are simply skipped.
RANDOM_COUNT = 80
RANDOM_PAGES = [f"https://mixkit.co/free-sound-effects/{c}/" for c in (
    "funny", "cartoon", "animals", "dog", "cat", "birds", "cow", "farm", "game", "arcade", "magic",
    "laugh", "crowd", "human", "voice", "baby", "whistle", "horn", "car", "bell", "drum", "impact",
    "explosion", "whoosh", "water", "kitchen", "household", "toy", "music", "guitar", "piano",
    "sci-fi", "robot", "monster", "party", "sport", "cheering", "kids")]
RANDOM_MAX_KB, RANDOM_MIN_KB = 110, 5   # ~1–7 s clips


def ids_with_titles(page_html):
    """[(id, title_text)] — the title is the text just before each sound's player on the page."""
    import html as H
    out, seen, last = [], set(), 0
    for m in SFX_ID.finditer(page_html):
        sid = m.group(1)
        if sid not in seen:
            seen.add(sid)
            chunk = re.sub(r"<[^>]+>", " ", page_html[max(last, m.start() - 1500):m.start()])
            out.append((sid, " ".join(H.unescape(chunk).split())[-120:].lower()))
        last = m.end()
    return out


def fetch_pool(dest, prefix, pages, count, per_page=None, max_kb=RANDOM_MAX_KB, label="", verbose=True,
               keyword_pages=(), keywords=()):
    """Download `count` random short clips from `pages` as <prefix>01.mp3 …; at most `per_page`
    from any one page, so the pool stays varied."""
    import random
    os.makedirs(dest, exist_ok=True)
    pat = re.compile(re.escape(prefix) + r"\d\d\.mp3")
    if len([f for f in os.listdir(dest) if pat.fullmatch(f)]) >= count:
        return count
    buckets = []
    for page in pages:
        try:
            ids = list(dict.fromkeys(SFX_ID.findall(get(page).decode("utf-8", "ignore"))))
        except Exception:
            continue
        random.shuffle(ids)
        buckets.append(ids)
    # broad pages: keep only sounds whose title mentions one of the keywords
    for page in keyword_pages:
        try:
            pairs = ids_with_titles(get(page).decode("utf-8", "ignore"))
        except Exception:
            continue
        ids = [sid for sid, t in pairs if any(k in t for k in keywords)]
        random.shuffle(ids)
        if ids:
            buckets.append(ids)
    # round-robin across pages for variety
    order, seen = [], set()
    rounds = 0
    while any(buckets) and (per_page is None or rounds < per_page * 3):
        rounds += 1
        for bkt in buckets:
            if bkt:
                sid = bkt.pop()
                if sid not in seen:
                    seen.add(sid)
                    order.append(sid)
    taken = 0
    for sid in order:
        if taken >= count:
            break
        try:
            data = get(f"https://assets.mixkit.co/active_storage/sfx/{sid}/{sid}-preview.mp3", timeout=15)
        except Exception:
            continue
        if not (RANDOM_MIN_KB * 1024 <= len(data) <= max_kb * 1024):
            continue
        taken += 1
        with open(os.path.join(dest, f"{prefix}{taken:02d}.mp3"), "wb") as f:
            f.write(data)
    if verbose:
        print(f"  sounds: {label or prefix} pool {taken}/{count} (from {len(order)} candidates on {len(buckets)} pages)")
    return taken


def fetch_random(dest, count=RANDOM_COUNT, verbose=True):
    return fetch_pool(dest, "rnd", RANDOM_PAGES, count, label="surprise", verbose=verbose)


# ---------------------------------------------------------------- "Animals" pool
ANIMAL_COUNT = 80
ANIMAL_PAGES = [f"https://mixkit.co/free-sound-effects/{c}/" for c in (
    "animals", "dog", "cat", "birds", "bird", "cow", "farm", "horse", "sheep", "goat", "pig", "chicken",
    "rooster", "duck", "frog", "wolf", "lion", "monkey", "elephant", "owl", "insect", "bee", "crow",
    "seagull", "dolphin", "whale", "bear", "tiger", "parrot", "donkey", "zoo", "jungle")]


def fetch_animals(dest, count=ANIMAL_COUNT, verbose=True):
    # max 4 per category page so it's not all dogs; clips up to ~9 s
    return fetch_pool(dest, "ani", ANIMAL_PAGES, count, per_page=4, max_kb=140, label="animals", verbose=verbose)


# ---------------------------------------------------------------- "Awkward" pool
AWKWARD_COUNT = 60
AWKWARD_PAGES = [f"https://mixkit.co/free-sound-effects/{c}/" for c in (
    "crickets", "cricket", "cough", "throat", "gulp", "burp", "fail", "lose", "game-over", "wrong",
    "error", "sad", "trombone", "record", "scratch", "clock", "tick", "wind", "squeak", "creak",
    "awkward", "silence", "sigh", "yawn", "hiccup", "sneeze", "slurp", "oops")]


AWKWARD_BROAD = [f"https://mixkit.co/free-sound-effects/{c}/" for c in (
    "human", "funny", "cartoon", "game", "voice", "people", "comedy", "mouth", "body", "notification")]
AWKWARD_WORDS = ("cough", "burp", "gulp", "swallow", "fail", "oops", "uh oh", "wrong", "lose", "losing", "sad",
                 "sigh", "yawn", "hiccup", "sneeze", "slurp", "squeak", "creak", "cricket", "awkward", "record",
                 "scratch", "tick", "negative", "error", "buzzer", "trombone", "disappoint", "game over", "throat",
                 "snore", "groan", "hmm", "whistle", "tumbleweed")


def fetch_awkward(dest, count=AWKWARD_COUNT, verbose=True):
    return fetch_pool(dest, "awk", AWKWARD_PAGES, count, per_page=6, max_kb=110, label="awkward", verbose=verbose,
                      keyword_pages=AWKWARD_BROAD, keywords=AWKWARD_WORDS)



# ---------------------------------------------------------------- spoken "bless you" (text-to-speech)
# Microsoft's neural voices (the ones behind Edge "Read aloud"), via the edge-tts package:
# natural-sounding, and they include native Lithuanian voices. gTTS is only a fallback.
# (file, text, voice, rate, pitch)
TTS = [
    ("bless_en01.mp3", "Bless you!", "en-GB-SoniaNeural", "+0%", "+0Hz"),
    ("bless_en02.mp3", "Oh, bless you!", "en-US-GuyNeural", "-5%", "+0Hz"),
    ("bless_en03.mp3", "Bless you, stay healthy!", "en-US-AriaNeural", "+0%", "+2Hz"),
    ("bless_en04.mp3", "Gesundheit!", "en-US-ChristopherNeural", "-5%", "+0Hz"),
    ("bless_lt01.mp3", "Į sveikatą!", "lt-LT-OnaNeural", "+0%", "+0Hz"),
    ("bless_lt02.mp3", "Oi, į sveikatą!", "lt-LT-LeonasNeural", "-5%", "+0Hz"),
    ("bless_lt03.mp3", "Sveikatos!", "lt-LT-OnaNeural", "-5%", "+2Hz"),
    ("bless_lt04.mp3", "Į sveikatą! Nesirk!", "lt-LT-LeonasNeural", "+0%", "+0Hz"),
]


def _edge(text, voice, rate, pitch, path):
    import asyncio
    import edge_tts
    asyncio.run(edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(path))


def _gtts(text, voice, path):
    from gtts import gTTS
    gTTS(text, lang=voice[:2]).save(path)


def fetch_tts(dest, verbose=True):
    try:
        import edge_tts  # noqa: F401
        engine = "edge"
    except ImportError:
        try:
            import gtts  # noqa: F401
            engine = "gtts"
        except ImportError:
            if verbose:
                print("  sounds: no text-to-speech package, skipping spoken 'bless you'")
            return 0
    os.makedirs(dest, exist_ok=True)
    made = 0
    for name, text, voice, rate, pitch in TTS:
        path, src = os.path.join(dest, name), os.path.join(dest, name + ".src")
        tag = f"{engine}:{voice}:{rate}:{pitch}:{text}"
        if os.path.exists(path) and os.path.exists(src) and open(src).read() == tag:
            made += 1
            continue
        try:
            if engine == "edge":
                _edge(text, voice, rate, pitch, path)
            else:
                _gtts(text, voice, path)
            with open(src, "w") as f:
                f.write(tag)
            made += 1
        except Exception as e:
            print(f"  sounds: couldn't make {name} ({e.__class__.__name__}: {e})")
    if verbose:
        print(f"  sounds: spoken 'bless you' {made}/{len(TTS)} ({engine} voices)")
    return made

if __name__ == "__main__":
    dest = sys.argv[1] if len(sys.argv) > 1 else "sounds"
    n, miss = fetch(dest)
    print(f"{n}/{len(MIXKIT)} Mixkit sounds ready")
    fetch_random(dest)
    fetch_animals(dest)
    fetch_awkward(dest)
    fetch_tts(dest)
    sys.exit(1 if miss else 0)
