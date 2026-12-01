"""Instagram Reels cez Instagram Graph API (prihlásenie cez Facebook, Page token).

Postup: POST /{ig_id}/media (media_type=REELS, upload_type=resumable, thumb_offset) → nahratie na
rupload.facebook.com/ig-api-upload/v27.0/{container} → čakanie na status_code=FINISHED (Meta odporúča
1× za minútu, najviac 5 minút) → /media_publish → overenie permalinku.
Plánovanie API nepodporuje → pri termíne agent pripraví kontajner vopred a /media_publish zavolá presne
v zadanom čase. Kontajner nezverejnený do 24 h vyprší (EXPIRED).
Resumable upload je podľa Meta len pre aplikácie s Facebook Login for Business.
Oprávnenia: instagram_basic, instagram_content_publish, pages_read_engagement (Standard Access stačí).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ..http import ApiError
from .base import API_VERSION, GRAPH, RUPLOAD, Item, Publisher


class InstagramPublisher(Publisher):
    network = "instagram"
    secrets = ("META_PAGE_TOKEN", "META_IG_USER_ID")

    def _tok(self):
        return self.secret("META_PAGE_TOKEN")

    def _ig(self):
        return self.secret("META_IG_USER_ID")

    def _container_params(self, item: Item, tok: str) -> dict:
        return {
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": item.captions["instagram"]["caption"],
            "share_to_feed": "true" if self.cfg.get("share_to_feed", True) else "false",
            "thumb_offset": str(int(item.cover_sec * 1000)),
            "access_token": tok,
        }

    def plan(self, item: Item) -> dict:
        ig = self.env.get("META_IG_USER_ID", "<META_IG_USER_ID>")
        p = self._container_params(item, "***")
        return {
            "kanal": "Instagram Reels",
            "kroky": [
                {"POST": f"{GRAPH}/{ig}/media", "data": p},
                {"POST": f"{RUPLOAD}/ig-api-upload/{API_VERSION}/<container_id>",
                 "headers": {"Authorization": "OAuth ***", "offset": "0", "file_size": str(item.size)},
                 "telo": f"{item.stem}.mp4 ({item.size/1e6:.1f} MB)"},
                {"GET": f"{GRAPH}/<container_id>?fields=status_code", "ucel": "čakať na FINISHED (1×/min)"},
                {"POST": f"{GRAPH}/{ig}/media_publish", "data": {"creation_id": "<container_id>", "access_token": "***"}},
                {"GET": f"{GRAPH}/<media_id>?fields=permalink,media_product_type", "ucel": "overenie zverejnenia"},
            ],
            "popis": p["caption"],
            "obalka": f"thumb_offset = {p['thumb_offset']} ms (snímka {item.cover_sec:g} s)",
            "cas": ("kontajner sa pripraví vopred, media_publish presne v termíne"
                    if self.publish_at(item.stem) else "zverejnenie hneď po spracovaní"),
            "odkaz": ("odkaz v popise Instagramu nie je klikateľný – popis je presne schválený text; "
                      f"produkt: {item.product['url']} (odporúčame dať do bio profilu)"),
        }

    def find_existing(self, item: Item):
        cands = self._candidates(item.captions["instagram"]["caption"], since=None)
        if len(cands) > 1:
            raise ApiError("invalid", f"Na Instagrame je {len(cands)}× Reel s rovnakým popisom – nedá sa jednoznačne "
                                      "určiť, ktorý je náš. Nič nezverejňujem; skontroluj účet a použi mark-done.",
                           None, self.network)
        if cands:
            return {"media_id": cands[0]["id"], "url": cands[0].get("permalink"),
                    "match": "jednoznačná zhoda popisu (stav sa stratil)"}
        return None

    # --- jednoznačné priradenie zverejneného videa ---
    @staticmethod
    def _ts(v: str) -> datetime:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M:%S%z")

    def _candidates(self, caption: str, since: datetime | None) -> list[dict]:
        """Reels s presne rovnakým popisom; ak je zadané since, iba zverejnené po vytvorení nášho kontajnera."""
        text = (caption or "").strip()
        floor = since - timedelta(minutes=2) if since is not None else None

        def older_than_floor(page):  # zoznam je od najnovšieho → ďalšie stránky sú už staršie
            ts = page[-1].get("timestamp")
            return floor is not None and bool(ts) and self._ts(ts) < floor
        media, complete = self.paged(f"{GRAPH}/{self._ig()}/media",
                                     {"fields": "id,caption,permalink,media_product_type,timestamp", "limit": 100,
                                      "access_token": self._tok()}, stop=older_than_floor)
        if not complete:
            raise ApiError("invalid", "Nepodarilo sa prehľadať všetky príspevky Instagramu (limit stránok) – nedá sa "
                                      "bezpečne určiť, či video už existuje. Nič nezverejňujem.", None, self.network)
        out = []
        for m in media:
            if m.get("media_product_type") != "REELS" or (m.get("caption") or "").strip() != text:
                continue
            if since is not None:
                ts = m.get("timestamp")
                if not ts or self._ts(ts) < since - timedelta(minutes=2):
                    continue
            out.append(m)
        return out

    def _match_published(self, stem: str) -> str | None:
        """Nájde naše zverejnené video bez media_id. Priradí ho IBA pri jednoznačnej zhode:
        rovnaký presný popis + Reel + zverejnené po vytvorení nášho kontajnera + práve jeden kandidát."""
        rec = self.rec(stem)
        caption, created = rec.get("caption_sent"), rec.get("container_created_at")
        if not caption or not created:
            raise ApiError("invalid", "Instagram: chýba media_id a v stave nie je popis/čas kontajnera – video "
                                      "nemožno bezpečne priradiť. Skontroluj účet a použi mark-done.",
                           None, self.network)
        cands = self._candidates(caption, since=datetime.fromisoformat(created))
        if len(cands) > 1:
            raise ApiError("invalid", f"Instagram: {len(cands)} Reels s rovnakým popisom po vytvorení kontajnera – "
                                      "priradenie nie je jednoznačné. Skontroluj účet a použi mark-done.",
                           None, self.network)
        if not cands:
            return None  # zatiaľ sa neobjavilo – overí sa neskôr, NIČ sa nepriraďuje
        m = cands[0]
        self.upd(stem, media_id=m["id"], note="media_id priradené jednoznačne (popis + čas + jediný kandidát)")
        return m["id"]

    def _wait_finished(self, stem: str, cid: str, tok: str) -> str:
        minutes = int(self.cfg.get("poll_minutes", 15))
        code = "IN_PROGRESS"
        for _ in range(minutes):
            r = self.http.call("GET", f"{GRAPH}/{cid}", self.network,
                               params={"fields": "status_code,status", "access_token": tok})
            code = r.json().get("status_code", "IN_PROGRESS")
            if code in ("FINISHED", "PUBLISHED", "ERROR", "EXPIRED"):
                if code in ("ERROR", "EXPIRED"):
                    self.upd(stem, container_id=None, uploaded=False)  # kontajner je mŕtvy → ďalší pokus začne nanovo
                    raise ApiError("transient" if code == "EXPIRED" else "invalid",
                                   f"Instagram kontajner {code}: {r.json().get('status', '')}", None, self.network)
                return code
            self.sleep(60)
        return code

    def publish(self, item: Item) -> None:
        tok = self._tok()
        rec = self.rec(item.stem)
        cid = rec.get("container_id")
        if not cid:
            r = self.http.call("POST", f"{GRAPH}/{self._ig()}/media", self.network,
                               data=self._container_params(item, tok))
            cid = r.json()["id"]
            self.upd(item.stem, status="uploading", container_id=cid, uploaded=False,
                     caption_sent=item.captions["instagram"]["caption"].strip(),
                     container_created_at=self.now().isoformat(), note="kontajner vytvorený")
            rec = self.rec(item.stem)
        if not rec.get("uploaded"):
            self.http.call("POST", f"{RUPLOAD}/ig-api-upload/{API_VERSION}/{cid}", self.network,
                           headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(item.size)},
                           data=self.file_bytes(item), timeout=600)
            self.upd(item.stem, status="processing", uploaded=True, note="súbor nahraný, Instagram spracúva")
        code = self._wait_finished(item.stem, cid, tok)
        if code == "IN_PROGRESS":
            self.upd(item.stem, status="processing", note="spracovanie trvá dlhšie – dokončí sa pri overovaní")
            return
        self._publish_container(item.stem, cid, tok, code)

    def _publish_container(self, stem: str, cid: str, tok: str, code: str) -> None:
        if code == "PUBLISHED":  # už zverejnené (napr. pád po media_publish) → nájsť media_id, nezverejňovať znova
            self.upd(stem, status="published", note="kontajner už bol zverejnený")
            return
        at = self.publish_at(stem)
        if at and at > self.now():
            if (at - self.now()).total_seconds() > 90 * 60:
                self.upd(stem, status="processing", note=f"pripravené, čaká na termín {at.isoformat()}")
                return
            self.upd(stem, status="processing", note=f"pripravené, čakám do {at.isoformat()}")
            self.wait_until(at)
        rec = self.rec(stem)
        if rec.get("publishing"):
            # Predchádzajúce volanie media_publish skončilo neistou odpoveďou → Instagram ho mohol vykonať.
            if self._match_published(stem):
                self.upd(stem, status="published", publishing=False,
                         note="neistá odpoveď: video sa našlo zverejnené – neopakujem")
                return
            sent = datetime.fromisoformat(rec["publish_sent_at"]) if rec.get("publish_sent_at") else None
            if sent is None or self.now() - sent < self.uncertain_wait():
                until = (sent + self.uncertain_wait()).isoformat() if sent else "?"
                self.upd(stem, status="processing",
                         note=f"neistá odpoveď media_publish – nič neopakujem, čakám na potvrdenie (najskôr {until})")
                return
            # Bezpečná doba uplynula, kontajner je stále FINISHED (nie PUBLISHED) a video sa nenašlo
            # → Instagram požiadavku nevykonal, nový pokus je bezpečný.
            self.upd(stem, note="po bezpečnej dobe: kontajner FINISHED, video sa nenašlo → nový pokus")
        self.upd(stem, status="processing", publishing=True, publish_sent_at=self.now().isoformat(),
                 note="volám media_publish")
        try:
            r = self.http.call("POST", f"{GRAPH}/{self._ig()}/media_publish", self.network,
                               data={"creation_id": cid, "access_token": tok}, retry_body_safe=False)
        except ApiError as e:
            if self.is_uncertain(e):
                raise ApiError(e.kind, f"neistá odpoveď media_publish ({e}) – pred ďalším pokusom overím, "
                                       f"či video nevzniklo", e.status, self.network) from e
            self.upd(stem, publishing=False, note="Instagram media_publish jednoznačne odmietol")
            raise
        self.upd(stem, status="published", publishing=False, media_id=r.json()["id"], note="zverejnené")

    def verify(self, stem: str) -> bool:
        tok = self._tok()
        rec = self.rec(stem)
        if rec.get("container_id") and not rec.get("media_id"):
            r = self.http.call("GET", f"{GRAPH}/{rec['container_id']}", self.network,
                               params={"fields": "status_code", "access_token": tok})
            code = r.json().get("status_code")
            if code in ("FINISHED", "PUBLISHED"):
                self._publish_container(stem, rec["container_id"], tok, code)
                rec = self.rec(stem)
                if not rec.get("media_id") and rec.get("status") != "published":
                    return False
            elif code in ("ERROR", "EXPIRED"):
                self.upd(stem, container_id=None, uploaded=False)
                raise ApiError("transient", f"Instagram kontajner {code}", None, self.network)
            else:
                return False
        mid = rec.get("media_id")
        if not mid:  # zverejnené, ale bez media_id → iba jednoznačné priradenie, nikdy „posledný príspevok"
            mid = self._match_published(stem)
            if not mid:
                return False
        r = self.http.call("GET", f"{GRAPH}/{mid}", self.network,
                           params={"fields": "permalink,media_product_type", "access_token": tok})
        j = r.json()
        if j.get("permalink"):
            self.upd(stem, status="verified", url=j["permalink"], note=f"overené ({j.get('media_product_type')})")
            return True
        return False
