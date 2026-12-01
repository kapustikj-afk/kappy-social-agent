# Kappy – agent na publikovanie K2 videí

Agent si z priečinka `inbox/` (neskôr zo zdieľaného Google Drive) zoberie hotové slovenské videá (`*_SK.mp4`)
a sám ich pripraví a zverejní na **Facebook Reels a Instagram Reels** (YouTube Shorts a TikTok sú pripravené, zatiaľ vypnuté). Beží na GitHub Actions
(v cloude, aj keď máš vypnutý počítač) **v utorok a vo štvrtok večer**, raz týždenne pošle prehľad.

## Čo agent robí pri každom behu

1. Dokončí a overí rozpracované zverejnenia z minulého behu.
2. Z priečinka vyberie ďalšie schválené video podľa `priority` v `products.yaml`.
3. Skontroluje video (9:16, 3–90 s, H.264, zvuk), vyrobí obálku zo sekundy `cover_sec`.
4. Použije schválený presný popis z `products.yaml → caption`, inak zostaví slovenský popis pre každý kanál.
5. Zverejní na každý kanál a **po každom zverejnení overí výsledok** (verejný odkaz).
6. Stav zapisuje do `state/state.json` **zvlášť pre každé video a kanál** a po každom kroku ho uloží do repozitára.
   Pri opakovaní sa nič neodošle druhýkrát (pred novým pokusom vždy najprv overí, či už video na platforme nie je;
   chýbajúce ID priradí iba pri jednoznačnej zhode). **Ak sa stav nepodarí uložiť, agent zastaví všetky ďalšie
   publikačné kroky** a beh skončí chybou.
7. Pri chybe uloží dôvod. **Upozorní ťa iba vtedy, keď treba tvoj zásah** (GitHub Issue → e-mail, prípadne priamo e-mail),
   a to len raz. Dočasné chyby skúša sám znova (max. 3 pokusy).

Nové video bez záznamu v `products.yaml`: AI (Claude API) pripraví návrh textov do `products_drafts.yaml`,
ale **nič nezverejní**, kým záznam neskontroluješ, nedoplníš odkaz a nenastavíš `approved: true`.

## Aktuálny stav

- Zapnuté: **Facebook Reels** a **Instagram Reels** (stránka a účet Kappy). YouTube a TikTok sú vypnuté (`config.yaml`).
- Odkazy vedú na **Kappy.sk**. FOX: `https://www.kappy.sk/fox-150-ml-rozprasovac-zabranuje-zahmlievaniu-okien/`
  (kód K636 – rozprašovač, ako vo videu).
- Ostré publikovanie je **vypnuté**, kým nenastavíš premennú `LIVE_PUBLISHING = true`.
- Postup nasadenia: **NASADENIE.md**. Publikačný plán všetkých videí: **plan/PLAN.md**.

## Dva režimy publikovania

| | Jednorazový termín | Pravidelné publikovanie |
|---|---|---|
| Kde sa nastavuje | `config.yaml → one_off` (video, čas, kanály) | `products.yaml → priority` |
| Workflow | Kappy – jednorazový termín (štart 40 min pred termínom) | Kappy – publikovanie (utorok a štvrtok ~18:40) |
| Facebook | Meta zverejní presne v čase (`video_state=SCHEDULED`) | zverejní hneď pri behu |
| Instagram | video sa pripraví vopred, zverejní sa v zadanom čase | zverejní hneď pri behu |
| Presnosť | FB: na minútu podľa Meta; IG: do ~1 min, ak beh štartuje včas | podľa toho, kedy GitHub beh spustí (bežne minúty) |
| Oneskorený beh | do 60 min zverejní hneď, neskôr nezverejní a upozorní | zverejní pri behu |

Videá s jednorazovým termínom pravidelný beh vynecháva.

## Kontrola pripojenia
*Actions → Kappy – kontrola pripojenia*: iba čítanie z Meta API (stránka, Reels, Instagram účet,
limit zverejnení). Nič nevytvára ani nezverejňuje.

## Ručné akcie (Actions → Kappy – ručné akcie)

- `status` – stav všetkých videí a kanálov
- `reset` – po oprave chyby (napr. nové pripojenie účtu) skúsiť kanál znova; nič už zverejnené sa neopakuje
- `mark-done` – zapísať ručne zverejnené video (napr. TikTok v režime manual) s odkazom

## Testy

`python -m pytest -q tests` – ostrý režim proti simulovaným API: zverejnenie na 4 kanály, žiadne duplicity pri
opakovanom behu, pokračovanie po páde, jednoznačné priradenie Instagram videa, zastavenie pri zlyhaní uloženia
stavu, chybový výsledok workflowu, termín FOX (3. 12. 18:30, pri zmeškaní najbližší utorok/štvrtok), stránkovanie, neisté odpovede, záloha stavu ako artefakt,
opakovaný termín, blokovanie pri zlyhaní záverečného uloženia, neznámy stav Facebooku,
ručné akcie s rovnakým ukladaním stavu, 1 video za deň, upozornenia iba pri potrebe zásahu (66 testov).
