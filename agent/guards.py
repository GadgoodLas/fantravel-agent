"""Garde-fous appliqués à TOUT ce que Claude propose, avant la moindre action réelle.

Le code a le dernier mot : une action non autorisée, un texte douteux ou un quota dépassé
ne part jamais en public. Dans le doute, l'action devient une demande de validation (Telegram).
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from .config import Config
from .models import Action

# Actions possibles selon le type d'interaction (contraintes de l'API Meta)
ALLOWED = {
    "comment": {"ignore", "like", "reply", "hide", "escalate"},
    "dm": {"ignore", "reply", "escalate"},
    "tag": {"ignore", "like", "propose", "escalate"},           # pas de commentaire via l'API
    "hashtag_post": {"ignore", "like", "propose"},              # lecture seule + like
}

NEEDS_TEXT = {"reply", "escalate", "propose"}
MAX_LEN = {"comment": 600, "dm": 1000, "tag": 400, "hashtag_post": 400}

URL_RE = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(?:com|net|org|io|app|me|ly|gg|xyz|link|site)\b\S*)", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"(?:\+?\d[\s.-]?){8,}")

# Quota consommé par chaque action exécutée
QUOTA_KEY = {"reply": ("replies", "max_public_replies_per_day"),
             "dm": ("dms", "max_dms_per_day"),
             "like": ("likes", "max_likes_per_day"),
             "hide": ("hides", "max_hides_per_day"),
             "escalate": ("proposals", "max_telegram_proposals_per_day"),
             "propose": ("proposals", "max_telegram_proposals_per_day")}


def text_problems(text: str, cfg: Config, kind: str) -> list[str]:
    problems = []
    t = (text or "").strip()
    if not t:
        return ["texte vide"]
    if len(t) > MAX_LEN.get(kind, 600):
        problems.append(f"texte trop long ({len(t)} caractères)")
    allowed_host = urlparse(cfg.raw["app_url"]).hostname or ""
    for u in URL_RE.findall(t):
        host = urlparse(u if "://" in u else "https://" + u).hostname or ""
        if host.lower().removeprefix("www.") != allowed_host.lower().removeprefix("www."):
            problems.append(f"lien non autorisé : {u}")
    if EMAIL_RE.search(t):
        problems.append("adresse e-mail dans le texte")
    if PHONE_RE.search(t):
        problems.append("numéro de téléphone dans le texte")
    if t.count("#") > 3:
        problems.append("trop de hashtags")
    if t.count("@") > 2:
        problems.append("trop de mentions")
    return problems


def quota_key(a: Action) -> str:
    """Clé de quota pour une action (une réponse à un message privé compte comme dm)."""
    if a.action == "reply" and a.event and a.event.kind == "dm":
        return "dm"
    return a.action


def review(a: Action, cfg: Config) -> Action:
    """Corrige ou rétrograde une action proposée. Ne touche pas aux quotas."""
    ev = a.event
    if ev is None:
        a.action, a.status, a.note = "ignore", "blocked", "événement inconnu"
        return a
    auto = cfg.autonomy

    if a.action not in ALLOWED.get(ev.kind, {"ignore"}):
        a.note = f"action « {a.action} » impossible sur {ev.kind}"
        a.action = "propose" if ev.kind in ("tag", "hashtag_post") else "escalate"

    # Autonomie réglée dans config/agent.yaml
    if a.action == "reply":
        allowed = auto.get("reply_to_dms") if ev.kind == "dm" else auto.get("reply_to_comments")
        if not allowed:
            a.action, a.note = "escalate", "réponse automatique désactivée"
    if a.action == "like" and not auto.get("like"):
        a.action, a.note = "ignore", "likes désactivés"
    if a.action == "hide" and not auto.get("hide_spam"):
        a.action, a.note = "escalate", "masquage automatique désactivé"

    if a.action in NEEDS_TEXT:
        problems = text_problems(a.text, cfg, ev.kind)
        if problems:
            if a.action == "reply":
                # Jamais de publication automatique d'un texte douteux : on demande à Momo.
                a.action = "escalate"
            a.note = (a.note + " ; " if a.note else "") + ", ".join(problems)
            if not a.text.strip():
                a.text = ""
    return a


def within_quota(a: Action, usage: dict, cfg: Config) -> bool:
    if a.action == "ignore":
        return True
    used_key, limit_key = QUOTA_KEY[quota_key(a)]
    return usage.get(used_key, 0) < cfg.quota[limit_key]
