"""Jednorazové pripojenie YouTube kanála.

Spúšťa sa na tvojom počítači:  python tools/connect_youtube.py cesta/k/client_secret.json
client_secret.json stiahneš z Google Cloud → APIs & Services → Credentials → OAuth client (Desktop app).
Otvorí sa prehliadač, prihlásiš sa a vyberieš kanál Kappy. Refresh token sa uloží do GitHub Secrets.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import sys
import urllib.parse
import webbrowser

import requests

from _secrets import set_secret

SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Použitie: python tools/connect_youtube.py client_secret.json")
    with open(sys.argv[1], encoding="utf-8") as f:
        c = json.load(f).get("installed") or {}
    cid, csec = c.get("client_id"), c.get("client_secret")
    if not cid:
        sys.exit("Súbor nie je OAuth klient typu Desktop app.")

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    got: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            got.update(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Hotovo – môžeš zavrieť okno a vrátiť sa do terminálu.</h2>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}/"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    print("Otváram prehliadač. Ak sa neotvorí, skopíruj odkaz:\n" + url)
    webbrowser.open(url)
    srv.timeout = 300
    srv.handle_request()  # čaká na návrat z prihlásenia (max. 5 minút)
    if got.get("state") != state or "code" not in got:
        sys.exit(f"Prihlásenie sa nepodarilo: {got.get('error', 'bez kódu')}")

    tok = requests.post("https://oauth2.googleapis.com/token", data={
        "code": got["code"], "client_id": cid, "client_secret": csec, "redirect_uri": redirect,
        "grant_type": "authorization_code", "code_verifier": verifier}, timeout=30).json()
    if "refresh_token" not in tok:
        sys.exit(f"Google nevrátil refresh token: {tok.get('error_description', tok.get('error'))}")
    ch = requests.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet,status", "mine": "true"},
                      headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=30).json()
    item = (ch.get("items") or [{}])[0]
    print(f"  Kanál: {item.get('snippet', {}).get('title', '?')}")

    set_secret("YT_CLIENT_ID", cid)
    set_secret("YT_CLIENT_SECRET", csec)
    set_secret("YT_REFRESH_TOKEN", tok["refresh_token"])
    print("Hotovo: YouTube je pripojený. (Over, že OAuth aplikácia je v stave „In production“, inak token vyprší o 7 dní.)")


if __name__ == "__main__":
    main()
