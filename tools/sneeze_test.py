#!/usr/bin/env python3
"""Checks the sneeze detector against real recordings (ESC-50, used for testing only, never shipped).
    python3 tools/sneeze_test.py yamnet.tflite ESC-50-folder
"""
import csv, sys, time, zipfile
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from ai_edge_litert.interpreter import Interpreter

model, esc = sys.argv[1:3]
z = zipfile.ZipFile(model)
labels = z.read(z.namelist()[0]).decode().splitlines()
idx = {n: labels.index(n) for n in ("Sneeze", "Cough", "Speech", "Laughter", "Clapping", "Throat clearing", "Sniff")}
it = Interpreter(model, num_threads=2); it.allocate_tensors()
i, o = it.get_input_details()[0], it.get_output_details()[0]
print("input", i["shape"], i["dtype"], "output", o["shape"], idx)
W, H = 15600, 4000
rng = np.random.default_rng(0)
res = {}; n = 0; t = time.time()
for r in csv.DictReader(open(esc + "/meta/esc50.csv")):
    c = r["category"]
    x, sr = sf.read(f"{esc}/audio/{r['filename']}")
    x = resample_poly(x, 160, 441).astype("f4")
    levels = [("near", 1.0, 0.0)]
    if c in ("sneezing", "coughing", "laughing", "clapping", "breathing", "footsteps", "door_wood_knock", "mouse_click", "keyboard_typing"):
        levels.append(("far", 0.08, 0.002))
    elif int(r["fold"]) > 2:
        continue
    for tag, g, nz in levels:
        y = x * g + rng.normal(0, nz, len(x)).astype("f4") if nz else x
        y = np.concatenate([np.zeros(W - H, "f4"), y, np.zeros(W, "f4")])
        s = []
        for k in range(0, len(y) - W, H):
            w = y[k:k + W]; peak = float(np.abs(w).max())  # same loudness boost as the app
            if peak < 0.012:
                s.append(np.zeros(len(idx), "f4")); continue
            w = w * min(20.0, 0.7 / peak)
            it.set_tensor(i["index"], w.reshape(i["shape"]).astype("f4")); it.invoke(); n += 1
            s.append(it.get_tensor(o["index"])[0][list(idx.values())])
        res.setdefault((c, tag), []).append(np.array(s))
print(f"{(time.time() - t) / n * 1000:.1f} ms per check")
def fires(s, th, need, dom):
    v = s[:, 0]; ok = (v >= th) & (v >= s[:, [1, 3]].max(1) * dom)
    return any(ok[k:k + need].all() for k in range(len(ok) - need + 1))
for dom in (0, 1.0):
    for need in (1, 2):
        for th in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6):
            q = {k: sum(fires(s, th, need, dom) for s in v) for k, v in res.items()}
            other = {k[0] + "/" + k[1]: q[k] for k in q if k[0] not in ("sneezing", "coughing") and q[k]}
            tot = sum(len(v) for k, v in res.items() if k[0] not in ("sneezing", "coughing"))
            print(f"dom={dom} need={need} th={th}: sneeze near {q[('sneezing','near')]}/40 far {q[('sneezing','far')]}/40 | "
                  f"cough {q[('coughing','near')]},{q[('coughing','far')]}/40 | other {sum(other.values())}/{tot} {other}")
