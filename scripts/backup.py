"""Back up or restore one Family OS database and its photos folder.

    python -m scripts.backup --db data/family_os.db --dest D:/family-os-backups
    python -m scripts.backup --db data/family_os.db --restore D:/family-os-backups/family-os-20261110-030000

Safe while the app is running. Restore never overwrites: move the damaged
database and photos folder aside first. Copies are not encrypted.
"""
import argparse
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

PREFIX = 'family-os-'


def photos_dir(db: Path) -> Path:
    return db.parent / (db.stem + '-photos')


def backup(db: Path, dest: Path, keep: int = 14) -> Path:
    if not db.is_file():
        raise SystemExit(f'No database at {db}. Nothing was backed up.')
    target = dest / (PREFIX + datetime.now().strftime('%Y%m%d-%H%M%S'))
    target.mkdir(parents=True)
    source = sqlite3.connect(f'file:{db.as_posix()}?mode=ro', uri=True)
    copy = sqlite3.connect(target / db.name)
    try:
        source.backup(copy)  # consistent snapshot even while the app writes
        if copy.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise SystemExit(f'Backup at {target} failed its integrity check. Older backups were kept.')
    finally:
        source.close(); copy.close()
    if photos_dir(db).is_dir():
        shutil.copytree(photos_dir(db), target / photos_dir(db).name)
    # Remove only this tool's own older folders, and only after a good backup.
    for old in sorted(p for p in dest.iterdir() if p.is_dir() and p.name.startswith(PREFIX))[:-keep]:
        shutil.rmtree(old)
    return target


def restore(folder: Path, db: Path) -> None:
    saved = folder / db.name
    if not saved.is_file():
        raise SystemExit(f'{folder} holds no backup of {db.name}. Nothing was restored.')
    existing = [p for p in (db, photos_dir(db)) if p.exists()]
    if existing:
        raise SystemExit('Restore will not overwrite ' + ' or '.join(str(p) for p in existing) + '. Move them aside first.')
    db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(saved, db)
    # ponytail: photo rows hold absolute paths, so restore to the original
    # database location; store relative paths if moving computers matters.
    if (folder / photos_dir(db).name).is_dir():
        shutil.copytree(folder / photos_dir(db).name, photos_dir(db))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--dest', type=Path, help='folder that collects backups, ideally on another drive')
    parser.add_argument('--keep', type=int, default=14)
    parser.add_argument('--restore', type=Path, help='one backup folder to restore from')
    args = parser.parse_args()
    if args.restore:
        restore(args.restore, args.db)
        print(f'Restored {args.db} from {args.restore}')
    elif args.dest and args.keep >= 1:
        print(f'Backed up to {backup(args.db, args.dest, args.keep)}')
    else:
        parser.error('Give --dest (with --keep of at least 1) to back up, or --restore to restore.')


if __name__ == '__main__':
    main()
