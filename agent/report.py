"""Týždenný prehľad: čo sa zverejnilo (s odkazmi), čo zlyhalo a čo je na rade."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

NAMES = {"facebook": "Facebook", "instagram": "Instagram", "youtube": "YouTube", "tiktok": "TikTok"}


def build(state, products: dict, days: int = 7) -> tuple[str, str]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    published, problems = [], []
    for stem, ch, r in state.all_records():
        t = r.get("updated_at")
        recent = t and datetime.fromisoformat(t) >= since
        if r["status"] == "verified" and recent:
            published.append(f"- {stem} → {NAMES.get(ch, ch)}: {r.get('url')}")
        elif r["status"] in ("needs_action", "failed"):
            problems.append(f"- {stem} → {NAMES.get(ch, ch)}: {r['status']} – {r.get('last_error', '')[:200]}")
        elif r["status"] in ("uploading", "processing", "published", "scheduled"):
            problems.append(f"- {stem} → {NAMES.get(ch, ch)}: ešte sa spracúva ({r['status']})")
    done = {s for s, v in state.data["videos"].items()
            if v["channels"] and all(r["status"] in ("verified", "skipped") for r in v["channels"].values())}
    queue = sorted(((p.get("priority", 99), s) for s, p in products.items() if s not in done))
    queue_txt = [f"- {s}" + ("" if products[s].get("approved") and products[s].get("url") else " (čaká na schválenie)")
                 for _, s in queue[:6]]
    week = datetime.now().strftime("%d. %m. %Y")
    title = f"Kappy – týždenný prehľad ({week})"
    body = "\n".join([
        f"Zverejnené za posledných {days} dní: {len(published)}",
        *(published or ["- nič"]),
        "",
        "Chyby a rozpracované:",
        *(problems or ["- žiadne"]),
        "",
        "Na rade:",
        *(queue_txt or ["- fronta je prázdna"]),
    ])
    return title, body
