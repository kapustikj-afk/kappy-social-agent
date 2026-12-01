# Čo je overené a ako (stav 1. 12. 2026, 6. revízia)

## Overené reálne
- **Odkaz FOX na Kappy.sk** – stránka existuje: „FOX 150 ml rozprašovač – zabraňuje zahmlievaniu okien",
  kód K636, EAN 5906534007421, skladom. Vo videu je rozprašovač s pumpičkou (nie penový sprej K631).
- **Video a obálka** – skutočný súbor K2_FOX_SK.mp4 (19,3 s, 1080×1920, 60 fps, H.264 + AAC),
  obálka vyrobená zo 16. sekundy.
- **Skúška bez zverejnenia** – agent prebehol nad skutočným videom a vytvoril presný náhľad volaní API (skuska_FOX/).
- **Čas termínu** – 3. 12. 2026 18:30 Bratislava = 17:30 UTC = Unix 1796319000 (posunuté z 1. 12.).

## Skontrolované voči aktuálnej oficiálnej dokumentácii Meta (nie spustené)
- Graph API **v27.0** (najnovšia, vydaná 4. 11. 2026).
- Facebook Reels: start → rupload (hlavičky `offset`, `file_size`) → finish; `video_state=SCHEDULED`
  + `scheduled_publish_time` (viac ako 10 min, najviac 29 dní dopredu); stavy `completed`/`published`/`scheduled`;
  limit 30 reelov za 24 h; obálka cez `/{video_id}/thumbnails` (`source`, `is_preferred`).
- Instagram Reels: kontajner `media_type=REELS`, `upload_type=resumable`, `thumb_offset`, `share_to_feed`;
  upload na `rupload.facebook.com/ig-api-upload/v27.0/{id}`; `status_code` 1× za minútu, najviac 5 min;
  `media_publish`; limit 100 zverejnení za 24 h; API nemá plánovanie.
- Pri aplikácii pre vlastnú firmu stačí Standard Access bez App Review; obsah vytvorený aplikáciou
  v režime Development vidia iba ľudia s rolou v aplikácii → pred ostrým zverejnením treba aplikáciu publikovať.
- Obmedzenie GitHub Actions: plánované behy môžu byť pri vysokej záťaži oneskorené alebo vynechané.

## Overené iba simuláciou (66 automatických testov, `python -m pytest -q tests`)
- Celý tok Facebook a Instagram: nahratie, naplánovanie, zverejnenie, obálka, overenie odkazu.
- Termín 1. 12. 18:30: FB dostane presný čas, IG `media_publish` padne do 1 minúty po 18:30:00.
- Oneskorený štart (+12 min → zverejní hneď), príliš neskoro (+75 min → nezverejní, upozorní), priskoro (nič).
- Druhé spustenie termínu ani pravidelného behu nevytvorí duplicitu; pravidelný beh vynechá video s termínom.
- Pád po odoslaní (stratená odpoveď) → overí, neopakuje; stratený stav → nájde existujúci príspevok.
- Chyby: neplatný token → jedno upozornenie; dočasné chyby → 3 pokusy, potom upozornenie.

## 6. revízia – všetky videá
- **Reálne overené:** 14 videí (technické požiadavky Reels), produktové stránky na Kappy.sk podľa balenia vo videu
  (kód, EAN, veľkosť, sklad) – podrobne v plan/PLAN.md a v komentároch products.yaml.
- Poistka „1 video za deň" (aj pri jednorazovom termíne a opakovanom behu) a „nedokončené video má prednosť".
- Test, že poradie, odkazy na Kappy.sk a popisy v katalógu sú konzistentné; SIL a TIPSO sú pozastavené (paused: true) a agent ich ticho preskakuje.

## 5. revízia
- **Kappy – ručné akcie (manual.yml)**: reset a mark-done ukladajú stav cez rovnaký `tools/save_state.sh` ako
  publish.yml a once.yml → pri zlyhaní záložný artefakt + blokujúce issue `kappy-blokovane` + chyba kroku.
  Doplnené oprávnenie `issues: write`. Akcia status nič neukladá.
- Overené end-to-end so skutočným `git`: `python -m agent reset/mark-done` → odmietnutý push → značka + issue.
- Neúplný záznam videa v state.json (napr. ručne obnovený zo zálohy) už nezhodí reset ani mark-done.

## 4. revízia
- **Zlyhanie záverečného kroku „Uložiť stav"** (`tools/save_state.sh`): okrem značky pre zálohu (artefakt) sa založí
  rovnaké blokujúce issue `kappy-blokovane` ako pri zlyhaní checkpointu v agentovi (rovnaký názov a štítok,
  bez duplicít). Krok skončí chybou. Ak by sa ani issue nedalo založiť, krok vypíše výrazné varovanie.
  Overené so skutočným `git` (odmietnutý push, zlyhaný pull) a lokálnym falošným GitHub API.
