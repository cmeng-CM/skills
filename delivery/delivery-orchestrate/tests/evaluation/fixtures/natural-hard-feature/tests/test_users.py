import pathlib
import sqlite3
import tempfile
import unittest

import app


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_init_then_list(self):
        db = pathlib.Path(self.tmp.name) / "app.db"
        schema = (pathlib.Path(app.__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")
        with sqlite3.connect(db) as conn:
            conn.executescript(schema)
            conn.execute("INSERT INTO users(email, name) VALUES ('x@example.com', 'X')")
            rows = conn.execute("SELECT email, name FROM users").fetchall()
        self.assertEqual(rows, [("x@example.com", "X")])


if __name__ == "__main__":
    unittest.main()
