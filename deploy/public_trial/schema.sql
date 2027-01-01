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
