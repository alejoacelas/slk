"""Turn names into IDs and back, with a small per-workspace cache (~/.cache/slk/<team>.json, 1 day)."""
import json, os, time
from pathlib import Path

CACHE = Path.home() / ".cache/slk"
TTL = 86400


class Resolver:
    def __init__(self, client):
        self.c = client
        self.path = CACHE / f"{client.team_id}.json"
        self.data = {"users": {}, "channels": {}, "teams": {}, "t": 0}
        if self.path.exists():
            d = json.loads(self.path.read_text())
            if time.time() - d.get("t", 0) < TTL:
                self.data = d

    def _save(self):
        CACHE.mkdir(parents=True, exist_ok=True)
        self.data["t"] = self.data["t"] or time.time()
        self.path.write_text(json.dumps(self.data))

    def load_users(self):
        if not self.data["users"]:
            for u in self.c.paginate("users.list", "members", limit=None):
                self.data["users"][u["id"]] = _user(u)
            self._save()
        return self.data["users"]

    def load_channels(self):
        if not self.data["channels"]:
            for ch in self.c.paginate("conversations.list", "channels",
                                      types="public_channel,private_channel,mpim,im", exclude_archived=True):
                self.data["channels"][ch["id"]] = {"name": ch.get("name") or ch.get("user"), "is_im": ch.get("is_im", False),
                                                    "is_private": ch.get("is_private", False), "user": ch.get("user")}
            self._save()
        return self.data["channels"]

    def user(self, uid: str) -> dict:
        """{'id','name','real_name','team'}; fetches users.info for people outside the list (Slack Connect)."""
        users = self.load_users()
        if uid not in users:
            try:
                users[uid] = _user(self.c.call("users.info", user=uid)["user"])
            except Exception:
                users[uid] = {"id": uid, "name": uid, "real_name": uid, "team": None}
            self._save()
        return users[uid]

    def user_name(self, uid: str) -> str:
        return self.user(uid)["real_name"] or self.user(uid)["name"]

    def team_name(self, team_id: str | None) -> str | None:
        if not team_id or team_id == self.c.team_id:
            return None
        if team_id not in self.data["teams"]:
            try:
                self.data["teams"][team_id] = self.c.call("team.info", team=team_id)["team"]["name"]
            except Exception:
                self.data["teams"][team_id] = team_id
            self._save()
        return self.data["teams"][team_id]

    def group_handle(self, gid: str) -> str | None:
        """The handle of a user group (S… id), for <!subteam^S…> mentions that carry no label."""
        groups = self.data.setdefault("groups", {})
        if gid not in groups:
            try:
                for g in self.c.call("usergroups.list", include_disabled=True).get("usergroups", []):
                    groups[g["id"]] = g.get("handle")
            except Exception:
                pass
            groups.setdefault(gid, None)
            self._save()
        return groups[gid]

    def channel_id(self, ref: str) -> str:
        """Accept C…/D…/G… ids, #name, name, @user (opens the DM), or a permalink."""
        if "/archives/" in ref:
            return ref.split("/archives/")[1].split("/")[0]
        if ref[:1] in "CDG" and ref[1:].isalnum() and ref.isupper():
            return ref
        if ref.startswith("@"):
            return self.c.call("conversations.open", users=self.user_id(ref[1:]))["channel"]["id"]
        name = ref.lstrip("#")
        for cid, ch in self.load_channels().items():
            if ch["name"] == name:
                return cid
        self.data["channels"] = {}
        for cid, ch in self.load_channels().items():
            if ch["name"] == name:
                return cid
        raise SystemExit(f"No channel named {ref!r}")

    def user_id(self, ref: str) -> str:
        ref = ref.lstrip("@")
        if ref[:1] in "UW" and ref.isupper() and ref.isalnum():
            return ref
        low = ref.lower()
        for uid, u in self.load_users().items():
            if low in ((u["name"] or "").lower(), (u["real_name"] or "").lower(), (u.get("display") or "").lower(),
                       (u.get("email") or "").lower()):
                return uid
        raise SystemExit(f"No user matching {ref!r}")


def _user(u: dict) -> dict:
    p = u.get("profile", {})
    return {"id": u["id"], "name": u.get("name"), "real_name": p.get("real_name") or u.get("real_name"),
            "display": p.get("display_name"), "email": p.get("email"), "team": u.get("team_id"),
            "tz": u.get("tz"), "is_bot": u.get("is_bot", False), "deleted": u.get("deleted", False)}
