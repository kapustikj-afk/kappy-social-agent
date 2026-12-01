#!/usr/bin/env bash
# Záverečné uloženie stavu do repozitára (volá workflow v kroku „Uložiť stav").
# Pri zlyhaní: značka state/.push_failed (→ záloha ako artefakt) + blokujúce issue kappy-blokovane
# (rovnaké ako pri zlyhaní checkpointu v agentovi) + chybový výsledok kroku.
set -u
msg="${1:-agent: stav}"

fail() {
  mkdir -p state
  echo "$(date -u +%FT%TZ) $1" > state/.push_failed
  echo "::error title=Stav sa neuložil::$1 – stav je v artefakte kappy-stav-zaloha"
  if ! python -m agent block "Stav sa nepodarilo uložiť na GitHub: $1"; then
    echo "::error title=Blokovanie zlyhalo::Issue kappy-blokovane sa nezaložilo – ďalšie ostré behy nespúšťaj, kým neobnovíš stav"
  fi
  exit 1
}

for f in state/state.json products_drafts.yaml; do
  if [ -f "$f" ]; then git add "$f" || fail "git add zlyhal"; fi
done
if ! git diff --cached --quiet; then
  git commit -m "$msg" -q || fail "git commit zlyhal"
fi
if ! git pull --rebase -q; then
  git rebase --abort 2>/dev/null
  fail "git pull --rebase zlyhal"
fi
git push -q || fail "git push zlyhal"
echo "Stav uložený."
