"""Použitie:
  python -m agent check            # kontrola pripojenia Meta (iba čítanie, nič nezverejní)
  python -m agent once             # jednorazový termín z config.yaml → one_off (skúška)
  python -m agent once --live      # jednorazový termín naostro (iba ak LIVE_PUBLISHING=true)
  python -m agent run              # pravidelný beh – skúška bez zverejnenia (predvolené)
  python -m agent run --live       # ostrý beh – funguje iba ak LIVE_PUBLISHING=true
  python -m agent report           # týždenný prehľad
  python -m agent status           # stav všetkých videí a kanálov
  python -m agent mark-done STEM KANAL URL   # ručne zverejnené (napr. TikTok manual)
  python -m agent reset STEM KANAL           # po oprave chyby: skúsiť kanál znova
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import yaml

from . import report as rep
from .notify import Notifier
from .runner import Agent
from .state import State

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(root: str):
    with open(os.path.join(root, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    with open(os.path.join(root, "products.yaml"), encoding="utf-8") as f:
        products = yaml.safe_load(f) or {}
    return cfg, products


def exit_code(res: dict) -> int:
    """0 = všetko v poriadku; 1 = neúspešné publikovanie alebo zastavenie → workflow skončí chybou."""
    if res.get("fatal"):
        print(f"VÝSLEDOK: ZASTAVENÉ – {res['fatal']}")
        return 1
    if res.get("errors"):
        print("VÝSLEDOK: CHYBA\n" + "\n".join(f"  - {e}" for e in res["errors"]))
        return 1
    print("VÝSLEDOK: OK")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agent")
    ap.add_argument("cmd", choices=["run", "once", "check", "report", "status", "mark-done", "reset", "block"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--source", choices=["local", "gdrive"], help="prepíše source.type z config.yaml")
    ap.add_argument("--out", help="priečinok pre výstup skúšky")
    a = ap.parse_args(argv)

    if a.cmd == "block":
        # Volá workflow, keď zlyhá záverečné uloženie stavu. Nepoužíva git – iba GitHub API.
        from .notify import open_block_issue
        reason = " ".join(a.args) or "Stav sa nepodarilo uložiť do repozitára"
        try:
            url = open_block_issue(reason, os.environ)
        except Exception as e:  # noqa: BLE001
            print(f"::error title=Blokovanie zlyhalo::{e}")
            return 1
        print(f"Blokujúce issue: {url}")
        return 0

    cfg, products = load(a.root)
    if a.source:
        cfg["source"]["type"] = a.source
    if cfg["source"]["type"] == "local":
        cfg["source"]["local_path"] = os.path.join(a.root, cfg["source"]["local_path"])

    live = a.live and os.environ.get("LIVE_PUBLISHING", "").lower() == "true"
    if a.live and not live:
        print("POZOR: --live bez LIVE_PUBLISHING=true → beží iba skúška bez zverejnenia.")
    state_path = os.path.join(a.root, "state", "state.json" if live else "dryrun_state.json")
    state = State(state_path, git_checkpoint=live and os.environ.get("STATE_GIT_PUSH") == "1")

    if a.cmd == "check":
        from .check import run as check_run
        ok = True
        print("Kontrola pripojenia (iba čítanie, nič sa nezverejňuje):")
        for name, good, msg in check_run(cfg):
            ok &= good
            print(f"  {'✓' if good else '✗'} {name}: {msg}")
        return 0 if ok else 1
    if a.cmd in ("run", "once"):
        agent = Agent(a.root, cfg, products, state, dry_run=not live)
        res = agent.run() if a.cmd == "run" else agent.run_once()
        if not live and res["videos"]:
            from .preview import write_preview
            out = a.out or os.path.join(a.root, "dryrun")
            write_preview(res, out)
            print(f"Náhľad skúšky: {out}")
        return exit_code(res)
    if a.cmd == "report":
        title, body = rep.build(state, products)
        Notifier(cfg, state, dry_run=not live).report(title, body)
        return 0
    if a.cmd == "status":
        print(json.dumps({s: {c: {k: r.get(k) for k in ("status", "url", "last_error", "attempts")}
                              for c, r in v["channels"].items()} for s, v in state.data["videos"].items()},
                         ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "mark-done":
        stem, ch, url = a.args
        state.update(stem, ch, status="verified", url=url, note="zverejnené ručne")
        state.clear_notified(f"err:{stem}:{ch}")
        return 0
    if a.cmd == "reset":
        stem, ch = a.args
        r = state.rec(stem, ch)
        keep = {k: r.get(k) for k in ("remote_id", "container_id", "media_id", "session_uri", "uploaded") if r.get(k)}
        state.update(stem, ch, status="published" if keep.get("remote_id") or keep.get("media_id") else "pending",
                     attempts=0, last_error=None, note="reset používateľom")
        state.clear_notified(f"err:{stem}:{ch}")
        state.clear_notified(f"secret:{ch}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
