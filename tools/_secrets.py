"""Uloží hodnotu priamo do GitHub Secrets cez `gh` – hodnota sa nikde nevypíše ani neuloží na disk."""
from __future__ import annotations

import shutil
import subprocess
import sys


def repo_arg() -> list[str]:
    r = subprocess.run(["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("Spusti nástroj v priečinku repozitára a prihlás sa: gh auth login")
    return ["--repo", r.stdout.strip()]


def set_secret(name: str, value: str) -> None:
    if not shutil.which("gh"):
        sys.exit("Chýba GitHub CLI (gh). Nainštaluj: https://cli.github.com/ a spusti gh auth login")
    r = subprocess.run(["gh", "secret", "set", name, *repo_arg()], input=value, text=True, capture_output=True)
    if r.returncode != 0:
        sys.exit(f"Uloženie {name} zlyhalo: {r.stderr.strip()}")
    print(f"  ✓ uložené do GitHub Secrets: {name}")
