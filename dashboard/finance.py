"""Local household finance storage; amounts are integer CNY cents."""
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path


def amount(value):
    if type(value) is not int or not 0 <= value <= 10**14:
        raise ValueError("invalid amount")
    return value


def day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("invalid date")
    return value


def month(value):
    day(value + "-01")
    return value


def name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
        raise ValueError("invalid name")
    return value.strip()


class Finance:
    def __init__(self, directory):
        self.path = Path(directory) / "finance.sqlite3"
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS category (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL
                    CHECK(kind IN ('asset','liability','income','expense')),
                    name TEXT NOT NULL, UNIQUE(kind,name));
                CREATE TABLE IF NOT EXISTS item (
                    id INTEGER PRIMARY KEY, category INTEGER NOT NULL
                    REFERENCES category(id), name TEXT NOT NULL,
                    UNIQUE(category,name));
                CREATE TABLE IF NOT EXISTS balance (
                    item INTEGER NOT NULL REFERENCES item(id),
                    day TEXT NOT NULL, cents INTEGER NOT NULL CHECK(cents>=0),
                    PRIMARY KEY(item,day));
                CREATE TABLE IF NOT EXISTS budget (
                    category INTEGER NOT NULL REFERENCES category(id),
                    month TEXT NOT NULL, cents INTEGER NOT NULL CHECK(cents>=0),
                    PRIMARY KEY(category,month));
                CREATE TABLE IF NOT EXISTS flow (
                    id INTEGER PRIMARY KEY, category INTEGER NOT NULL
                    REFERENCES category(id), day TEXT NOT NULL,
                    cents INTEGER NOT NULL CHECK(cents>=0), note TEXT NOT NULL);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def add_category(self, kind, label):
        if kind not in ("asset", "liability", "income", "expense"):
            raise ValueError("invalid kind")
        with closing(self.connect()) as db, db:
            return db.execute("INSERT INTO category(kind,name) VALUES (?,?)",
                              (kind, name(label))).lastrowid

    @staticmethod
    def require_kind(db, category, kinds):
        row = db.execute("SELECT kind FROM category WHERE id=?", (category,)).fetchone()
        if not row or row[0] not in kinds:
            raise ValueError("invalid category")

    def add_item(self, category, label):
        with closing(self.connect()) as db, db:
            self.require_kind(db, category, ("asset", "liability"))
            return db.execute("INSERT INTO item(category,name) VALUES (?,?)",
                              (category, name(label))).lastrowid

    def set_balance(self, item, when, cents):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO balance VALUES (?,?,?) ON CONFLICT(item,day) "
                       "DO UPDATE SET cents=excluded.cents", (item, day(when), amount(cents)))

    def set_budget(self, category, period, cents):
        with closing(self.connect()) as db, db:
            self.require_kind(db, category, ("income", "expense"))
            db.execute("INSERT INTO budget VALUES (?,?,?) ON CONFLICT(category,month) "
                       "DO UPDATE SET cents=excluded.cents",
                       (category, month(period), amount(cents)))

    def add_flow(self, category, when, cents, note=""):
        if not isinstance(note, str) or len(note) > 500:
            raise ValueError("invalid note")
        with closing(self.connect()) as db, db:
            self.require_kind(db, category, ("income", "expense"))
            return db.execute("INSERT INTO flow(category,day,cents,note) VALUES (?,?,?,?)",
                              (category, day(when), amount(cents), note)).lastrowid

    def net_worth(self, when):
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT c.kind, SUM(b.cents) FROM balance b
                JOIN item i ON i.id=b.item JOIN category c ON c.id=i.category
                WHERE b.day=(SELECT MAX(x.day) FROM balance x
                             WHERE x.item=b.item AND x.day<=?)
                GROUP BY c.kind
            """, (day(when),)).fetchall()
        totals = dict(rows)
        assets, debts = totals.get("asset", 0), totals.get("liability", 0)
        return {"assets": assets, "liabilities": debts, "net_worth": assets-debts}

    def monthly_report(self, period):
        period = month(period)
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT c.id,c.kind,c.name,
                    COALESCE((SELECT cents FROM budget b WHERE b.category=c.id
                              AND b.month=?),0),
                    COALESCE((SELECT SUM(cents) FROM flow f WHERE f.category=c.id
                              AND substr(f.day,1,7)=?),0)
                FROM category c WHERE c.kind IN ('income','expense')
                ORDER BY c.kind,c.id
            """, (period, period)).fetchall()
        return [dict(zip(("id","kind","name","budget","actual"), row)) for row in rows]
