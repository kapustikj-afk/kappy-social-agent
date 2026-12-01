"""Hlavná logika agenta: výber videa → príprava → zverejnenie po kanáloch → overenie."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import captions as cap
from . import media
from . import source as src
from .ai import draft_product, save_draft
from .http import ApiError, Http, redact
from .notify import BLOCK_LABEL, BLOCK_TITLE, Notifier, block_body, open_blockers
from .publishers import ORDER, build
from .publishers.base import Item
from .state import DONE, IN_FLIGHT, State, StateSaveError

HELP = {
    "auth": "Pripojenie účtu vypršalo alebo chýba oprávnenie. Spusti znova jednorazové pripojenie "
            "(README → Pripojenie účtov) a potom v GitHub Actions workflow „Kappy – ručné akcie\" "
            "s akciou reset.",
    "invalid": "Platforma video alebo údaje odmietla. Skontroluj chybu nižšie, oprav príčinu a spusti "
               "workflow „Kappy – ručné akcie\" s akciou reset.",
    "rate_limit": "Prekročený limit platformy – agent to skúsi automaticky znova pri ďalšom behu.",
    "transient": "Dočasná chyba – agent to skúsi automaticky znova pri ďalšom behu.",
}


def has_handle(rec: dict) -> bool:
    """Záznam už má niečo na platforme → pred akýmkoľvek ďalším krokom treba overiť, nie znova odoslať."""
    return bool(rec.get("remote_id") or rec.get("media_id") or rec.get("container_id"))


class Agent:
    def __init__(self, root: str, cfg: dict, products: dict, state: State, *, env=None, http: Http | None = None,
                 sleep=time.sleep, dry_run: bool = True, notifier: Notifier | None = None, work_dir: str = ".work",
                 now=None, blocker_lookup=None):
        self.root, self.cfg, self.products, self.state = root, cfg, products, state
        self.env = env if env is not None else os.environ
        self.http = http or Http(sleep=sleep)
        self.sleep = sleep
        self.dry_run = dry_run
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.blocker_lookup = blocker_lookup or (lambda: open_blockers(self.env))
        self.tz = ZoneInfo(cfg.get("timezone", "Europe/Bratislava"))
        self.notifier = notifier or Notifier(cfg, state, self.env, dry_run)
        self.work = os.path.join(root, work_dir)
        self.log: list[str] = []
        self.errors: list[tuple[str | None, str | None, str]] = []  # (video, kanál, text) → workflow skončí chybou
        self.fatal: str | None = None        # zlyhanie uloženia stavu → beh sa zastavil
        self.touched: set[tuple[str, str]] = set()
        self.late_one_off: list[str] = []
        self.pubs = {}
        for ch in ORDER:
            c = cfg["channels"].get(ch, {})
            if c.get("enabled"):
                pub_cfg = cfg.get("publishing", {})
                c = {"search_max_pages": pub_cfg.get("search_max_pages", 20),
                     "uncertain_wait_minutes": pub_cfg.get("uncertain_wait_minutes", 15),
                     **c, "timezone": cfg.get("timezone", "Europe/Bratislava"),
                     "poll_minutes": cfg["publishing"].get(
                         "instagram_poll_minutes" if ch == "instagram" else "verify_poll_minutes", 15)}
                self.pubs[ch] = build(ch, c, http=self.http, state=state, sleep=sleep, env=self.env, now=self.now)

    def say(self, msg: str) -> None:
        print(msg)
        self.log.append(msg)

    # ---------- príprava ----------
    def prepare(self, sf: src.SourceFile, source) -> Item:
        product = self.products[sf.stem]
        path = source.fetch(sf, os.path.join(self.work, "videos"))
        info = media.probe(path)
        problems = media.validate(info)
        if problems:
            raise ApiError("invalid", "video nespĺňa požiadavky: " + "; ".join(problems), None, "video")
        cover = media.make_cover(path, product["cover_sec"], os.path.join(self.work, "covers", f"{sf.stem}.jpg"))
        caps = cap.build(product, self.cfg["shop"]["label"])
        v = self.state.video(sf.stem)
        v.setdefault("sha256", media.sha256(path))
        return Item(sf.stem, path, info["size"], info["duration"], product, caps, cover,
                    float(product["cover_sec"]), sf.public_url, {"probe": info})

    # ---------- výber ----------
    def _channel_open(self, stem: str, ch: str) -> bool:
        r = self.state.rec(stem, ch) if stem in self.state.data["videos"] else {"status": "pending"}
        return r["status"] not in DONE and r["status"] != "needs_action"

    def reserved(self) -> set[str]:
        """Videá s jednorazovým termínom, ktorý ešte platí – pravidelný beh ich nezverejňuje.
        Keď termín uplynie (vrátane okna max_delay_min) a video nevyšlo, vráti sa do pravidelnej fronty,
        takže sa nikdy nevynechá (vyjde v najbližší voľný utorok/štvrtok podľa priority)."""
        now = self.now()
        out = set()
        for o in self.cfg.get("one_off") or []:
            late = timedelta(minutes=int(o.get("max_delay_min", 60)))
            if now <= self.parse_at(o["at"]) + late:
                out.add(o["video"])
        return out

    def select(self, files: list[src.SourceFile]) -> list[src.SourceFile]:
        ready, started = [], []
        reserved = self.reserved()
        for sf in files:
            if sf.stem in reserved:
                continue
            p = self.products.get(sf.stem)
            if p is None:
                self._unknown_product(sf.stem)
                continue
            if p.get("paused"):
                continue  # pozastavené používateľom – ticho preskočiť
            if not p.get("approved") or not p.get("url"):
                self.notifier.need_action(
                    f"approve:{sf.stem}", f"{sf.stem}: čaká na schválenie textov a odkazu",
                    f"Video {sf.name} je v priečinku, ale v products.yaml nemá approved: true alebo chýba url.\n"
                    f"Doplň/oprav texty a odkaz na produkt a nastav approved: true.")
                continue
            if not any(self._channel_open(sf.stem, ch) for ch in self.pubs):
                continue
            touched = sf.stem in self.state.data["videos"] and any(
                r["status"] != "pending" for r in self.state.video(sf.stem)["channels"].values())
            (started if touched else ready).append(sf)
        key = lambda sf: (self.products[sf.stem].get("priority", 99), sf.name)  # noqa: E731
        if started:
            # nedokončené video má prednosť – nové sa nezačne, kým sa predchádzajúce nedokončí
            return sorted(started, key=key)[:1]
        taken = self.day_taken()
        if taken:
            self.say(f"Dnes už je publikačný deň obsadený ({taken}) – nové video nezačínam.")
            return []
        n = int(self.cfg["schedule"].get("videos_per_run", 1))
        return sorted(ready, key=key)[:n]

    def today(self) -> str:
        return self.now().astimezone(self.tz).date().isoformat()

    def day_taken(self) -> str | None:
        """Jedno video za deň: deň je obsadený jednorazovým termínom alebo už začatým videom."""
        today = self.today()
        for o in self.cfg.get("one_off") or []:
            if self.parse_at(o["at"]).astimezone(self.tz).date().isoformat() == today:
                return f"jednorazový termín {o['video']}"
        for stem, v in self.state.data["videos"].items():
            if v.get("slot_day") == today:
                return stem
        return None

    def _unknown_product(self, stem: str) -> None:
        if not self.state.should_notify(f"approve:{stem}"):
            return
        draft = None
        if not self.dry_run:
            try:
                draft = draft_product(stem, self.cfg, self.http, self.env)
                if draft:
                    save_draft(stem, draft, os.path.join(self.root, "products_drafts.yaml"))
            except Exception as e:  # noqa: BLE001
                self.say(f"AI návrh pre {stem} zlyhal: {e}")
        self.notifier.need_action(
            f"approve:{stem}", f"Nové video {stem}: treba schváliť texty",
            "V priečinku je nové video bez záznamu v products.yaml.\n"
            + ("AI pripravila návrh v products_drafts.yaml – skontroluj ho, doplň url a presuň do products.yaml "
               "s approved: true.\n" if draft else "Doplň záznam do products.yaml (vzor: K2_FOX_SK).\n"))

    # ---------- kanály ----------
    def _fail(self, stem: str, ch: str, e: Exception) -> None:
        self.errors.append((stem, ch, f"{stem} → {ch}: {e}"))
        kind = getattr(e, "kind", "transient")
        rec = self.state.rec(stem, ch)
        max_att = int(self.cfg["publishing"].get("max_attempts", 3))
        human = getattr(e, "needs_human", False) or rec.get("attempts", 0) >= max_att
        if str(e).endswith("MANUAL_TIKTOK"):
            item_caption = rec.get("caption_preview", "")
            self.notifier.need_action(f"err:{stem}:{ch}", f"{stem}: zverejni na TikToku ručne",
                                      f"Popis:\n{item_caption}\n\nObálka: snímka {rec.get('cover_sec')} s.\n"
                                      f"Po zverejnení spusti „Kappy – ručné akcie\" → mark-done s odkazom na video.")
            return
        self.state.update(stem, ch, status="needs_action" if human else "failed", last_error=str(e)[:500],
                          note=f"chyba ({kind})")
        self.say(f"  ✗ {ch}: {e}")
        if human:
            self.notifier.need_action(
                f"err:{stem}:{ch}", f"{stem} → {ch}: treba tvoj zásah",
                f"{HELP.get(kind if getattr(e, 'needs_human', False) else 'invalid', '')}\n\n"
                f"Chyba: {e}\nPokusov: {rec.get('attempts')}\n")

    def process(self, item: Item, ch: str, plans: dict) -> None:
        pub = self.pubs[ch]
        rec = self.state.rec(item.stem, ch)
        if rec["status"] in DONE or rec["status"] == "needs_action":
            return
        if self.dry_run:
            plans[ch] = redact(pub.plan(item))
            return
        missing = pub.missing_secrets()
        if missing:
            self.notifier.need_action(f"secret:{ch}", f"Kanál {ch} nie je pripojený",
                                      f"Chýbajú GitHub Secrets: {', '.join(missing)}. Pozri README → Pripojenie účtov.")
            self.say(f"  – {ch}: preskočené, chýba pripojenie ({', '.join(missing)})")
            self.errors.append((item.stem, ch, f"{item.stem} → {ch}: chýba pripojenie ({', '.join(missing)})"))
            return
        self.touched.add((item.stem, ch))
        try:
            if has_handle(rec):
                if pub.verify(item.stem):
                    return
                if rec["status"] in ("published", "scheduled"):
                    return  # odoslané/naplánované, čaká na platformu – nezverejňovať znova
            if rec["status"] == "pending" and rec.get("attempts", 0) == 0:
                found = pub.find_existing(item)
                if found:
                    self.state.update(item.stem, ch, status="published", **found,
                                      note="nájdené už zverejnené video – nezverejňujem znova")
                    return
            self.state.update(item.stem, ch, attempts=rec.get("attempts", 0) + 1, cover_path=item.cover_path,
                              cover_sec=item.cover_sec, caption_preview=json.dumps(item.captions[ch], ensure_ascii=False)[:1500],
                              status="uploading" if rec["status"] in ("pending", "failed") else rec["status"],
                              note=f"pokus {rec.get('attempts', 0) + 1}")
            pub.publish(item)
            self.say(f"  ✓ {ch}: {self.state.rec(item.stem, ch)['status']}")
        except StateSaveError:
            raise
        except ApiError as e:
            self._fail(item.stem, ch, e)
        except Exception as e:  # noqa: BLE001 – neočakávaná chyba = dočasná, s limitom pokusov
            self._fail(item.stem, ch, ApiError("transient", f"{type(e).__name__}: {e}", None, ch))

    def verify_until(self, deadline: datetime) -> None:
        """Overuje rozpracované záznamy každú minútu až do zadaného času (alebo kým nie je všetko overené)."""
        while True:
            self.verify_all(1)
            busy = [1 for _, c, r in self.state.all_records() if c in self.pubs and r["status"] in IN_FLIGHT
                    and has_handle(r)]
            if not busy or self.now() >= deadline:
                return
            self.sleep(60)

    def verify_all(self, minutes: int) -> None:
        for i in range(max(1, minutes)):
            pending = [(s, c) for s, c, r in self.state.all_records()
                       if c in self.pubs and r["status"] in IN_FLIGHT | {"failed"} and has_handle(r)]
            if not pending:
                return
            for stem, ch in pending:
                try:
                    if self.pubs[ch].verify(stem):
                        self.say(f"  ✔ overené {stem} → {ch}: {self.state.rec(stem, ch).get('url')}")
                        self.state.clear_notified(f"err:{stem}:{ch}")
                except StateSaveError:
                    raise
                except ApiError as e:
                    self._fail(stem, ch, e)
                except Exception as e:  # noqa: BLE001
                    self.say(f"  overenie {stem}/{ch} zatiaľ neúspešné: {e}")
            if i + 1 < minutes:
                self.sleep(60)
        for s, c, r in self.state.all_records():
            if r["status"] in IN_FLIGHT and c in self.pubs and has_handle(r):
                self.say(f"  … {s} → {c}: stále sa spracúva, overí sa pri ďalšom behu")

    # ---------- výsledok behu ----------
    def _abort(self, e: StateSaveError) -> None:
        """Uloženie stavu zlyhalo → zastaviť všetky ďalšie publikačné kroky a jasne to ohlásiť."""
        self.fatal = str(e)
        self.state.git_checkpoint = False  # ďalej už len lokálny zápis (workflow ho skúsi uložiť na konci)
        print(f"::error title=Kappy agent zastavený::{e}. Ďalšie publikačné kroky sa nevykonali.")
        self.say(f"ZASTAVENÉ: {e}")
        try:
            self.notifier.need_action("state-save", BLOCK_TITLE,
                                      f"{e}\n\nAgent nespravil žiadne ďalšie publikačné kroky.\n\n" + block_body(str(e)),
                                      label=BLOCK_LABEL)
        except Exception as ne:  # noqa: BLE001
            print(f"[notify] upozornenie zlyhalo: {ne}")

    def _finish(self, result: dict) -> dict:
        warnings: list[str] = []
        if not self.dry_run and not self.fatal:
            now = self.now()
            for stem, ch in sorted(self.touched):
                r = self.state.rec(stem, ch)
                st = r["status"]
                at = datetime.fromisoformat(r["publish_at"]) if r.get("publish_at") else None
                if st == "verified":
                    continue
                if at and at > now and st in IN_FLIGHT:
                    warnings.append(f"{stem} → {ch}: pripravené na termín {at.isoformat()} ({st}) – overí sa po termíne")
                    continue
                if not any(e[0] == stem and e[1] == ch for e in self.errors):
                    self.errors.append((stem, ch, f"{stem} → {ch}: zverejnenie sa v tomto behu nepodarilo overiť "
                                                  f"(stav {st})"))
        if not self.dry_run and not self.fatal:
            # nevyriešené zásahy z predchádzajúcich behov držia workflow v chybe, kým ich človek nevyrieši
            for stem, ch, r in self.state.all_records():
                if ch in self.pubs and r["status"] == "needs_action" and not any(
                        e[0] == stem and e[1] == ch for e in self.errors):
                    self.errors.append((stem, ch, f"{stem} → {ch}: čaká na tvoj zásah – {r.get('last_error', '')}"))
        warnings.extend(self.late_one_off)
        final = []
        for stem, ch, msg in self.errors:
            if ch and self.state.rec(stem, ch)["status"] == "verified":
                warnings.append(f"{msg} → nakoniec overené, zverejnené raz")
            else:
                final.append(msg)
        result["notifications"] = self.notifier.sent
        result["errors"] = final
        result["warnings"] = warnings
        result["fatal"] = self.fatal
        result["ok"] = not final and not self.fatal
        for w in warnings:
            print(f"::warning title=Kappy agent::{w}")
        for err in final:
            print(f"::error title=Kappy agent::{err}")
        return result

    # ---------- jednorazový termín ----------
    def parse_at(self, s: str) -> datetime:
        local = datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=self.tz)
        return local.astimezone(timezone.utc)

    def run_once(self) -> dict:
        """Jednorazové termíny z config.yaml → one_off. Každý termín sa vybaví najviac raz."""
        source = src.build(self.cfg, self.http, self.env)
        mode = "SKÚŠKA (nič sa neodošle)" if self.dry_run else "OSTRÝ BEH"
        self.say(f"Kappy agent – jednorazový termín – {mode}")
        result = {"mode": mode, "videos": {}, "schedule": []}
        if not self.dry_run:
            try:
                blockers = self.blocker_lookup()
            except Exception as be:  # noqa: BLE001
                blockers = [f"(kontrola zlyhala: {be})"]
            if blockers:
                self.fatal = ("Ostrý beh je zablokovaný: predchádzajúci beh nemohol uložiť stav. Obnov state.json "
                              f"zo zálohy (artefakt) a zatvor issue so štítkom {BLOCK_LABEL}: {', '.join(blockers)}")
                print(f"::error title=Kappy agent zablokovaný::{self.fatal}")
                return self._finish(result)
        try:
            if not self.dry_run:
                self.state.preflight()
            self._once_loop(source, result)
        except StateSaveError as err:
            self._abort(err)
        return self._finish(result)

    def _once_loop(self, source, result: dict) -> None:
        files = {f.stem: f for f in source.list()}
        for e in self.cfg.get("one_off") or []:
            stem, at = e["video"], self.parse_at(e["at"])
            chans = [c for c in e.get("channels", ORDER) if c in self.pubs]
            now = self.now()
            early = timedelta(minutes=int(e.get("start_before_min", 180)))
            late = timedelta(minutes=int(e.get("max_delay_min", 60)))
            info = {"video": stem, "at_local": at.astimezone(self.tz).strftime("%d. %m. %Y %H:%M"),
                    "at_utc": at.isoformat(), "channels": chans}
            result["schedule"].append(info)
            # 1) rozpracované z predchádzajúceho behu (published/scheduled/…) sa vždy overia – nikdy neopakujú
            inflight = [c for c in chans if self.state.rec(stem, c)["status"] in IN_FLIGHT | {"failed"}
                        and has_handle(self.state.rec(stem, c))]
            if inflight and not self.dry_run:
                self.say(f"{stem}: overujem rozpracované kanály z predchádzajúceho behu: {', '.join(inflight)}")
                self.touched.update((stem, c) for c in inflight)
                if now < at + timedelta(minutes=10) and all(
                        self.state.rec(stem, c)["status"] in IN_FLIGHT for c in chans):
                    self.verify_until(at + timedelta(minutes=10))
                else:
                    self.verify_all(1)
            if all(self.state.rec(stem, c)["status"] in ("verified", "skipped") for c in chans):
                self.say(f"{stem}: termín {info['at_local']} je vybavený a overený")
                continue
            # 2) ostatné kanály: ak sú už odoslané/naplánované, nič nové sa nerobí
            todo = [c for c in chans if self.state.rec(stem, c)["status"] not in DONE | {"needs_action"}]
            if not todo:
                continue
            if not self.dry_run and now < at - early:
                self.say(f"{stem}: na termín {info['at_local']} je ešte skoro – nič nerobím")
                continue
            if not self.dry_run and now > at + late:
                # Video sa NEVYNECHÁ: po uplynutí termínu sa vráti do pravidelnej fronty (reserved()).
                msg = (f"{stem}: termín {info['at_local']} uplynul bez zverejnenia – video pôjde v najbližšom "
                       "pravidelnom behu (utorok/štvrtok) ako prvé v poradí")
                self.say(msg)
                self.late_one_off.append(msg)
                continue
            sf = files.get(stem)
            p = self.products.get(stem)
            if not sf or not p or not p.get("approved") or not p.get("url"):
                self.notifier.need_action(f"approve:{stem}", f"{stem}: termín sa nedá vybaviť",
                                          "Video nie je v priečinku alebo produkt nie je schválený (approved/url).")
                self.errors.append((stem, None, f"{stem}: termín sa nedá vybaviť (video/schválenie)"))
                continue
            try:
                item = self.prepare(sf, source)
            except ApiError as err:
                self.notifier.need_action(f"video:{stem}", f"{stem}: video sa nedá použiť", str(err))
                self.errors.append((stem, None, f"{stem}: {err}"))
                continue
            if not self.dry_run and not self.state.video(stem).get("slot_day"):
                self.state.video(stem)["slot_day"] = at.astimezone(self.tz).date().isoformat()
                self.state.save()
            for c in todo:
                if self.state.rec(stem, c)["status"] in ("pending", "failed"):
                    self.state.update(stem, c, publish_at=at.isoformat(), note=f"termín {info['at_local']}")
            plans: dict = {}
            self.say(f"▶ {stem} – termín {info['at_local']} ({', '.join(todo)})")
            for c in ORDER:
                if c in todo:
                    self.process(item, c, plans)
            result["videos"][stem] = {"item": item, "plans": plans}
            if not self.dry_run:
                self.verify_until(at + timedelta(minutes=10))

    # ---------- beh ----------
    def run(self) -> dict:
        source = src.build(self.cfg, self.http, self.env)
        mode = "SKÚŠKA (nič sa neodošle)" if self.dry_run else "OSTRÝ BEH"
        self.say(f"Kappy agent – {mode}")
        result = {"mode": mode, "videos": {}}
        if not self.dry_run:
            try:
                blockers = self.blocker_lookup()
            except Exception as be:  # noqa: BLE001
                blockers = [f"(kontrola zlyhala: {be})"]
            if blockers:
                self.fatal = ("Ostrý beh je zablokovaný: predchádzajúci beh nemohol uložiť stav. Obnov state.json "
                              f"zo zálohy (artefakt) a zatvor issue so štítkom {BLOCK_LABEL}: {', '.join(blockers)}")
                print(f"::error title=Kappy agent zablokovaný::{self.fatal}")
                return self._finish(result)
        try:
            if not self.dry_run:
                self.state.preflight()
                self.verify_all(1)  # najprv dokončiť/overiť rozpracované z minulého behu
            self._run_loop(source, result)
        except StateSaveError as err:
            self._abort(err)
        return self._finish(result)

    def _run_loop(self, source, result: dict) -> None:
        files = source.list()
        chosen = self.select(files)
        self.say(f"Videá v priečinku: {len(files)}, vybrané na tento beh: {[f.stem for f in chosen]}")
        for sf in chosen:
            try:
                item = self.prepare(sf, source)
            except ApiError as e:
                for ch in self.pubs:
                    self.state.update(sf.stem, ch, status="needs_action", last_error=str(e))
                self.notifier.need_action(f"video:{sf.stem}", f"{sf.stem}: video sa nedá použiť", str(e))
                self.errors.append((sf.stem, None, f"{sf.stem}: {e}"))
                continue
            plans: dict = {}
            if not self.dry_run and not self.state.video(sf.stem).get("slot_day"):
                self.state.video(sf.stem)["slot_day"] = self.today()
                self.state.save()
            self.say(f"▶ {sf.stem} ({item.duration:.1f} s, {item.size/1e6:.1f} MB)")
            for ch in ORDER:
                if ch in self.pubs:
                    self.process(item, ch, plans)
            result["videos"][sf.stem] = {"item": item, "plans": plans}
        if not self.dry_run:
            self.verify_all(int(self.cfg["publishing"].get("verify_poll_minutes", 15)))
