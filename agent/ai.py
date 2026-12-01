"""AI krok: pri novom videe bez záznamu v products.yaml pripraví návrh cez Claude API.

Návrh sa uloží do products_drafts.yaml s approved: false – agent ho NEzverejní, kým ho
neschváliš (presunieš do products.yaml a nastavíš approved: true). Tak sa na sociálne siete
nikdy nedostane neschválené tvrdenie o produkte.
"""
from __future__ import annotations

import json
import os
import re

import yaml

from .http import Http

PROMPT = """Si copywriter slovenského e-shopu s autokozmetikou K2 ({shop}).
Video sa volá "{stem}". Priprav YAML záznam pre katalóg so slovenskými textmi na sociálne siete.
Pravidlá: píš po slovensky, tykaj, nevymýšľaj technické parametre ani sľuby, ktoré nie sú zrejmé
z názvu produktu; benefits = 3 krátke body; hook = 1 krátka veta s 1 emoji; yt_title max 70 znakov;
hashtags 5–7 bez #, posledný "kappy". Odpovedz IBA JSON objektom s kľúčmi:
name, full_name, hook, benefits, yt_title, hashtags, cover_sec (odhad, číslo), priority (číslo 50).
"""


def draft_product(stem: str, cfg: dict, http: Http, env=None) -> dict | None:
    env = env if env is not None else os.environ
    key = env.get("ANTHROPIC_API_KEY")
    if not (cfg.get("ai", {}).get("enabled") and key):
        return None
    r = http.call("POST", "https://api.anthropic.com/v1/messages", "anthropic",
                  headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                  json={"model": cfg["ai"].get("model", "claude-sonnet-5-5"), "max_tokens": 800,
                        "messages": [{"role": "user", "content": PROMPT.format(shop=cfg["shop"]["label"], stem=stem)}]})
    text = "".join(b.get("text", "") for b in r.json().get("content", []))
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    d = json.loads(m.group(0))
    d.update({"approved": False, "url": None})
    return d


def save_draft(stem: str, draft: dict, path: str = "products_drafts.yaml") -> None:
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    data[stem] = draft
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
