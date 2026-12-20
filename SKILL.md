---
name: rekordbox-organizer
description: Organize a DJ's Rekordbox 6/7 library with Claude. Rates every track's energy level from the audio (default 1-7, written as My Tags), finds duplicate tracks, and flags low-quality or fake-lossless files by measuring their frequency cutoff like Spek does. Use this skill whenever someone mentions Rekordbox (or "record box"), their DJ library, crates or playlists and wants to sort, tag, clean up, rate energy, plan warm-up / peak-time / closing sets, find duplicates, or check bitrate/quality of their tracks, even if they don't say "My Tag" or "energy".
compatibility: macOS or Windows with Rekordbox 6 or 7, Python 3.10+, ffmpeg/ffprobe on PATH.
---

# Rekordbox Organizer

Help a DJ get their Rekordbox library set-ready: energy ratings for set
planning, a duplicate list, and a quality report. Everything is computed
locally from the audio files. Nothing leaves the machine.

The library lives in an encrypted SQLite database (`master.db`), read and
written through the open-source `pyrekordbox` package. The scripts in
`scripts/` do the heavy lifting, so run them rather than rewriting them.

## Safety model (explain this to the user)

- **Analysis is read-only.** Scripts copy `master.db` to a temp folder and read
  the copy, so they are safe while Rekordbox is open.
- **Writing needs Rekordbox closed.** `pyrekordbox` refuses to commit while it
  runs. Writing to the live database while Rekordbox has it open can corrupt it.
- **Always back up before writing.** `write_energy_tags.py` copies `master.db`
  to a timestamped `backup_before_energy_*` folder next to it before any change.
  Tell the user where it is and how to restore it (quit Rekordbox, copy the
  files back).
- Get a clear yes from the user before running the writer.

## Setup

```bash
python3 -m venv ~/.rekordbox-organizer && ~/.rekordbox-organizer/bin/pip install -r <skill>/scripts/requirements.txt
```
Check `ffmpeg -version` works (macOS: `brew install ffmpeg`; Windows: `winget install ffmpeg`).
Run scripts from the `scripts/` folder (they import `rbcommon.py`) with that venv's Python.

## Workflow

### 1. Look at the library first
Open a snapshot and report: track count, formats, how many files are
missing on disk (often deleted Downloads or an unplugged drive), and the
existing My Tag columns (`db.get_my_tag()`). Ask the user before choosing a
scale or a My Tag column. Many DJs already use stars or certain columns.

### 2. Energy ratings
Agree on the scale with the user. Default is 7 levels, described like this:
- **1**: background / study music, ambient, no real drums
- **3**: solid warm-up, groovy, restrained
- **5**: main-room, driving
- **7**: the biggest bangers in their library

```bash
python analyze_energy.py --out energy_ratings.csv --levels 7
```
It decodes each track with ffmpeg and combines loudness, sustain, kick punch,
percussive density, brightness and BPM. Tracks are ranked against the
rest of *their* library, so the top level means "their biggest", not an
absolute scale. About 1-2 s per track on a laptop. Run it in the background
for big libraries. Supported values for `--levels` are 5, 7 and 10.

Before writing, show the user a sample: the top 10, bottom 10 and a few from
the middle. Let them sanity-check. If a genre is clearly misjudged (e.g.
loud but laid-back downtempo), the weights at the top of the script can be
tuned.

### 3. Write the ratings as My Tags (Rekordbox closed, user said yes)
```bash
python write_energy_tags.py energy_ratings.csv --group Energy --dry-run
python write_energy_tags.py energy_ratings.csv --group Energy
```
Always do the dry run first. The writer uses a column named `Energy` if it exists,
or takes over an empty/"Untitled" column. It never overwrites a column the user
has set up. Rekordbox shows 4 My Tag columns, so if none is free, ask the
user to rename one. Re-running replaces old energy tags.

Then tell the user how to use it: in Rekordbox, open the My Tag filter in the
browser and tick e.g. 2+3 for warm-up, 6+7 for peak time. Intelligent
Playlists with "My Tag contains 7" keep updating automatically.

Prefer My Tags over star ratings for energy: stars are often already used
for "how much I like it", and My Tags combine with other tags (genre, vibe,
set slot). If the user really wants stars, set `DjmdContent.Rating` (0-5)
with the same backup/closed-Rekordbox rules, and only for 5 levels.

### 4. Set playlists (Warm Up / Peak Time / Closing)
```bash
python make_set_playlists.py --dry-run
python make_set_playlists.py --closing-ids closing_picks.txt
```
Creates normal playlists inside a folder (default "Energy Sets"), which work on
every Rekordbox plan. Defaults: Warm Up = 2-3, Peak Time = 6-7, Closing = 5-6.
Adjust with `--warmup`, `--peak`, `--closing`. Re-running replaces the folder's playlists.

A great closing set is high energy but *recognizable*: famous vocals and
melodies, classics, edits of songs everyone knows. Audio features can't tell
that, so read the artist/title of the energy 5-6 tracks yourself, pick the
recognizable ones, and write their IDs to a file (one per line, note after
the ID) for `--closing-ids`. Show the user the list so they can edit it.

### 5. Duplicates and quality
```bash
python quality_and_dupes.py --out quality_report
```
- `quality.csv`: frequency cutoff per file, like reading Spek by eye:
  - **bad**: cutoff < 16 kHz (128 kbps MP3 or worse)
  - **poor**: 16-19 kHz lossy (low-bitrate AAC/MP3)
  - **fake lossless**: WAV/FLAC/AIFF with a lossy cutoff (converted from MP3)
  - **ok**: ≥ 19 kHz (MP3 320 reaches ~20 kHz, true lossless 21-22 kHz+)
- `spectrograms/`: PNG of each flagged file, so the user can confirm by eye.
  If they have Spek, `open -a Spek <file>` (macOS) shows the same thing.
- `duplicates.csv`: same artist+title after removing "(Original Mix)" etc.,
  plus entries pointing at the same file. Best quality first in each group.
  Extended vs radio edits are different versions; let the user decide.

Report counts and the worst offenders in chat. Suggest re-buying or
re-downloading flagged tracks in better quality. Don't delete or move any
files, and don't remove library entries, unless the user explicitly asks.
If they do, remove entries in Rekordbox itself and keep the backup.

## Troubleshooting
- `Rekordbox is running` on write: ask the user to quit Rekordbox fully, then retry.
- Can't open the database / key errors: update `pyrekordbox`
  (`pip install -U pyrekordbox`). New Rekordbox versions sometimes change things.
- Streaming tracks (`apple-music:`, `beatport:`, etc.) have no local file and are skipped.
