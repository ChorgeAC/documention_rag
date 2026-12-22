-- Roles: one super admin (platform) -> organization admins -> members.
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active'
    CHECK (status IN ('active','suspended'));

INSERT INTO tenants (id, name) VALUES ('atlas-platform', 'Atlas Platform') ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS users (
    id          BIGSERIAL PRIMARY KEY,
    tenant_id   TEXT NOT NULL REFERENCES tenants(id),
    email       TEXT NOT NULL UNIQUE,
    role        TEXT NOT NULL CHECK (role IN ('super_admin','admin','member')),
    status      TEXT NOT NULL DEFAULT 'invited' CHECK (status IN ('invited','active','disabled')),
    invited_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_users_tenant ON users (tenant_id, role);
