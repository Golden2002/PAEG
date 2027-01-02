-- Public testing only. Apply to a separate D1 database before deploying.
CREATE TABLE IF NOT EXISTS accounts (
  uid TEXT PRIMARY KEY,
  identifier_tag TEXT NOT NULL UNIQUE,
  password_tag TEXT NOT NULL,
  nickname TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  grade TEXT NOT NULL DEFAULT '',
  answers TEXT NOT NULL DEFAULT '{}',
  created INTEGER NOT NULL,
  touched INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  tag TEXT PRIMARY KEY,
  uid TEXT NOT NULL REFERENCES accounts(uid) ON DELETE CASCADE,
  expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_uid ON sessions(uid);
CREATE INDEX IF NOT EXISTS sessions_expires ON sessions(expires);
CREATE TABLE IF NOT EXISTS attempts (
  network_tag TEXT PRIMARY KEY,
  until_time INTEGER NOT NULL,
  hits INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS stale_profiles ON accounts(touched);
CREATE TABLE IF NOT EXISTS remember (
  uid TEXT PRIMARY KEY REFERENCES accounts(uid) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS practice (
  uid TEXT NOT NULL REFERENCES remember(uid) ON DELETE CASCADE,
  course TEXT NOT NULL,
  outcome TEXT NOT NULL CHECK(outcome IN ('retry','transfer')),
  at INTEGER NOT NULL,
  PRIMARY KEY (uid,course)
);

-- Explicit, separate consent for classroom summaries. Revoke by deleting
-- the parent, including when a slow in-flight lesson finishes after opt-out.
CREATE TABLE IF NOT EXISTS study_consent (
  uid TEXT PRIMARY KEY REFERENCES accounts(uid) ON DELETE CASCADE,
  generation TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS study_notes (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL REFERENCES study_consent(uid) ON DELETE CASCADE,
  subject TEXT NOT NULL,
  note TEXT NOT NULL,
  at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS study_latest ON study_notes(uid, at DESC, id DESC);
CREATE TABLE IF NOT EXISTS inference_usage (
  bucket TEXT PRIMARY KEY, until_time INTEGER NOT NULL, hits INTEGER NOT NULL
);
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
-- Private teaching observations inherit the lifetime of their source.
CREATE TABLE IF NOT EXISTS study_effects (
  note_id INTEGER PRIMARY KEY REFERENCES study_notes(id) ON DELETE CASCADE,
  lesson TEXT NOT NULL CHECK(length(lesson) BETWEEN 1 AND 96),
  move TEXT NOT NULL CHECK(move IN ('normal','probe','bridge','release')),
  feedback TEXT NOT NULL CHECK(feedback IN ('none','observed','counter'))
);
