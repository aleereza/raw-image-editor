-- Phase 4 (plan §10, ADR 0028): what the app learned in the background, and the owner's answer to it.
-- A learner files a row when it is ready to change something; nothing changes until the owner accepts it.

CREATE TABLE learned (
    id         INTEGER PRIMARY KEY,
    learner    TEXT NOT NULL,                 -- trust: the trust dial
    key        TEXT NOT NULL,                 -- what it is about, such as a kind of decision
    state      TEXT NOT NULL CHECK (state IN ('ready', 'accepted', 'later', 'never', 'withdrawn')),
    title      TEXT NOT NULL,                 -- what it learned, in one sentence with its numbers
    action     TEXT NOT NULL,                 -- what accepting does, in a few words
    evidence   TEXT NOT NULL DEFAULT '{}',    -- the numbers behind it
    change     TEXT NOT NULL DEFAULT '{}',    -- what accepting applies
    seen       TEXT NOT NULL DEFAULT '{}',    -- how much data it had seen; "Not now" waits until this grows
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE INDEX learned_key ON learned (learner, key);
