# Multi-tenancy (organizations)

RoleGate can serve several organizations (tenants) from one deployment. A person can belong to more than one
organization and has **one role in each**. Services you build on top of RoleGate read the active organization
from the access token and keep each tenant's data apart.

## The model

| Thing | What it is |
| --- | --- |
| Organization | A tenant: `name`, unique `slug`, `is_active`. |
| Membership | One person in one organization, with one role. Unique per (organization, person). |
| Organization role | An ordinary RoleGate role that is handed out through memberships. Its permissions count only in that organization. Starter roles: `org_owner`, `org_admin`, `org_member`. |
| Global role | The roles RoleGate already had. They apply everywhere, in every organization and with no organization. |
| Active organization | The one the current access token is for. Switching gets a new token. |

**Effective permissions = global permissions + the role's permissions in the active organization.**
A person who belongs to no organization sees no change at all.

### Starter roles

| Permission | org_owner | org_admin | org_member |
| --- | :-: | :-: | :-: |
| `members:read` (see who is in it) | yes | yes | yes |
| `members:manage` (add, change roles, remove) | yes | yes | |
| `org:update` (rename) | yes | yes | |
| `org:delete` | yes | | |
| `org_owners:manage` (appoint or remove owners) | yes | | |

Platform-level permissions, held through normal global roles: `organizations:create` (start an organization),
`organizations:read` (list all), `organizations:manage` (act on any organization, enable or disable one).

You can edit these roles on the Roles page. Any role whose name starts with `org_` can be given out inside
an organization; the Organizations page offers the three starter roles.

## The token

```json
{ "sub": "7", "email": "ann@acme.com", "org_id": 3, "org_slug": "acme",
  "roles": ["user"], "perms": ["dashboard:view", "members:manage", "org:update", "members:read"], ... }
```

* `org_id` / `org_slug` are present only when the person is in an organization.
* Login and token refresh land in the organization used last (`users.last_org_id`), or the oldest membership.
* `POST /api/orgs/{id}/switch` checks membership, remembers the choice and returns a new token.
* Other services verify the token offline with the JWKS, exactly as before, and read `org_id`.

### What is re-checked on every request

RoleGate does not trust the `org_id` in an old token. On each request it loads the membership again.
If the person was removed, or the organization was disabled or deleted, they fall back to their global
permissions straight away. Other services only see the token, so for them the change takes effect when the token
expires (15 minutes by default). Keep the lifetime short if that matters to you.

## API

| Endpoint | Who | Notes |
| --- | --- | --- |
| `GET /api/orgs/mine` | any signed-in user | Your organizations, your role in each, which one is current. |
| `POST /api/orgs/{id}/switch` | members | Returns `{access_token, org}`. Same 403 for "not a member" and "disabled". |
| `POST /api/orgs` | `organizations:create` | You become the owner. Slug is made from the name unless given; 409 if taken. |
| `GET /api/orgs` | `organizations:read` | Every organization with member counts. |
| `PATCH /api/orgs/{id}` | `org:update` in it | `name`. Only `organizations:manage` may change `is_active`. |
| `DELETE /api/orgs/{id}` | `org:delete` in it | Removes memberships. People keep their accounts. |
| `GET /api/orgs/{id}/members` | `members:read` in it | |
| `POST /api/orgs/{id}/members` | `members:manage` in it | Body `{email, role}`. The person must already have an account. |
| `PATCH /api/orgs/{id}/members/{user_id}` | `members:manage` in it | Body `{role}`. |
| `DELETE /api/orgs/{id}/members/{user_id}` | `members:manage`, or yourself | Anyone can leave. |

"In it" means through your role in THAT organization (or `organizations:manage`). Being an owner of one
organization gives you nothing in another.

Rules the server enforces:

* **Owners are protected.** Giving someone `org_owner`, taking it away, or removing an owner needs `org_owners:manage`.
  An admin cannot promote themselves or touch an owner.
* **An organization always keeps one owner.** Demoting, removing or leaving as the last owner returns 409.
* Audit log entries: `org.created`, `org.updated`, `org.deleted`, `org.member_added`, `org.member_role_changed`,
  `org.member_removed`.

## Building tenant-scoped features

The rule for every tenant-owned table: **it has an `org_id`, and every query filters by it in one place.**

In RoleGate:

```python
from app.tenancy import TenantMixin, scoped

class Project(TenantMixin, Base):          # adds org_id with a foreign key to organizations
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]

get_current_org = tenancy.get_current_org_factory(get_current_user, get_db)

@router.get("/projects")
def projects(org=Depends(get_current_org), db=Depends(get_db)):
    return db.scalars(scoped(select(Project), Project, org)).all()
```

`get_current_org` answers 400 when no organization is active. Filter reads with `scoped()`, and set `org_id = org.id`
on every insert. For updates and deletes by id, load the row through `scoped()` too, otherwise a guessed id
from another tenant works.

In another service, with `rolegate-client` 0.3.0:

```python
@app.get("/orders")
def orders(user: Principal = Depends(auth.require_org("orders:read"))):
    return db.query(Order).filter(Order.org_id == user.org_id).all()
```

`require_org` answers 400 with no active organization and 403 when a permission is missing.
Service tokens (client credentials) carry no organization.

## Decisions worth knowing

* **Permissions are a union.** Global roles are never cut back by an organization role. A platform admin keeps
  their power inside every organization they join. If you want strict isolation instead, build `perms` from the
  organization role only.
* **One role per membership**, not a list. It keeps the Organizations page simple. If you need several, make a
  role that bundles them.
* **Adding a person needs an existing account.** There are no invitations by email yet.
* **Giving `org_*` roles globally does nothing** for the organization endpoints, which only look at a person's
  membership in that organization.

## Troubleshooting

* **`/orgs/...` returns 404.** `orgs.router` is registered after `app.include_router(api)` in `main.py`.
* **Switching works but the page still shows the old organization.** The layout does not reload data on
  `@switched`. Use `router.go(0)` or refetch.
* **`UndefinedColumn users.last_org_id` or `relation "organizations" does not exist`.** The migration has not been
  applied: `alembic upgrade head`.
* **Switch returns 403 for an organization you belong to.** It is disabled (only `organizations:manage` can enable it).
* **Admin cannot create organizations.** The three `organizations:*` permissions were created after admin got its
  permissions. Add them to admin on the Roles page.
* **Everything fails to log in after the change.** `_access` signature: it must accept `user` alone.

## Not included yet (good next steps)

* Invitations by email for people without an account.
* Scoping service clients to one organization (add `org_id` to `ServiceClient` and to the service token).
* Per-organization custom roles (today roles are shared by all organizations).
* Postgres row-level security as a second line of defence behind `scoped()`.
