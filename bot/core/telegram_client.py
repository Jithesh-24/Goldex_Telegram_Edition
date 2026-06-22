"""
Tiny Telegram Bot API client over the stdlib (urllib) — no third-party deps,
works cleanly on Python 3.14. Supports long-poll getUpdates, sendMessage and
sendDocument (for CSV export).
"""
from __future__ import annotations
import io
import os
import json
import uuid
import urllib.request
import urllib.parse
from typing import Optional


class TelegramClient:
    def __init__(self, token: str, timeout: int = 30, proxy: str = ""):
        self.base = f"https://api.telegram.org/bot{token}"
        self.timeout = timeout
        # build_opener() already honours HTTP(S)_PROXY env vars; an explicit
        # proxy (telegram.proxy in config) overrides that for blocked networks.
        if proxy:
            handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            self.opener = urllib.request.build_opener(handler)
        else:
            self.opener = urllib.request.build_opener()
        self.last_ok: bool = True   # set by get_updates so callers can see Telegram health

    def _get(self, method: str, params: dict) -> dict:
        url = f"{self.base}/{method}?{urllib.parse.urlencode(params)}"
        with self.opener.open(url, timeout=self.timeout + 10) as r:
            return json.loads(r.read().decode("utf-8"))

    def _post(self, method: str, data: dict) -> dict:
        body = urllib.parse.urlencode(data).encode("utf-8")
        req = urllib.request.Request(f"{self.base}/{method}", data=body)
        with self.opener.open(req, timeout=self.timeout + 10) as r:
            return json.loads(r.read().decode("utf-8"))

    # -- API ---------------------------------------------------------------- #
    def get_me(self) -> dict:
        # Never raise — a network blip must not crash the caller (the bot keeps
        # running on the terminal feed and retries Telegram).
        try:
            return self._get("getMe", {})
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def get_updates(self, offset: int = 0) -> list[dict]:
        try:
            resp = self._get("getUpdates",
                             {"offset": offset, "timeout": self.timeout})
            self.last_ok = True
            return resp.get("result", []) if resp.get("ok") else []
        except Exception:
            self.last_ok = False
            return []

    def send_message(self, chat_id, text: str, parse_mode: str = "HTML") -> dict:
        # Telegram hard-caps messages at 4096 chars.
        text = text[:4090]
        try:
            return self._post("sendMessage", {
                "chat_id": chat_id, "text": text,
                "parse_mode": parse_mode, "disable_web_page_preview": "true"})
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def send_document(self, chat_id, file_path: str, caption: str = "") -> dict:
        boundary = uuid.uuid4().hex
        with open(file_path, "rb") as f:
            file_bytes = f.read()
        fname = os.path.basename(file_path)
        buf = io.BytesIO()

        def field(name, value):
            buf.write(f"--{boundary}\r\n".encode())
            buf.write(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
            buf.write(f"{value}\r\n".encode())

        field("chat_id", chat_id)
        if caption:
            field("caption", caption[:1000])
        buf.write(f"--{boundary}\r\n".encode())
        buf.write(f'Content-Disposition: form-data; name="document"; filename="{fname}"\r\n'.encode())
        buf.write(b"Content-Type: text/csv\r\n\r\n")
        buf.write(file_bytes)
        buf.write(f"\r\n--{boundary}--\r\n".encode())

        req = urllib.request.Request(f"{self.base}/sendDocument", data=buf.getvalue())
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            return {"ok": False, "error": str(e)}
