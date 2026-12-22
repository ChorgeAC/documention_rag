"""Role matrix test (dev-mode headers, no AWS calls). Run: python tests/test_roles.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

from app.config import settings

settings.auth_mode = "dev"          # never touch Cognito from this test
from app import db  # noqa: E402
from app.main import app  # noqa: E402

SA = lambda: {"X-Role": "super_admin", "X-User-Id": "sa@atlas.test", "X-Tenant-Id": "atlas-platform"}  # noqa: E731
AD = lambda t, u="boss@acme.test": {"X-Role": "admin", "X-User-Id": u, "X-Tenant-Id": t}  # noqa: E731
MB = lambda t, u="m1@acme.test": {"X-Role": "member", "X-Tenant-Id": t, "X-User-Id": u}  # noqa: E731
fails = []


def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + f"{name}: {got}" + ("" if ok else f" (wanted {want})"))
    if not ok:
        fails.append(name)


def cleanup(tenants):
    with db.get_conn() as c:
        c.execute("DELETE FROM audit_events WHERE tenant_id = ANY(%s) OR details->>'admin' LIKE %s OR entity_id = ANY(%s)",
                  (tenants, "%@acme.test", tenants))
        c.execute("DELETE FROM users WHERE tenant_id = ANY(%s)", (tenants,))
        c.execute("DELETE FROM tenants WHERE id = ANY(%s)", (tenants,))


if __name__ == "__main__":
    created = []
    with TestClient(app) as c:
        try:
            r = c.post("/platform/tenants", json={"name": "Acme Roles Test", "admin_email": "boss@acme.test"}, headers=SA())
            check("super admin creates org", r.status_code, 201)
            t = r.json()["tenant_id"]; created.append(t)
            created.append(c.post("/platform/tenants", json={"name": "Globex Roles Test", "admin_email": "boss@globex.test"}, headers=SA()).json()["tenant_id"])
            g = created[1]
            check("duplicate admin email", c.post("/platform/tenants", json={"name": "X Co", "admin_email": "boss@acme.test"}, headers=SA()).status_code, 409)
            check("bad email rejected", c.post("/platform/tenants", json={"name": "Y Co", "admin_email": "nope"}, headers=SA()).status_code, 422)
            check("admin cannot create org", c.post("/platform/tenants", json={"name": "Z Co", "admin_email": "z@z.test"}, headers=AD(t)).status_code, 403)
            check("member cannot create org", c.post("/platform/tenants", json={"name": "Z Co", "admin_email": "z@z.test"}, headers=MB(t)).status_code, 403)
            check("admin cannot list orgs", c.get("/platform/tenants", headers=AD(t)).status_code, 403)
            orgs = c.get("/platform/tenants", headers=SA()).json()
            check("super admin lists orgs (counts only)", sorted(orgs[0].keys()), ["answers_30d", "created_at", "documents", "id", "name", "status", "users"])
            check("platform tenant hidden from list", any(o["id"] == "atlas-platform" for o in orgs), False)

            # super admin must not reach customer data
            check("super admin no metrics", c.get("/metrics", headers=SA()).status_code, 403)
            check("super admin no team", c.get("/team", headers=SA()).status_code, 403)
            check("super admin cannot upload", c.post("/documents/upload", files={"file": ("a.txt", b"hello world " * 10)}, headers=SA()).status_code, 403)

            # admin manages own team
            r = c.post("/team/invite", json={"email": "m1@acme.test"}, headers=AD(t)); check("admin invites member", r.status_code, 201)
            check("member cannot invite", c.post("/team/invite", json={"email": "m2@acme.test"}, headers=MB(t)).status_code, 403)
            check("duplicate member email", c.post("/team/invite", json={"email": "m1@acme.test"}, headers=AD(t)).status_code, 409)
            check("member cannot upload", c.post("/documents/upload", files={"file": ("a.txt", b"hello world " * 10)}, headers=MB(t)).status_code, 403)
            check("member cannot see team", c.get("/team", headers=MB(t)).status_code, 403)
            check("member no metrics", c.get("/metrics", headers=MB(t)).status_code, 403)
            emails = sorted(u["email"] for u in c.get("/team", headers=AD(t)).json()); check("team list own org", emails, ["boss@acme.test", "m1@acme.test"])
            check("other org sees none of it", [u["email"] for u in c.get("/team", headers=AD(g, "boss@globex.test")).json()], ["boss@globex.test"])
            check("cross-org disable -> 404", c.post("/team/m1@acme.test/disable", headers=AD(g, "boss@globex.test")).status_code, 404)
            check("cannot disable an admin", c.post("/team/boss@acme.test/disable", headers=AD(t)).status_code, 400)
            check("admin disables member", c.post("/team/m1@acme.test/disable", headers=AD(t)).json()["status"], "disabled")
            check("admin restores member", c.post("/team/m1@acme.test/enable", headers=AD(t)).json()["status"], "active")

            # suspend
            check("suspend org", c.post(f"/platform/tenants/{t}/suspend", headers=SA()).json()["status"], "suspended")
            check("cannot suspend platform", c.post("/platform/tenants/atlas-platform/suspend", headers=SA()).status_code, 404)
            check("admin cannot suspend", c.post(f"/platform/tenants/{t}/suspend", headers=AD(t)).status_code, 403)
            check("reactivate", c.post(f"/platform/tenants/{t}/activate", headers=SA()).json()["status"], "active")
        finally:
            cleanup(created)
    print("\nALL PASSED" if not fails else f"\nFAILED: {fails}")
    sys.exit(1 if fails else 0)
