"""Write energy ratings into Rekordbox as My Tags.

Usage:
  python write_energy_tags.py energy_ratings.csv [--group Energy] [--dry-run]

- Rekordbox must be closed (pyrekordbox refuses to commit while it runs).
- Backs up master.db (+ WAL/SHM) to a timestamped folder next to it first.
- Uses a My Tag column named --group if one exists; otherwise takes over an
  unused column (no tags assigned to any track) and renames it. Rekordbox
  shows 4 My Tag columns, so it never creates a 5th.
- Tags inside the column are the level numbers "1".."N".
- Re-runnable: clears previous energy tags before writing new ones.
"""
import argparse
import csv
import shutil
import sys
from datetime import datetime
from uuid import uuid4

from pyrekordbox import MasterDatabase
from pyrekordbox.masterdb import models as M

from rbcommon import library_dir


def backup():
    src = library_dir()
    dest = src / f"backup_before_energy_{datetime.now():%Y%m%d_%H%M%S}"
    dest.mkdir()
    for f in src.glob("master.db*"):
        shutil.copy2(f, dest / f.name)
    return dest


def pick_column(s, name):
    roots = s.query(M.DjmdMyTag).filter_by(ParentID="root").order_by(M.DjmdMyTag.Seq).all()
    for g in roots:
        if g.Name == name:
            return g
    # Only take over a column the user never set up: named "Untitled..." or
    # with no tags in it, and not assigned to any track. Named columns with
    # tag lists (even unused ones) are the user's plan, so leave them alone.
    for g in roots:
        kids = s.query(M.DjmdMyTag).filter_by(ParentID=g.ID).all()
        used = any(s.query(M.DjmdSongMyTag).filter_by(MyTagID=k.ID).count() for k in kids)
        if not used and (g.Name.lower().startswith("untitled") or not kids):
            return g
    sys.exit(f"No free My Tag column. In Rekordbox, rename one column to '{name}' "
             "(or delete its tags) and run again.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--group", default="Energy")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    ratings = {}
    with open(a.csv) as fh:
        for r in csv.DictReader(fh):
            if r.get("energy"):
                ratings[r["ID"]] = int(r["energy"])
    levels = max(ratings.values())
    print(f"{len(ratings)} rated tracks, levels 1-{levels}")

    if not a.dry_run:
        print("backup:", backup())
    db = MasterDatabase()
    s = db.session
    group = pick_column(s, a.group)
    print(f"using My Tag column '{group.Name}' -> '{a.group}'")
    group.Name = a.group

    tags = {}
    for k in s.query(M.DjmdMyTag).filter_by(ParentID=group.ID).all():
        if k.Name.isdigit() and int(k.Name) <= levels:
            tags[int(k.Name)] = k
        else:
            s.delete(k)  # column was unused, so its leftover tags are safe to drop
    for lvl in range(1, levels + 1):
        if lvl not in tags:
            tags[lvl] = M.DjmdMyTag.create(ID=db.generate_unused_id(M.DjmdMyTag), Seq=lvl,
                                           Name=str(lvl), Attribute=0, ParentID=group.ID,
                                           UUID=str(uuid4()))
            s.add(tags[lvl])
    s.flush()

    ids = [t.ID for t in tags.values()]
    cleared = s.query(M.DjmdSongMyTag).filter(M.DjmdSongMyTag.MyTagID.in_(ids)).delete()
    print("cleared previous energy tags:", cleared)

    valid = {c.ID for c in db.get_content()}
    counts = {}
    for cid, lvl in ratings.items():
        if cid in valid:
            s.add(M.DjmdSongMyTag.create(ID=str(uuid4()), UUID=str(uuid4()),
                                         MyTagID=tags[lvl].ID, ContentID=cid, TrackNo=1))
            counts[lvl] = counts.get(lvl, 0) + 1
    print("tracks per level:", dict(sorted(counts.items())))

    if a.dry_run:
        db.rollback()
        print("dry run: nothing written")
    else:
        db.commit()
        print("committed. Open Rekordbox and check the My Tag panel.")


if __name__ == "__main__":
    main()
