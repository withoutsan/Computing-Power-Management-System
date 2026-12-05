CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE TABLE IF NOT EXISTS users (
 id serial PRIMARY KEY, name text UNIQUE NOT NULL, password text NOT NULL,
 admin boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS sessions (
 token text PRIMARY KEY, user_id integer REFERENCES users NOT NULL, expires timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
 id serial PRIMARY KEY, owner integer REFERENCES users NOT NULL, model text NOT NULL,
 kind text NOT NULL CHECK (kind IN ('GPU','CPU')), cores integer NOT NULL CHECK(cores>0),
 memory integer NOT NULL CHECK(memory>0), vram integer NOT NULL CHECK(vram>=0),
 price numeric(10,2) NOT NULL CHECK(price>0), opens timestamptz NOT NULL, closes timestamptz NOT NULL,
 listed boolean NOT NULL DEFAULT true, CHECK(opens<closes)
);
CREATE INDEX IF NOT EXISTS devices_market ON devices(kind,price) WHERE listed;
CREATE TABLE IF NOT EXISTS rentals (
 id serial PRIMARY KEY, device integer REFERENCES devices NOT NULL, renter integer REFERENCES users NOT NULL,
 starts timestamptz NOT NULL, ends timestamptz NOT NULL, rate numeric(10,2) NOT NULL,
 state text NOT NULL DEFAULT 'reserved' CHECK(state IN ('reserved','done','cancelled')),
 ran_at timestamptz, seconds numeric, result bigint, CHECK(starts<ends),
 EXCLUDE USING gist(device WITH =, tstzrange(starts,ends,'[)') WITH &&) WHERE (state <> 'cancelled')
);
CREATE INDEX IF NOT EXISTS rentals_renter ON rentals(renter, starts DESC);
CREATE TABLE IF NOT EXISTS bills (
 rental integer PRIMARY KEY REFERENCES rentals, amount numeric(12,2) NOT NULL CHECK(amount>=0),
 created timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS samples (
 rental integer REFERENCES rentals, at timestamptz NOT NULL, cpu integer NOT NULL,
 gpu integer, vram numeric, PRIMARY KEY(rental,at)
);
