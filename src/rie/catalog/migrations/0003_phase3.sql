-- Phase 3: Claude Code passes (culling, editing, taste drafting, look variations), response caching, per-burst
-- Claude suggestions, and proposed updates to the owner's taste notes.

CREATE TABLE claude_runs (
    id             INTEGER PRIMARY KEY,
    folder_id      INTEGER REFERENCES folders(id),
    kind           TEXT NOT NULL CHECK (kind IN ('cull', 'edit', 'taste', 'look')),
    prompt_version TEXT NOT NULL,
    model          TEXT,
    state          TEXT NOT NULL CHECK (state IN ('running', 'paused', 'done', 'failed')),
    chunks_done    INTEGER NOT NULL DEFAULT 0,
    chunks_total   INTEGER NOT NULL DEFAULT 0,
    items_done     INTEGER NOT NULL DEFAULT 0,
    items_total    INTEGER NOT NULL DEFAULT 0,
    cached_hits    INTEGER NOT NULL DEFAULT 0,
    usage          TEXT NOT NULL DEFAULT '{}',
    rate_limits    TEXT NOT NULL DEFAULT '[]',
    cost_usd       REAL,
    error          TEXT,
    started_at     TEXT NOT NULL,
    finished_at    TEXT
);
CREATE INDEX claude_runs_folder ON claude_runs (folder_id);

-- Cached Claude answers keyed by (kind, cache_key, prompt_version) so re-runs and resumed runs skip completed work.
CREATE TABLE claude_cache (
    kind           TEXT NOT NULL,
    cache_key      TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    response       TEXT NOT NULL,
    run_id         INTEGER REFERENCES claude_runs(id),
    created_at     TEXT NOT NULL,
    PRIMARY KEY (kind, cache_key, prompt_version)
);

-- Claude's burst-level culling suggestions (kept separately from `suggestions`, which `sort_folder` rebuilds).
CREATE TABLE burst_suggestions (
    burst_id      INTEGER PRIMARY KEY REFERENCES groups(id) ON DELETE CASCADE,
    folder_id     INTEGER NOT NULL REFERENCES folders(id),
    best_image_id INTEGER NOT NULL REFERENCES images(id),
    ranking       TEXT NOT NULL DEFAULT '[]',   -- image ids, best first
    reject_ids    TEXT NOT NULL DEFAULT '[]',   -- image ids Claude would reject
    reason        TEXT NOT NULL,
    source        TEXT NOT NULL,                -- e.g. claude:cull@1
    cache_key     TEXT NOT NULL DEFAULT '',
    run_id        INTEGER REFERENCES claude_runs(id),
    created_at    TEXT NOT NULL
);
CREATE INDEX burst_suggestions_folder ON burst_suggestions (folder_id);

-- Proposed updates to `<data>/taste.md`, drafted by Claude from disagreements or interactive sessions, awaiting review.
CREATE TABLE taste_proposals (
    id         INTEGER PRIMARY KEY,
    folder_id  INTEGER REFERENCES folders(id),
    run_id     INTEGER REFERENCES claude_runs(id),
    text       TEXT NOT NULL,
    examples   TEXT NOT NULL DEFAULT '[]',
    status     TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'dismissed')),
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX taste_proposals_status ON taste_proposals (status);
