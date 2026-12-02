"""Objets échangés entre la collecte, Claude et l'exécution."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

# Types d'interactions collectées
#   comment      : commentaire sur une publication FanTravel (Instagram ou Facebook)
#   dm           : message privé reçu (réponse possible sous 24 h)
#   tag          : publication d'un autre compte où FanTravel est identifié
#   hashtag_post : publication d'un autre compte trouvée par hashtag (lecture seule)
KINDS = ("comment", "dm", "tag", "hashtag_post")

# Actions que Claude peut proposer
ACTIONS = ("ignore", "like", "reply", "hide", "escalate", "propose")


@dataclass
class Event:
    id: str                 # identifiant unique interne, ex. "ig:comment:1789..."
    platform: str           # "instagram" | "facebook"
    kind: str               # voir KINDS
    object_id: str          # identifiant Meta sur lequel agir (commentaire, média, destinataire)
    author: str = ""
    text: str = ""
    created_at: str = ""
    permalink: str = ""
    context: str = ""       # légende de NOTRE publication commentée, ou légende du post trouvé
    lang_hint: str | None = None

    def for_prompt(self) -> dict:
        d = asdict(self)
        d.pop("object_id")
        return d


@dataclass
class Action:
    event_id: str
    action: str
    text: str = ""
    reason: str = ""
    # Rempli par l'agent, pas par Claude
    event: Event | None = field(default=None, repr=False)
    original: str = ""        # action proposée par Claude avant les garde-fous
    status: str = "planned"   # planned | done | dry_run | blocked | failed | sent_for_approval
    note: str = ""
