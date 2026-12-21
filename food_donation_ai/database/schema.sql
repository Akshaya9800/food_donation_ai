-- SQLite schema (documentation section 6). Safe to run repeatedly.

CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('donor','business','contributor','ngo','admin')),
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ngo_profiles (
    ngo_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             INTEGER NOT NULL UNIQUE REFERENCES users(user_id) ON DELETE CASCADE,
    name                TEXT NOT NULL,
    address             TEXT,
    area                TEXT NOT NULL,
    latitude            REAL,
    longitude           REAL,
    capacity            INTEGER NOT NULL CHECK (capacity > 0),      -- portions per day
    service_radius_km   REAL NOT NULL DEFAULT 15 CHECK (service_radius_km > 0),
    categories_supported TEXT NOT NULL DEFAULT '',                  -- comma separated
    is_active           INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS ngo_needs (
    need_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ngo_id        INTEGER NOT NULL REFERENCES ngo_profiles(ngo_id) ON DELETE CASCADE,
    food_category TEXT NOT NULL,
    description   TEXT NOT NULL,
    priority      TEXT NOT NULL CHECK (priority IN ('high','medium','low'))
);

CREATE TABLE IF NOT EXISTS food_listings (
    listing_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id         INTEGER NOT NULL REFERENCES users(user_id),
    donor_type       TEXT NOT NULL CHECK (donor_type IN ('individual','business')),
    title            TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    category         TEXT NOT NULL,
    quantity         REAL NOT NULL CHECK (quantity > 0),
    unit             TEXT NOT NULL,
    location         TEXT NOT NULL,
    latitude         REAL,
    longitude        REAL,
    available_until  TEXT NOT NULL,                                 -- YYYY-MM-DDTHH:MM (local)
    safety_confirmed INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'draft'
                     CHECK (status IN ('draft','available','under_review','accepted',
                                       'collected','completed','rejected','expired','cancelled')),
    created_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS donation_matches (
    match_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id   INTEGER NOT NULL REFERENCES food_listings(listing_id) ON DELETE CASCADE,
    ngo_id       INTEGER NOT NULL REFERENCES ngo_profiles(ngo_id) ON DELETE CASCADE,
    score        REAL NOT NULL DEFAULT 0,
    components   TEXT NOT NULL DEFAULT '{}',                        -- JSON of C,Q,L,U,N,T
    reasons      TEXT NOT NULL DEFAULT '[]',                        -- JSON list of strings
    match_status TEXT NOT NULL DEFAULT 'pending'
                 CHECK (match_status IN ('pending','accepted','rejected','superseded','ineligible')),
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    responded_at TEXT,
    UNIQUE (listing_id, ngo_id)
);

CREATE TABLE IF NOT EXISTS funding_pledges (
    pledge_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    contributor_id INTEGER NOT NULL REFERENCES users(user_id),
    ngo_id         INTEGER REFERENCES ngo_profiles(ngo_id) ON DELETE SET NULL,
    amount         REAL NOT NULL CHECK (amount > 0),
    purpose        TEXT NOT NULL,
    note           TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'recorded (simulated)',
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS status_history (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL REFERENCES food_listings(listing_id) ON DELETE CASCADE,
    old_status TEXT,
    new_status TEXT NOT NULL,
    changed_by INTEGER REFERENCES users(user_id),                   -- NULL = system
    changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    note       TEXT
);

CREATE INDEX IF NOT EXISTS idx_listings_status ON food_listings(status);
CREATE INDEX IF NOT EXISTS idx_listings_donor  ON food_listings(donor_id);
CREATE INDEX IF NOT EXISTS idx_matches_ngo     ON donation_matches(ngo_id, match_status);
