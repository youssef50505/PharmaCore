"""Extension points for the shared-device attendance sessions.

The quick user switch calls these; the attendance session lane registers real handlers.
With nothing registered every call is a no-op, so the switch works on its own.
"""
from typing import Callable

_switch: list[Callable] = []
_login: list[Callable] = []
_logout: list[Callable] = []


def register_switch(fn: Callable) -> None:
    """fn(db, from_user, to_user, request). Runs in the same DB transaction as the switch."""
    _switch.append(fn)


def register_login(fn: Callable) -> None:
    _login.append(fn)


def register_logout(fn: Callable) -> None:
    _logout.append(fn)


def on_switch(db, from_user, to_user, request) -> None:
    for fn in list(_switch):
        fn(db, from_user, to_user, request)


def on_login(db, user, request) -> None:
    for fn in list(_login):
        fn(db, user, request)


def on_logout(db, user, request) -> None:
    for fn in list(_logout):
        fn(db, user, request)


def reset() -> None:
    _switch.clear()
    _login.clear()
    _logout.clear()
