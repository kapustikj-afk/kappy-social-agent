"""Jednorazové pripojenie Metricoolu (pre TikTok).

Predpoklad: Metricool plán Advanced (obsahuje API) a TikTok účet pripojený v Metricoole.
Token: Metricool → Account Settings → API → REST API Access token.
userId a blogId sú v adrese pri otvorenej značke: ...?blogId=XXXX&userId=YYYY
"""
from __future__ import annotations

import getpass
import sys

import requests

from _secrets import set_secret


def main() -> None:
    token = getpass.getpass("Metricool API token (skryté): ").strip()
    user_id = input("Metricool userId: ").strip()
    blog_id = input("Metricool blogId (značka Kappy): ").strip()
    r = requests.get("https://app.metricool.com/api/admin/simpleProfiles",
                     params={"userId": user_id, "blogId": blog_id}, headers={"X-Mc-Auth": token}, timeout=30)
    if not r.ok:
        sys.exit(f"Metricool odmietol prístup ({r.status_code}). Skontroluj plán Advanced, token a ID.")
    brands = r.json() if isinstance(r.json(), list) else r.json().get("data", [])
    names = [f"{b.get('label') or b.get('title')} ({b.get('id')})" for b in brands]
    print("  Značky:", ", ".join(names) or "?")
    set_secret("METRICOOL_TOKEN", token)
    set_secret("METRICOOL_USER_ID", user_id)
    set_secret("METRICOOL_BLOG_ID", blog_id)
    print("Hotovo: Metricool je pripojený.")


if __name__ == "__main__":
    main()