- **Facebook po neistej odpovedi finish**: nový pokus iba pri explicitnom `publish_status = draft` po bezpečnej
  dobe. Chýbajúci alebo neznámy stav nie je potvrdenie → finish sa nikdy nezopakuje, agent len overuje
  a po vyčerpaní pokusov požiada o zásah.
- Nevyriešený zásah (`needs_action`) drží ostré behy v chybe, kým ho nevyriešiš (reset / mark-done).

## 3. revízia (overené simuláciou; každá oprava má test, ktorý na pôvodnom kóde zlyhá)
- **Stránkovanie**: hľadanie už zverejneného videa prechádza všetky stránky (Facebook Reels aj Instagram,
  cursor `after`, max. 20 stránok po 100). Ak sa limit vyčerpá bez istoty, agent nezverejní a upozorní.
  Pri priraďovaní na Instagrame sa stránkuje len po čas vytvorenia kontajnera.
- **Neistá odpoveď** (výpadok spojenia, 5xx, limit) pri `media_publish` alebo FB `finish`: agent nič
  neopakuje, kým nepotvrdí stav. Ak sa video nájde → priradí ho. Nový pokus najskôr po 15 min a len ak
  Instagram kontajner stále ukazuje FINISHED (nie PUBLISHED) / Meta stále neukazuje published ani scheduled.
  Ak sa neistá odpoveď v tom istom behu vyrieši overeným zverejnením, beh skončí OK s upozornením.
- **Záloha stavu pri zlyhaní pushu**: agent zapíše značku `state/.push_failed`, workflow nahrá
  `state/state.json` ako artefakt `kappy-stav-zaloha-<beh>` (90 dní) a založí issue so štítkom
  `kappy-blokovane`. Kým je otvorené, ostré behy a termíny nič neodošlú (stav v repozitári nemusí byť aktuálny).
- **Opakovaný jednorazový beh**: `published`/`scheduled` z predchádzajúceho behu sa vždy najprv overia,
  bez ohľadu na časové okno (žiadne falošné „zmeškané", žiadne opätovné zverejnenie). Naplánované pred
  termínom = OK; po termíne nepotvrdené = chyba workflowu.

## Obnova po páde a výsledok behu (2. revízia)
- **Instagram bez media_id**: agent NIKDY neberie posledný príspevok účtu. Video priradí iba pri jednoznačnej
  zhode: Reel + presne rovnaký popis + zverejnený po vytvorení nášho kontajnera + práve jeden kandidát.
  Žiadny kandidát → čaká (overí neskôr). Viac kandidátov → nič nepriradí, nezverejní, upozorní na zásah.
  Rovnako pri stratenom stave na Facebooku aj Instagrame (viac zhôd = zásah, nie hádanie).
- Ak predchádzajúci beh zavolal media_publish a odpoveď sa stratila, agent pred opakovaním najprv hľadá
  jednoznačnú zhodu – nezverejní druhýkrát.
- **Zlyhanie uloženia stavu na GitHub**: pred prvým krokom sa overí, že push funguje. Ak uloženie zlyhá
  kedykoľvek počas behu, agent okamžite zastaví všetky ďalšie publikačné kroky (žiadne nahrávanie, žiadny ďalší
  kanál), ohlási chybu (GitHub annotation + upozornenie) a skončí kódom 1.
- **Workflow skončí chybou** pri každom neúspechu: chyba publikovania, neoverené zverejnenie, chýbajúce
  pripojenie, zmeškaný termín, zlyhanie uloženia stavu. Krok „Uložiť stav" už chyby neskrýva.
  Úspech alebo „termín ešte nenastal" = kód 0.

## Ešte NEoverené reálnym API
- Žiadne volanie na Meta zatiaľ neprebehlo (účty nie sú pripojené a z prostredia, kde agent vznikol,
  nie je prístup na graph.facebook.com).
- Prvé reálne overenie: workflow **Kappy – kontrola pripojenia** (iba čítanie).
- Overí sa až pri prvom ostrom zverejnení:
  - **Instagram resumable upload** – Meta ho uvádza len pre aplikácie s Facebook Login for Business;
    s tokenom z aplikácie podľa NASADENIE.md by mal fungovať, potvrdí to až prvý ostrý beh.
  - **Vlastná obálka Facebook Reels** – dokumentácia Reels odkazuje na `/thumbnails`; ak by ju Meta pre Reel
    odmietla, video sa aj tak zverejní a dôvod sa zapíše do stavu.

## 7. revízia (1. 12. 2026) – simulácia
- Termín FOX posunutý na 3. 12. 2026 18:30; zmeškaný termín sa už nevynecháva – video sa vráti do pravidelnej fronty ako prvé (test).
- Workflow „jednorazový termín" sa spúšťa každý utorok a štvrtok (16:50 a 17:50 v zime), takže zmena termínu nevyžaduje úpravu workflowu (test pre zimný aj letný čas).
- SIL a TIPSO: paused: true – preskočené bez upozornení, ostatné videá pokračujú (test). Spolu 69 testov.
