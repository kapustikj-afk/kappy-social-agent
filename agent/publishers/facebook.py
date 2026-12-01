"""Facebook Reels cez Graph API (Reels Publishing API, v27.0).

Postup podľa dokumentácie Meta:
  1. POST /{page_id}/video_reels  upload_phase=start                → video_id
  2. POST rupload.facebook.com/video-upload/v27.0/{video_id}         (hlavičky offset, file_size)
  3. POST /{page_id}/video_reels  upload_phase=finish
       • video_state=PUBLISHED                                       → hneď
       • video_state=SCHEDULED + scheduled_publish_time (Unix)       → Meta zverejní presne v čase;
         čas musí byť viac ako 10 min a najviac 29 dní dopredu
  4. POST /{video_id}/thumbnails  source + is_preferred=true          (vlastná obálka; nepovinné)
  5. GET  /{video_id}?fields=status,permalink_url                     (overenie)
Oprávnenia: pages_show_list, pages_read_engagement, pages_manage_posts (Page token, úloha CREATE_CONTENT);
obálka navyše pages_read_user_content, pages_manage_engagement.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ..http import ApiError
from .base import API_VERSION, GRAPH, RUPLOAD, Item, Publisher

MIN_SCHEDULE = timedelta(minutes=11)   # Meta: > 10 min (1 min rezerva)
MAX_SCHEDULE = timedelta(days=29)


class FacebookPublisher(Publisher):
    network = "facebook"
    secrets = ("META_PAGE_TOKEN", "META_PAGE_ID")

    def _tok(self):
        return self.secret("META_PAGE_TOKEN")

    def _page(self):
        return self.secret("META_PAGE_ID")

    def _mode(self, stem: str):
        """Vráti ('SCHEDULED', čas) ak sa dá použiť plánovanie Meta, inak ('PUBLISHED', čas alebo None)."""
        at = self.publish_at(stem)
        if at and MIN_SCHEDULE <= at - self.now() <= MAX_SCHEDULE:
            return "SCHEDULED", at
        return "PUBLISHED", at

    def plan(self, item: Item) -> dict:
        page = self.env.get("META_PAGE_ID", "<META_PAGE_ID>")
        mode, at = self._mode(item.stem)
        finish = {"upload_phase": "finish", "video_id": "<video_id>", "video_state": mode,
                  "description": item.captions["facebook"]["description"], "access_token": "***"}
        if mode == "SCHEDULED":
            finish["scheduled_publish_time"] = str(int(at.timestamp()))
        return {
            "kanal": "Facebook Reels (stránka Kappy)",
            "kroky": [
                {"POST": f"{GRAPH}/{page}/video_reels", "data": {"upload_phase": "start", "access_token": "***"}},
                {"POST": f"{RUPLOAD}/video-upload/{API_VERSION}/<video_id>",
                 "headers": {"Authorization": "OAuth ***", "offset": "0", "file_size": str(item.size)},
                 "telo": f"{item.stem}.mp4 ({item.size/1e6:.1f} MB)"},
                {"POST": f"{GRAPH}/{page}/video_reels", "data": finish},
                {"POST": f"{GRAPH}/<video_id>/thumbnails",
                 "files": {"source": f"obalka.jpg (snímka {item.cover_sec:g} s)"}, "data": {"is_preferred": "true"}},
                {"GET": f"{GRAPH}/<video_id>?fields=status,permalink_url", "ucel": "overenie zverejnenia"},
            ],
            "popis": item.captions["facebook"]["description"],
            "obalka": f"snímka {item.cover_sec:g} s, nahraná ako preferovaná obálka (is_preferred=true)",
            "cas": ("Meta zverejní presne v čase (video_state=SCHEDULED)" if mode == "SCHEDULED"
                    else "zverejnenie hneď po nahratí" if not at else "agent počká do času a zverejní"),
            "odkaz": item.product["url"],
        }

    def find_existing(self, item: Item):
        text = item.captions["facebook"]["description"].strip()
        reels, complete = self.paged(f"{GRAPH}/{self._page()}/video_reels",
                                     {"fields": "id,description", "limit": 100, "access_token": self._tok()})
        hits = [v for v in reels if (v.get("description") or "").strip() == text]
        if not hits and not complete:
            raise ApiError("invalid", "Nepodarilo sa prehľadať všetky Reels stránky (limit stránok) – duplicitu nemožno "
                                      "vylúčiť, preto nič nezverejňujem. Zvýš publishing.search_max_pages.",
                           None, self.network)
        if len(hits) > 1:
            raise ApiError("invalid", f"Na Facebooku je {len(hits)}× Reel s rovnakým popisom – nedá sa jednoznačne "
                                      "určiť, ktorý je náš. Nič nezverejňujem; skontroluj stránku a použi mark-done.",
                           None, self.network)
        return {"remote_id": hits[0]["id"]} if hits else None

    def publish(self, item: Item) -> None:
        rec = self.rec(item.stem)
        tok = self._tok()
        vid = rec.get("remote_id")
        if not vid:
            r = self.http.call("POST", f"{GRAPH}/{self._page()}/video_reels", self.network,
                               data={"upload_phase": "start", "access_token": tok})
            vid = r.json()["video_id"]
            self.upd(item.stem, status="uploading", remote_id=vid, note="relácia vytvorená")
        if not self.rec(item.stem).get("uploaded"):
            self.http.call("POST", f"{RUPLOAD}/video-upload/{API_VERSION}/{vid}", self.network,
                           headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(item.size)},
                           data=self.file_bytes(item), timeout=600)
            self.upd(item.stem, uploaded=True, note="súbor nahraný")
        rec = self.rec(item.stem)
        if rec.get("finish_sent_at"):
            # Predchádzajúci finish skončil neistou odpoveďou → najprv zistiť, čo Meta naozaj spravila.
            pub = self._publish_status(vid)
            if pub in ("published", "scheduled"):
                self.upd(item.stem, status="scheduled" if pub == "scheduled" else "published",
                         note=f"neistá odpoveď: Meta má video ako {pub} – neopakujem")
                return
            sent = datetime.fromisoformat(rec["finish_sent_at"])
            if self.now() - sent < self.uncertain_wait():
                self.upd(item.stem, note=f"neistá odpoveď finish – nič neopakujem, čakám na potvrdenie "
                                         f"(najskôr {(sent + self.uncertain_wait()).isoformat()})")
                raise ApiError("transient", "Facebook: čakám na potvrdenie predchádzajúceho zverejnenia", None,
                               self.network)
            if pub != "draft":
                # Neznámy alebo chýbajúci publish_status NIE JE potvrdenie, že video nevzniklo → neopakovať,
                # pokračovať v overovaní. Po vyčerpaní pokusov rozhodne človek.
                self.upd(item.stem, note=f"publish_status={pub!r} – nie je potvrdené, že video nevzniklo; "
                                         "finish neopakujem, overujem ďalej")
                raise ApiError("transient", f"Facebook: stav po neistej odpovedi je {pub!r} (nie draft) – finish "
                                            "sa neopakuje, kým Meta jednoznačne nepotvrdí, že video nevzniklo",
                               None, self.network)
            # Meta explicitne ukazuje draft aj po bezpečnej dobe → finish sa nevykonal, nový pokus je bezpečný.
            self.upd(item.stem, note="po bezpečnej dobe: Meta ukazuje draft → nový pokus")
        mode, at = self._mode(item.stem)
        data = {"upload_phase": "finish", "video_id": vid, "video_state": mode,
                "description": item.captions["facebook"]["description"], "access_token": tok}
        if mode == "SCHEDULED":
            data["scheduled_publish_time"] = str(int(at.timestamp()))
        elif at:
            self.wait_until(at)  # menej ako 11 min do termínu → počkať a zverejniť presne
        self.upd(item.stem, finish_sent_at=self.now().isoformat())
        try:
            self.http.call("POST", f"{GRAPH}/{self._page()}/video_reels", self.network, data=data,
                           retry_body_safe=False)
        except ApiError as e:
            if self.is_uncertain(e):
                raise ApiError(e.kind, f"neistá odpoveď finish ({e}) – pred ďalším pokusom overím stav v Meta",
                               e.status, self.network) from e
            self.upd(item.stem, finish_sent_at=None, note="Facebook finish jednoznačne odmietol")
            raise
        self.upd(item.stem, finish_sent_at=None, status="scheduled" if mode == "SCHEDULED" else "published",
                 note=f"naplánované v Meta na {at.isoformat()}" if mode == "SCHEDULED" else "odoslané na zverejnenie")
        self._cover(item, vid, tok)

    def _cover(self, item: Item, vid: str, tok: str) -> None:
        try:
            with open(item.cover_path, "rb") as fh:
                self.http.call("POST", f"{GRAPH}/{vid}/thumbnails", self.network,
                               data={"is_preferred": "true", "access_token": tok},
                               files={"source": ("cover.jpg", fh, "image/jpeg")})
            self.upd(item.stem, cover="nastavená")
        except ApiError as e:  # video beží aj bez vlastnej obálky; zapíše sa dôvod
            self.upd(item.stem, cover=f"nenastavená: {str(e)[:200]}")

    def _publish_status(self, vid: str) -> str | None:
        j = self.http.call("GET", f"{GRAPH}/{vid}", self.network,
                           params={"fields": "status", "access_token": self._tok()}).json()
        return ((j.get("status") or {}).get("publishing_phase") or {}).get("publish_status")

    def verify(self, stem: str) -> bool:
        rec = self.rec(stem)
        r = self.http.call("GET", f"{GRAPH}/{rec['remote_id']}", self.network,
                           params={"fields": "status,permalink_url", "access_token": self._tok()})
        j = r.json()
        st = j.get("status", {}) or {}
        phases = {p: (st.get(p) or {}) for p in ("uploading_phase", "processing_phase", "publishing_phase")}
        if st.get("video_status") in ("error", "expired", "upload_failed") or any(
                ph.get("status") == "error" for ph in phases.values()):
            raise ApiError("invalid", f"Facebook spracovanie zlyhalo: {str(st)[:300]}", None, self.network)
        pub = phases["publishing_phase"]
        if pub.get("publish_status") == "scheduled":
            if rec.get("status") != "scheduled":
                self.upd(stem, status="scheduled", note="Meta má video naplánované")
            return False
        if pub.get("publish_status") == "published" or (pub.get("status") == "completed"
                                                         and st.get("video_status") == "ready"):
            link = j.get("permalink_url") or f"/reel/{rec['remote_id']}"
            url = link if link.startswith("http") else "https://www.facebook.com" + link
            self.upd(stem, status="verified", url=url, note="overené: zverejnené")
            return True
        return False
