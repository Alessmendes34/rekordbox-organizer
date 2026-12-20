"""Find duplicate tracks and low-quality files (Spek-style frequency cutoff).

Usage:
  python quality_and_dupes.py --out quality_report [--db PATH] [--no-spectrograms]

Writes to the output folder:
  quality.csv     every track: format, bitrate, sample rate, cutoff kHz, verdict
  duplicates.csv  groups of entries that look like the same song
  spectrograms/   PNG spectrograms of flagged files, for checking by eye
"""
import argparse
import csv
import json
import os
import re
import subprocess
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from rbcommon import LOSSLESS, open_snapshot, safe_row, track_rows

NFFT = 8192


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                          "-show_entries", "stream=sample_rate,bit_rate,codec_name:format=bit_rate",
                          "-of", "json", path], capture_output=True, timeout=30).stdout
    j = json.loads(out or "{}")
    st = (j.get("streams") or [{}])[0]
    br = st.get("bit_rate") or j.get("format", {}).get("bit_rate") or 0
    return int(st.get("sample_rate") or 44100), int(br) // 1000, st.get("codec_name", "")


def cutoff_khz(path, sr, length):
    """Highest frequency with real content, from 3 x 20 s chunks of the track.

    Lossy encoders low-pass the signal, leaving a cliff where content falls
    far below the midrange. We call the cutoff the last frequency still within
    50 dB of the 2-6 kHz level (MP3 320 ~20 kHz, 128 kbps ~16-18 kHz).
    """
    spec = []
    for frac in (0.3, 0.5, 0.7):
        out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(max(0, length * frac - 10)),
                              "-t", "20", "-i", path, "-vn", "-ac", "1", "-f", "f32le", "-"],
                             capture_output=True, timeout=120).stdout
        y = np.frombuffer(out, np.float32)
        if len(y) < NFFT * 4:
            continue
        n = 1 + (len(y) - NFFT) // (NFFT // 2)
        idx = np.arange(NFFT)[None, :] + (NFFT // 2) * np.arange(n)[:, None]
        spec.append((np.abs(np.fft.rfft(y[idx] * np.hanning(NFFT), axis=1)) ** 2).mean(axis=0))
    if not spec:
        return None
    freqs = np.fft.rfftfreq(NFFT, 1 / sr)
    db = np.convolve(10 * np.log10(np.mean(spec, axis=0) + 1e-20), np.ones(9) / 9, mode="same")
    ref = db[(freqs > 2000) & (freqs < 6000)].mean()
    above = np.where((db > ref - 50) & (freqs > 5000))[0]
    return round(float(freqs[above[-1]]) / 1000, 1) if len(above) else None


def verdict(cut, ext):
    if cut is None:
        return "unknown"
    if cut < 16.0:
        return "bad"            # 128 kbps MP3 or worse
    if cut < 19.0:
        return "fake lossless" if ext in LOSSLESS else "poor"
    if ext in LOSSLESS and cut < 19.8:
        return "fake lossless"  # WAV/FLAC/AIFF converted from a lossy file
    return "ok"


def work(row):
    try:
        sr, br, codec = probe(row["path"])
        cut = cutoff_khz(row["path"], sr, row["length"])
        return {**row, "samplerate": sr, "kbps": br, "codec": codec, "cutoff_khz": cut,
                "verdict": verdict(cut, os.path.splitext(row["path"])[1].lower())}
    except Exception as e:  # noqa: BLE001 - keep scanning, report per file
        return {**row, "verdict": "error", "error": str(e)[:200]}


def spectrogram(args):
    path, png = args
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", path, "-vn",
                    "-lavfi", "showspectrumpic=s=1200x500:legend=1:scale=log", png],
                   capture_output=True, timeout=180)


NOISE = re.compile(r"\((original|extended|club)( mix)?\)|\b(original|extended) mix\b|\[.*?\]")


def norm(s):
    s = NOISE.sub("", (s or "").lower())
    s = re.sub(r"\b(feat|ft)\.?\b.*", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="quality_report")
    ap.add_argument("--db", help="path to master.db (default: auto-detect)")
    ap.add_argument("--no-spectrograms", action="store_true")
    a = ap.parse_args()
    os.makedirs(os.path.join(a.out, "spectrograms"), exist_ok=True)

    rows = [r for r, reason in track_rows(open_snapshot(a.db)) if not reason]
    print(f"scanning {len(rows)} files", flush=True)
    res = []
    with ProcessPoolExecutor(max_workers=os.cpu_count()) as ex:
        for i, r in enumerate(ex.map(work, rows, chunksize=4)):
            res.append(r)
            if i % 200 == 0:
                print(f"{i}/{len(rows)}", flush=True)

    order = {"bad": 0, "fake lossless": 1, "poor": 2, "unknown": 3, "error": 4, "ok": 5}
    res.sort(key=lambda r: (order.get(r["verdict"], 9), r.get("cutoff_khz") or 0))
    cols = ["verdict", "cutoff_khz", "kbps", "samplerate", "codec", "artist", "title", "ID", "path", "error"]
    with open(os.path.join(a.out, "quality.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(safe_row(r) for r in res)

    flagged = [r for r in res if r["verdict"] in ("bad", "poor", "fake lossless")]
    if not a.no_spectrograms:
        jobs = [(r["path"], os.path.join(a.out, "spectrograms", re.sub(
            r"[^\w\- ]+", "_", f"{r['verdict']} - {r['artist']} - {r['title']}")[:150] + ".png"))
            for r in flagged]
        with ProcessPoolExecutor(max_workers=os.cpu_count()) as ex:
            list(ex.map(spectrogram, jobs))

    groups, by_path = defaultdict(list), defaultdict(list)
    for r in res:
        if norm(r["title"]):
            groups[norm(r["artist"]) + "|" + norm(r["title"])].append(r)
        by_path[r["path"]].append(r)
    dupes = [g for g in groups.values() if len(g) > 1]
    dupes += [g for g in by_path.values() if len(g) > 1 and g not in dupes]
    with open(os.path.join(a.out, "duplicates.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["group", "artist", "title", "length_s", "verdict", "cutoff_khz", "kbps", "ID", "path"])
        for gi, g in enumerate(dupes, 1):
            for r in sorted(g, key=lambda r: -(r.get("cutoff_khz") or 0)):
                w.writerow(safe_row([gi, r["artist"], r["title"], r["length"], r["verdict"],
                            r.get("cutoff_khz"), r.get("kbps"), r["ID"], r["path"]]))

    counts = defaultdict(int)
    for r in res:
        counts[r["verdict"]] += 1
    print("verdicts:", dict(counts), "| duplicate groups:", len(dupes), "| flagged:", len(flagged))


if __name__ == "__main__":
    main()
