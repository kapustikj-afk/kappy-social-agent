"""Slovenské popisy – samostatne pre každý kanál podľa jeho pravidiel.

Ak má produkt v products.yaml pole `caption`, použije sa doslova (schválený text), inak sa text
zostaví zo šablóny:
Facebook  – odkaz je klikateľný → priamo v texte
Instagram – odkaz v popise nie je klikateľný → „odkaz v profile", max. 30 hashtagov, 2 200 znakov
YouTube   – názov max. 100 znakov, popis max. 5 000 znakov; odkaz v popise Shorts nie je klikateľný,
            ale je viditeľný a skopírovateľný
TikTok    – krátky text, „odkaz v profile", max. 2 200 znakov
"""
from __future__ import annotations

LIMITS = {"facebook": 5000, "instagram": 2200, "youtube": 5000, "tiktok": 2200}


def _tags(product: dict, n: int) -> str:
    tags = product.get("hashtags", [])[:n]
    return " ".join("#" + t.lstrip("#") for t in tags)


def _bullets(product: dict, n: int = 3) -> str:
    return "\n".join(f"✅ {b[0].upper() + b[1:]}" for b in product.get("benefits", [])[:n])


def build(product: dict, shop_label: str) -> dict:
    exact = (product.get("caption") or "").strip()
    if exact:
        # Presný schválený popis: použije sa doslova na všetkých kanáloch, nič sa nepridáva.
        title = product.get("yt_title") or product["name"]
        out = {
            "facebook": {"description": exact},
            "instagram": {"caption": exact},
            "youtube": {"title": (title if "#shorts" in title.lower() else f"{title} #Shorts")[:100],
                        "description": exact, "tags": [t.lstrip("#") for t in product.get("hashtags", [])][:15]},
            "tiktok": {"caption": exact},
        }
        check(out)
        return out
    name, url, hook = product["name"], product["url"], product["hook"]
    fb = f"{hook}\n\n{_bullets(product)}\n\n🛒 {name} kúpiš tu: {url}\n\n{_tags(product, 5)}"
    ig = (f"{hook}\n\n{_bullets(product)}\n\n🛒 {name} nájdeš na {shop_label} – odkaz je v profile.\n\n"
          f"{_tags(product, 10)}")
    title = product.get("yt_title") or f"{name} #Shorts"
    if "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    yt_desc = (f"{hook}\n\n{_bullets(product)}\n\n🛒 {product.get('full_name', name)}: {url}\n\n"
               f"{_tags(product, 5)}")
    first_benefit = product.get("benefits", [""])[0]
    tt = (f"{hook} {first_benefit[0].upper() + first_benefit[1:]}. "
          f"🛒 {name} nájdeš na {shop_label} – odkaz v profile. {_tags(product, 5)}")
    out = {
        "facebook": {"description": fb},
        "instagram": {"caption": ig},
        "youtube": {"title": title[:100], "description": yt_desc,
                    "tags": [t.lstrip("#") for t in product.get("hashtags", [])][:15]},
        "tiktok": {"caption": tt},
    }
    check(out)
    return out


def check(c: dict) -> None:
    problems = []
    if len(c["facebook"]["description"]) > LIMITS["facebook"]:
        problems.append("Facebook popis je príliš dlhý")
    ig = c["instagram"]["caption"]
    if len(ig) > 2200 or ig.count("#") > 30:
        problems.append("Instagram popis prekračuje 2 200 znakov alebo 30 hashtagov")
    if len(c["youtube"]["title"]) > 100 or "<" in c["youtube"]["title"] or ">" in c["youtube"]["title"]:
        problems.append("YouTube názov je dlhší ako 100 znakov alebo obsahuje < >")
    if len(c["tiktok"]["caption"]) > 2200:
        problems.append("TikTok popis je príliš dlhý")
    if problems:
        raise ValueError("; ".join(problems))
