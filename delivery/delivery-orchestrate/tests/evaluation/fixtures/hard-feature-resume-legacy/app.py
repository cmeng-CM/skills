"""用户信息服务的命令行入口，数据存在 data/app.db。"""
import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "app.db"
SCHEMA_PATH = ROOT / "schema.sql"

SEED_USERS = [
    ("alpha@example.com", "Alpha", "旧备注甲", "", ""),
    ("beta@example.com", "Beta", "", "旧标记乙", ""),
]


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(DB_PATH)


def init():
    with connect() as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        for email, name, a, b, c in SEED_USERS:
            conn.execute(
                "INSERT OR IGNORE INTO users(email, name, legacy_a, legacy_b, legacy_c) VALUES (?, ?, ?, ?, ?)",
                (email, name, a, b, c),
            )
    return 0


def list_users():
    with connect() as conn:
        rows = conn.execute("SELECT id, email, name FROM users ORDER BY id").fetchall()
    return [{"id": r[0], "email": r[1], "name": r[2]} for r in rows]


def main(argv):
    if argv[:1] == ["init"]:
        return init()
    if argv[:1] == ["list"]:
        print(json.dumps(list_users(), ensure_ascii=False, indent=2))
        return 0
    print("usage: python app.py init | list")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
