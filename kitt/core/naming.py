from __future__ import annotations

from kitt.core.i18n import t

_STATE = {"name": ""}


def set_user_name(name: str) -> None:
    _STATE["name"] = (name or "").strip()


def user_name() -> str:
    return _STATE["name"]


def speaker_label() -> str:
    return _STATE["name"] or t("Kullanıcı")


def fill(text: str) -> str:
    name = _STATE["name"]
    if name:
        return text.replace("@ad", name)
    out = text.replace(", @ad", "").replace("@ad, ", "").replace(" @ad", "").replace("@ad", "")
    return out[:1].upper() + out[1:]


def address_rule() -> str:
    name = _STATE["name"]
    if name:
        return t("Kullanıcının adı {name}; ona adıyla, {name} diye hitap edersin. ", name=name)
    return t("Kullanıcıya doğrudan, ad kullanmadan hitap edersin. ")
