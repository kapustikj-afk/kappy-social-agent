# Skúška bez zverejnenia – K2_FOX_SK

- Produkt: K2 FOX – rozprašovač proti zahmlievaniu okien 150 ml (kód K636)
- Odkaz: https://www.kappy.sk/fox-150-ml-rozprasovac-zabranuje-zahmlievaniu-okien/
- Video: 19.3 s, 20.7 MB, 1080×1920, 60 fps
- Obálka: snímka 16 s → obalka.jpg
- Jednorazový termín: 03. 12. 2026 18:30 (Bratislava) = 2026-12-03T17:30:00+00:00 UTC (posunuté z 1. 12.; náhľad volaní API nižšie bol vytvorený pre 1. 12., líši sa iba čas), kanály: facebook, instagram

## Facebook Reels

**Popis (presne takto):**

```
Zahmlené sklá? Pozri si test K2 FOX na polovici čelného skla. K2 FOX nájdeš na Kappy.sk.
```

**Obálka:** snímka 16 s, nahraná ako preferovaná obálka (is_preferred=true)

**Čas:** Meta zverejní presne v čase (video_state=SCHEDULED)

**Odkaz na produkt:** https://www.kappy.sk/fox-150-ml-rozprasovac-zabranuje-zahmlievaniu-okien/

**Volania API (v poradí):**

1. `POST https://graph.facebook.com/v27.0/<META_PAGE_ID>/video_reels`
1. `POST https://rupload.facebook.com/video-upload/v27.0/<video_id>`
1. `POST https://graph.facebook.com/v27.0/<META_PAGE_ID>/video_reels`
   `video_state=SCHEDULED`, `scheduled_publish_time=1796146200`
1. `POST https://graph.facebook.com/v27.0/<video_id>/thumbnails`
1. `GET https://graph.facebook.com/v27.0/<video_id>?fields=status,permalink_url`

## Instagram Reels

**Popis (presne takto):**

```
Zahmlené sklá? Pozri si test K2 FOX na polovici čelného skla. K2 FOX nájdeš na Kappy.sk.
```

**Obálka:** thumb_offset = 16000 ms (snímka 16 s)

**Čas:** kontajner sa pripraví vopred, media_publish presne v termíne

**Odkaz na produkt:** odkaz v popise Instagramu nie je klikateľný – popis je presne schválený text; produkt: https://www.kappy.sk/fox-150-ml-rozprasovac-zabranuje-zahmlievaniu-okien/ (odporúčame dať do bio profilu)

**Volania API (v poradí):**

1. `POST https://graph.facebook.com/v27.0/<META_IG_USER_ID>/media`
   `thumb_offset=16000`, `media_type=REELS`, `upload_type=resumable`, `share_to_feed=true`
1. `POST https://rupload.facebook.com/ig-api-upload/v27.0/<container_id>`
1. `GET https://graph.facebook.com/v27.0/<container_id>?fields=status_code`
1. `POST https://graph.facebook.com/v27.0/<META_IG_USER_ID>/media_publish`
1. `GET https://graph.facebook.com/v27.0/<media_id>?fields=permalink,media_product_type`

