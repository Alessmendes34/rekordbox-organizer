"""Rate every track in a Rekordbox library on an energy scale (default 1-7).

Usage:
  python analyze_energy.py --out energy_ratings.csv [--levels 7] [--db PATH]

Read-only: analyzes a snapshot copy of the library. Decodes each file with
ffmpeg and combines six audio features into one score, then ranks tracks
against the rest of the library so the top level holds the biggest tracks.
"""
import argparse
import csv
import os
import subprocess
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from rbcommon import open_snapshot, safe_row, track_rows

SR, NFFT, HOP = 11025, 2048, 1024

WEIGHTS = {
    # Tuned on a ~2600-track house/techno library: kick and flux under-read
    # techno with rolling bass/acid lines, so loudness and sustain lead.
    "loud": 1.2,     # p90 frame RMS (dBFS): mastered loudness
    "sustain": 1.0,  # share of frames within 6 dB of peak: stays loud vs. dynamic
    "kick": 0.7,     # low-band (40-150 Hz) onset strength: kick/bass punch
    "flux": 0.6,     # full-spectrum onset strength: percussive density
    "bright": 0.5,   # spectral centroid: brightness / hats / synth energy
    "bpm": 0.8,      # tempo, clipped to 70-150
}

# Share of the library per level, low to high. Bell-shaped, thin at both ends,
# so the bottom level is truly ambient and the top level is truly the bangers.
DISTRIBUTIONS = {
    5: [0.10, 0.25, 0.35, 0.20, 0.10],
    7: [0.05, 0.10, 0.20, 0.25, 0.20, 0.13, 0.07],
    10: [0.03, 0.05, 0.08, 0.12, 0.15, 0.17, 0.15, 0.12, 0.08, 0.05],
}


def decode(path):
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-vn",
           "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, timeout=180).stdout, np.float32)


def features(path):
    y = decode(path)
    if len(y) < SR * 30:
        return None
    n = 1 + (len(y) - NFFT) // HOP
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(n)[:, None]
    rms_db = 20 * np.log10(np.sqrt(np.mean(y[idx] ** 2, axis=1)) + 1e-9)
    mag = np.abs(np.fft.rfft(y[idx] * np.hanning(NFFT)[None, :], axis=1))
    freqs = np.fft.rfftfreq(NFFT, 1 / SR)

    body = rms_db >= np.median(rms_db)  # skip quiet intros, outros, breakdowns
    flux = np.maximum(np.diff(np.log1p(10 * mag), axis=0), 0).mean(axis=1)
    low = (freqs >= 40) & (freqs <= 150)
    kick = np.maximum(np.diff(np.log1p(10 * mag[:, low].sum(axis=1))), 0)
    cent = (mag * freqs).sum(axis=1) / (mag.sum(axis=1) + 1e-9)
    return {
        "loud": float(np.percentile(rms_db, 90)),
        "sustain": float(np.mean(rms_db >= np.percentile(rms_db, 95) - 6)),
        "kick": float(kick[body[1:]].mean()),
        "flux": float(flux[body[1:]].mean()),
        "bright": float(cent[body].mean()),
    }


def work(row):
    try:
        return row["ID"], features(row["path"]), None
    except Exception as e:  # noqa: BLE001 - one bad file must not stop the run
        return row["ID"], None, str(e)[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="energy_ratings.csv")
    ap.add_argument("--levels", type=int, default=7, choices=sorted(DISTRIBUTIONS))
    ap.add_argument("--db", help="path to master.db (default: auto-detect)")
    ap.add_argument("--rescore", action="store_true",
                    help="re-rank the existing --out CSV instead of re-analyzing audio")
    a = ap.parse_args()
    if a.rescore:
        return rescore(a.out, a.levels)

    db = open_snapshot(a.db)
    items, skipped = [], []
    for row, reason in track_rows(db):
        (skipped if reason else items).append((row, reason))
    rows = {r["ID"]: r for r, _ in items}
    print(f"analyzing {len(rows)} tracks, skipping {len(skipped)}", flush=True)

    with ProcessPoolExecutor(max_workers=os.cpu_count()) as ex:
        for i, (tid, f, err) in enumerate(ex.map(work, list(rows.values()), chunksize=4)):
            rows[tid].update(f or {"error": err or "too short"})
            if i % 200 == 0:
                print(f"{i}/{len(rows)}", flush=True)

    ok = [r for r in rows.values() if "loud" in r]
    score_rows(ok, a.levels)
    write_csv(a.out, rows.values(), skipped)
    print(f"rated {len(ok)}, failed {len(rows) - len(ok)}, skipped {len(skipped)} -> {a.out}")


def score_rows(ok, levels):
    """Combine z-scored features into a score and assign levels by rank."""
    z = {}
    for k in WEIGHTS:
        if k == "bpm":
            # BPM 0 = Rekordbox never analyzed the track: treat as unknown
            # (neutral), not as a very slow tempo.
            raw = np.array([float(r[k] or 0) for r in ok])
            known = raw > 0
            v = np.clip(raw, 70, 150)
            mu, sd = v[known].mean(), v[known].std() + 1e-9
            z[k] = np.where(known, (v - mu) / sd, 0.0)
        else:
            v = np.array([float(r[k]) for r in ok])
            z[k] = (v - v.mean()) / (v.std() + 1e-9)
    score = sum(WEIGHTS[k] * z[k] for k in WEIGHTS)
    ranks = score.argsort().argsort() / max(len(ok) - 1, 1)
    cuts = np.cumsum(DISTRIBUTIONS[levels])
    for r, s, q in zip(ok, score, ranks):
        r["score"] = round(float(s), 3)
        r["energy"] = int(np.searchsorted(cuts, q - 1e-9) + 1)


COLS = ["ID", "energy", "score", "artist", "title", "bpm", "genre",
        "loud", "sustain", "kick", "flux", "bright", "error", "path"]


def write_csv(out, rows, skipped=()):
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(safe_row(r) for r in sorted(rows, key=lambda r: -float(r.get("score") or -99)))
        w.writerows(safe_row({**r, "error": reason}) for r, reason in skipped)


def rescore(path, levels):
    """Re-rank an existing CSV (after tuning WEIGHTS) without re-decoding audio."""
    rows = list(csv.DictReader(open(path)))
    ok = [r for r in rows if r.get("loud")]
    for r in rows:
        r["energy"] = r["score"] = ""
    score_rows(ok, levels)
    write_csv(path, rows)
    print(f"rescored {len(ok)} tracks -> {path}")


if __name__ == "__main__":
    main()
