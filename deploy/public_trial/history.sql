-- Additive migration for the account classroom. No session or profile columns change.
CREATE TABLE IF NOT EXISTS history_policy (
 uid TEXT PRIMARY KEY REFERENCES accounts(uid) ON DELETE CASCADE,
 epoch TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS classrooms (
 uid TEXT NOT NULL REFERENCES history_policy(uid) ON DELETE CASCADE,
 id TEXT NOT NULL,
 version TEXT NOT NULL,
 incarnation TEXT NOT NULL,
 name TEXT NOT NULL,
 pinned INTEGER NOT NULL DEFAULT 0,
 archived INTEGER NOT NULL DEFAULT 0,
 updated INTEGER NOT NULL,
 busy INTEGER NOT NULL DEFAULT 0,
 count INTEGER NOT NULL,
 complete INTEGER NOT NULL,
 body TEXT NOT NULL,
 PRIMARY KEY(uid,id)
);
CREATE INDEX IF NOT EXISTS classroom_recent ON classrooms(uid,updated DESC);
