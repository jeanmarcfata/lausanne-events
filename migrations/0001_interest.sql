-- Anonymous "Intéressé·e · Interested" counts (functions/api/[[route]].js), Cloudflare D1 (SQLite).
-- Apply once: Cloudflare dashboard -> Storage & Databases -> D1 -> leplan -> Console -> paste this whole
-- file -> Execute. Running it again changes nothing.

-- One row per (event, device). voter = SHA-256 of the device's random id + the event key: the rows of one
-- device can't be linked together. event_date (from the key): to delete interests in events that are over.
CREATE TABLE IF NOT EXISTS interest (
  event_key  TEXT NOT NULL,
  voter      TEXT NOT NULL,
  event_date TEXT NOT NULL,
  PRIMARY KEY (event_key, voter)
);
CREATE INDEX IF NOT EXISTS interest_by_date ON interest (event_date);

-- Rate limits. k = HMAC of the IP with the day's salt + what is counted ("|h|<hour>" or "|e|<event key>").
-- Raw IPs are never stored. Earlier days' rows are deleted by each day's first request.
CREATE TABLE IF NOT EXISTS rate (
  k   TEXT PRIMARY KEY,
  day TEXT NOT NULL,
  n   INTEGER NOT NULL
);

-- The day's random salt for the IP hashes (made by the day's first request; earlier ones are deleted).
CREATE TABLE IF NOT EXISTS salt (
  day  TEXT PRIMARY KEY,
  salt TEXT NOT NULL
);
