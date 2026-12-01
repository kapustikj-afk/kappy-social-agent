"""Stav každého videa zvlášť pre každý kanál – zabraňuje duplicitám pri opakovaní.

Stavy kanála:
  pending      – ešte sa nezačalo
  uploading    – nahrávanie začalo (uložené ID relácie/kontajnera → pri páde sa pokračuje, nie znova)
  processing   – platforma video spracúva
  scheduled    – Facebook má video naplánované na presný čas (čaká sa na zverejnenie)
  published    – zverejnené, čaká na overenie
  verified     – overené: video je verejne dostupné, máme odkaz
  failed       – dočasná chyba, skúsi sa pri ďalšom behu (max. max_attempts)
  needs_action – treba zásah človeka (raz sa pošle upozornenie)
  skipped      – kanál vypnutý pre toto video
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone

DONE = {"published", "scheduled", "verified", "skipped"}
IN_FLIGHT = {"uploading", "processing", "published", "scheduled"}


class StateSaveError(RuntimeError):
    """Stav sa nepodarilo uložiť do repozitára. Ďalšie publikačné kroky sa NESMÚ vykonať – inak by
    po páde ďalší beh nevedel, čo už je na platforme, a hrozila by duplicita."""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class State:
    def __init__(self, path: str, git_checkpoint: bool = False, pusher=None):
        self.path = path
        self.git_checkpoint = git_checkpoint
        self.pusher = pusher or self._git_push
        self.broken: str | None = None  # po prvom zlyhaní ostáva stav „pokazený" až do konca behu
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        else:
            self.data = {"version": 1, "videos": {}, "notified": {}}
        self.data.setdefault("notified", {})

    # --- čítanie ---
    def video(self, stem: str) -> dict:
        v = self.data["videos"].setdefault(stem, {})
        v.setdefault("channels", {})       # tolerancia voči neúplnému (napr. ručne obnovenému) stavu
        v.setdefault("first_seen", now_iso())
        return v

    def rec(self, stem: str, channel: str) -> dict:
        return self.video(stem)["channels"].setdefault(
            channel, {"status": "pending", "attempts": 0, "history": []}
        )

    def all_records(self):
        for stem, v in self.data["videos"].items():
            for ch, r in v["channels"].items():
                yield stem, ch, r

    # --- zápis ---
    def update(self, stem: str, channel: str, note: str | None = None, **fields) -> dict:
        r = self.rec(stem, channel)
        old = r.get("status")
        r.update(fields)
        r["updated_at"] = now_iso()
        if fields.get("status") and fields["status"] != old or note:
            r["history"].append({"at": r["updated_at"], "status": r["status"], "note": (note or "")[:300]})
            r["history"] = r["history"][-20:]
        self.save()
        return r

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, self.path)  # atomický zápis lokálne
        if self.git_checkpoint:
            if self.broken:
                raise StateSaveError(self.broken)
            try:
                self.pusher()
            except Exception as e:  # noqa: BLE001
                self.broken = f"Stav sa nepodarilo uložiť na GitHub: {e}"
                self.write_push_failed_marker(self.broken)
                raise StateSaveError(self.broken) from e

    @property
    def marker_path(self) -> str:
        return os.path.join(os.path.dirname(self.path) or ".", ".push_failed")

    def write_push_failed_marker(self, reason: str) -> None:
        """Značka pre workflow: nahraj state.json ako artefakt (záloha), lebo push zlyhal."""
        with open(self.marker_path, "w", encoding="utf-8") as f:
            f.write(f"{now_iso()} {reason}\n")

    def preflight(self) -> None:
        """Pred prvým publikačným krokom overí, že ukladanie stavu na GitHub funguje."""
        if self.git_checkpoint:
            self.save()

    def _git_push(self) -> None:
        """Na hostingu: po každej zmene stavu commit + push. Pri neúspechu vyhodí výnimku."""
        def git(*args, check=True):
            r = subprocess.run(["git", *args], capture_output=True, text=True)
            if check and r.returncode != 0:
                raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:300]}")
            return r
        git("add", self.path)
        if git("diff", "--cached", "--quiet", check=False).returncode != 0:
            git("commit", "-m", "agent: stav", "--quiet")
        err = ""
        for _ in range(3):
            r = git("push", "--quiet", check=False)
            if r.returncode == 0:
                return
            err = (r.stderr or r.stdout).strip()[:300]
            git("pull", "--rebase", "--quiet", check=False)
        raise RuntimeError(f"git push zlyhal 3×: {err}")

    # --- upozornenia bez opakovania ---
    def should_notify(self, key: str) -> bool:
        return key not in self.data["notified"]

    def mark_notified(self, key: str) -> None:
        self.data["notified"][key] = now_iso()
        self.save()

    def clear_notified(self, prefix: str) -> None:
        for k in [k for k in self.data["notified"] if k.startswith(prefix)]:
            del self.data["notified"][k]
        self.save()
