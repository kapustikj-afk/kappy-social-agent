"""Zdroj hotových videí: zdieľaný priečinok Google Drive alebo lokálny priečinok."""
from __future__ import annotations

import os
from dataclasses import dataclass

from .http import Http

DRIVE = "https://www.googleapis.com/drive/v3/files"


@dataclass
class SourceFile:
    stem: str
    name: str
    size: int
    ref: str                  # cesta alebo Drive file ID
    public_url: str | None    # verejný odkaz (pre Metricool)
    checksum: str | None = None


class LocalSource:
    def __init__(self, path: str, suffix: str):
        self.path, self.suffix = path, suffix

    def list(self) -> list[SourceFile]:
        out = []
        for n in sorted(os.listdir(self.path)):
            if n.endswith(self.suffix):
                p = os.path.join(self.path, n)
                out.append(SourceFile(n[:-4], n, os.path.getsize(p), p, None))
        return out

    def fetch(self, f: SourceFile, dest_dir: str) -> str:
        return f.ref


class DriveSource:
    """Priečinok zdieľaný „každý s odkazom môže zobraziť". Číta sa API kľúčom (len čítanie)."""

    def __init__(self, folder_id: str, suffix: str, api_key: str, http: Http):
        self.folder, self.suffix, self.key, self.http = folder_id, suffix, api_key, http

    def list(self) -> list[SourceFile]:
        out, token = [], None
        while True:
            params = {"q": f"'{self.folder}' in parents and trashed=false", "key": self.key, "pageSize": 200,
                      "fields": "nextPageToken,files(id,name,size,md5Checksum,mimeType)"}
            if token:
                params["pageToken"] = token
            j = self.http.call("GET", DRIVE, "google", params=params).json()
            for f in j.get("files", []):
                if f["name"].endswith(self.suffix):
                    out.append(SourceFile(f["name"][:-4], f["name"], int(f.get("size", 0)), f["id"],
                                          f"https://drive.usercontent.google.com/download?id={f['id']}&export=download&confirm=t",
                                          f.get("md5Checksum")))
            token = j.get("nextPageToken")
            if not token:
                return sorted(out, key=lambda x: x.name)

    def fetch(self, f: SourceFile, dest_dir: str) -> str:
        os.makedirs(dest_dir, exist_ok=True)
        p = os.path.join(dest_dir, f.name)
        if os.path.exists(p) and os.path.getsize(p) == f.size:
            return p
        r = self.http.s.get(f"{DRIVE}/{f.ref}", params={"alt": "media", "key": self.key}, stream=True, timeout=600)
        r.raise_for_status()
        with open(p, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
        return p


def build(cfg: dict, http: Http, env) -> LocalSource | DriveSource:
    s = cfg["source"]
    if s["type"] == "local":
        return LocalSource(s["local_path"], s.get("suffix", "_SK.mp4"))
    return DriveSource(s["gdrive_folder_id"], s.get("suffix", "_SK.mp4"), env.get("GDRIVE_API_KEY", ""), http)
