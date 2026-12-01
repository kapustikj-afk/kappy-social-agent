"""Kontrola pripojenia Meta účtov – IBA ČÍTANIE, nič sa nevytvára ani nezverejňuje.

Overí reálnym API: platnosť tokenu stránky, prístup k stránke a jej Reels, prepojený Instagram účet
a jeho aktuálny limit zverejnení (content_publishing_limit).
"""
from __future__ import annotations

import os

from .http import ApiError, Http
from .publishers.base import GRAPH


def run(cfg: dict, env=None, http: Http | None = None) -> list[tuple[str, bool, str]]:
    env = env if env is not None else os.environ
    http = http or Http()
    out: list[tuple[str, bool, str]] = []

    def step(name, fn):
        try:
            out.append((name, True, fn()))
        except KeyError as e:
            out.append((name, False, f"chýba GitHub Secret {e}"))
        except ApiError as e:
            out.append((name, False, str(e)))

    tok = env.get("META_PAGE_TOKEN", "")
    page = env.get("META_PAGE_ID", "")
    ig = env.get("META_IG_USER_ID", "")

    def need(v, n):
        if not v:
            raise KeyError(n)

    if cfg["channels"].get("facebook", {}).get("enabled"):
        def fb_page():
            need(tok, "META_PAGE_TOKEN"); need(page, "META_PAGE_ID")
            j = http.call("GET", f"{GRAPH}/{page}", "facebook",
                          params={"fields": "id,name,link", "access_token": tok}).json()
            return f"stránka „{j.get('name')}“ ({j.get('id')})"

        def fb_reels():
            need(tok, "META_PAGE_TOKEN"); need(page, "META_PAGE_ID")
            j = http.call("GET", f"{GRAPH}/{page}/video_reels", "facebook",
                          params={"fields": "id", "limit": 1, "access_token": tok}).json()
            return f"čítanie Reels OK ({len(j.get('data', []))} posledný)"
        step("Facebook – stránka", fb_page)
        step("Facebook – prístup k Reels", fb_reels)

    if cfg["channels"].get("instagram", {}).get("enabled"):
        def ig_acc():
            need(tok, "META_PAGE_TOKEN"); need(ig, "META_IG_USER_ID")
            j = http.call("GET", f"{GRAPH}/{ig}", "instagram",
                          params={"fields": "id,username", "access_token": tok}).json()
            return f"Instagram @{j.get('username')} ({j.get('id')})"

        def ig_limit():
            need(tok, "META_PAGE_TOKEN"); need(ig, "META_IG_USER_ID")
            j = http.call("GET", f"{GRAPH}/{ig}/content_publishing_limit", "instagram",
                          params={"fields": "config,quota_usage", "access_token": tok}).json()
            d = (j.get("data") or [{}])[0]
            return f"zverejnenia za 24 h: {d.get('quota_usage')} / {(d.get('config') or {}).get('quota_total')}"
        step("Instagram – účet", ig_acc)
        step("Instagram – limit zverejnení", ig_limit)
    return out
