"""Jednorazové pripojenie Facebook stránky + Instagram účtu.

Spúšťa sa na tvojom počítači v priečinku repozitára:  python tools/connect_meta.py
Potrebuješ: Meta aplikáciu (App ID, App Secret) a krátkodobý User token z Graph API Explorer
s oprávneniami: pages_show_list, pages_read_engagement, pages_manage_posts,
instagram_basic, instagram_content_publish, business_management
a pre vlastnú obálku na Facebooku aj pages_read_user_content, pages_manage_engagement.

Nástroj vymení token za dlhodobý token stránky (bez expirácie), nájde Instagram účet a všetko
uloží rovno do GitHub Secrets. Tokeny sa zadávajú skryto a nikde sa nevypisujú.
"""
from __future__ import annotations

import getpass
import sys

import requests

from _secrets import set_secret

G = "https://graph.facebook.com/v25.0"


def main() -> None:
    app_id = input("Meta App ID: ").strip()
    app_secret = getpass.getpass("Meta App Secret (skryté): ").strip()
    short = getpass.getpass("User token z Graph API Explorer (skryté): ").strip()

    r = requests.get(f"{G}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": app_secret,
        "fb_exchange_token": short}, timeout=30)
    if not r.ok:
        sys.exit(f"Výmena tokenu zlyhala: {r.json().get('error', {}).get('message')}")
    long_user = r.json()["access_token"]

    pages = requests.get(f"{G}/me/accounts", params={
        "fields": "id,name,access_token,tasks,instagram_business_account{id,username}", "access_token": long_user},
        timeout=30).json().get("data", [])
    if not pages:
        sys.exit("Token nevidí žiadnu stránku – skontroluj oprávnenia a výber stránky v Explorer.")
    for i, p in enumerate(pages):
        ig = p.get("instagram_business_account") or {}
        print(f"  [{i}] {p['name']} (FB {p['id']})  Instagram: @{ig.get('username', '— neprepojený —')}")
    page = pages[int(input("Číslo stránky Kappy: ").strip() or 0)]
    if "CREATE_CONTENT" not in (page.get("tasks") or []):
        sys.exit("Tvoj účet nemá na stránke úlohu CREATE_CONTENT (vytváranie obsahu) – požiadaj o plný prístup.")
    ig = page.get("instagram_business_account")
    if not ig:
        sys.exit("Stránka nemá prepojený profesionálny Instagram účet (Nastavenia stránky → Prepojené účty).")

    dbg = requests.get(f"{G}/debug_token", params={"input_token": page["access_token"],
                                                    "access_token": f"{app_id}|{app_secret}"}, timeout=30).json()
    d = dbg.get("data", {})
    need = {"pages_manage_posts", "pages_read_engagement", "pages_show_list", "instagram_basic",
            "instagram_content_publish"}
    missing = need - set(d.get("scopes", []))
    if missing:
        sys.exit(f"Tokenu chýbajú oprávnenia: {', '.join(sorted(missing))}")
    cover_missing = {"pages_read_user_content", "pages_manage_engagement"} - set(d.get("scopes", []))
    if cover_missing:
        print(f"  Upozornenie: bez {', '.join(sorted(cover_missing))} sa na Facebooku nenastaví vlastná obálka "
              "(video sa zverejní s automatickou obálkou).")
    print(f"  Token stránky: platný={d.get('is_valid')}, expirácia={'nikdy' if d.get('expires_at') == 0 else d.get('expires_at')}")

    set_secret("META_PAGE_TOKEN", page["access_token"])
    set_secret("META_PAGE_ID", page["id"])
    set_secret("META_IG_USER_ID", ig["id"])
    print(f"Hotovo: Facebook „{page['name']}“ a Instagram @{ig.get('username')} sú pripojené.")


if __name__ == "__main__":
    main()
