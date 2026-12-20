"""Build set playlists (Warm Up / Peak Time / Closing) from Energy My Tags.

Usage:
  python make_set_playlists.py [--group Energy] [--folder "Energy Sets"]
                               [--warmup 2,3] [--peak 6,7] [--closing 4,5] [--dry-run]

- Run write_energy_tags.py first: this reads the Energy My Tag column.
- Rekordbox must be closed. Backs up master.db first.
- Creates normal playlists (they work on every Rekordbox plan) inside a folder.
  Re-running replaces that folder's playlists with fresh ones.
- Tracks are ordered by energy, then BPM, so each list flows upward.
"""
import argparse
import sys

from pyrekordbox import MasterDatabase
from pyrekordbox.masterdb import models as M

from write_energy_tags import backup


def levels(text):
    return {int(x) for x in text.split(",") if x.strip()}


def read_ids(path):
    with open(path) as fh:
        return {ln.split()[0] for ln in fh if ln.strip() and not ln.startswith("#")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", default="Energy")
    ap.add_argument("--folder", default="Energy Sets")
    ap.add_argument("--warmup", type=levels, default={2, 3})
    ap.add_argument("--peak", type=levels, default={6, 7})
    ap.add_argument("--closing", type=levels, default={5, 6})
    ap.add_argument("--closing-ids", help="text file of hand-picked content IDs for Closing "
                    "(e.g. recognizable vocals/melodies chosen by Claude); one ID per line")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    sets = [("Warm Up", a.warmup, None), ("Peak Time", a.peak, None),
            ("Closing", a.closing, read_ids(a.closing_ids) if a.closing_ids else None)]

    if not a.dry_run:
        print("backup:", backup())
    db = MasterDatabase()
    s = db.session
    group = s.query(M.DjmdMyTag).filter_by(ParentID="root", Name=a.group).one_or_none()
    if group is None:
        sys.exit(f"No My Tag column named '{a.group}'. Run write_energy_tags.py first.")

    # content ID -> energy level
    energy = {}
    for tag in s.query(M.DjmdMyTag).filter_by(ParentID=group.ID):
        if tag.Name.isdigit():
            for st in s.query(M.DjmdSongMyTag).filter_by(MyTagID=tag.ID):
                energy[st.ContentID] = int(tag.Name)
    contents = {c.ID: c for c in db.get_content() if c.ID in energy}

    folder = db.get_playlist(Name=a.folder, Attribute=1).one_or_none()
    if folder is None:
        folder = db.create_playlist_folder(a.folder)
    for child in list(db.get_playlist(ParentID=folder.ID)):
        db.delete_playlist(child)

    for name, lv, only in sets:
        picks = [c for cid, c in contents.items()
                 if energy[cid] in lv and (only is None or cid in only)]
        # Warm Up / Peak build upward; a hand-picked Closing list winds down.
        down = only is not None
        picks.sort(key=lambda c: (energy[c.ID], c.BPM or 0), reverse=down)
        pl = db.create_playlist(name, parent=folder)
        for c in picks:
            db.add_to_playlist(pl, c)
        print(f"{name}: energy {sorted(lv)} -> {len(picks)} tracks")

    if a.dry_run:
        db.rollback()
        print("dry run: nothing written")
    else:
        db.commit()
        print(f"committed. Open Rekordbox: Playlists > {a.folder}")


if __name__ == "__main__":
    main()
