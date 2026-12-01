# Nasadenie – Facebook a Instagram Kappy (krok za krokom)

Heslá, App Secret ani tokeny nikdy neposielaj do chatu ani e-mailom. Zadávaš ich iba do skrytého
vstupu v termináli a uložia sa rovno do **GitHub Secrets**. Ostré publikovanie zostáva vypnuté,
kým sám nenastavíš `LIVE_PUBLISHING = true` (krok 10).

## 1. Priprav počítač (raz)
1. Nainštaluj **Git** (git-scm.com), **Python 3.12+** (python.org – pri inštalácii zaškrtni „Add to PATH")
   a **GitHub CLI** (cli.github.com).
2. V termináli: `gh auth login` → GitHub.com → HTTPS → prihlásenie v prehliadači.
3. `pip install requests PyYAML`

## 2. Nahraj agenta na GitHub (súkromný repozitár)
1. Rozbaľ `kappy-social-agent.zip` a v termináli prejdi do priečinka: `cd kappy-social-agent`
2. Spusti:
   ```
   git init
   git add .
   git commit -m "Kappy agent"
   gh repo create kappy-social-agent --private --source . --push
   ```
3. Na GitHube otvor repozitár → záložka **Actions** → ak sa zobrazí výzva, povoľ workflowy.

Alternatíva k bodom 1–2: prepoj GitHub v nastaveniach Claude (Connectors → GitHub), vytvor prázdny súkromný
repozitár `kappy-social-agent` a povoľ k nemu prístup aplikácii Claude. Agenta doň potom nahrá Claude.
Tokeny Meta (krok 7) však vždy zadávaš iba ty na svojom počítači.

## 3. Videá
- Všetkých 14 hotových videí je už v priečinku `inbox/` (súčasť ZIPu) a nahrajú sa spolu s agentom cez git.
  Šesť z nich má viac ako 25 MB, preto ich cez prehliadač (Upload files) nahrať nejde – použi git (bod 2).
- Ďalšie hotové videá (`*_SK.mp4`) pridáš do `inbox/`: na GitHube **Add file → Upload files**
  (cieľový priečinok `inbox`, limit prehliadača 25 MB na súbor) alebo `git add inbox/… && git push`.
- Video sa zverejní až keď má v `products.yaml` `approved: true` a overenú `url`.

## 4. Skontroluj účty Kappy (raz)
1. Instagram Kappy je **profesionálny účet** (firemný alebo tvorca) a je **prepojený s Facebook stránkou** Kappy
   (Facebook stránka → Nastavenia → Prepojené účty → Instagram).
2. Tvoj Facebook účet má na stránke **plný prístup** (vrátane vytvárania obsahu).

## 5. Vytvor Meta aplikáciu (raz)
1. developers.facebook.com → prihlás sa svojím Facebook účtom → **My Apps → Create App**.
2. Názov napr. „Kappy publikovanie", e-mail firmy.
3. Use cases: zvoľ **Manage everything on your Page** a **Manage messaging and content on Instagram**.
4. Pri Instagram use case: **Customize → API setup with Facebook Login → Add all required permissions**.
5. Pri Page use case pridaj oprávnenia: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`,
   `pages_read_user_content`, `pages_manage_engagement` (posledné dve sú pre vlastnú obálku).
6. **App settings → Basic**: poznač si **App ID**. **App Secret** zobraz až pri kroku 7 a nikam ho neukladaj.
   Privacy Policy URL: `https://www.kappy.sk/podmienky-ochrany-osobnych-udajov/`

## 6. Vygeneruj dočasný token (raz)
1. developers.facebook.com/tools/explorer → vpravo vyber aplikáciu „Kappy publikovanie" → **User Token**.
2. Pridaj oprávnenia: `pages_show_list, pages_read_engagement, pages_manage_posts, pages_read_user_content,
   pages_manage_engagement, instagram_basic, instagram_content_publish, business_management`.
3. **Generate Access Token** → v okne vyber stránku **Kappy** a Instagram **Kappy** → potvrď.
4. Token zatiaľ nikam nevkladaj – použiješ ho hneď v kroku 7 (platí cca 1 hodinu).

## 7. Pripoj Meta účty do GitHubu (raz)
V priečinku `kappy-social-agent` spusti:
```
python tools/connect_meta.py
```
Zadáš App ID, App Secret a token (skryté). Nástroj ho vymení za trvalý token stránky, skontroluje
oprávnenia a úlohu CREATE_CONTENT, nájde Instagram účet a uloží `META_PAGE_TOKEN`, `META_PAGE_ID`,
`META_IG_USER_ID` do GitHub Secrets. Nič sa nevypíše ani neuloží na disk.

## 8. Prvé reálne overenie API – iba čítanie
GitHub → **Actions → Kappy – kontrola pripojenia → Run workflow**.
Všetky 4 riadky musia mať ✓ (stránka, prístup k Reels, Instagram účet, limit zverejnení). Nič sa nezverejní.

## 9. Skúška termínu bez zverejnenia
**Actions → Kappy – jednorazový termín → Run workflow → skuska**. Po dobehnutí stiahni artefakt
`nahlad-terminu` (popis, obálka, presné volania API bez tokenov) a skontroluj ho.

## 10. Zapnutie ostrého publikovania – až po tvojom schválení
1. Meta aplikácia → ľavé menu **Publish** → doplň, čo Meta vyžaduje (ikona, kategória, Privacy Policy URL)
   → **Publish**. Bez toho by príspevky z aplikácie videli iba ľudia s rolou v aplikácii.
2. GitHub → **Settings → Secrets and variables → Actions → Variables → New repository variable**:
   `LIVE_PUBLISHING` = `true`.
3. Termín FOX 3. 12. 2026 18:30 sa spustí automaticky (workflow beží každý utorok a štvrtok o 16:50 a 17:50).
   Aby platil, krok 10 musí byť hotový **do 3. 12. 16:45**. Ak sa nestihne, FOX sa nevynechá – pôjde v najbližší
   pravidelný utorok/štvrtok ako prvý. Presný iný termín nastavíš iba v `config.yaml → one_off → at` (workflow sa nemení).
4. Poistka: ak by GitHub plánovaný beh nespustil, o 18:00 spusti ručne **Kappy – jednorazový termín → ostry**.
   Agent nič nezverejní dvakrát.

## Ak sa stav nepodarí uložiť (issue „kappy-blokovane")
1. Oprav príčinu: workflow musí mať `permissions: contents: write` a vetva nesmie byť chránená proti pushu z Actions.
2. Actions → zlyhaný beh → **Artifacts** → stiahni `kappy-stav-zaloha-…`.
3. Súbor `state.json` zo zálohy nahraj do priečinka `state/` v repozitári (Add file → Upload files, prepíš).
4. Zatvor issue so štítkom `kappy-blokovane`. Až potom agent znova publikuje.

## Vypnutie
Stačí zmazať premennú `LIVE_PUBLISHING` (alebo nastaviť `false`). Všetky behy sa vrátia do skúšobného režimu.
