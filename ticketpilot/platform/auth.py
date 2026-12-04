"""Roles and permissions. A request carries a user; the user has one role; each action names the
roles allowed to do it. Swap the user table for your identity provider (SSO, OAuth) in production."""


class Forbidden(Exception):
    pass


class Roles:
    def __init__(self, users, permissions):
        self.users, self.permissions = users, permissions  # users: {id: {name, role}}, permissions: {action: [roles]}

    def user(self, user_id):
        if user_id not in self.users:
            raise Forbidden("unknown user")
        return dict(self.users[user_id], id=user_id)

    def can(self, user_id, action):
        return user_id in self.users and self.users[user_id]["role"] in self.permissions.get(action, [])

    def require(self, user_id, action):
        u = self.user(user_id)
        if u["role"] not in self.permissions.get(action, []):
            allowed = ", ".join(self.permissions.get(action, [])) or "nobody"
            raise Forbidden(f"{u['name']} ({u['role']}) can't {action}; allowed: {allowed}")
        return u

    def matrix(self):
        roles = sorted({u["role"] for u in self.users.values()})
        return {"roles": roles, "actions": {a: [r in rs for r in roles] for a, rs in self.permissions.items()}}
