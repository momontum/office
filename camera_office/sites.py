"""Keep 6.0 data in place. Additional ledgers have independent databases and photo trees."""
from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4, UUID

from .ledger import Ledger
from .relay import Pairing
from .secrets_win import reveal, seal


class Sites:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.file = root / "sites.sqlite3"
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS sites(
                id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, original INTEGER,
                selected INTEGER, pairing BLOB)""")
            if not db.execute("SELECT 1 FROM sites LIMIT 1").fetchone():
                db.execute("INSERT INTO sites VALUES(?, '默认厂区', 1, 1, NULL)", (uuid4().hex,))
            self.current = db.execute("SELECT id FROM sites WHERE selected=1").fetchone()[0]

    def names(self):
        with closing(sqlite3.connect(self.file)) as db:
            return dict(db.execute("SELECT id,name FROM sites ORDER BY rowid"))

    @property
    def name(self):
        return self.names()[self.current]

    def save(self, name, *, rename=False):
        name = name.strip()
        if not 1 <= len(name) <= 32:
            raise ValueError("厂区名称须为 1 至 32 个字符")
        key = self.current if rename else uuid4().hex
        try:
            with closing(sqlite3.connect(self.file)) as db, db:
                if rename:
                    db.execute("UPDATE sites SET name=? WHERE id=?", (name, key))
                else:
                    db.execute("INSERT INTO sites VALUES(?,?,0,0,NULL)", (key, name))
        except sqlite3.IntegrityError:
            raise ValueError("厂区名称已存在") from None
        return key

    def open(self, key=None):
        key = key or self.current
        with closing(sqlite3.connect(self.file)) as db, db:
            info = db.execute("SELECT original FROM sites WHERE id=?", (key,)).fetchone()
            if not info:
                raise ValueError("找不到该厂区")
            root = self.root if info[0] else self.root / "sites" / UUID(key).hex
            ledger = Ledger(root)
            db.execute("UPDATE sites SET selected=(id=?)", (key,))
        self.current = key
        return ledger

    def save_link(self, pairing):
        if pairing is not None and pairing.site != self.current:
            raise ValueError("配对文件属于其他厂区")
        data = seal(pairing.dump()) if pairing is not None else None
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE sites SET pairing=? WHERE id=?", (data, self.current))

    def link(self):
        with closing(sqlite3.connect(self.file)) as db:
            blob, = db.execute("SELECT pairing FROM sites WHERE id=?", (self.current,)).fetchone()
        if blob is None:
            return None
        return Pairing.load(reveal(blob), self.current)
