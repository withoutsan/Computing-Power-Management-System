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
 ran_at timestamptz, seconds numeric, result bigint, CHECK(starts<ends)
);
ALTER TABLE rentals ALTER COLUMN ends DROP NOT NULL;
ALTER TABLE rentals ADD COLUMN IF NOT EXISTS stop_at timestamptz;
DO $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='rentals'::regclass
                AND conname='rentals_reserved_slot_excl') THEN
  ALTER TABLE rentals ADD CONSTRAINT rentals_reserved_slot_excl
   EXCLUDE USING gist(device WITH =, tstzrange(starts,ends,'[)') WITH &&) WHERE (state='reserved');
  ALTER TABLE rentals DROP CONSTRAINT IF EXISTS rentals_device_tstzrange_excl;
 END IF;
END $$;
CREATE INDEX IF NOT EXISTS rentals_renter ON rentals(renter, starts DESC);
CREATE TABLE IF NOT EXISTS bills (
 rental integer PRIMARY KEY REFERENCES rentals, amount numeric(12,2) NOT NULL CHECK(amount>=0),
 created timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS wallet_opened timestamptz NOT NULL DEFAULT now();
ALTER TABLE users ADD COLUMN IF NOT EXISTS opening_balance numeric(12,2) NOT NULL DEFAULT 100.00;
CREATE TABLE IF NOT EXISTS samples (
 rental integer REFERENCES rentals, at timestamptz NOT NULL, cpu integer NOT NULL,
 gpu integer, vram numeric, PRIMARY KEY(rental,at)
);
ALTER TABLE samples ADD COLUMN IF NOT EXISTS memory numeric;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS memory_total numeric;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS vram_total numeric;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS memory_source text
 CHECK (memory_source IN ('instance','simulated','host','unavailable'));
-- Keep historical CPU-only nodes addressable by their existing rental IDs.
ALTER TABLE devices ADD COLUMN IF NOT EXISTS gpu_count integer;
UPDATE devices SET gpu_count=CASE WHEN kind='GPU' THEN 1 ELSE 0 END WHERE gpu_count IS NULL;
ALTER TABLE devices ALTER COLUMN gpu_count SET NOT NULL;
ALTER TABLE devices ALTER COLUMN gpu_count SET DEFAULT 1;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS cpu_model text;
UPDATE devices SET listed=false WHERE gpu_count=0 AND listed;
CREATE TABLE IF NOT EXISTS demo_batches (name text PRIMARY KEY);
ALTER TABLE devices ADD COLUMN IF NOT EXISTS archived boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS gpu_nodes (
 device integer PRIMARY KEY REFERENCES devices, uuid text NOT NULL UNIQUE, seen timestamptz
);
CREATE TABLE IF NOT EXISTS gpu_workspaces (
 rental integer PRIMARY KEY REFERENCES rentals, port integer NOT NULL, token text NOT NULL,
 started timestamptz NOT NULL DEFAULT now()
);
-- A rental owns the running container. The renter and device own its saved files.
CREATE TABLE IF NOT EXISTS gpu_storage (
 renter integer NOT NULL REFERENCES users,
 device integer NOT NULL REFERENCES gpu_nodes(device),
 volume text NOT NULL UNIQUE CHECK(volume ~ '^campus-workspace-[0-9a-f]{32}$'),
 saved_at timestamptz,
 expires_at timestamptz DEFAULT now()+interval '240 hours',
 used_bytes bigint CHECK(used_bytes>=0),
 measured_at timestamptz,
 PRIMARY KEY (renter,device)
);
CREATE INDEX IF NOT EXISTS gpu_storage_expiry ON gpu_storage(expires_at) WHERE expires_at IS NOT NULL;
ALTER TABLE rentals ADD COLUMN IF NOT EXISTS on_demand boolean NOT NULL DEFAULT false;

ALTER TABLE rentals ADD COLUMN IF NOT EXISTS funded_until timestamptz;
ALTER TABLE rentals ADD COLUMN IF NOT EXISTS prepaid numeric(14,2) NOT NULL DEFAULT 0 CHECK (prepaid>=0);
ALTER TABLE rentals ADD COLUMN IF NOT EXISTS stop_reason text
 CHECK (stop_reason IN ('manual','scheduled','insufficient_balance'));
CREATE INDEX IF NOT EXISTS rental_deadlines ON rentals(funded_until,stop_at) WHERE state='reserved';
CREATE TABLE IF NOT EXISTS wallet_accounts (
 user_id integer PRIMARY KEY REFERENCES users, balance numeric(14,2) NOT NULL DEFAULT 0 CHECK (balance>=0),
 updated timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS wallet_transactions (
 id bigserial PRIMARY KEY, user_id integer NOT NULL REFERENCES wallet_accounts,
 rental integer REFERENCES rentals, category text NOT NULL,
 amount numeric(14,2) NOT NULL, description text NOT NULL,
 created timestamptz NOT NULL DEFAULT clock_timestamp(),
 balance_after numeric(14,2) CHECK (balance_after>=0),
 event_key text NOT NULL UNIQUE,
 CHECK ((category IN ('opening','adjustment','income','refund') AND amount>=0)
     OR (category='topup' AND amount>0) OR (category IN ('charge','expense') AND amount<=0)),
 CHECK ((rental IS NULL) = (category IN ('opening','adjustment','topup')))
);
CREATE INDEX IF NOT EXISTS wallet_history ON wallet_transactions(user_id,created DESC,id DESC);
CREATE INDEX IF NOT EXISTS wallet_rental ON wallet_transactions(rental) WHERE rental IS NOT NULL;
