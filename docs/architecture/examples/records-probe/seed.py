# SPDX-License-Identifier: GPL-3.0-or-later
# Synthetic data for the Records R0 probe. Run inside `odoo-bin shell -d <throwaway database>`:
#
#     odoo-bin shell -d turbodoo_r0_19 --addons-path=... < seed.py > keys.json
#
# It creates, in a database made for the probe and dropped afterwards:
#   - a second company, "R0 Company B";
#   - three users: r0_user (internal, company A only), r0_multi (internal, companies A and B) and r0_admin (Settings);
#   - partners whose names start with "R0 Synthetic": a parent with an address, a child, a partner of company B;
#   - API keys for the three users: one with scope "rpc" each, plus one global key (scope NULL) for r0_user.
# It prints the keys as JSON on stdout (keep that file private; the database is dropped at the end).
import json
import sys

env = env  # noqa: F821  (given by odoo-bin shell)
Users = env["res.users"].with_context(no_reset_password=True)
company_a = env.ref("base.main_company")
company_b = env["res.company"].create({"name": "R0 Company B"})
internal = env.ref("base.group_user")
settings = env.ref("base.group_system")
groups_field = "group_ids" if "group_ids" in Users._fields else "groups_id"


def user(login, companies, groups):
    return Users.create({
        "name": login.replace("_", " ").title(), "login": login, "password": login + "-synthetic",
        "company_id": companies[0].id, "company_ids": [(6, 0, [c.id for c in companies])],
        groups_field: [(6, 0, [g.id for g in groups])],
    })


r0_user = user("r0_user", [company_a], [internal])
r0_multi = user("r0_multi", [company_a, company_b], [internal])
r0_admin = user("r0_admin", [company_a, company_b], [internal, settings])

country = env.ref("base.sr", raise_if_not_found=False) or env["res.country"].search([], limit=1)
Partner = env["res.partner"]
parent = Partner.create({"name": "R0 Synthetic Parent", "is_company": True, "street": "1 Synthetic Street",
                         "city": "Testville", "zip": "0000", "country_id": country.id, "company_id": False})
child = Partner.create({"name": "R0 Synthetic Child", "parent_id": parent.id, "type": "contact",
                        "email": "child@example.invalid"})
for n in range(1, 61):  # enough children to page a one2many
    Partner.create({"name": f"R0 Synthetic Child {n:02d}", "parent_id": parent.id, "type": "contact"})
of_b = Partner.create({"name": "R0 Synthetic Partner of B", "company_id": company_b.id})

keys = {}
Keys = env["res.users.apikeys"]
for u in (r0_user, r0_multi, r0_admin):
    keys[u.login] = Keys.with_user(u).sudo()._generate("rpc", "R0 probe (rpc)", None)
try:
    keys["r0_user_global"] = Keys.with_user(r0_user).sudo()._generate(None, "R0 probe (global)", None)
except Exception as exc:  # noqa: BLE001
    keys["r0_user_global"] = None
    keys["r0_user_global_error"] = f"{type(exc).__name__}: {exc}"
env.cr.commit()

json.dump({
    "keys": keys,
    "ids": {"company_a": company_a.id, "company_b": company_b.id, "parent": parent.id, "child": child.id,
            "partner_of_b": of_b.id, "country": country.id, "r0_user": r0_user.id, "r0_multi": r0_multi.id,
            "r0_admin": r0_admin.id},
}, sys.stdout)
print()
