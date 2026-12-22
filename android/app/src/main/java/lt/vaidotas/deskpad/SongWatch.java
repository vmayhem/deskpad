package lt.vaidotas.deskpad;

/** Decides, from what YouTube Music reports once a second, when our song has started and ended. */
class SongWatch {
    static final int WAIT = 0, STARTED = 1, PLAYING = 2, ENDED = 3, LEFT = 4;
    private static final long NEAR_END_MS = 12000;

    private final String want;
    private boolean matched = false;
    private String track = "";
    private long remaining = Long.MAX_VALUE;
    private int idleAtEnd = 0;

    SongWatch(String title) { want = norm(title); }

    static String norm(String s) {
        return s == null ? "" : s.toLowerCase(java.util.Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]", "");
    }

    /** dur / pos in ms; dur <= 0 when unknown. */
    int update(String title, String artist, long pos, long dur, boolean playing) {
        String t = norm(title), now = t + "|" + norm(artist);
        long left = dur > 0 ? dur - pos : Long.MAX_VALUE;
        if (!matched) {
            if (!playing || want.isEmpty() || !t.contains(want)) return WAIT;
            matched = true;
            track = now;
            remaining = left;
            return STARTED;
        }
        if (t.isEmpty()) return PLAYING; // nothing reported for a moment
        boolean nearEnd = remaining <= NEAR_END_MS;
        if (nearEnd && (!now.equals(track) || left > remaining + NEAR_END_MS)) return ENDED;
        if (!t.contains(want)) return dur > 0 && remaining == Long.MAX_VALUE ? ENDED : LEFT; // changed mid-song by hand
        track = now;
        remaining = left;
        idleAtEnd = !playing && left <= 3000 ? idleAtEnd + 1 : 0; // stopped on the last second
        return idleAtEnd >= 3 ? ENDED : PLAYING;
    }
}
