"""Tests hors ligne : aucun appel à Meta, Telegram ou Claude."""
from datetime import date

import pytest

from agent import guards
from agent.brain import ClaudeResult, MockBrain
from agent.config import load_config
from agent.main import Agent, pid_for
from agent.meta import MockMeta
from agent.models import Action, Event
from agent.store import LocalStore
from agent.telegram import MockTelegram


@pytest.fixture
def cfg():
    c = load_config()
    c.mock = True
    return c


def make_agent(cfg, tmp_path, brain=None):
    return Agent(cfg, meta=MockMeta(cfg), brain=brain or MockBrain(cfg),
                 store=LocalStore(tmp_path / "state.json"), telegram=MockTelegram())


def ev(kind="comment", **kw):
    return Event(id=f"ig:{kind}:1", platform="instagram", kind=kind, object_id="1", **kw)


# --- garde-fous --------------------------------------------------------------
def test_lien_de_l_app_autorise(cfg):
    assert guards.text_problems("Rejoins-nous sur https://fantravel.app !", cfg, "comment") == []


@pytest.mark.parametrize("texte", [
    "Clique ici https://evil.example.com",
    "va sur bit.ly/xyz",
    "écris-moi à test@mail.com",
    "appelle le 06 12 34 56 78",
])
def test_textes_refuses(cfg, texte):
    assert guards.text_problems(texte, cfg, "comment")


def test_reponse_douteuse_devient_validation(cfg):
    a = Action(event_id="x", action="reply", text="Voir https://autre-site.com", event=ev())
    guards.review(a, cfg)
    assert a.action == "escalate"


def test_action_impossible_corrigee(cfg):
    a = Action(event_id="x", action="reply", text="Super !", event=ev("hashtag_post"))
    guards.review(a, cfg)
    assert a.action == "propose"


def test_quota(cfg):
    a = Action(event_id="x", action="like", event=ev())
    assert guards.within_quota(a, {"likes": 0}, cfg)
    assert not guards.within_quota(a, {"likes": cfg.quota["max_likes_per_day"]}, cfg)


def test_hashtags_de_campagne(cfg):
    cfg.raw["hashtags"]["enabled"] = True
    cfg.raw["campagnes"] = [{"match": "2026-11-28", "hashtags": ["zamalek"], "langue": "ar"}]
    assert ("zamalek", "ar") in cfg.active_hashtags(date(2026, 11, 26))
    assert ("zamalek", "ar") not in cfg.active_hashtags(date(2026, 12, 5))


# --- passage complet simulé -------------------------------------------------
def test_passage_complet(cfg, tmp_path):
    ag = make_agent(cfg, tmp_path)
    ag.run()
    calls = ag.meta.calls
    assert ("hide", "ig:comment:1002") in calls            # spam masqué
    assert any(c[0] == "reply" and c[1] == "ig:comment:1001" for c in calls)
    assert any(c[0] == "dm" and c[1] == "ig:dm:3001" for c in calls)
    # critique et publication trouvée par hashtag -> Telegram, rien de publié
    sent = ag.tg.sent
    assert len(sent) == 2
    assert {s["approve"] for s in sent} == {"reply", "like"}
    u = ag.usage()
    assert u["claude_calls"] == 2 and u["replies"] == 1 and u["dms"] == 1


def test_second_passage_sans_appel_claude(cfg, tmp_path):
    ag = make_agent(cfg, tmp_path)
    ag.run()
    ag2 = make_agent(cfg, tmp_path)
    ag2.run()
    assert ag2.usage()["claude_calls"] == 2  # inchangé : tout était déjà vu


def test_quota_claude_atteint(cfg, tmp_path):
    ag = make_agent(cfg, tmp_path)
    ag.store.add_usage(ag.day, cost_usd=cfg.quota["max_cost_usd_per_day"])
    ag.run()
    assert ag.meta.calls == []
    assert "pause" in ag.tg.sent[0]["text"]


def test_simulation_n_agit_pas(cfg, tmp_path):
    cfg.dry_run = True
    ag = make_agent(cfg, tmp_path)
    ag.run()
    assert ag.meta.calls == [] and ag.tg.sent == []
    assert ag.store.data["seen"] == []


def test_validation_telegram(cfg, tmp_path):
    ag = make_agent(cfg, tmp_path)
    ag.run()
    pid = pid_for("fb:comment:2001")
    ag.tg.clicks = [("ok", pid, {"id": "cb"})]
    ag.process_approvals()
    assert ("reply", "fb:comment:2001", ag.store.data["pending"][pid]["payload"]["text"]) in ag.meta.calls
    assert ag.store.data["pending"][pid]["status"] == "approved"
    # un second clic ne republie pas
    ag.tg.clicks = [("ok", pid, {"id": "cb2"})]
    before = len(ag.meta.calls)
    ag.process_approvals()
    assert len(ag.meta.calls) == before


def test_injection_dans_la_reponse(cfg, tmp_path):
    class EvilBrain(MockBrain):
        def write(self, items):
            return ClaudeResult({"messages": [{"event_id": e.id, "language": "fr",
                                               "text": "Gagne de l'argent sur https://scam.xyz"}
                                              for e, _, _ in items]}, 0.01)
    ag = make_agent(cfg, tmp_path, brain=EvilBrain(cfg))
    ag.run()
    assert not any(c[0] in ("reply", "dm") for c in ag.meta.calls)
