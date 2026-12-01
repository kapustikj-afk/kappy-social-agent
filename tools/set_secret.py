"""Uloží jeden secret (napr. GDRIVE_API_KEY, SMTP_PASSWORD) so skrytým zadaním.
Použitie: python tools/set_secret.py GDRIVE_API_KEY
"""
import getpass
import sys

from _secrets import set_secret

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Použitie: python tools/set_secret.py NAZOV")
    set_secret(sys.argv[1], getpass.getpass(f"{sys.argv[1]} (skryté): ").strip())
