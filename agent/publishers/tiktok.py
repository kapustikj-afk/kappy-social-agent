"""TikTok.

TikTok oficiálne neschvaľuje (audit) aplikácie, ktoré slúžia len na nahrávanie do vlastných
firemných účtov – bez auditu je obsah iba súkromný. Preto sú dve možnosti:

  metricool – automatické zverejnenie cez Metricool API (plán Advanced). Metricool si video
              stiahne z verejného odkazu (saveExternalMediaFiles) a zverejní ho s autoPublish.
              Stav a verejný odkaz sa overujú cez GET /v2/scheduler/posts/{id}.
  manual    – agent pripraví popis a odkaz na súbor a pošle ti upozornenie; video zverejníš
              v aplikácii TikTok sám a odkaz zapíšeš príkazom `mark-done`.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..http import ApiError
from .base import Item, Publisher

MC = "https://app.metricool.com/api"


class TikTokMetricoolPublisher(Publisher):
    network = "tiktok"
    secrets = ("METRICOOL_TOKEN", "METRICOOL_USER_ID", "METRICOOL_BLOG_ID")

    def _q(self) -> dict:
        return {"blogId": self.secret("METRICOOL_BLOG_ID"), "userId": self.secret("METRICOOL_USER_ID")}

    def _h(self) -> dict:
        return {"X-Mc-Auth": self.secret("METRICOOL_TOKEN"), "Content-Type": "application/json"}

    def _body(self, item: Item, tz: str) -> dict:
        when = datetime.now(ZoneInfo(tz)) + timedelta(minutes=5)  # dátum musí byť v budúcnosti
        return {
            "publicationDate": {"dateTime": when.strftime("%Y-%m-%dT%H:%M:%S"), "timezone": tz},
            "text": item.captions["tiktok"]["caption"],
            "providers": [{"network": "tiktok"}],
            "media": [item.public_url or "<verejný odkaz na MP4>"],
            "saveExternalMediaFiles": True,
            "autoPublish": True,
            "tiktokData": {"privacyOption": self.cfg.get("privacy", "PUBLIC_TO_EVERYONE")},
        }

    def plan(self, item: Item) -> dict:
        b = self._body(item, self.cfg.get("timezone", "Europe/Bratislava"))
        return {
            "kanal": "TikTok (cez Metricool)",
            "kroky": [
                {"POST": f"{MC}/v2/scheduler/posts?blogId=<blogId>&userId=<userId>",
                 "headers": {"X-Mc-Auth": "***"}, "json": b},
                {"GET": f"{MC}/v2/scheduler/posts/<id>", "ucel": "overenie: status PUBLISHED + publicUrl"},
            ],
            "popis": b["text"],
            "obalka": "Metricool API nemá zdokumentované nastavenie obálky pre TikTok → prvá snímka videa "
                      "(dá sa doplniť v Metricoole ručne pred časom zverejnenia)",
            "odkaz": "v popise nie je klikateľný → text odkazuje na odkaz v profile",
        }

    def publish(self, item: Item) -> None:
        rec = self.rec(item.stem)
        if rec.get("remote_id"):
            return
        if not item.public_url:
            raise ApiError("invalid", "Metricool potrebuje verejný odkaz na MP4 (zdroj gdrive so zdieľaním odkazom)",
                           None, self.network)
        body = self._body(item, self.cfg.get("timezone", "Europe/Bratislava"))
        r = self.http.call("POST", f"{MC}/v2/scheduler/posts", self.network, params=self._q(), headers=self._h(),
                           json=body, retry_body_safe=False)
        j = r.json()
        pid = (j.get("data") or {}).get("id") or j.get("id")
        if not pid:
            raise ApiError("invalid", f"Metricool nevrátil ID príspevku: {str(j)[:200]}", None, self.network)
        self.upd(item.stem, status="published", remote_id=str(pid), note="naplánované v Metricoole (autoPublish)")

    def verify(self, stem: str) -> bool:
        rec = self.rec(stem)
        r = self.http.call("GET", f"{MC}/v2/scheduler/posts/{rec['remote_id']}", self.network,
                           params=self._q(), headers=self._h())
        j = r.json()
        post = j.get("data", j)
        for p in post.get("providers", []):
            if p.get("network") != "tiktok":
                continue
            st = p.get("status")
            if st == "PUBLISHED" and p.get("publicUrl"):
                self.upd(stem, status="verified", url=p["publicUrl"], note="overené cez Metricool")
                return True
            if st == "ERROR":
                raise ApiError("invalid", f"TikTok cez Metricool: {p.get('detailedStatus')}", None, self.network)
            if st == "AWAITING_CONFIRMATION":
                raise ApiError("invalid", "TikTok čaká na potvrdenie v aplikácii (notifikácia Metricool)",
                               None, self.network)
        return False


class TikTokManualPublisher(Publisher):
    network = "tiktok"
    secrets = ()

    def plan(self, item: Item) -> dict:
        return {
            "kanal": "TikTok (ručne)",
            "kroky": [{"upozornenie": "GitHub Issue/e-mail s popisom, obálkou a odkazom na súbor"}],
            "popis": item.captions["tiktok"]["caption"],
            "obalka": f"v aplikácii TikTok vyber snímku {item.cover_sec:g} s",
            "odkaz": "odkaz v profile",
        }

    def publish(self, item: Item) -> None:
        self.upd(item.stem, status="needs_action", manual=True,
                 last_error="TikTok: zverejni ručne v aplikácii (popis je v upozornení)")
        raise ApiError("invalid", "MANUAL_TIKTOK", None, self.network)

    def verify(self, stem: str) -> bool:
        return self.rec(stem).get("status") == "verified"
