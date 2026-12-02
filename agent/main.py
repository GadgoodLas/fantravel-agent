"""Point d'entrée : `python -m agent.main [--mode full|approvals]`.

full      : relève les validations Telegram, collecte les nouvelles interactions,
            demande à Claude quoi faire, applique les garde-fous et agit.
approvals : relève seulement les validations Telegram (aucun appel à Claude).
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
from dataclasses import asdict

from . import guards
from .brain import BrainError, ClaudeBrain, MockBrain
from .config import ROOT, Config, load_config
from .meta import MetaClient, MetaError, MockMeta
from .models import Action, Event
from .store import LocalStore, SupabaseStore
from .telegram import MockTelegram, Telegram

log = logging.getLogger("agent")

KIND_LABEL = {"comment": "Commentaire", "dm": "Message privé", "tag": "Identification",
              "hashtag_post": "Publication trouvée"}


def pid_for(event_id: str) -> str:
    return hashlib.sha1(event_id.encode()).hexdigest()[:16]


class Agent:
    def __init__(self, cfg: Config, meta=None, brain=None, store=None, telegram=None):
        self.cfg = cfg
        s = cfg.secrets
        if meta is None:
            meta = MockMeta(cfg) if cfg.mock else MetaClient(cfg)
        if brain is None:
            brain = MockBrain(cfg) if cfg.mock else ClaudeBrain(cfg)
        if store is None:
            store = (SupabaseStore(s.supabase_url, s.supabase_key) if s.supabase_url and s.supabase_key
                     else LocalStore(ROOT / ".state" / "state.json"))
        if telegram is None and s.telegram_token and s.telegram_chat_id and not cfg.mock:
            telegram = Telegram(s.telegram_token, s.telegram_chat_id)
        self.meta, self.brain, self.store, self.tg = meta, brain, store, telegram
        self.day = cfg.today()
        self.report: list[str] = []

    # ------------------------------------------------------------------ outils
    def usage(self) -> dict:
        return self.store.usage(self.day)

    def note(self, msg: str):
        log.info(msg)
        self.report.append(msg)

    def claude_budget_left(self) -> bool:
        u, q = self.usage(), self.cfg.quota
        return u["claude_calls"] < q["max_claude_calls_per_day"] and u["cost_usd"] < q["max_cost_usd_per_day"]

    def notify_quota_once(self, why: str):
        key = "quota_notice_day"
        if self.store.kv_get(key) == self.day.isoformat():
            return
        self.store.kv_set(key, self.day.isoformat())
        if self.tg and not self.cfg.dry_run:
            self.tg.send(f"⏸️ Agent FanTravel en pause jusqu'à demain : {why}.")

    # ---------------------------------------------------------- exécution Meta
    def execute(self, a: Action) -> None:
        ev = a.event
        key = guards.quota_key(a)
        if a.action == "ignore":
            a.status = "done"
            return
        if not guards.within_quota(a, self.usage(), self.cfg):
            a.status, a.note = "blocked", "quota du jour atteint"
            return
        if self.cfg.dry_run:
            a.status = "dry_run"
            return
        try:
            if a.action == "like":
                self.meta.like(ev)
            elif a.action == "hide":
                self.meta.hide(ev)
            elif a.action == "reply":
                self.meta.send_dm(ev, a.text) if ev.kind == "dm" else self.meta.reply(ev, a.text)
            elif a.action in ("escalate", "propose"):
                self.send_for_approval(a)
                self.store.add_usage(self.day, proposals=1)
                return
            a.status = "done"
            used_key = guards.QUOTA_KEY[key][0]
            self.store.add_usage(self.day, **{used_key: 1})
        except (MetaError, RuntimeError) as e:
            a.status, a.note = "failed", str(e)[:300]

    def approval_target(self, a: Action) -> str | None:
        ev, auto = a.event, self.cfg.autonomy
        if a.action == "propose":
            return "like" if auto.get("like") else None
        if a.original == "hide" or (not a.text and ev.kind == "comment"):
            return "hide" if ev.kind == "comment" else None
        if a.text:
            return "dm" if ev.kind == "dm" else ("reply" if ev.kind == "comment" else None)
        return None

    def send_for_approval(self, a: Action):
        ev = a.event
        approve = self.approval_target(a)
        lines = [f"{KIND_LABEL.get(ev.kind, ev.kind)} · {ev.platform}"
                 + (f" · @{ev.author}" if ev.author else "")]
        if ev.context:
            lines.append(f"Contexte : {ev.context[:200]}")
        if ev.text:
            lines.append(f"« {ev.text[:700]} »")
        if ev.permalink:
            lines.append(ev.permalink)
        lines.append(f"\nPourquoi : {a.reason}" + (f" ({a.note})" if a.note else ""))
        if a.text:
            label = ("Commentaire suggéré (à poster toi-même)" if a.action == "propose"
                     else "Réponse proposée")
            lines.append(f"\n{label} :\n{a.text}")
        pid = pid_for(ev.id)
        if self.tg is None:
            a.status, a.note = "failed", "Telegram non configuré : validation impossible"
            return
        self.store.save_pending(pid, {"event": asdict(ev), "text": a.text, "approve": approve})
        self.tg.send("\n".join(lines), pid=pid, approve=approve)
        a.status = "sent_for_approval"

    # --------------------------------------------------- validations Telegram
    def process_approvals(self):
        if not self.tg:
            return
        offset = self.store.kv_get("telegram_offset")
        clicks, next_offset = self.tg.poll(offset)
        if next_offset != offset:
            self.store.kv_set("telegram_offset", next_offset)
        for decision, pid, cb in clicks:
            pending = self.store.get_pending(pid)
            if not pending:
                self.tg.acknowledge(cb, "déjà traité")
                continue
            payload = pending["payload"]
            if decision == "no":
                self.store.close_pending(pid, "rejected")
                self.tg.acknowledge(cb, "ignoré")
                continue
            approve = payload.get("approve")
            ev = Event(**payload["event"])
            act = {"dm": "reply", "reply": "reply", "like": "like", "hide": "hide"}.get(approve or "")
            if not act:
                self.store.close_pending(pid, "seen")
                self.tg.acknowledge(cb, "noté")
                continue
            a = Action(event_id=ev.id, action=act, text=payload.get("text", ""),
                       reason="validé par Momo", event=ev, original=act)
            self.execute(a)
            self.store.log_action(self.day, a)
            self.store.close_pending(pid, "approved" if a.status == "done" else a.status)
            self.tg.acknowledge(cb, "fait ✅" if a.status == "done" else f"{a.status} : {a.note}")
            self.note(f"Validation Telegram : {act} sur {ev.id} → {a.status}")

    # ------------------------------------------------------------- passage
    def run(self, mode: str = "full"):
        self.process_approvals()
        if mode == "approvals":
            return

        events = self.meta.collect(self.cfg.active_hashtags(self.day))
        already = self.store.seen([e.id for e in events])
        new = [e for e in events if e.id not in already]
        new.sort(key=lambda e: e.created_at)
        new = new[: self.cfg.quota["max_events_per_call"]]
        self.note(f"{len(events)} interactions relevées, {len(new)} nouvelles.")
        if not new:
            return  # rien de nouveau : Claude n'est pas appelé, aucun crédit consommé

        if not self.claude_budget_left():
            self.note("Quota Claude du jour atteint : arrêt.")
            self.notify_quota_once("quota Claude du jour atteint")
            return

        by_id = {e.id: e for e in new}
        try:
            tri = self.brain.triage(new)
        except BrainError as e:
            self.note(f"Tri impossible : {e}")
            return
        self.store.add_usage(self.day, claude_calls=1, cost_usd=tri.cost_usd)

        actions: list[Action] = []
        for d in tri.data.get("decisions", []):
            ev = by_id.get(d.get("event_id"))
            if ev is None:
                continue
            actions.append(Action(event_id=ev.id, action=d.get("action", "ignore"),
                                  reason=d.get("reason", ""), event=ev, original=d.get("action", "")))
        decided = {a.event_id for a in actions}
        # Un événement oublié par Claude sera revu au prochain passage (pas marqué comme vu).

        to_write = [a for a in actions if a.action in guards.NEEDS_TEXT]
        if to_write:
            if self.claude_budget_left():
                try:
                    res = self.brain.write([(a.event, a.action, a.reason) for a in to_write])
                    self.store.add_usage(self.day, claude_calls=1, cost_usd=res.cost_usd)
                    texts = {m["event_id"]: m.get("text", "") for m in res.data.get("messages", [])}
                    for a in to_write:
                        a.text = texts.get(a.event_id, "")
                except BrainError as e:
                    self.note(f"Rédaction impossible : {e}")
            else:
                self.notify_quota_once("quota Claude atteint avant la rédaction")

        done_events: list[Event] = []
        for a in actions:
            if a.action in ("reply",) and not a.text:
                a.note = "texte non rédigé"
                a.status = "blocked"
                self.store.log_action(self.day, a)
                continue
            guards.review(a, self.cfg)
            self.execute(a)
            self.store.log_action(self.day, a)
            self.note(f"{a.event_id} : {a.original} → {a.action} [{a.status}]"
                      + (f" — {a.note}" if a.note else "")
                      + (f" — « {a.text[:200]} »" if a.text else ""))
            if a.status in ("done", "sent_for_approval", "failed"):
                done_events.append(a.event)

        if not self.cfg.dry_run:
            self.store.mark_seen(done_events)
        missing = len(new) - len(decided)
        if missing:
            self.note(f"{missing} interaction(s) sans décision, reportée(s).")
        u = self.usage()
        self.note(f"Usage du jour : {u['claude_calls']} appels Claude, {u['cost_usd']:.3f} $ "
                  f"(plafond {self.cfg.quota['max_cost_usd_per_day']} $), {u['replies']} réponses, "
                  f"{u['likes']} likes.")


def write_summary(lines: list[str]):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path and lines:
        with open(path, "a", encoding="utf-8") as f:
            f.write("## Passage de l'agent FanTravel\n\n" + "\n".join(f"- {l}" for l in lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent de promotion FanTravel")
    parser.add_argument("--mode", choices=["full", "approvals"], default="full")
    parser.add_argument("--dry-run", action="store_true", help="n'agit pas sur Meta ni Telegram")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    cfg = load_config()
    if args.dry_run:
        cfg.dry_run = True
    if not cfg.mock and not cfg.secrets.meta_token:
        msg = "Secrets Meta non configurés : agent en attente (voir README, étape 5)."
        log.warning(msg)
        write_summary([msg])
        return 0
    agent = Agent(cfg)
    try:
        agent.run(args.mode)
    finally:
        write_summary(agent.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
