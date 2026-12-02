"""Mémoire de l'agent : événements déjà traités, journal, compteurs du jour, validations en attente.

SupabaseStore en production (API REST de Supabase), LocalStore (fichier JSON) pour les tests.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from .models import Action, Event

USAGE_FIELDS = ("claude_calls", "cost_usd", "replies", "likes", "dms", "hides", "proposals")


def _empty_usage() -> dict:
    return {k: 0 for k in USAGE_FIELDS}


class LocalStore:
    def __init__(self, path: Path):
        self.path = path
        self.data = {"seen": [], "usage": {}, "log": [], "pending": {}, "kv": {}}
        if path.exists():
            self.data.update(json.loads(path.read_text(encoding="utf-8")))

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")

    def seen(self, ids: list[str]) -> set[str]:
        return set(ids) & set(self.data["seen"])

    def mark_seen(self, events: list[Event]):
        self.data["seen"] += [e.id for e in events if e.id not in self.data["seen"]]
        self._save()

    def usage(self, day: date) -> dict:
        return {**_empty_usage(), **self.data["usage"].get(day.isoformat(), {})}

    def add_usage(self, day: date, **inc):
        u = self.usage(day)
        for k, v in inc.items():
            u[k] = u.get(k, 0) + v
        self.data["usage"][day.isoformat()] = u
        self._save()

    def log_action(self, day: date, a: Action):
        self.data["log"].append({"day": day.isoformat(), "event_id": a.event_id, "action": a.action,
                                 "text": a.text, "reason": a.reason, "status": a.status, "note": a.note})
        self._save()

    def save_pending(self, pid: str, payload: dict):
        self.data["pending"][pid] = {"payload": payload, "status": "waiting"}
        self._save()

    def get_pending(self, pid: str) -> dict | None:
        p = self.data["pending"].get(pid)
        return p if p and p["status"] == "waiting" else None

    def close_pending(self, pid: str, status: str):
        if pid in self.data["pending"]:
            self.data["pending"][pid]["status"] = status
            self._save()

    def kv_get(self, key: str, default=None):
        return self.data["kv"].get(key, default)

    def kv_set(self, key: str, value):
        self.data["kv"][key] = value
        self._save()


class SupabaseStore:
    """Utilise les tables créées par supabase/schema.sql (préfixe agent_)."""

    def __init__(self, url: str, key: str):
        self.base = url.rstrip("/") + "/rest/v1"
        headers = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):
            # Ancienne clé service_role (JWT) : aussi dans Authorization.
            # Les nouvelles clés secrètes (sb_secret_...) ne vont QUE dans apikey.
            headers["Authorization"] = f"Bearer {key}"
        self.http = httpx.Client(timeout=20, headers=headers)

    def _req(self, method: str, table: str, params=None, body=None, prefer: str | None = None):
        headers = {"Prefer": prefer} if prefer else {}
        r = self.http.request(method, f"{self.base}/{table}", params=params, json=body, headers=headers)
        if r.status_code >= 400:
            raise RuntimeError(f"Supabase {method} {table}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    def seen(self, ids: list[str]) -> set[str]:
        found: set[str] = set()
        for i in range(0, len(ids), 100):
            chunk = ids[i:i + 100]
            quoted = ",".join('"' + x.replace('"', "") + '"' for x in chunk)
            rows = self._req("GET", "agent_seen_events", params={"select": "id", "id": f"in.({quoted})"})
            found |= {r["id"] for r in rows}
        return found

    def mark_seen(self, events: list[Event]):
        if not events:
            return
        rows = [{"id": e.id, "platform": e.platform, "kind": e.kind} for e in events]
        self._req("POST", "agent_seen_events", body=rows,
                  prefer="resolution=ignore-duplicates,return=minimal")

    def usage(self, day: date) -> dict:
        rows = self._req("GET", "agent_daily_usage", params={"select": "*", "day": f"eq.{day.isoformat()}"})
        return {**_empty_usage(), **({k: rows[0][k] for k in USAGE_FIELDS} if rows else {})}

    def add_usage(self, day: date, **inc):
        u = self.usage(day)
        for k, v in inc.items():
            u[k] = float(u.get(k, 0)) + v if k == "cost_usd" else int(u.get(k, 0)) + int(v)
        self._req("POST", "agent_daily_usage", body={"day": day.isoformat(), **u},
                  prefer="resolution=merge-duplicates,return=minimal")

    def log_action(self, day: date, a: Action):
        ev = a.event
        self._req("POST", "agent_actions_log", prefer="return=minimal", body={
            "day": day.isoformat(), "event_id": a.event_id, "platform": ev.platform if ev else None,
            "kind": ev.kind if ev else None, "action": a.action, "text": a.text, "reason": a.reason,
            "status": a.status, "note": a.note, "permalink": ev.permalink if ev else None,
        })

    def save_pending(self, pid: str, payload: dict):
        self._req("POST", "agent_pending_approvals", prefer="resolution=merge-duplicates,return=minimal",
                  body={"id": pid, "payload": payload, "status": "waiting"})

    def get_pending(self, pid: str) -> dict | None:
        rows = self._req("GET", "agent_pending_approvals",
                         params={"select": "*", "id": f"eq.{pid}", "status": "eq.waiting"})
        return rows[0] if rows else None

    def close_pending(self, pid: str, status: str):
        self._req("PATCH", "agent_pending_approvals", params={"id": f"eq.{pid}"},
                  body={"status": status, "closed_at": datetime.now(timezone.utc).isoformat()},
                  prefer="return=minimal")

    def kv_get(self, key: str, default=None):
        rows = self._req("GET", "agent_kv", params={"select": "value", "key": f"eq.{key}"})
        return rows[0]["value"] if rows else default

    def kv_set(self, key: str, value):
        self._req("POST", "agent_kv", body={"key": key, "value": value},
                  prefer="resolution=merge-duplicates,return=minimal")
