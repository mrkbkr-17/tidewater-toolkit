"""Addresses the engine will send keys to: https, or http only to a server on this machine."""

from __future__ import annotations

import re

from ..settings import shown

LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
_URL_RE = re.compile(r"^(https?)://(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+)(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?$")


class EndpointRefused(ValueError):
    """An address the engine will not send keys to, said in plain words."""


def check_endpoint(url: str) -> str:
    """The address as given, or EndpointRefused: https, or http only to this machine; no user or
    password in it; no query."""
    if "@" in url:
        raise EndpointRefused("the address must not hold a user name or password; keys come from the AWS profile")
    m = _URL_RE.fullmatch(url)
    if not m:
        raise EndpointRefused(f"{shown(url)!r} is not an address like https://s3.example.com or http://localhost:4566")
    scheme, host = m.group(1), m.group(2).strip("[]").lower()
    if scheme == "http" and host not in LOOPBACK_HOSTS:
        raise EndpointRefused("plain http is only for a server on this machine (localhost); use https")
    return url


def is_loopback(url: str | None) -> bool:
    """Whether the address is a server on this machine."""
    if not url:
        return False
    m = _URL_RE.fullmatch(url)
    return bool(m) and m.group(2).strip("[]").lower() in LOOPBACK_HOSTS
