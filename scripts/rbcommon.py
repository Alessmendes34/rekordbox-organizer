"""Shared helpers: locate the Rekordbox library and open a read-only snapshot."""
import os
import shutil
import tempfile
from pathlib import Path

from pyrekordbox import MasterDatabase
from pyrekordbox.config import get_config

AUDIO_EXT = {".wav", ".mp3", ".flac", ".aif", ".aiff", ".m4a"}
LOSSLESS = {".wav", ".flac", ".aif", ".aiff"}


def csv_safe(value):
    """Stop spreadsheet apps from running track metadata as a formula.

    Artist/title tags come from downloaded files; a cell starting with
    = + - @ tab or CR would be executed by Excel/Numbers. Prefix with '.
    Numbers are left alone so numeric columns stay numeric.
    """
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        try:
            float(value)  # e.g. "-2.76" read back from a CSV: keep as number
            return value
        except ValueError:
            return "'" + value
    return value


def safe_row(row):
    if isinstance(row, dict):
        return {k: csv_safe(v) for k, v in row.items()}
    return [csv_safe(v) for v in row]


def library_dir() -> Path:
    """Folder holding master.db (works on macOS and Windows via pyrekordbox)."""
    for key in ("rekordbox7", "rekordbox6"):
        cfg = get_config(key) or {}
        if cfg.get("db_dir"):
            return Path(cfg["db_dir"])
    raise SystemExit("Could not find a Rekordbox 6/7 library on this computer.")


def open_snapshot(db_path: str | None = None) -> MasterDatabase:
    """Copy master.db (+ WAL/SHM) to a temp folder and open the copy.

    Reading a copy means the analysis never locks or touches the live library,
    so it is safe while Rekordbox is open.
    """
    src = Path(db_path).parent if db_path else library_dir()
    tmp = Path(tempfile.mkdtemp(prefix="rb_snapshot_"))
    for f in src.glob("master.db*"):
        shutil.copy2(f, tmp / f.name)
    return MasterDatabase(path=str(tmp / "master.db"))


def track_rows(db: MasterDatabase):
    """Yield (row, skip_reason) for every library entry."""
    for c in db.get_content():
        p = c.FolderPath or ""
        reason = None
        if not p or not os.path.exists(p):
            reason = "missing file"
        elif os.path.splitext(p)[1].lower() not in AUDIO_EXT:
            reason = "not audio"
        elif "/Sampler/" in p or "\\Sampler\\" in p or (c.Length or 0) < 90:
            reason = "sample/short"
        yield {
            "ID": c.ID, "path": p, "title": c.Title or "", "artist": c.ArtistName or "",
            "bpm": (c.BPM or 0) / 100, "length": c.Length or 0,
            "genre": c.Genre.Name if c.Genre else "",
        }, reason
