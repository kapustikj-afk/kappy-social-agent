"""YouTube Shorts cez YouTube Data API v3.

Postup: obnova prístupového tokenu z refresh tokenu → resumable upload (URI relácie sa uloží, takže
pád uprostred nahrávania pokračuje a nevytvorí druhé video) → čakanie na spracovanie →
thumbnails.set (obálka pre Shorts – podporované od 3. 11. 2026, vyžaduje overený kanál) →
overenie cez videos.list. Shorts = vertikálne video do 3 minút.
"""
from __future__ import annotations

import json

from ..http import ApiError
from .base import Item, Publisher

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
API = "https://www.googleapis.com/youtube/v3"
THUMB_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"


class YouTubePublisher(Publisher):
    network = "youtube"
    secrets = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")
    _access: str | None = None

    def _token(self) -> str:
        if not self._access:
            r = self.http.call("POST", TOKEN_URL, "google", data={
                "client_id": self.secret("YT_CLIENT_ID"), "client_secret": self.secret("YT_CLIENT_SECRET"),
                "refresh_token": self.secret("YT_REFRESH_TOKEN"), "grant_type": "refresh_token"})
            self._access = r.json()["access_token"]
        return self._access

    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self._token()}"}

    def _meta(self, item: Item) -> dict:
        c = item.captions["youtube"]
        return {
            "snippet": {"title": c["title"], "description": c["description"], "tags": c["tags"],
                        "categoryId": self.cfg.get("category_id", "2"),
                        "defaultLanguage": "sk", "defaultAudioLanguage": "sk"},
            "status": {"privacyStatus": self.cfg.get("privacy", "public"), "selfDeclaredMadeForKids": False},
        }

    def plan(self, item: Item) -> dict:
        m = self._meta(item)
        return {
            "kanal": "YouTube Shorts",
            "kroky": [
                {"POST": TOKEN_URL, "data": {"grant_type": "refresh_token", "refresh_token": "***"}},
                {"POST": f"{UPLOAD_URL}?uploadType=resumable&part=snippet,status",
                 "headers": {"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(item.size)},
                 "json": m},
                {"PUT": "<URI relácie>", "telo": f"{item.stem}.mp4 ({item.size/1e6:.1f} MB)"},
                {"GET": f"{API}/videos?part=status,processingDetails&id=<video_id>", "ucel": "čakať na spracovanie"},
                {"POST": f"{THUMB_URL}?videoId=<video_id>", "telo": f"obalka.jpg (snímka {item.cover_sec:g} s)"},
                {"GET": f"{API}/videos?part=status&id=<video_id>", "ucel": "overenie: verejné"},
            ],
            "nazov": m["snippet"]["title"],
            "popis": m["snippet"]["description"],
            "obalka": f"thumbnails.set so snímkou {item.cover_sec:g} s",
            "odkaz": item.product["url"] + " (v popise; v Shorts nie je klikateľný)",
        }

    def find_existing(self, item: Item):
        ch = self.http.call("GET", f"{API}/channels", self.network, headers=self._auth(),
                            params={"part": "contentDetails", "mine": "true"}).json()
        uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl = self.http.call("GET", f"{API}/playlistItems", self.network, headers=self._auth(),
                            params={"part": "snippet", "playlistId": uploads, "maxResults": 25}).json()
        title = item.captions["youtube"]["title"]
        for it in pl.get("items", []):
            if it["snippet"]["title"] == title:
                return {"remote_id": it["snippet"]["resourceId"]["videoId"]}
        return None

    def _upload(self, item: Item, session_uri: str) -> dict | None:
        # zistí, koľko bajtov už YouTube má (pri pokračovaní po páde)
        offset = 0
        r = self.http.s.put(session_uri, headers={"Content-Range": f"bytes */{item.size}", **self._auth()},
                            timeout=60)
        if r.status_code in (200, 201):
            return r.json()
        if r.status_code == 308 and r.headers.get("Range"):
            offset = int(r.headers["Range"].split("-")[1]) + 1
        elif r.status_code == 404:
            return None  # relácia vypršala
        data = self.file_bytes(item, offset)
        r = self.http.call("PUT", session_uri, self.network, ok=(200, 201), retry_body_safe=False,
                           headers={"Content-Type": "video/mp4", "Content-Length": str(len(data)),
                                    "Content-Range": f"bytes {offset}-{item.size - 1}/{item.size}", **self._auth()},
                           data=data, timeout=900)
        return r.json()

    def publish(self, item: Item) -> None:
        rec = self.rec(item.stem)
        if rec.get("remote_id"):
            return  # video už existuje – nič neopakujeme
        uri = rec.get("session_uri")
        if not uri:
            r = self.http.call("POST", UPLOAD_URL, self.network,
                               params={"uploadType": "resumable", "part": "snippet,status"},
                               headers={**self._auth(), "Content-Type": "application/json; charset=UTF-8",
                                        "X-Upload-Content-Type": "video/mp4",
                                        "X-Upload-Content-Length": str(item.size)},
                               data=json.dumps(self._meta(item)))
            uri = r.headers["Location"]
            self.upd(item.stem, status="uploading", session_uri=uri, note="relácia nahrávania vytvorená")
        video = self._upload(item, uri)
        if video is None:
            self.upd(item.stem, status="failed", session_uri=None, note="relácia vypršala, začne sa nanovo")
            raise ApiError("transient", "YouTube relácia nahrávania vypršala", None, self.network)
        self.upd(item.stem, status="processing", remote_id=video["id"], session_uri=None, note="nahrané")
        self._wait_and_thumb(item)

    def _wait_and_thumb(self, item: Item) -> None:
        vid = self.rec(item.stem)["remote_id"]
        for _ in range(int(self.cfg.get("poll_minutes", 15)) * 2):
            j = self.http.call("GET", f"{API}/videos", self.network, headers=self._auth(),
                               params={"part": "status,processingDetails", "id": vid}).json()
            items = j.get("items", [])
            st = items[0]["status"] if items else {}
            if st.get("uploadStatus") in ("processed",):
                break
            if st.get("uploadStatus") in ("failed", "rejected", "deleted"):
                raise ApiError("invalid", f"YouTube video {st.get('uploadStatus')}: "
                               f"{st.get('failureReason') or st.get('rejectionReason')}", None, self.network)
            self.sleep(30)
        else:
            self.upd(item.stem, status="published", note="spracovanie pokračuje – obálka sa nastaví pri overení")
            return
        self.upd(item.stem, status="published", note="spracované")
        self.set_thumbnail(item.stem, item.cover_path)

    def set_thumbnail(self, stem: str, cover_path: str) -> None:
        vid = self.rec(stem)["remote_id"]
        try:
            with open(cover_path, "rb") as fh:
                self.http.call("POST", THUMB_URL, self.network, params={"videoId": vid},
                               headers={**self._auth(), "Content-Type": "image/jpeg"}, data=fh.read())
            self.upd(stem, cover="nastavená")
        except ApiError as e:
            # najčastejšie: kanál nie je overený telefónom → vlastné miniatúry nie sú povolené
            self.upd(stem, cover=f"nenastavená: {e}")

    def verify(self, stem: str) -> bool:
        rec = self.rec(stem)
        j = self.http.call("GET", f"{API}/videos", self.network, headers=self._auth(),
                           params={"part": "status", "id": rec["remote_id"]}).json()
        if not j.get("items"):
            return False
        st = j["items"][0]["status"]
        if st.get("uploadStatus") in ("failed", "rejected", "deleted"):
            raise ApiError("invalid", f"YouTube video {st.get('uploadStatus')}", None, self.network)
        if st.get("uploadStatus") == "processed" and st.get("privacyStatus") == self.cfg.get("privacy", "public"):
            if not str(rec.get("cover", "")).startswith("nastaven") and rec.get("cover_path"):
                self.set_thumbnail(stem, rec["cover_path"])
            self.upd(stem, status="verified", url=f"https://www.youtube.com/shorts/{rec['remote_id']}",
                     note="overené: verejné")
            return True
        return False
