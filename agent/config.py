"""Chargement de la configuration (fichier YAML + variables d'environnement)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Secrets:
    meta_token: str = field(default_factory=lambda: _env("META_ACCESS_TOKEN"))
    fb_page_id: str = field(default_factory=lambda: _env("FB_PAGE_ID"))
    ig_user_id: str = field(default_factory=lambda: _env("IG_USER_ID"))
    telegram_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    telegram_chat_id: str = field(default_factory=lambda: _env("TELEGRAM_CHAT_ID"))
    supabase_url: str = field(default_factory=lambda: _env("SUPABASE_URL"))
    supabase_key: str = field(default_factory=lambda: _env("SUPABASE_SERVICE_KEY"))


@dataclass
class Config:
    raw: dict
    secrets: Secrets
    dry_run: bool
    mock: bool

    # Raccourcis
    @property
    def quota(self) -> dict:
        return self.raw["quota"]

    @property
    def autonomy(self) -> dict:
        return self.raw["autonomy"]

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.raw.get("timezone", "Europe/Paris"))

    def today(self) -> date:
        return datetime.now(self.tz).date()

    def active_hashtags(self, today: date | None = None) -> list[tuple[str, str | None]]:
        """Hashtags à scanner aujourd'hui : (hashtag, langue suggérée)."""
        today = today or self.today()
        cfg = self.raw.get("hashtags", {})
        if not cfg.get("enabled"):
            return []
        tags: dict[str, str | None] = {t.lower().lstrip("#"): None for t in cfg.get("permanents", [])}
        for c in self.raw.get("campagnes", []) or []:
            if "match" in c:
                m = date.fromisoformat(str(c["match"]))
                debut, fin = m - timedelta(days=3), m + timedelta(days=1)
            else:
                debut = date.fromisoformat(str(c["debut"]))
                fin = date.fromisoformat(str(c["fin"]))
            if debut <= today <= fin:
                for t in c.get("hashtags", []):
                    tags[t.lower().lstrip("#")] = c.get("langue")
        return list(tags.items())[:30]


def load_config(path: Path | None = None) -> Config:
    path = path or ROOT / "config" / "agent.yaml"
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return Config(
        raw=raw,
        secrets=Secrets(),
        dry_run=_env("DRY_RUN", "0") in ("1", "true", "yes"),
        mock=_env("MOCK", "0") in ("1", "true", "yes"),
    )
