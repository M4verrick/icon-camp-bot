"""A stand-in for the Telegram Bot API, plugged into python-telegram-bot's
request layer. The real Application, Bot and handlers run unchanged; only the
HTTP calls are answered here. Nothing leaves the machine."""

import itertools
import json

from telegram.request import BaseRequest

BOT_USER = {"id": 999, "is_bot": True, "first_name": "ICON Camp Bot", "username": "icon_test_bot"}
_ids = itertools.count(1)


class FakeTelegram(BaseRequest):
    def __init__(self):
        self.calls = []          # (method, parameters) for every successful call
        self.errors = {}         # chat_id -> list of (status, body) to answer before succeeding
        self._message_ids = itertools.count(1000)

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    @property
    def read_timeout(self):
        return None

    async def do_request(self, url, method, request_data=None, read_timeout=None, write_timeout=None,
                         connect_timeout=None, pool_timeout=None):
        name = url.rsplit("/", 1)[-1]
        params = request_data.parameters if request_data else {}
        chat = params.get("chat_id")
        if self.errors.get(chat):
            status, body = self.errors[chat].pop(0)
            return status, json.dumps(body).encode()
        self.calls.append((name, params))
        if name == "getMe":
            result = BOT_USER
        elif name.startswith("send") or name.startswith("edit"):
            result = {"message_id": next(self._message_ids), "date": 0,
                      "chat": {"id": chat, "type": "private"}, "text": params.get("text", "")}
        else:
            result = True
        return 200, json.dumps({"ok": True, "result": result}).encode()

    # --- helpers for assertions ---
    def sent_to(self, chat_id):
        return [(n, p) for n, p in self.calls if p.get("chat_id") == chat_id]

    def texts(self, chat_id):
        return [p.get("text") or p.get("caption") or "" for _, p in self.sent_to(chat_id)]

    def last_text(self, chat_id):
        return self.texts(chat_id)[-1]

    def last_buttons(self, chat_id):
        """callback_data (or url) of every inline button in the latest message with a keyboard."""
        for _, p in reversed(self.sent_to(chat_id)):
            markup = p.get("reply_markup")
            if isinstance(markup, str):
                markup = json.loads(markup)
            if markup and "inline_keyboard" in markup:
                return [b.get("callback_data") or b.get("url") for row in markup["inline_keyboard"] for b in row]
        return []

    def clear(self):
        self.calls.clear()


def _user(uid, username):
    user = {"id": uid, "is_bot": False, "first_name": f"User{uid}"}
    if username:
        user["username"] = username
    return user


def text_update(uid, text, username=None):
    n = next(_ids)
    message = {"message_id": n, "date": 0, "chat": {"id": uid, "type": "private"},
               "from": _user(uid, username), "text": text}
    if text.startswith("/"):
        message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    return {"update_id": n, "message": message}


def button_update(uid, data, username=None):
    n = next(_ids)
    return {"update_id": n, "callback_query": {
        "id": str(n), "from": _user(uid, username), "chat_instance": "test", "data": data,
        "message": {"message_id": n, "date": 0, "chat": {"id": uid, "type": "private"},
                    "from": BOT_USER, "text": "menu"}}}


def location_update(uid, lat, lon, username=None):
    n = next(_ids)
    return {"update_id": n, "message": {"message_id": n, "date": 0, "chat": {"id": uid, "type": "private"},
                                        "from": _user(uid, username),
                                        "location": {"latitude": lat, "longitude": lon}}}
