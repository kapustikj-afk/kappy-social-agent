from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..http import Http
from ..state import State

API_VERSION = "v27.0"  # aktuálna verzia Graph API (vydaná 4. 11. 2026)
GRAPH = f"https://graph.facebook.com/{API_VERSION}"
RUPLOAD = "https://rupload.facebook.com"


@dataclass
class Item:
    stem: str
    path: str
    size: int
    duration: float
    product: dict
    captions: dict
    cover_path: str
    cover_sec: float
    public_url: str | None = None   # verejný odkaz na MP4 (potrebuje len Metricool)
    extra: dict = field(default_factory=dict)


class Publisher:
    network = "base"
    secrets: tuple[str, ...] = ()

    def __init__(self, cfg: dict, http: Http, state: State, sleep, env=None, now=None):
        self.cfg = cfg
        self.http = http
        self.state = state
        self.sleep = sleep
        self.env = env if env is not None else os.environ
        self.now = now or (lambda: datetime.now(timezone.utc))

    def publish_at(self, stem: str) -> datetime | None:
        v = self.rec(stem).get("publish_at")
        return datetime.fromisoformat(v) if v else None

    def uncertain_wait(self):
        from datetime import timedelta
        return timedelta(minutes=int(self.cfg.get("uncertain_wait_minutes", 15)))

    @staticmethod
    def is_uncertain(e) -> bool:
        """Odpoveď nevieme vyhodnotiť (výpadok siete, 5xx, limit) → server mohol požiadavku vykonať."""
        return getattr(e, "kind", "transient") in ("transient", "rate_limit")

    def wait_until(self, t: datetime) -> None:
        """Čaká do presného času (po krokoch max. 60 s)."""
        while True:
            left = (t - self.now()).total_seconds()
            if left <= 0:
                return
            self.sleep(min(left, 60))

    def secret(self, name: str) -> str:
        v = self.env.get(name, "")
        if not v:
            raise KeyError(name)
        return v

    def missing_secrets(self) -> list[str]:
        return [s for s in self.secrets if not self.env.get(s)]

    # Každý publisher implementuje:
    def plan(self, item: Item) -> dict:  # náhľad bez odoslania
        raise NotImplementedError

    def publish(self, item: Item) -> None:  # zverejní, priebežne zapisuje stav
        raise NotImplementedError

    def verify(self, stem: str) -> bool:  # True = overené (verified), False = ešte nie
        raise NotImplementedError

    def find_existing(self, item: Item) -> dict | None:  # poistka proti duplicite
        return None

    # pomocné
    def rec(self, stem: str) -> dict:
        return self.state.rec(stem, self.network)

    def upd(self, stem: str, note: str | None = None, **f) -> dict:
        return self.state.update(stem, self.network, note=note, **f)

    def paged(self, url: str, params: dict, stop=None) -> tuple[list[dict], bool]:
        """Prejde všetky stránky Graph API (cursor `after`). Vráti (položky, úplné?).
        stop(page) → True ukončí prechádzanie (napr. keď sú položky staršie než hľadaný čas).
        úplné = False, ak sa prekročil limit stránok – vtedy sa nedá vylúčiť, že hľadané je ďalej."""
        items: list[dict] = []
        after = None
        for _ in range(int(self.cfg.get("search_max_pages", 20))):
            p = dict(params)
            if after:
                p["after"] = after
            j = self.http.call("GET", url, self.network, params=p).json()
            page = j.get("data", []) or []
            items.extend(page)
            paging = j.get("paging") or {}
            after = (paging.get("cursors") or {}).get("after")
            if (stop and page and stop(page)) or not page or not paging.get("next") or not after:
                return items, True
        return items, False

    def file_bytes(self, item: Item, offset: int = 0) -> bytes:
        with open(item.path, "rb") as fh:
            fh.seek(offset)
            return fh.read()
