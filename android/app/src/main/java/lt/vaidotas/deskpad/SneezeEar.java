package lt.vaidotas.deskpad;

import android.content.res.AssetFileDescriptor;
import android.content.res.AssetManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.SystemClock;

import org.tensorflow.lite.Interpreter;

import java.io.FileInputStream;
import java.nio.MappedByteBuffer;
import java.nio.channels.FileChannel;

/**
 * Listens for sneezes with Google's YAMNet sound model, entirely on this phone.
 * Audio only ever lives in a one-second buffer in memory: never saved, never sent anywhere.
 * Settings (threshold, loudness boost, overlap) match tools/sneeze_test.py.
 */
class SneezeEar extends Thread {
    interface Callback { void onSneeze(); void onError(String why); }

    private static final int RATE = 16000, WINDOW = 15600, HOP = 4000;
    private static final int COUGH = 42, SNEEZE = 44, LAUGHTER = 13, CLASSES = 521;
    private static final float THRESHOLD = 0.3f, SILENCE = 0.012f;
    private static final long COOLDOWN_MS = 5000; // also stops our own answer from being heard as a sneeze

    private final AssetManager assets;
    private final Callback callback;
    private volatile boolean running = true;

    SneezeEar(AssetManager assets, Callback callback) {
        super("sneeze-ear");
        this.assets = assets;
        this.callback = callback;
    }

    void stopListening() { running = false; }

    @Override
    public void run() {
        AudioRecord mic = null;
        Interpreter model = null;
        try {
            AssetFileDescriptor fd = assets.openFd("yamnet.tflite");
            FileInputStream in = new FileInputStream(fd.getFileDescriptor());
            MappedByteBuffer file = in.getChannel().map(FileChannel.MapMode.READ_ONLY, fd.getStartOffset(), fd.getDeclaredLength());
            in.close();
            fd.close();
            model = new Interpreter(file, new Interpreter.Options().setNumThreads(2));

            int min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            mic = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, Math.max(min, RATE * 2 * 2));
            if (mic.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException("microphone unavailable");
            mic.startRecording();

            short[] hop = new short[HOP];
            float[] window = new float[WINDOW], input = new float[WINDOW];
            float[][] scores = new float[1][CLASSES];
            long quietUntil = 0;
            while (running) {
                int got = 0;
                while (got < HOP && running) {
                    int n = mic.read(hop, got, HOP - got);
                    if (n < 0) throw new IllegalStateException("microphone stopped (" + n + ")");
                    got += n;
                }
                System.arraycopy(window, HOP, window, 0, WINDOW - HOP);
                float peak = 0;
                for (int i = 0; i < HOP; i++) window[WINDOW - HOP + i] = hop[i] / 32768f;
                for (float v : window) peak = Math.max(peak, Math.abs(v));
                if (peak < SILENCE || SystemClock.elapsedRealtime() < quietUntil) continue;
                float gain = Math.min(20f, 0.7f / peak);
                for (int i = 0; i < WINDOW; i++) input[i] = window[i] * gain;
                model.run(input, scores);
                float[] s = scores[0];
                if (running && s[SNEEZE] >= THRESHOLD && s[SNEEZE] >= s[COUGH] && s[SNEEZE] >= s[LAUGHTER]) {
                    quietUntil = SystemClock.elapsedRealtime() + COOLDOWN_MS;
                    callback.onSneeze();
                }
            }
        } catch (Throwable e) {
            if (running) callback.onError(String.valueOf(e.getMessage()));
        } finally {
            try { if (mic != null) { mic.stop(); mic.release(); } } catch (Exception ignored) { }
            if (model != null) model.close();
        }
    }
}
