"""Client minimal de l'API Graph de Meta (Page Facebook + compte Instagram professionnel).

Seuls des appels officiels sont utilisés. Aucun scraping, aucun pilotage de navigateur.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from .config import ROOT, Config
from .models import Event

log = logging.getLogger(__name__)


class MetaError(RuntimeError):
    pass


def _parse_time(s: str) -> datetime:
    # Meta renvoie "2026-12-01T18:22:10+0000"
    s = s.replace("Z", "+0000")
    if len(s) > 5 and s[-5] in "+-" and s[-3] != ":":
        s = s[:-2] + ":" + s[-2:]
    return datetime.fromisoformat(s)


class MetaClient:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        s = cfg.secrets
        if not s.meta_token:
            raise MetaError("META_ACCESS_TOKEN manquant")
        self.token = s.meta_token
        self.page_id = s.fb_page_id
        self.ig_id = s.ig_user_id
        self.base = f"https://graph.facebook.com/{cfg.raw.get('graph_api_version', 'v24.0')}"
        self.http = httpx.Client(timeout=30)
        self._ig_username: str | None = None
        self.since = datetime.now(timezone.utc) - timedelta(days=cfg.raw.get("lookback_days", 7))
        self.media_limit = cfg.raw.get("media_per_account", 15)

    # --- bas niveau ---------------------------------------------------------
    def _get(self, path: str, **params) -> dict:
        params["access_token"] = self.token
        r = self.http.get(f"{self.base}/{path.lstrip('/')}", params=params)
        data = r.json()
        if r.status_code >= 400 or "error" in data:
            raise MetaError(f"GET {path}: {data.get('error', data)}")
        return data

    def _post(self, path: str, **data) -> dict:
        data["access_token"] = self.token
        r = self.http.post(f"{self.base}/{path.lstrip('/')}", json=data)
        body = r.json() if r.content else {}
        if r.status_code >= 400 or "error" in body:
            raise MetaError(f"POST {path}: {body.get('error', body)}")
        return body

    def _recent(self, ts: str) -> bool:
        try:
            return _parse_time(ts) >= self.since
        except Exception:
            return True

    @property
    def ig_username(self) -> str:
        if self._ig_username is None and self.ig_id:
            self._ig_username = self._get(self.ig_id, fields="username").get("username", "")
        return self._ig_username or ""

    # --- collecte -------------------------------------------------------------
    def collect(self, hashtags: list[tuple[str, str | None]]) -> list[Event]:
        events: list[Event] = []
        steps = []
        if self.ig_id:
            steps += [self.ig_comments, self.ig_tags]
            if hashtags:
                steps.append(lambda: self.ig_hashtags(hashtags))
        if self.page_id:
            steps += [self.fb_comments, self.dms]
        for step in steps:
            try:
                events += step()
            except MetaError as e:  # une source en panne ne bloque pas les autres
                log.warning("Collecte partielle : %s", e)
        return events

    def ig_comments(self) -> list[Event]:
        out = []
        me = self.ig_username.lower()
        media = self._get(f"{self.ig_id}/media", fields="id,caption,permalink,timestamp,comments_count",
                          limit=self.media_limit).get("data", [])
        for m in media:
            if not m.get("comments_count"):
                continue
            comments = self._get(f"{m['id']}/comments",
                                 fields="id,text,username,timestamp,replies{username}", limit=50).get("data", [])
            for c in comments:
                if not self._recent(c.get("timestamp", "")):
                    continue
                if c.get("username", "").lower() == me:
                    continue
                replied = any(r.get("username", "").lower() == me
                              for r in c.get("replies", {}).get("data", []))
                if replied:
                    continue
                out.append(Event(
                    id=f"ig:comment:{c['id']}", platform="instagram", kind="comment",
                    object_id=c["id"], author=c.get("username", ""), text=c.get("text", ""),
                    created_at=c.get("timestamp", ""), permalink=m.get("permalink", ""),
                    context=(m.get("caption") or "")[:500],
                ))
        return out

    def ig_tags(self) -> list[Event]:
        out = []
        data = self._get(f"{self.ig_id}/tags", fields="id,caption,permalink,timestamp,username", limit=25)
        for m in data.get("data", []):
            if not self._recent(m.get("timestamp", "")):
                continue
            out.append(Event(
                id=f"ig:tag:{m['id']}", platform="instagram", kind="tag", object_id=m["id"],
                author=m.get("username", ""), text=(m.get("caption") or "")[:800],
                created_at=m.get("timestamp", ""), permalink=m.get("permalink", ""),
            ))
        return out

    def ig_hashtags(self, hashtags: list[tuple[str, str | None]]) -> list[Event]:
        out = []
        per_tag = self.cfg.raw.get("hashtags", {}).get("posts_per_hashtag", 10)
        for tag, lang in hashtags:
            try:
                found = self._get("ig_hashtag_search", user_id=self.ig_id, q=tag).get("data", [])
                if not found:
                    continue
                media = self._get(f"{found[0]['id']}/recent_media", user_id=self.ig_id,
                                  fields="id,caption,permalink,timestamp", limit=per_tag).get("data", [])
            except MetaError as e:
                log.warning("Hashtag #%s ignoré : %s", tag, e)
                continue
            for m in media:
                out.append(Event(
                    id=f"ig:hashtag:{m['id']}", platform="instagram", kind="hashtag_post",
                    object_id=m["id"], text=(m.get("caption") or "")[:800],
                    created_at=m.get("timestamp", ""), permalink=m.get("permalink", ""),
                    context=f"trouvé via #{tag}", lang_hint=lang,
                ))
        return out

    def fb_comments(self) -> list[Event]:
        out = []
        posts = self._get(f"{self.page_id}/posts", fields="id,message,permalink_url,created_time",
                          limit=self.media_limit).get("data", [])
        for p in posts:
            comments = self._get(f"{p['id']}/comments",
                                 fields="id,message,from{id,name},created_time,comments.limit(25){from{id}}",
                                 limit=50).get("data", [])
            for c in comments:
                if not self._recent(c.get("created_time", "")):
                    continue
                if c.get("from", {}).get("id") == self.page_id:
                    continue
                replied = any(r.get("from", {}).get("id") == self.page_id
                              for r in c.get("comments", {}).get("data", []))
                if replied:
                    continue
                out.append(Event(
                    id=f"fb:comment:{c['id']}", platform="facebook", kind="comment",
                    object_id=c["id"], author=c.get("from", {}).get("name", ""),
                    text=c.get("message", ""), created_at=c.get("created_time", ""),
                    permalink=p.get("permalink_url", ""), context=(p.get("message") or "")[:500],
                ))
        return out

    def dms(self) -> list[Event]:
        """Derniers messages privés reçus (Messenger + Instagram) auxquels on peut encore répondre."""
        out = []
        limit_24h = datetime.now(timezone.utc) - timedelta(hours=23)  # marge sous la règle des 24 h
        for platform, prefix in (("messenger", "fb"), ("instagram", "ig")):
            try:
                convs = self._get(f"{self.page_id}/conversations", platform=platform,
                                  fields="id,messages.limit(1){id,message,from,created_time}",
                                  limit=20).get("data", [])
            except MetaError as e:
                log.warning("Messages %s non lus : %s", platform, e)
                continue
            for conv in convs:
                msgs = conv.get("messages", {}).get("data", [])
                if not msgs:
                    continue
                last = msgs[0]
                sender = last.get("from", {})
                if sender.get("id") in (self.page_id, self.ig_id):
                    continue  # le dernier message est de nous : rien à faire
                if _parse_time(last["created_time"]) < limit_24h:
                    continue
                out.append(Event(
                    id=f"{prefix}:dm:{last['id']}",
                    platform="facebook" if platform == "messenger" else "instagram",
                    kind="dm", object_id=sender.get("id", ""),
                    author=sender.get("username") or sender.get("name", ""),
                    text=last.get("message", ""), created_at=last.get("created_time", ""),
                ))
        return out

    # --- actions --------------------------------------------------------------
    def reply(self, ev: Event, text: str) -> dict:
        if ev.kind != "comment":
            raise MetaError(f"réponse publique impossible sur un événement {ev.kind}")
        if ev.platform == "instagram":
            return self._post(f"{ev.object_id}/replies", message=text)
        return self._post(f"{ev.object_id}/comments", message=text)

    def send_dm(self, ev: Event, text: str) -> dict:
        return self._post(f"{self.page_id}/messages", recipient={"id": ev.object_id},
                          message={"text": text}, messaging_type="RESPONSE")

    def like(self, ev: Event) -> dict:
        if ev.platform == "instagram":
            key = "comment_id" if ev.kind == "comment" else "media_id"
            return self._post(f"{self.ig_id}/likes", **{key: ev.object_id})
        return self._post(f"{ev.object_id}/likes")

    def hide(self, ev: Event) -> dict:
        if ev.kind != "comment":
            raise MetaError("seuls les commentaires sur nos publications peuvent être masqués")
        if ev.platform == "instagram":
            return self._post(ev.object_id, hide=True)
        return self._post(ev.object_id, is_hidden=True)


class MockMeta:
    """Faux client pour tester sans compte Meta : lit tests/fixtures/events.json."""

    def __init__(self, cfg: Config, fixture: Path | None = None):
        self.cfg = cfg
        self.fixture = fixture or ROOT / "tests" / "fixtures" / "events.json"
        self.calls: list[tuple] = []

    def collect(self, hashtags):
        with open(self.fixture, encoding="utf-8") as f:
            return [Event(**e) for e in json.load(f)]

    def reply(self, ev, text):
        self.calls.append(("reply", ev.id, text)); return {"id": "mock"}

    def send_dm(self, ev, text):
        self.calls.append(("dm", ev.id, text)); return {"id": "mock"}

    def like(self, ev):
        self.calls.append(("like", ev.id)); return {"success": True}

    def hide(self, ev):
        self.calls.append(("hide", ev.id)); return {"success": True}
