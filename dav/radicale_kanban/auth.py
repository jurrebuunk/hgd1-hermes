"""Radicale login against the board's app passwords (board/dav.py)."""
from radicale import auth

from .storage import BoardError, api


class Auth(auth.BaseAuth):
    def _login(self, login, password):
        try:
            ok = api("POST", "/auth", body={"user": login, "password": password}).get("ok")
        except BoardError:
            ok = False
        return login if ok else ""
