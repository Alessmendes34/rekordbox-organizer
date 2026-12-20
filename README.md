# rekordbox-organizer

A Claude skill that gets your Rekordbox library set-ready:

- **Energy ratings (1–7)** from the actual audio, written into Rekordbox as My Tags.
  Filter warm-up (2–3), peak time (6–7) and closing tracks in seconds.
- **Duplicate finder**: same song imported twice, best-quality copy listed first.
- **Quality check**: measures each file's frequency cutoff (what you'd eyeball in Spek)
  and flags low-bitrate and fake-lossless files, with spectrogram images.

Everything runs locally. Your music never leaves your computer.

## Install

**Claude Code**
```bash
git clone https://github.com/Alessmendes34/rekordbox-organizer ~/.claude/skills/rekordbox-organizer
```
Then ask Claude: *"Rate the energy of my Rekordbox tracks"* or *"find low quality files in my rekordbox"*.

**Requirements:** Rekordbox 6 or 7 (macOS/Windows), Python 3.10+, ffmpeg.
Claude sets up the Python packages for you (`scripts/requirements.txt`).

## Safety

- Analysis reads a **copy** of your library, so it's safe with Rekordbox open.
- Writing tags requires Rekordbox to be **closed**, always does a dry run first, and
  **backs up `master.db`** to a `backup_before_energy_*` folder before changing anything.
- It never deletes files or library entries.

To restore: quit Rekordbox and copy the files from the backup folder back into your
Rekordbox folder.

## How energy is scored

Six features per track: loudness, sustain (how much of it stays near peak level),
kick/bass punch, percussive density, brightness and BPM. Each track is ranked
against the rest of your library, so **7 = your biggest bangers**. Weights and the
level distribution are at the top of `scripts/analyze_energy.py` if you want to tune them.

## Credits

Built on [pyrekordbox](https://github.com/dylanljones/pyrekordbox) (MIT).
Not affiliated with AlphaTheta / Pioneer DJ. Use at your own risk, and keep backups.

## License

MIT
