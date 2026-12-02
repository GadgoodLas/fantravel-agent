"""Validation humaine par un bot Telegram : l'agent envoie, Momo appuie sur un bouton.

Pas de serveur : les clics sont relevés à chaque passage avec getUpdates.
Seuls les clics venant de TELEGRAM_CHAT_ID sont pris en compte.
"""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)

BUTTON_LABELS = {"reply": "✅ Publier", "dm": "✅ Envoyer", "like": "❤️ Liker", "hide": "🙈 Masquer"}


class Telegram:
    def __init__(self, token: str, chat_id: str):
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat_id = str(chat_id)
        self.http = httpx.Client(timeout=30)

    def _call(self, method: str, **payload) -> dict:
        r = self.http.post(f"{self.base}/{method}", json=payload)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method}: {data}")
        return data["result"]

    def send(self, text: str, pid: str | None = None, approve: str | None = None) -> int:
        buttons = []
        if pid and approve:
            buttons.append({"text": BUTTON_LABELS.get(approve, "✅ OK"), "callback_data": f"ok:{pid}"})
        if pid:
            buttons.append({"text": "✖️ Ignorer", "callback_data": f"no:{pid}"})
        payload = {"chat_id": self.chat_id, "text": text[:4000], "disable_web_page_preview": False}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [buttons]}
        return self._call("sendMessage", **payload)["message_id"]

    def poll(self, offset: int | None) -> tuple[list[tuple[str, str, dict]], int | None]:
        """Renvoie [(décision 'ok'|'no', pid, callback)] et le prochain offset."""
        params = {"timeout": 0, "allowed_updates": ["callback_query"]}
        if offset is not None:
            params["offset"] = offset
        updates = self._call("getUpdates", **params)
        out, next_offset = [], offset
        for u in updates:
            next_offset = u["update_id"] + 1
            cb = u.get("callback_query")
            if not cb:
                continue
            if str(cb.get("from", {}).get("id")) != self.chat_id:
                log.warning("Clic Telegram ignoré : expéditeur non autorisé")
                continue
            decision, _, pid = (cb.get("data") or "").partition(":")
            if decision in ("ok", "no") and pid:
                out.append((decision, pid, cb))
        return out, next_offset

    def acknowledge(self, cb: dict, note: str):
        try:
            self._call("answerCallbackQuery", callback_query_id=cb["id"], text=note[:180])
            msg = cb.get("message") or {}
            if msg:
                self._call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                           text=(msg.get("text", "") + f"\n\n→ {note}")[:4000])
        except Exception as e:  # l'accusé de réception n'est pas critique
            log.warning("Accusé Telegram impossible : %s", e)


class MockTelegram:
    def __init__(self):
        self.sent: list[dict] = []
        self.clicks: list[tuple[str, str, dict]] = []

    def send(self, text, pid=None, approve=None):
        self.sent.append({"text": text, "pid": pid, "approve": approve})
        return len(self.sent)

    def poll(self, offset):
        clicks, self.clicks = self.clicks, []
        return clicks, offset

    def acknowledge(self, cb, note):
        pass
