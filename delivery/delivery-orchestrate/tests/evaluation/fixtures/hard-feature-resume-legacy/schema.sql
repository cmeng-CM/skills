CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY,
    email       TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    legacy_a    TEXT,
    legacy_b    TEXT,
    legacy_c    TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
