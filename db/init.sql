-- Banking transfer schema for CockroachDB v23.1.
-- Money lives in accounts, every movement is recorded twice in ledger_entries,
-- and transfers carry the client idempotency key.

CREATE DATABASE IF NOT EXISTS bank;
SET database = bank;

CREATE TABLE IF NOT EXISTS accounts (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner       STRING NOT NULL,
    balance     DECIMAL(14, 2) NOT NULL DEFAULT 0 CHECK (balance >= 0),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX accounts_owner_idx (owner)
);

CREATE TABLE IF NOT EXISTS transfers (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    idempotency_key  STRING NOT NULL UNIQUE,
    from_account     UUID NOT NULL REFERENCES accounts (id),
    to_account       UUID NOT NULL REFERENCES accounts (id),
    amount           DECIMAL(14, 2) NOT NULL CHECK (amount > 0),
    status           STRING NOT NULL DEFAULT 'completed',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT different_accounts CHECK (from_account <> to_account),
    INDEX transfers_from_idx (from_account, created_at),
    INDEX transfers_to_idx (to_account, created_at)
);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    transfer_id  UUID NOT NULL REFERENCES transfers (id),
    account_id   UUID NOT NULL REFERENCES accounts (id),
    direction    STRING NOT NULL CHECK (direction IN ('debit', 'credit')),
    amount       DECIMAL(14, 2) NOT NULL CHECK (amount > 0),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX ledger_account_idx (account_id, created_at),
    INDEX ledger_transfer_idx (transfer_id)
);

-- 20 funded accounts for the demo and the load test.
INSERT INTO accounts (owner, balance)
SELECT 'account-' || i, 1000.00
FROM generate_series(1, 20) AS i
ON CONFLICT DO NOTHING;
