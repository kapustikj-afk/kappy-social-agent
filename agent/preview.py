"""Výstup skúšky: čo by agent odoslal na každý kanál (bez tokenov)."""
from __future__ import annotations

import json
import os
import shutil

NAMES = {"facebook": "Facebook Reels", "instagram": "Instagram Reels", "youtube": "YouTube Shorts",
         "tiktok": "TikTok"}


def write_preview(res: dict, out: str) -> None:
    os.makedirs(out, exist_ok=True)
    for stem, v in res["videos"].items():
        item, plans = v["item"], v["plans"]
        d = os.path.join(out, stem)
        os.makedirs(d, exist_ok=True)
        shutil.copy(item.cover_path, os.path.join(d, "obalka.jpg"))
        with open(os.path.join(d, "plan.json"), "w", encoding="utf-8") as f:
            json.dump(plans, f, ensure_ascii=False, indent=2)
        lines = [f"# Skúška bez zverejnenia – {stem}", "",
                 f"- Produkt: {item.product['full_name']}",
                 f"- Odkaz: {item.product['url']}",
                 f"- Video: {item.duration:.1f} s, {item.size/1e6:.1f} MB, "
                 f"{item.extra['probe']['width']}×{item.extra['probe']['height']}, {item.extra['probe']['fps']:g} fps",
                 f"- Obálka: snímka {item.cover_sec:g} s → obalka.jpg"]
        for sch in res.get("schedule", []):
            if sch["video"] == stem:
                lines.append(f"- Jednorazový termín: {sch['at_local']} (Bratislava) = {sch['at_utc']} UTC, "
                             f"kanály: {', '.join(sch['channels'])}")
        lines.append("")
        for ch, p in plans.items():
            lines += [f"## {NAMES.get(ch, ch)}", ""]
            if "nazov" in p:
                lines += [f"**Názov:** {p['nazov']}", ""]
            lines += ["**Popis (presne takto):**", "", "```", p.get("popis", ""), "```", "",
                      f"**Obálka:** {p.get('obalka')}", ""]
            if p.get("cas"):
                lines += [f"**Čas:** {p['cas']}", ""]
            lines += [f"**Odkaz na produkt:** {p.get('odkaz')}", "",
                      "**Volania API (v poradí):**", ""]
            for k in p["kroky"]:
                method = next(iter(k))
                lines.append(f"1. `{method} {k[method]}`")
                kd = k.get("data") or {}
                extra = {x: kd[x] for x in ("video_state", "scheduled_publish_time", "thumb_offset", "media_type",
                                            "upload_type", "share_to_feed") if x in kd}
                if extra:
                    lines.append("   " + ", ".join(f"`{x}={v}`" for x, v in extra.items()))
            lines.append("")
        if res.get("notifications"):
            lines += ["## Upozornenia, ktoré by agent poslal", ""]
            lines += [f"- {n['title']}" for n in res["notifications"]]
        with open(os.path.join(d, "nahlad.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
