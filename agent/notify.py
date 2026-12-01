"""Upozornenia – len keď je potrebný zásah človeka. Každé len raz (deduplikácia v stave)."""
from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage

import requests


def _api(env) -> str:
    return (env.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")


def _github_issue(title: str, body: str, label: str, env) -> str | None:
    repo, tok = env.get("GITHUB_REPOSITORY"), env.get("GITHUB_TOKEN")
    if not (repo and tok):
        return None
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    api = f"{_api(env)}/repos/{repo}/issues"
    existing = requests.get(api, headers=h, params={"state": "open", "labels": label, "per_page": 100}, timeout=30)
    if existing.ok:
        for i in existing.json():
            if i["title"] == title:
                return i["html_url"]
    r = requests.post(api, headers=h, json={"title": title, "body": body, "labels": [label]}, timeout=30)
    return r.json().get("html_url") if r.ok else None


BLOCK_LABEL = "kappy-blokovane"
BLOCK_TITLE = "Agent zastavený – stav sa nedá uložiť"


def block_body(reason: str) -> str:
    return (f"{reason}\n\nPosledný stav je uložený ako artefakt „kappy-stav-zaloha-…“ v tomto behu "
            "(Actions → beh → Artifacts).\n\n"
            "Kým je toto issue otvorené, agent ďalšie ostré behy NESPUSTÍ (stav v repozitári nemusí byť aktuálny).\n"
            "Postup: 1) oprav príčinu (permissions: contents: write, ochrana vetvy), 2) stiahni artefakt, "
            "3) jeho state.json nahraj do priečinka state/ v repozitári, 4) zatvor toto issue.")


def open_block_issue(reason: str, env) -> str:
    """Založí (alebo nájde existujúce) blokujúce issue. Bez GitHub API prístupu vyhodí chybu."""
    url = _github_issue(f"[Kappy agent] {BLOCK_TITLE}", block_body(reason), BLOCK_LABEL, env)
    if not url:
        raise RuntimeError("blokujúce issue sa nepodarilo založiť (chýba GITHUB_TOKEN/GITHUB_REPOSITORY "
                           "alebo GitHub API odmietlo)")
    return url


def open_blockers(env) -> list[str]:
    """Otvorené GitHub Issues so štítkom kappy-blokovane = stav v repozitári nemusí byť aktuálny."""
    repo, tok = env.get("GITHUB_REPOSITORY"), env.get("GITHUB_TOKEN")
    if not (repo and tok):
        return []
    r = requests.get(f"{_api(env)}/repos/{repo}/issues",
                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"},
                     params={"state": "open", "labels": BLOCK_LABEL, "per_page": 20}, timeout=30)
    if not r.ok:
        raise RuntimeError(f"nepodarilo sa overiť blokovanie (GitHub API {r.status_code})")
    return [i["html_url"] for i in r.json()]


def _email(subject: str, body: str, env) -> bool:
    host, to = env.get("SMTP_HOST"), env.get("NOTIFY_EMAIL")
    if not (host and to):
        return False
    msg = EmailMessage()
    msg["Subject"], msg["To"] = subject, to
    msg["From"] = env.get("SMTP_FROM") or env.get("SMTP_USER", to)
    msg.set_content(body)
    with smtplib.SMTP(host, int(env.get("SMTP_PORT", 587)), timeout=30) as s:
        s.starttls()
        if env.get("SMTP_USER"):
            s.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
        s.send_message(msg)
    return True


class Notifier:
    def __init__(self, cfg: dict, state, env=None, dry_run=False):
        self.cfg, self.state = cfg.get("notifications", {}), state
        self.env = env if env is not None else os.environ
        self.dry_run = dry_run
        self.sent: list[dict] = []

    def need_action(self, key: str, title: str, body: str, label: str = "kappy-agent") -> None:
        if not self.state.should_notify(key):
            return
        self.sent.append({"title": title, "body": body, "label": label})
        if self.dry_run:
            return
        ok = False
        if self.cfg.get("github_issues", True):
            ok = bool(_github_issue(f"[Kappy agent] {title}", body, label, self.env)) or ok
        if self.cfg.get("email", True):
            try:
                ok = _email(f"[Kappy agent] {title}", body, self.env) or ok
            except Exception as e:  # noqa: BLE001
                print(f"[notify] e-mail zlyhal: {e}")
        if not ok:
            print(f"[notify] UPOZORNENIE (bez kanála): {title}\n{body}")
        self.state.mark_notified(key)

    def report(self, title: str, body: str) -> None:
        if self.dry_run:
            print(body)
            return
        sent = False
        if self.cfg.get("email", True):
            try:
                sent = _email(title, body, self.env)
            except Exception as e:  # noqa: BLE001
                print(f"[report] e-mail zlyhal: {e}")
        if not sent and self.cfg.get("github_issues", True):
            _github_issue(title, body, "kappy-report", self.env)
        print(body)
