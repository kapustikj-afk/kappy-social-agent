"""Testy ostrého režimu proti simulovaným API (bez siete).

Overujú: zverejnenie na 4 kanály, overenie odkazov, žiadne duplicity pri opakovanom behu,
pokračovanie po páde, poistku pri stratenom stave, upozornenia len pri potrebe zásahu.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys

import pytest
import requests
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent.runner import Agent  # noqa: E402
from agent.state import State  # noqa: E402

FOX = os.path.join(ROOT, "inbox", "K2_FOX_SK.mp4")

ENV = {
    "META_PAGE_TOKEN": "tok", "META_PAGE_ID": "111", "META_IG_USER_ID": "222",
    "YT_CLIENT_ID": "c", "YT_CLIENT_SECRET": "s", "YT_REFRESH_TOKEN": "r",
    "METRICOOL_TOKEN": "m", "METRICOOL_USER_ID": "u", "METRICOOL_BLOG_ID": "b",
}


from datetime import datetime, timedelta, timezone  # noqa: E402


class Clock:
    """Simulované hodiny: sleep() posúva čas, nič sa reálne nečaká."""

    def __init__(self, t: datetime):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._b, self.headers = status, body if body is not None else {}, headers or {}
        self.text = json.dumps(self._b, default=str)
        self.ok = status < 400

    def json(self):
        return self._b


class FakePlatforms:
    """Minimálna simulácia FB, IG, YouTube a Metricool."""

    def __init__(self, clock=None):
        self.clock = clock or Clock(datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))
        self.calls: list[tuple[str, str]] = []
        self.fb_videos, self.ig_containers, self.ig_media, self.yt_videos, self.mc_posts = {}, {}, {}, {}, {}
        self.fail: dict[str, list] = {}  # kľúč → zoznam odpovedí/výnimiek, ktoré sa vrátia namiesto normálu
        self.n = 1000
        self.page_size = 1000        # menšia hodnota = API vracia viac stránok
        self.ig_lag = None           # timedelta: Instagram ukazuje zverejnenie až s oneskorením
        self.fb_lag = None           # timedelta: Facebook ukazuje publish_status až s oneskorením
        self.fb_stuck = False        # Facebook ostane v stave spracovania
        self.fb_status_mode = None   # "missing" = bez publish_status, "unknown" = neznáma hodnota
        self.publish_times: list = []
        self.finish_times: list = []
        self.fb_filler: list[dict] = []  # cudzie staršie Reels na stránke

    def _page(self, items, kw):
        p = kw.get("params") or {}
        size = min(int(p.get("limit", 25)), self.page_size)
        start = int(p.get("after") or 0)
        chunk = items[start:start + size]
        body = {"data": chunk}
        if start + size < len(items):
            body["paging"] = {"cursors": {"after": str(start + size)}, "next": "https://graph.facebook.com/next"}
        return Resp(200, body)

    def _id(self):
        self.n += 1
        return str(self.n)

    def request(self, method, url, **kw):
        self.calls.append((method, url))
        for key, queue in self.fail.items():
            if key in f"{method} {url}" and queue:
                x = queue.pop(0)
                if isinstance(x, Exception):
                    raise x
                return x
        data = kw.get("data") if isinstance(kw.get("data"), dict) else {}
        # --- Facebook ---
        if "video_reels" in url and method == "POST":
            if data.get("upload_phase") == "start":
                vid = self._id()
                self.fb_videos[vid] = {"state": "started", "description": None}
                return Resp(200, {"video_id": vid, "upload_url": "x"})
            self.finish_times.append(self.clock.now())
            v = self.fb_videos[data["video_id"]]
            if v["state"] in ("published", "scheduled"):
                return Resp(400, {"error": {"code": 100, "message": "already published"}})
            if data.get("video_state") == "SCHEDULED":
                at = datetime.fromtimestamp(int(data["scheduled_publish_time"]), timezone.utc)
                assert at - self.clock.now() > timedelta(minutes=10), "Meta: termín musí byť > 10 min dopredu"
                v.update(state="scheduled", at=at, description=data["description"])
            else:
                v.update(state="published", at=self.clock.now(), description=data["description"])
            v["visible_from"] = self.clock.now() + (self.fb_lag or timedelta(0))
            return Resp(200, {"success": True})
        if "video_reels" in url and method == "GET":
            ours = [{"id": k, "description": v["description"]} for k, v in reversed(list(self.fb_videos.items()))
                    if v["state"] == "published"]
            return self._page(ours + self.fb_filler, kw)
        if "rupload.facebook.com/video-upload" in url:
            self.fb_videos[url.rsplit("/", 1)[1]]["state"] = "uploaded"
            return Resp(200, {"success": True})
        if re.search(r"/v27\.0/\d+/thumbnails$", url):
            return Resp(200, {"success": True})
        m = re.search(r"graph\.facebook\.com/v27\.0/(\d+)$", url)
        if m and method == "GET" and m.group(1) in self.fb_videos:
            v = self.fb_videos[m.group(1)]
            if v["state"] == "scheduled" and self.clock.now() >= v["at"]:
                v["state"] = "published"   # Meta zverejní v naplánovanom čase
            pub = {"published": "published", "scheduled": "scheduled"}.get(v["state"], "draft")
            if self.fb_stuck or (v.get("visible_from") and self.clock.now() < v["visible_from"]):
                pub = "draft"                # Meta ešte neukazuje výsledok
            if self.fb_status_mode:
                phase = {"status": "in_progress"}
                if self.fb_status_mode == "unknown":
                    phase["publish_status"] = "pending_review"
                return Resp(200, {"status": {"video_status": "processing", "publishing_phase": phase},
                                  "permalink_url": f"/reel/{m.group(1)}"})
            return Resp(200, {"status": {
                "video_status": "ready" if v["state"] in ("published", "scheduled") else "processing",
                "uploading_phase": {"status": "completed"},
                "processing_phase": {"status": "completed"},
                "publishing_phase": {"status": "completed" if pub == "published" else "not_started",
                                     "publish_status": pub}},
                "permalink_url": f"/reel/{m.group(1)}"})
        # --- Instagram ---
        if url.endswith("/222/media") and method == "POST":
            cid = self._id()
            self.ig_containers[cid] = {"status": "IN_PROGRESS", "caption": data["caption"], "thumb": data["thumb_offset"]}
            return Resp(200, {"id": cid})
        if url.endswith("/222/media") and method == "GET":
            now = self.clock.now()
            items = [{"id": k, **v} for k, v in reversed(list(self.ig_media.items()))
                     if not v.get("hidden") and not (v.get("visible_from") and now < v["visible_from"])]
            return self._page(items, kw)
        if "ig-api-upload" in url:
            self.ig_containers[url.rsplit("/", 1)[1]]["status"] = "FINISHED"
            return Resp(200, {"success": True})
        if url.endswith("/222/media_publish"):
            self.publish_times.append(self.clock.now())
            c = self.ig_containers[data["creation_id"]]
            assert c["status"] == "FINISHED", "publikovanie nespracovaného kontajnera"
            c["status"] = "PUBLISHED"
            c["published_at"] = self.clock.now()
            mid = self._id()
            self.ig_media[mid] = {"caption": c["caption"], "permalink": f"https://www.instagram.com/reel/{mid}/",
                                  "media_product_type": "REELS",
                                  "timestamp": self.clock.now().strftime("%Y-%m-%dT%H:%M:%S+0000")}
            if self.ig_lag:
                c["lag_until"] = self.ig_media[mid]["visible_from"] = self.clock.now() + self.ig_lag
            return Resp(200, {"id": mid})
        if m and method == "GET" and m.group(1) in self.ig_containers:
            c = self.ig_containers[m.group(1)]
            if c.get("lag_until") and self.clock.now() < c["lag_until"]:
                return Resp(200, {"status_code": "FINISHED"})   # zverejnenie sa ešte neprejavilo
            return Resp(200, {"status_code": c["status"]})
        if m and method == "GET" and m.group(1) in self.ig_media:
            return Resp(200, self.ig_media[m.group(1)])
        # --- YouTube ---
        if "oauth2.googleapis.com/token" in url:
            return Resp(200, {"access_token": "yt-access"})
        if "upload/youtube/v3/videos" in url:
            sid = self._id()
            return Resp(200, {}, {"Location": f"https://upload.example/yt/{sid}"})
        if url.startswith("https://upload.example/yt/") and method == "PUT":
            vid = "yt" + self._id()
            self.yt_videos[vid] = {"title": json.loads(self._last_meta)["snippet"]["title"] if hasattr(self, "_last_meta") else ""}
            return Resp(201, {"id": vid})
        if "thumbnails/set" in url:
            return Resp(200, {"items": []})
        if "youtube/v3/videos" in url:
            vid = kw["params"]["id"]
            return Resp(200, {"items": [{"status": {"uploadStatus": "processed", "privacyStatus": "public"}}]}
                        if vid in self.yt_videos else {"items": []})
        if "youtube/v3/channels" in url:
            return Resp(200, {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
        if "youtube/v3/playlistItems" in url:
            return Resp(200, {"items": [{"snippet": {"title": v["title"], "resourceId": {"videoId": k}}}
                                        for k, v in self.yt_videos.items()]})
        # --- Metricool ---
        if url.endswith("/v2/scheduler/posts") and method == "POST":
            pid = self._id()
            self.mc_posts[pid] = kw["json"]
            return Resp(201, {"data": {"id": int(pid)}})
        if "/v2/scheduler/posts/" in url:
            pid = url.rsplit("/", 1)[1]
            return Resp(200, {"data": {"providers": [{"network": "tiktok", "status": "PUBLISHED",
                                                      "publicUrl": f"https://www.tiktok.com/@kappy/video/{pid}"}]}})
        raise AssertionError(f"neočakávané volanie {method} {url}")

    def put(self, url, **kw):
        if kw.get("headers", {}).get("Content-Range", "").startswith("bytes */"):
            self.calls.append(("PUT?", url))
            return Resp(308, {}, {})
        return self.request("PUT", url, **kw)


@pytest.fixture
def env_setup(tmp_path, monkeypatch):
    if not os.path.exists(FOX):
        pytest.skip("na test treba inbox/K2_FOX_SK.mp4")
    root = tmp_path / "repo"
    (root / "inbox").mkdir(parents=True)
    shutil.copy(FOX, root / "inbox" / "K2_FOX_SK.mp4")
    for f in ("config.yaml", "products.yaml"):
        shutil.copy(os.path.join(ROOT, f), root / f)
    cfg = yaml.safe_load(open(root / "config.yaml", encoding="utf-8"))
    cfg["source"].update(type="local", local_path=str(root / "inbox"))
    cfg["one_off_real_at"] = cfg["one_off"][0]["at"]  # skutočný termín v config.yaml (overuje sa zvlášť)
    # scenáre termínu sa testujú na pevnom dátume 1. 12. 2026 18:30 (TARGET), nezávisle od posunov v config.yaml
    cfg["one_off_repo"] = [{**o, "at": "2026-12-01 18:30"} for o in cfg.pop("one_off")]
    cfg["one_off"] = []
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = True
    products = yaml.safe_load(open(root / "products.yaml", encoding="utf-8"))
    products = {"K2_FOX_SK": products["K2_FOX_SK"]}
    clock = Clock(datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))
    fake = FakePlatforms(clock)

    # YouTube: zapamätať názov z metadát pri vytvorení relácie
    orig = fake.request

    def req(method, url, **kw):
        if "upload/youtube/v3/videos" in url:
            fake._last_meta = kw.get("data")
        return orig(method, url, **kw)

    fake.request = req
    sess = requests.Session()
    monkeypatch.setattr(sess, "request", lambda m, u, **kw: fake.request(m, u, **kw))
    monkeypatch.setattr(sess, "put", lambda u, **kw: fake.put(u, **kw))
    # Metricool potrebuje verejný odkaz → simulujeme Drive odkaz
    from agent import source as src
    monkeypatch.setattr(src.LocalSource, "list", lambda self: [
        src.SourceFile("K2_FOX_SK", "K2_FOX_SK.mp4", os.path.getsize(root / "inbox" / "K2_FOX_SK.mp4"),
                       str(root / "inbox" / "K2_FOX_SK.mp4"), "https://drive.usercontent.google.com/download?id=FOX")])
    return root, cfg, products, fake, sess, clock


def make_agent(root, cfg, products, sess, env=None, clock=None, dry_run=False, state_name="state.json",
               pusher=None, blockers=None):
    from agent.http import Http
    clock = clock or Clock(datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))
    state = State(str(root / "state" / state_name), git_checkpoint=pusher is not None, pusher=pusher)
    http = Http(session=sess, sleep=clock.sleep)
    return Agent(str(root), cfg, products, state, env=env or ENV, http=http, sleep=clock.sleep,
                 dry_run=dry_run, now=clock.now, blocker_lookup=(lambda: list(blockers or []))), state


def creates(fake):
    """Volania, ktoré by vytvorili nový príspevok."""
    return [c for c in fake.calls if (c[0] == "POST" and (
        c[1].endswith("/video_reels") or c[1].endswith("/222/media") or c[1].endswith("/media_publish")
        or "upload/youtube/v3/videos" in c[1] or c[1].endswith("/v2/scheduler/posts")))]


def test_live_publish_all_channels_and_verify(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    agent, state = make_agent(root, cfg, products, sess)
    res = agent.run()
    st = {ch: state.rec("K2_FOX_SK", ch) for ch in ("facebook", "instagram", "youtube", "tiktok")}
    assert all(r["status"] == "verified" for r in st.values()), {k: v["status"] for k, v in st.items()}
    assert st["facebook"]["url"].startswith("https://www.facebook.com/reel/")
    assert st["instagram"]["url"].startswith("https://www.instagram.com/reel/")
    assert st["youtube"]["url"].startswith("https://www.youtube.com/shorts/")
    assert st["tiktok"]["url"].startswith("https://www.tiktok.com/")
    assert res["notifications"] == []  # nič nevyžaduje zásah
    # obálka IG = 16 s, TikTok cez Metricool s verejným odkazom a autoPublish
    assert list(fake.ig_containers.values())[0]["thumb"] == "16000"
    post = list(fake.mc_posts.values())[0]
    assert post["autoPublish"] and post["media"][0].startswith("https://drive.usercontent")
    exact = "Zahmlené sklá? Pozri si test K2 FOX na polovici čelného skla. K2 FOX nájdeš na Kappy.sk."
    assert list(fake.fb_videos.values())[0]["description"] == exact
    assert list(fake.ig_containers.values())[0]["caption"] == exact
    assert products["K2_FOX_SK"]["url"] == "https://www.kappy.sk/fox-150-ml-rozprasovac-zabranuje-zahmlievaniu-okien/"


def test_second_run_creates_no_duplicates(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    agent, _ = make_agent(root, cfg, products, sess)
    agent.run()
    n = len(creates(fake))
    agent2, _ = make_agent(root, cfg, products, sess)
    agent2.run()
    assert len(creates(fake)) == n, "druhý beh vytvoril nový príspevok"


def test_lost_state_detects_existing_posts(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    agent, _ = make_agent(root, cfg, products, sess)
    agent.run()
    n_fb, n_ig, n_yt = len(fake.fb_videos), len(fake.ig_media), len(fake.yt_videos)
    os.remove(root / "state" / "state.json")  # stav sa stratil
    cfg["channels"]["tiktok"]["enabled"] = False
    agent2, state2 = make_agent(root, cfg, products, sess)
    agent2.run()
    assert (len(fake.fb_videos), len(fake.ig_media), len(fake.yt_videos)) == (n_fb, n_ig, n_yt)
    assert "nájdené už zverejnené" in json.dumps(state2.rec("K2_FOX_SK", "facebook")["history"], ensure_ascii=False)


def test_crash_after_fb_finish_does_not_republish(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    cfg["channels"]["instagram"]["enabled"] = cfg["channels"]["youtube"]["enabled"] = False
    cfg["channels"]["tiktok"]["enabled"] = False

    # finish prejde na serveri, ale odpoveď sa stratí (výpadok siete)
    orig = fake.request

    def flaky(method, url, **kw):
        d = kw.get("data") if isinstance(kw.get("data"), dict) else {}
        if d.get("upload_phase") == "finish" and not getattr(fake, "_crashed", False):
            fake._crashed = True
            orig(method, url, **kw)
            raise requests.ConnectionError("spojenie prerušené")
        return orig(method, url, **kw)

    monkey_sess = sess
    monkey_sess.request = lambda m, u, **kw: flaky(m, u, **kw)
    agent, state = make_agent(root, cfg, products, monkey_sess)
    agent.run()
    r = state.rec("K2_FOX_SK", "facebook")
    assert r["status"] == "verified", r  # overenie zistilo, že je zverejnené
    assert len([v for v in fake.fb_videos.values() if v["state"] == "published"]) == 1


def test_auth_error_notifies_once(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    for ch in ("instagram", "youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    fake.fail["POST https://graph.facebook.com/v27.0/111/video_reels"] = [
        Resp(400, {"error": {"code": 190, "type": "OAuthException", "message": "Session has expired"}})] * 2
    fake.fail["GET https://graph.facebook.com/v27.0/111/video_reels"] = [Resp(200, {"data": []})] * 2
    agent, state = make_agent(root, cfg, products, sess)
    res = agent.run()
    assert state.rec("K2_FOX_SK", "facebook")["status"] == "needs_action"
    assert len(res["notifications"]) == 1 and "treba tvoj zásah" in res["notifications"][0]["title"]
    agent2, _ = make_agent(root, cfg, products, sess)
    res2 = agent2.run()
    assert res2["notifications"] == []  # rovnaké upozornenie sa neposiela znova


def test_transient_errors_retry_then_escalate(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    for ch in ("facebook", "instagram", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    fake.fail["upload/youtube/v3/videos"] = [Resp(503, {"error": {"message": "backend error"}})] * 30
    for i in range(3):
        agent, state = make_agent(root, cfg, products, sess)
        res = agent.run()
        r = state.rec("K2_FOX_SK", "youtube")
        if i < 2:
            assert r["status"] == "failed" and res["notifications"] == []
    assert r["status"] == "needs_action" and r["attempts"] == 3
    assert len(res["notifications"]) == 1


def test_missing_secrets_skip_channel_with_single_notice(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    env = {k: v for k, v in ENV.items() if not k.startswith("METRICOOL")}
    agent, state = make_agent(root, cfg, products, sess, env=env)
    res = agent.run()
    assert state.rec("K2_FOX_SK", "tiktok")["status"] == "pending"
    assert [n["title"] for n in res["notifications"]] == ["Kanál tiktok nie je pripojený"]
    assert state.rec("K2_FOX_SK", "facebook")["status"] == "verified"


def test_unapproved_product_is_not_published(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    products["K2_FOX_SK"]["approved"] = False
    agent, state = make_agent(root, cfg, products, sess)
    res = agent.run()
    assert creates(fake) == []
    assert "čaká na schválenie" in res["notifications"][0]["title"]


def test_crash_before_any_id_resumes_cleanly(env_setup):
    """Beh spadol hneď po zápise „uploading" (bez ID z platformy) → ďalší beh normálne zverejní, raz."""
    root, cfg, products, fake, sess, clock = env_setup
    for ch in ("instagram", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    state = State(str(root / "state" / "state.json"))
    for ch in ("facebook", "youtube"):
        state.update("K2_FOX_SK", ch, status="uploading", attempts=1, note="simulovaný pád")
    agent, state = make_agent(root, cfg, products, sess)
    agent.run()
    assert state.rec("K2_FOX_SK", "facebook")["status"] == "verified"
    assert state.rec("K2_FOX_SK", "youtube")["status"] == "verified"
    assert len(fake.fb_videos) == 1 and len(fake.yt_videos) == 1


def test_youtube_resumes_interrupted_upload_session(env_setup):
    """Pád počas nahrávania na YouTube → pokračuje v tej istej relácii, nevznikne druhé video."""
    root, cfg, products, fake, sess, clock = env_setup
    for ch in ("facebook", "instagram", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    fake.fail["PUT https://upload.example/yt/"] = [requests.ConnectionError("prerušené")]
    agent, state = make_agent(root, cfg, products, sess)
    agent.run()
    r = state.rec("K2_FOX_SK", "youtube")
    assert r["status"] == "failed" and r.get("session_uri")
    sessions = [c for c in fake.calls if "upload/youtube/v3/videos" in c[1]]
    agent2, state2 = make_agent(root, cfg, products, sess)
    agent2.run()
    assert state2.rec("K2_FOX_SK", "youtube")["status"] == "verified"
    assert len([c for c in fake.calls if "upload/youtube/v3/videos" in c[1]]) == len(sessions) == 1
    assert len(fake.yt_videos) == 1


def test_weekly_report_lists_links_and_errors(env_setup):
    from agent import report
    root, cfg, products, fake, sess, clock = env_setup
    agent, state = make_agent(root, cfg, products, sess)
    agent.run()
    state.update("K2_X_SK", "tiktok", status="needs_action", last_error="[tiktok:auth] token vypršal")
    title, body = report.build(state, products)
    assert "týždenný prehľad" in title
    assert "https://www.youtube.com/shorts/" in body and "token vypršal" in body


# ---------------- jednorazový termín 1. 12. 2026 18:30 (Bratislava = 17:30 UTC) ----------------
TARGET = datetime(2026, 12, 1, 17, 30, tzinfo=timezone.utc)


def fbig_only(cfg):
    cfg["one_off"] = cfg["one_off_repo"]
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    return cfg


def test_one_off_config_is_fb_ig_at_1830_bratislava(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    one = cfg["one_off_repo"][0]
    assert one == {**one, "video": "K2_FOX_SK", "channels": ["facebook", "instagram"]}
    assert cfg["one_off_real_at"] == "2026-12-03 18:30"              # posunuté z 1. 12. – FOX sa nevynecháva
    agent, _ = make_agent(root, fbig_only(cfg), products, sess)
    assert agent.parse_at(one["at"]) == TARGET
    assert agent.parse_at(cfg["one_off_real_at"]) == datetime(2026, 12, 3, 17, 30, tzinfo=timezone.utc)


def test_one_off_precise_time_fb_scheduled_ig_published_on_time(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc)   # workflow štartuje 17:50 slovenského času
    agent, state = make_agent(root, fbig_only(cfg), products, sess, clock=clock)
    agent.run_once()
    fb = list(fake.fb_videos.values())[0]
    assert fb["at"] == TARGET                      # Meta dostala presný čas (video_state=SCHEDULED)
    ig = list(fake.ig_containers.values())[0]
    assert TARGET <= ig["published_at"] < TARGET + timedelta(minutes=1)  # media_publish presne v termíne
    assert state.rec("K2_FOX_SK", "facebook")["status"] == "verified"
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "verified"
    assert creates_on(fake, "media_publish") == 1


def creates_on(fake, suffix):
    return len([c for c in fake.calls if c[0] == "POST" and c[1].endswith(suffix)])


def test_one_off_run_twice_no_duplicates(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc)
    fbig_only(cfg)
    make_agent(root, cfg, products, sess, clock=clock)[0].run_once()
    n = len(creates(fake))
    make_agent(root, cfg, products, sess, clock=clock)[0].run_once()   # napr. ručné spustenie navyše
    assert len(creates(fake)) == n


def test_one_off_github_delay_within_window_publishes_immediately(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = TARGET + timedelta(minutes=12)        # GitHub spustil beh o 12 min neskôr
    agent, state = make_agent(root, fbig_only(cfg), products, sess, clock=clock)
    agent.run_once()
    assert list(fake.fb_videos.values())[0]["state"] == "published"
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "verified"


def test_one_off_too_late_does_not_publish(env_setup):
    """Beh termínu po okne max_delay nič nezverejní, ale video sa nevynechá (vráti sa do fronty)."""
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = TARGET + timedelta(minutes=75)
    agent, _ = make_agent(root, fbig_only(cfg), products, sess, clock=clock)
    res = agent.run_once()
    assert creates(fake) == []
    assert res["ok"] is True and res["notifications"] == []
    assert any("pravidelnom behu" in w for w in res["warnings"])
    assert "K2_FOX_SK" not in agent.reserved()


def test_one_off_too_early_does_nothing(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 11, 30, 21, 50, tzinfo=timezone.utc)
    agent, _ = make_agent(root, fbig_only(cfg), products, sess, clock=clock)
    agent.run_once()
    assert fake.calls == []


def test_recurring_run_skips_one_off_video(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    agent, _ = make_agent(root, fbig_only(cfg), products, sess, clock=clock)
    agent.run()
    assert creates(fake) == []


def test_one_off_dry_run_plan_has_exact_values(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 11, 30, 21, 50, tzinfo=timezone.utc)
    agent, _ = make_agent(root, fbig_only(cfg), products, sess, clock=clock, dry_run=True, state_name="dry.json")
    res = agent.run_once()
    assert fake.calls == []                          # skúška nič neodoslala
    plans = res["videos"]["K2_FOX_SK"]["plans"]
    assert set(plans) == {"facebook", "instagram"}
    fin = plans["facebook"]["kroky"][2]["data"]
    assert fin["video_state"] == "SCHEDULED" and fin["scheduled_publish_time"] == str(int(TARGET.timestamp()))
    assert plans["instagram"]["kroky"][0]["data"]["thumb_offset"] == "16000"
    assert "***" == fin["access_token"]


# ---------------- obnova po páde: Instagram bez media_id ----------------
def ig_only(cfg):
    for ch in ("facebook", "youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    return cfg


def lose_media_publish_response(sess, fake, after=None):
    """media_publish na serveri prebehne, ale odpoveď sa stratí (výpadok spojenia)."""
    orig = fake.request

    def flaky(method, url, **kw):
        if url.endswith("/222/media_publish") and not getattr(fake, "_lost", False):
            fake._lost = True
            orig(method, url, **kw)
            if after:
                after()
            raise requests.ConnectionError("odpoveď sa stratila")
        return orig(method, url, **kw)
    sess.request = lambda m, u, **kw: flaky(m, u, **kw)


def add_media(fake, caption, minutes_later=1, hidden=False):
    mid = fake._id()
    fake.ig_media[mid] = {"caption": caption, "permalink": f"https://www.instagram.com/reel/{mid}/",
                          "media_product_type": "REELS", "hidden": hidden,
                          "timestamp": (fake.clock.now() + timedelta(minutes=minutes_later)).strftime(
                              "%Y-%m-%dT%H:%M:%S+0000")}
    return mid


def ours(fake):
    return next(k for k, v in fake.ig_media.items() if v["caption"].startswith("Zahmlené sklá?"))


def test_ig_missing_media_id_never_takes_latest_post(env_setup):
    """Po strate odpovede je NAJNOVŠÍ príspevok účtu iný (napr. ručne pridaný) – agent ho nesmie priradiť."""
    root, cfg, products, fake, sess, clock = env_setup
    lose_media_publish_response(sess, fake, after=lambda: add_media(fake, "Iný príspevok Kappy"))
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    res = agent.run()
    r = state.rec("K2_FOX_SK", "instagram")
    assert r["media_id"] == ours(fake)                 # priradené naše video, nie posledný príspevok
    assert r["status"] == "verified" and r["url"].endswith(f"/reel/{ours(fake)}/")
    assert len([v for v in fake.ig_media.values() if v["caption"].startswith("Zahmlené")]) == 1  # bez duplicity
    assert "jednoznačne" in json.dumps(r["history"], ensure_ascii=False)
    # neistá odpoveď sa v tom istom behu vyriešila overeným zverejnením → beh OK, s upozornením
    assert res["ok"] is True and any("nakoniec overené" in w for w in res["warnings"])


def test_ig_ambiguous_match_is_not_assigned(env_setup):
    """Dva Reels s rovnakým popisom po vytvorení kontajnera → žiadne priradenie, zásah človeka."""
    root, cfg, products, fake, sess, clock = env_setup
    exact = products["K2_FOX_SK"]["caption"]
    lose_media_publish_response(sess, fake, after=lambda: add_media(fake, exact))
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    res = agent.run()
    r = state.rec("K2_FOX_SK", "instagram")
    assert not r.get("media_id") and r["status"] == "needs_action"
    assert "jednoznačné" in r["last_error"]
    assert any("treba tvoj zásah" in n["title"] for n in res["notifications"])
    assert res["ok"] is False
    assert len([c for c in fake.calls if c[1].endswith("/media_publish")]) == 1  # žiadne ďalšie zverejnenie


def test_ig_published_but_not_yet_listed_stays_unassigned(env_setup):
    """Naše video sa v zozname ešte neukázalo, najnovší je iný príspevok → nič sa nepriradí."""
    root, cfg, products, fake, sess, clock = env_setup

    def hide_ours_and_add_other():
        fake.ig_media[ours(fake)]["hidden"] = True
        add_media(fake, "Iný príspevok Kappy")
    lose_media_publish_response(sess, fake, after=hide_ours_and_add_other)
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    res = agent.run()
    r = state.rec("K2_FOX_SK", "instagram")
    assert not r.get("media_id") and r["status"] == "published"   # zverejnené, ale neoverené
    assert res["ok"] is False
    # ďalší beh: video sa už v zozname zobrazuje → priradí sa správne, bez nového zverejnenia
    fake.ig_media[ours(fake)]["hidden"] = False
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    res2 = agent2.run()
    assert state2.rec("K2_FOX_SK", "instagram")["media_id"] == ours(fake)
    assert len([c for c in fake.calls if c[1].endswith("/media_publish")]) == 1
    assert res2["ok"] is True


def test_ig_state_lost_and_duplicate_captions_blocks_publish(env_setup):
    """Stratený stav a na účte sú 2 Reels s naším popisom → nepublikovať ani nepriradiť."""
    root, cfg, products, fake, sess, clock = env_setup
    exact = products["K2_FOX_SK"]["caption"]
    add_media(fake, exact, -60)
    add_media(fake, exact, -30)
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    res = agent.run()
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "needs_action"
    assert not any(c[1].endswith("/222/media") and c[0] == "POST" for c in fake.calls)
    assert res["ok"] is False


# ---------------- zlyhanie uloženia stavu na GitHub ----------------
class Pusher:
    def __init__(self, fail_from: int):
        self.n, self.fail_from = 0, fail_from

    def __call__(self):
        self.n += 1
        if self.n >= self.fail_from:
            raise RuntimeError("git push zlyhal 3×: remote: Permission denied")


def test_state_save_fails_before_start_nothing_is_sent(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    from agent.__main__ import exit_code
    agent, state = make_agent(root, cfg, products, sess, clock=clock, pusher=Pusher(fail_from=1))
    res = agent.run()
    assert fake.calls == []                      # žiadne volanie platforiem
    assert res["fatal"] and "nepodarilo uložiť" in res["fatal"]
    assert exit_code(res) == 1
    assert any("stav sa nedá uložiť" in n["title"] for n in res["notifications"])


def test_state_save_fails_midway_stops_all_further_steps(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    from agent.__main__ import exit_code
    # 1 = kontrola pred štartom, 2 = zápis publikačného dňa, 3 = zápis pokusu FB,
    # 4 = zápis video_id po upload_phase=start → zlyhá
    agent, state = make_agent(root, cfg, products, sess, clock=clock, pusher=Pusher(fail_from=4))
    res = agent.run()
    posts = [c for c in fake.calls if c[0] == "POST"]
    assert len(posts) == 1 and posts[0][1].endswith("/video_reels")   # iba upload_phase=start
    assert not any("rupload" in c[1] for c in fake.calls)              # žiadne nahrávanie
    assert not any("/222/" in c[1] for c in fake.calls)                # Instagram sa vôbec nezačal
    assert not any("youtube" in c[1] or "metricool" in c[1] for c in fake.calls)
    assert exit_code(res) == 1 and res["fatal"]
    # lokálne je video_id uložené → po oprave ďalší beh pokračuje bez duplicity
    assert state.rec("K2_FOX_SK", "facebook")["remote_id"]
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    agent2.run()
    assert len(fake.fb_videos) == 1 and state2.rec("K2_FOX_SK", "facebook")["status"] == "verified"


def test_state_save_fails_during_one_off(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc)
    agent, _ = make_agent(root, fbig_only(cfg), products, sess, clock=clock, pusher=Pusher(fail_from=1))
    res = agent.run_once()
    assert fake.calls == [] and res["fatal"]


# ---------------- výsledok workflowu ----------------
def test_exit_codes(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    from agent.__main__ import exit_code
    ok, _ = make_agent(root, cfg, products, sess, clock=clock)
    assert exit_code(ok.run()) == 0                                     # úspech → 0
    clock.t = datetime(2026, 11, 30, 21, 0, tzinfo=timezone.utc)
    early, _ = make_agent(root, fbig_only(cfg), products, sess, clock=clock, state_name="s2.json")
    assert exit_code(early.run_once()) == 0                             # termín ešte nenastal → 0


def test_publish_failure_gives_nonzero_exit(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    from agent.__main__ import exit_code
    for ch in ("youtube", "tiktok", "instagram"):
        cfg["channels"][ch]["enabled"] = False
    fake.fail["POST https://graph.facebook.com/v27.0/111/video_reels"] = [Resp(500, {"error": {"code": 2}})] * 9
    agent, _ = make_agent(root, cfg, products, sess, clock=clock)
    res = agent.run()
    assert exit_code(res) == 1 and any("facebook" in e for e in res["errors"])


def test_missing_connection_in_live_gives_nonzero_exit(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    from agent.__main__ import exit_code
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    agent, _ = make_agent(root, cfg, products, sess, clock=clock, env={"UNRELATED": "1"})
    assert exit_code(agent.run()) == 1


def test_workflows_do_not_hide_save_failures():
    script = open(os.path.join(ROOT, "tools", "save_state.sh"), encoding="utf-8").read()
    assert "|| true" not in script and "exit 1" in script
    for name in ("publish.yml", "once.yml", "manual.yml"):
        txt = open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8").read()
        assert "|| true" not in txt, name
        assert "exit 1" in txt or "tools/save_state.sh" in txt, name
        wf = yaml.safe_load(txt)
        steps = wf["jobs"][next(iter(wf["jobs"]))]["steps"]
        assert not any(st.get("continue-on-error") for st in steps), name


def test_live_publishing_stays_off_in_repo():
    for name in os.listdir(os.path.join(ROOT, ".github", "workflows")):
        txt = open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8").read()
        assert "LIVE_PUBLISHING: true" not in txt and "LIVE_PUBLISHING: \"true\"" not in txt


# =============== 1) stránkovanie pri hľadaní existujúcich videí ===============
def fb_only(cfg):
    for ch in ("instagram", "youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    return cfg


def test_fb_existing_reel_found_on_third_page(env_setup):
    """Stav sa stratil, naše video je na Facebooku až na 3. stránke → nezverejní sa znova."""
    root, cfg, products, fake, sess, clock = env_setup
    agent, _ = make_agent(root, fb_only(cfg), products, sess, clock=clock)
    agent.run()
    assert len(fake.fb_videos) == 1
    os.remove(root / "state" / "state.json")
    fake.page_size = 2
    newer = [{"id": f"f{i}", "description": f"iný príspevok {i}"} for i in range(5)]
    ours_v = [{"id": k, "description": v["description"]} for k, v in fake.fb_videos.items()]
    fake.fb_filler = []
    fake.fb_videos_backup = dict(fake.fb_videos)
    # poradie od najnovšieho: 5 cudzích, potom naše (3. stránka pri 2 položkách na stránku)
    orig = fake._page
    fake._page = lambda items, kw: orig(newer + ours_v if items and items[0].get("description") else items, kw)
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    agent2.run()
    assert len(fake.fb_videos) == 1                                    # žiadne nové video
    r = state2.rec("K2_FOX_SK", "facebook")
    assert r["status"] == "verified" and "nájdené už zverejnené" in json.dumps(r["history"], ensure_ascii=False)
    pages = [c for c in fake.calls if c[0] == "GET" and c[1].endswith("/111/video_reels")]
    assert len(pages) >= 3


def test_ig_existing_reel_found_on_third_page(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    exact = products["K2_FOX_SK"]["caption"]
    add_media(fake, exact, -120)                     # naše staršie video
    for i in range(5):
        add_media(fake, f"iný príspevok {i}", -60 + i)   # novšie cudzie
    fake.page_size = 2
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    agent.run()
    assert not any(c[0] == "POST" and c[1].endswith("/222/media") for c in fake.calls)
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "verified"


def test_search_page_limit_reached_blocks_publish(env_setup):
    """Ak sa nedajú prehľadať všetky stránky, agent nezverejní (nevie vylúčiť duplicitu)."""
    root, cfg, products, fake, sess, clock = env_setup
    for i in range(10):
        add_media(fake, f"iný príspevok {i}", -60 + i)
    fake.page_size = 2
    cfg["channels"]["instagram"]["search_max_pages"] = 2
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    res = agent.run()
    assert not any(c[0] == "POST" and c[1].endswith("/222/media") for c in fake.calls)
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "needs_action"
    assert res["ok"] is False


def test_ig_match_stops_paging_at_container_time(env_setup):
    """Pri priraďovaní sa stránkuje len po čas vytvorenia kontajnera (staršie príspevky sa nesťahujú)."""
    root, cfg, products, fake, sess, clock = env_setup
    for i in range(40):
        add_media(fake, f"starý príspevok {i}", -10000 + i)
    fake.page_size = 2
    lose_media_publish_response(sess, fake)
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    agent.run()
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "verified"


# =============== 2) bezpečné čakanie pri neistej odpovedi ===============
def test_ig_uncertain_publish_waits_and_never_republishes(env_setup):
    """media_publish prebehol, odpoveď sa stratila a Instagram ho ukáže až o 8 min → žiadne opakovanie."""
    root, cfg, products, fake, sess, clock = env_setup
    fake.ig_lag = timedelta(minutes=8)
    lose_media_publish_response(sess, fake)
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    res = agent.run()
    assert len(fake.publish_times) == 1                       # media_publish iba raz
    assert len(fake.ig_media) == 1
    r = state.rec("K2_FOX_SK", "instagram")
    assert r["status"] == "verified"
    assert "nič neopakujem" in json.dumps(r["history"], ensure_ascii=False)
    assert res["ok"] is True


def test_ig_uncertain_publish_not_executed_retries_only_after_safe_wait(env_setup):
    """Požiadavka na server nedorazila → nový pokus až po bezpečnej dobe 15 min, výsledok jedno video."""
    root, cfg, products, fake, sess, clock = env_setup
    cfg["publishing"]["verify_poll_minutes"] = 25
    orig = fake.request

    def drop_first(method, url, **kw):
        if url.endswith("/222/media_publish") and not getattr(fake, "_dropped", False):
            fake._dropped = True
            fake.publish_times.append(clock.now())
            raise requests.ConnectionError("spojenie prerušené pred serverom")
        return orig(method, url, **kw)
    sess.request = lambda m, u, **kw: drop_first(m, u, **kw)
    agent, state = make_agent(root, ig_only(cfg), products, sess, clock=clock)
    agent.run()
    assert len(fake.publish_times) == 2
    assert fake.publish_times[1] - fake.publish_times[0] >= timedelta(minutes=15)
    assert len(fake.ig_media) == 1
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "verified"


def test_fb_uncertain_finish_is_not_repeated_while_waiting(env_setup):
    """FB finish prebehol, odpoveď sa stratila, Meta ukáže výsledok až po 20 min.
    Ďalší beh o 5 min nesmie finish zopakovať; po potvrdení sa video len overí."""
    root, cfg, products, fake, sess, clock = env_setup
    fake.fb_lag = timedelta(minutes=20)
    orig = fake.request

    def lose_finish(method, url, **kw):
        d = kw.get("data") if isinstance(kw.get("data"), dict) else {}
        if d.get("upload_phase") == "finish" and not getattr(fake, "_lostf", False):
            fake._lostf = True
            orig(method, url, **kw)
            raise requests.ConnectionError("odpoveď sa stratila")
        return orig(method, url, **kw)
    sess.request = lambda m, u, **kw: lose_finish(m, u, **kw)
    cfg["publishing"]["verify_poll_minutes"] = 2
    agent, state = make_agent(root, fb_only(cfg), products, sess, clock=clock)
    res1 = agent.run()
    assert res1["ok"] is False                                  # v tomto behu neoverené → chyba
    clock.sleep(5 * 60)
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    agent2.run()                                                # o 5 min: stále čaká, nič neopakuje
    assert len(fake.finish_times) == 1
    clock.sleep(30 * 60)
    agent3, state3 = make_agent(root, cfg, products, sess, clock=clock)
    res3 = agent3.run()
    assert len(fake.finish_times) == 1 and len(fake.fb_videos) == 1
    assert state3.rec("K2_FOX_SK", "facebook")["status"] == "verified" and res3["ok"] is True


# =============== 3) záloha stavu ako artefakt pri zlyhaní pushu ===============
def test_push_failure_writes_marker_for_backup_artifact(tmp_path):
    from agent.state import StateSaveError
    st = State(str(tmp_path / "state" / "state.json"), git_checkpoint=True,
               pusher=lambda: (_ for _ in ()).throw(RuntimeError("remote: Permission denied")))
    with pytest.raises(StateSaveError):
        st.update("K2_FOX_SK", "facebook", status="uploading", remote_id="123")
    marker = tmp_path / "state" / ".push_failed"
    assert marker.exists() and "Permission denied" in marker.read_text(encoding="utf-8")
    saved = json.loads((tmp_path / "state" / "state.json").read_text(encoding="utf-8"))
    assert saved["videos"]["K2_FOX_SK"]["channels"]["facebook"]["remote_id"] == "123"   # obsah zálohy


def test_workflows_upload_state_backup_when_push_fails():
    for name in ("publish.yml", "once.yml", "manual.yml"):
        txt = open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8").read()
        wf = yaml.safe_load(txt)
        steps = wf["jobs"][next(iter(wf["jobs"]))]["steps"]
        names = [st.get("name") for st in steps]
        save = steps[names.index("Uložiť stav")]
        backup = steps[names.index("Záloha stavu (push zlyhal)")]
        assert names.index("Záloha stavu (push zlyhal)") > names.index("Uložiť stav")
        assert "tools/save_state.sh" in save["run"] and "always()" in save.get("if", "")
        assert "GITHUB_TOKEN" in save.get("env", {})                       # potrebné na blokujúce issue
        assert wf["permissions"].get("issues") == "write"
        assert "hashFiles('state/.push_failed')" in backup["if"] and "always()" in backup["if"]
        assert backup["uses"].startswith("actions/upload-artifact@")
        w = backup["with"]
        assert "state/state.json" in w["path"] and w["include-hidden-files"] is True
        assert int(w["retention-days"]) >= 30


def test_state_abort_opens_blocking_issue(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    agent, _ = make_agent(root, cfg, products, sess, clock=clock, pusher=Pusher(fail_from=3))
    res = agent.run()
    blk = [n for n in res["notifications"] if n.get("label") == "kappy-blokovane"]
    assert blk and "artefakt" in blk[0]["body"]


def test_open_blocker_prevents_live_runs(env_setup):
    """Kým je otvorené issue o neuloženom stave, ostrý beh ani termín nič neodošle."""
    root, cfg, products, fake, sess, clock = env_setup
    from agent.__main__ import exit_code
    agent, _ = make_agent(root, cfg, products, sess, clock=clock, blockers=["https://github.com/x/issues/1"])
    res = agent.run()
    assert fake.calls == [] and exit_code(res) == 1 and "zablokovaný" in res["fatal"]
    clock.t = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc)
    agent2, _ = make_agent(root, fbig_only(cfg), products, sess, clock=clock, blockers=["https://github.com/x/issues/1"])
    assert exit_code(agent2.run_once()) == 1 and fake.calls == []


# =============== 4) opakovaný jednorazový beh overí published/scheduled ===============
def first_run_without_final_verification(root, cfg, products, sess, clock):
    agent, state = make_agent(root, fbig_only(cfg), products, sess, clock=clock)
    agent.verify_until = lambda deadline: None          # simulovaný pád pred záverečným overením
    agent.run_once()
    return state


def test_one_off_rerun_after_target_verifies_without_republishing(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc)
    st = first_run_without_final_verification(root, cfg, products, sess, clock)
    assert st.rec("K2_FOX_SK", "facebook")["status"] == "scheduled"
    assert st.rec("K2_FOX_SK", "instagram")["status"] == "published"
    clock.t = TARGET + timedelta(minutes=15)
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    res = agent2.run_once()
    assert state2.rec("K2_FOX_SK", "facebook")["status"] == "verified"
    assert state2.rec("K2_FOX_SK", "instagram")["status"] == "verified"
    assert len(fake.fb_videos) == 1 and len(fake.publish_times) == 1
    assert res["ok"] is True


def test_one_off_rerun_after_late_window_still_verifies_no_missed_alert(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc)
    first_run_without_final_verification(root, cfg, products, sess, clock)
    clock.t = TARGET + timedelta(minutes=90)            # mimo okna max_delay_min
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    res = agent2.run_once()
    assert not any("zmeškaný" in n["title"] for n in res["notifications"])
    assert state2.rec("K2_FOX_SK", "facebook")["status"] == "verified" and res["ok"] is True


def test_one_off_rerun_before_target_keeps_schedule_without_duplicates(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)   # 2,5 h pred termínom
    first_run_without_final_verification(root, cfg, products, sess, clock)
    clock.t = datetime(2026, 12, 1, 15, 10, tzinfo=timezone.utc)
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    res = agent2.run_once()
    starts = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/111/video_reels")]
    containers = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/222/media")]
    assert len(fake.fb_videos) == 1 and len(containers) == 1 and len(fake.publish_times) == 1
    assert len(starts) == 2                                       # start + finish z prvého behu, nič nové
    assert TARGET <= fake.publish_times[0] < TARGET + timedelta(minutes=1)
    assert state2.rec("K2_FOX_SK", "facebook")["status"] == "verified" and res["ok"] is True


def test_one_off_rerun_published_but_unconfirmed_fails(env_setup):
    root, cfg, products, fake, sess, clock = env_setup
    clock.t = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc)
    first_run_without_final_verification(root, cfg, products, sess, clock)
    fake.fb_stuck = True                                          # Meta zverejnenie nepotvrdzuje
    clock.t = TARGET + timedelta(minutes=15)
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    res = agent2.run_once()
    assert res["ok"] is False and any("facebook" in e for e in res["errors"])
    assert len(fake.fb_videos) == 1 and len(fake.finish_times) == 1   # nič sa neopakovalo


# =============== zlyhanie záverečného kroku „Uložiť stav" (tools/save_state.sh) ===============
import http.server  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402


class FakeGitHub:
    """Lokálny falošný GitHub Issues API – zaznamená založené issues."""

    def __init__(self):
        self.created: list[dict] = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                body = json.dumps([{"title": i["title"], "html_url": i["html_url"]} for i in outer.created]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):  # noqa: N802
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                data["html_url"] = f"https://github.com/kafi/kappy/issues/{len(outer.created) + 1}"
                data["auth"] = self.headers.get("Authorization")
                outer.created.append(data)
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def close(self):
        self.srv.shutdown()


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def make_repo(tmp_path, push_rejected=False, no_remote=False):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    if push_rejected:  # server odmietne každý push (ako chránená vetva / chýbajúce práva)
        hook = remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'remote: Permission denied' >&2\nexit 1\n")
        hook.chmod(0o755)
    git(tmp_path, "init", "-q", "-b", "main", str(work))
    git(work, "config", "user.email", "t@t")
    git(work, "config", "user.name", "t")
    (work / "state").mkdir()
    (work / "state" / "state.json").write_text('{"version": 1, "videos": {}}')
    git(work, "add", ".")
    git(work, "commit", "-qm", "init")
    if not no_remote:
        git(work, "remote", "add", "origin", str(remote))
        # prvý push bez hooku, potom hook zapneme
        hook = remote / "hooks" / "pre-receive"
        if push_rejected:
            hook.rename(remote / "hooks" / "pre-receive.off")
        git(work, "push", "-q", "-u", "origin", "main")
        if push_rejected:
            (remote / "hooks" / "pre-receive.off").rename(hook)
    else:
        git(work, "remote", "add", "origin", str(tmp_path / "neexistuje.git"))
        git(work, "config", "branch.main.remote", "origin")
        git(work, "config", "branch.main.merge", "refs/heads/main")
    (work / "state" / "state.json").write_text('{"version": 1, "videos": {"K2_FOX_SK": {}}}')
    return work


def run_save(work, api):
    env = {**os.environ, "PYTHONPATH": ROOT, "GITHUB_API_URL": api, "GITHUB_REPOSITORY": "kafi/kappy",
           "GITHUB_TOKEN": "test-token", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
    return subprocess.run(["bash", os.path.join(ROOT, "tools", "save_state.sh"), "agent: stav po behu"],
                          cwd=work, env=env, capture_output=True, text=True)


@pytest.mark.parametrize("case", ["push_rejected", "pull_failed"])
def test_final_save_failure_creates_backup_marker_and_blocking_issue(tmp_path, case):
    gh = FakeGitHub()
    try:
        work = make_repo(tmp_path, push_rejected=case == "push_rejected", no_remote=case == "pull_failed")
        r = run_save(work, gh.url)
        assert r.returncode == 1, r.stdout + r.stderr                     # krok skončí chybou
        marker = work / "state" / ".push_failed"
        assert marker.exists()                                           # → workflow nahrá zálohu (artefakt)
        assert ("git push zlyhal" if case == "push_rejected" else "git pull --rebase zlyhal") in marker.read_text()
        assert len(gh.created) == 1                                      # blokujúce issue založené
        issue = gh.created[0]
        assert issue["labels"] == ["kappy-blokovane"]
        assert issue["title"] == "[Kappy agent] Agent zastavený – stav sa nedá uložiť"   # rovnaké ako v agentovi
        assert "artefakt" in issue["body"] and issue["auth"] == "Bearer test-token"
        assert "::error" in r.stdout
    finally:
        gh.close()


def test_final_save_success_no_marker_no_issue(tmp_path):
    gh = FakeGitHub()
    try:
        work = make_repo(tmp_path)
        r = run_save(work, gh.url)
        assert r.returncode == 0, r.stdout + r.stderr
        assert not (work / "state" / ".push_failed").exists() and gh.created == []
    finally:
        gh.close()


def test_blocking_issue_from_workflow_blocks_next_live_run(tmp_path, env_setup):
    """Issue založené záverečným krokom sa nájde pri ďalšom behu a ostrý beh nič neodošle."""
    from agent.notify import open_blockers
    gh = FakeGitHub()
    try:
        work = make_repo(tmp_path / "g", push_rejected=True) if (tmp_path / "g").mkdir() is None else None
        run_save(work, gh.url)
        env = {"GITHUB_API_URL": gh.url, "GITHUB_REPOSITORY": "kafi/kappy", "GITHUB_TOKEN": "t"}
        root, cfg, products, fake, sess, clock = env_setup
        blockers = open_blockers(env)
        assert blockers
        agent, _ = make_agent(root, cfg, products, sess, clock=clock, blockers=blockers)
        res = agent.run()
        assert fake.calls == [] and res["fatal"] and "zablokovaný" in res["fatal"]
    finally:
        gh.close()


def test_agent_checkpoint_and_workflow_use_same_blocking_issue():
    from agent import notify
    from agent.runner import BLOCK_LABEL, BLOCK_TITLE
    assert BLOCK_LABEL == notify.BLOCK_LABEL == "kappy-blokovane" and BLOCK_TITLE == notify.BLOCK_TITLE


# =============== Facebook: neznámy/chýbajúci publish_status po neistej odpovedi ===============
@pytest.mark.parametrize("mode", ["missing", "unknown"])
@pytest.mark.parametrize("executed", [True, False])
def test_fb_unknown_publish_status_never_repeats_finish(env_setup, mode, executed):
    """Po neistej odpovedi finish Meta nevráti published/scheduled/draft (chýba alebo neznáma hodnota).
    To nie je potvrdenie, že video nevzniklo → finish sa NIKDY nezopakuje, agent len overuje a nakoniec
    požiada o zásah človeka."""
    root, cfg, products, fake, sess, clock = env_setup
    cfg["publishing"]["verify_poll_minutes"] = 2
    orig = fake.request

    def lose_finish(method, url, **kw):
        d = kw.get("data") if isinstance(kw.get("data"), dict) else {}
        if d.get("upload_phase") == "finish" and not getattr(fake, "_lostf", False):
            fake._lostf = True
            if executed:
                orig(method, url, **kw)
            else:
                fake.finish_times.append(clock.now())
            fake.fb_status_mode = mode
            raise requests.ConnectionError("odpoveď sa stratila")
        return orig(method, url, **kw)
    sess.request = lambda m, u, **kw: lose_finish(m, u, **kw)
    results = []
    for minutes in (0, 20, 40, 60, 90):                         # behy aj dlho po bezpečnej dobe 15 min
        clock.t = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)
        agent, state = make_agent(root, fb_only(cfg), products, sess, clock=clock)
        results.append(agent.run())
    assert len(fake.finish_times) == 1                          # finish iba raz
    # start (+ finish, ak dorazil na server) – žiadne ďalšie volanie video_reels
    assert len([c for c in fake.calls if c[0] == "POST" and c[1].endswith("/111/video_reels")]) == (2 if executed else 1)
    r = state.rec("K2_FOX_SK", "facebook")
    assert r["status"] == "needs_action" and r["status"] != "verified"
    assert all(res["ok"] is False for res in results)
    assert "neopakujem" in json.dumps(r["history"], ensure_ascii=False)
    assert sum(1 for res in results for n in res["notifications"] if "treba tvoj zásah" in n["title"]) == 1


def test_fb_explicit_draft_after_safe_wait_allows_single_retry(env_setup):
    """Iba explicitný stav draft po bezpečnej dobe potvrdzuje, že finish sa nevykonal → jeden nový pokus."""
    root, cfg, products, fake, sess, clock = env_setup
    cfg["publishing"]["verify_poll_minutes"] = 2
    orig = fake.request

    def drop_finish(method, url, **kw):
        d = kw.get("data") if isinstance(kw.get("data"), dict) else {}
        if d.get("upload_phase") == "finish" and not getattr(fake, "_dropped", False):
            fake._dropped = True
            fake.finish_times.append(clock.now())
            raise requests.ConnectionError("požiadavka nedorazila")
        return orig(method, url, **kw)
    sess.request = lambda m, u, **kw: drop_finish(m, u, **kw)
    agent, _ = make_agent(root, fb_only(cfg), products, sess, clock=clock)
    agent.run()
    clock.sleep(20 * 60)
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    res = agent2.run()
    assert len(fake.finish_times) == 2 and fake.finish_times[1] - fake.finish_times[0] >= timedelta(minutes=15)
    assert len([v for v in fake.fb_videos.values() if v["state"] == "published"]) == 1
    assert state2.rec("K2_FOX_SK", "facebook")["status"] == "verified" and res["ok"] is True


# =============== manual.yml: reset / mark-done ukladajú stav cez tools/save_state.sh ===============
def test_manual_workflow_saves_via_shared_script_for_reset_and_mark_done():
    wf = yaml.safe_load(open(os.path.join(ROOT, ".github", "workflows", "manual.yml"), encoding="utf-8"))
    assert wf["permissions"] == {"contents": "write", "issues": "write"}
    steps = wf["jobs"]["act"]["steps"]
    names = [st.get("name") for st in steps]
    save = steps[names.index("Uložiť stav")]
    assert "tools/save_state.sh" in save["run"] and "git push" not in save["run"]
    assert "always()" in save["if"] and "'reset'" in save["if"] and "'mark-done'" in save["if"]
    assert "'status'" not in save["if"]                       # status nič nemení, neukladá
    assert save["env"]["GITHUB_TOKEN"] == "${{ secrets.GITHUB_TOKEN }}"
    action = steps[names.index("Akcia")]
    assert "git push" not in action["run"] and "git commit" not in action["run"]   # žiadna vlastná logika pushu
    assert names.index("Záloha stavu (push zlyhal)") > names.index("Uložiť stav")


@pytest.mark.parametrize("action", ["reset", "mark-done"])
def test_manual_action_push_failure_blocks_and_backs_up(tmp_path, action):
    """Celá cesta ručnej akcie: agent zmení stav → záverečné uloženie zlyhá (odmietnutý push)
    → značka pre záložný artefakt + blokujúce issue + chyba kroku."""
    gh = FakeGitHub()
    try:
        work = make_repo(tmp_path, push_rejected=True)
        for f in ("config.yaml", "products.yaml"):
            shutil.copy(os.path.join(ROOT, f), work / f)
        env = {**os.environ, "PYTHONPATH": ROOT, "LIVE_PUBLISHING": "true"}
        args = ["reset", "K2_FOX_SK", "facebook"] if action == "reset" else \
            ["mark-done", "K2_FOX_SK", "facebook", "https://www.facebook.com/reel/1"]
        r1 = subprocess.run([sys.executable, "-m", "agent", *args, "--live", "--root", str(work)],
                            cwd=work, env=env, capture_output=True, text=True)
        assert r1.returncode == 0, r1.stdout + r1.stderr
        saved = json.loads((work / "state" / "state.json").read_text(encoding="utf-8"))
        assert saved["videos"]["K2_FOX_SK"]["channels"]["facebook"]["status"] in ("pending", "verified")
        r2 = run_save(work, gh.url)
        assert r2.returncode == 1
        assert "git push zlyhal" in (work / "state" / ".push_failed").read_text()
        assert len(gh.created) == 1 and gh.created[0]["labels"] == ["kappy-blokovane"]
        assert gh.created[0]["title"] == "[Kappy agent] Agent zastavený – stav sa nedá uložiť"
    finally:
        gh.close()


def test_manual_action_success_saves_without_issue(tmp_path):
    gh = FakeGitHub()
    try:
        work = make_repo(tmp_path)
        for f in ("config.yaml", "products.yaml"):
            shutil.copy(os.path.join(ROOT, f), work / f)
        env = {**os.environ, "PYTHONPATH": ROOT, "LIVE_PUBLISHING": "true"}
        subprocess.run([sys.executable, "-m", "agent", "reset", "K2_FOX_SK", "instagram", "--live", "--root",
                        str(work)], cwd=work, env=env, check=True, capture_output=True)
        r = run_save(work, gh.url)
        assert r.returncode == 0 and gh.created == [] and not (work / "state" / ".push_failed").exists()
        log = git(work, "log", "-1", "--format=%s").stdout.strip()
        assert log == "agent: stav po behu"
    finally:
        gh.close()


def test_partial_state_entry_is_tolerated(tmp_path):
    p = tmp_path / "state" / "state.json"
    p.parent.mkdir()
    p.write_text('{"version": 1, "videos": {"K2_FOX_SK": {}}}')
    st = State(str(p))
    st.update("K2_FOX_SK", "facebook", status="verified", url="https://www.facebook.com/reel/1")
    assert st.rec("K2_FOX_SK", "facebook")["status"] == "verified"


# =============== publikačný plán: 1 video za deň, poradie, Kappy.sk ===============
def full_catalog(root):
    return yaml.safe_load(open(os.path.join(ROOT, "products.yaml"), encoding="utf-8"))


def all_inbox(root, monkeypatch, stems):
    from agent import source as src
    path = str(root / "inbox" / "K2_FOX_SK.mp4")
    monkeypatch.setattr(src.LocalSource, "list", lambda self: [
        src.SourceFile(s, s + ".mp4", os.path.getsize(path), path, None) for s in stems])


def test_catalog_links_captions_and_order():
    p = full_catalog(None)
    assert len(p) == 14
    for stem, v in p.items():
        if v["approved"]:
            assert v["url"].startswith("https://www.kappy.sk/"), stem
            assert "autickovo" not in v["url"] and "autíčkovo" not in v["caption"].lower()
            assert v["caption"].strip().endswith("nájdeš na Kappy.sk."), stem
        else:
            assert v["url"] is None, stem                  # neschválené nemajú aktívny odkaz
    order = [s for s, _ in sorted(p.items(), key=lambda kv: kv[1]["priority"])]
    assert order[:3] == ["K2_FOX_SK", "K2_DFA_SK", "K2_ALASKA_SK"]
    assert {s for s, v in p.items() if not v["approved"]} == {"K2_SIL_SK", "K2_TIPSO_SK"}
    assert {s for s, v in p.items() if v.get("paused")} == {"K2_SIL_SK", "K2_TIPSO_SK"}


def test_no_second_video_on_one_off_day(env_setup, monkeypatch):
    """Utorok 1. 12.: FOX má jednorazový termín → pravidelný beh v ten deň nezačne ďalšie video."""
    root, cfg, products, fake, sess, clock = env_setup
    products = {k: v for k, v in full_catalog(root).items()}
    all_inbox(root, monkeypatch, list(products))
    cfg["one_off"] = cfg["one_off_repo"]
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    clock.t = datetime(2026, 12, 1, 17, 40, tzinfo=timezone.utc)      # utorok 18:40 Bratislava
    agent, state = make_agent(root, cfg, products, sess, clock=clock)
    agent.run()
    assert creates(fake) == []


def test_thursday_run_publishes_next_by_priority_and_only_one(env_setup, monkeypatch):
    """FOX už vyšiel → vo štvrtok ide DFA-39 a v ten deň už nič ďalšie."""
    root, cfg, products, fake, sess, clock = env_setup
    products = full_catalog(root)
    all_inbox(root, monkeypatch, list(products))
    cfg["one_off"] = cfg["one_off_repo"]
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    st = State(str(root / "state" / "state.json"))
    for ch in ("facebook", "instagram"):
        st.update("K2_FOX_SK", ch, status="verified", url="https://x/fox")
    clock.t = datetime(2026, 12, 3, 17, 40, tzinfo=timezone.utc)      # štvrtok 3. 12.
    agent, state = make_agent(root, cfg, products, sess, clock=clock)
    agent.run()
    assert state.rec("K2_DFA_SK", "facebook")["status"] == "verified"
    assert len(fake.fb_videos) == 1 and len(fake.ig_media) == 1
    assert list(fake.fb_videos.values())[0]["description"] == products["K2_DFA_SK"]["caption"]
    agent2, _ = make_agent(root, cfg, products, sess, clock=clock)
    agent2.run()                                                       # druhý beh v ten istý deň
    assert len(fake.fb_videos) == 1


def test_missed_fox_is_not_skipped_goes_first_next_regular_day(env_setup, monkeypatch):
    """Termín FOX 1. 12. sa nestihol → vo štvrtok 3. 12. ide FOX (nie DFA), DFA v utorok 8. 12."""
    root, cfg, products, fake, sess, clock = env_setup
    products = full_catalog(root)
    all_inbox(root, monkeypatch, list(products))
    cfg["one_off"] = cfg["one_off_repo"]
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    clock.t = datetime(2026, 12, 3, 15, 50, tzinfo=timezone.utc)      # beh termínového workflowu
    once, _ = make_agent(root, cfg, products, sess, clock=clock)
    r0 = once.run_once()
    assert creates(fake) == [] and r0["ok"] is True
    clock.t = datetime(2026, 12, 3, 17, 40, tzinfo=timezone.utc)      # pravidelný beh štvrtok
    agent, state = make_agent(root, cfg, products, sess, clock=clock)
    agent.run()
    assert state.rec("K2_FOX_SK", "facebook")["status"] == "verified"
    assert state.rec("K2_FOX_SK", "instagram")["status"] == "verified"
    assert "K2_DFA_SK" not in state.data["videos"]
    clock.t = datetime(2026, 12, 8, 17, 40, tzinfo=timezone.utc)      # utorok
    agent2, state2 = make_agent(root, cfg, products, sess, clock=clock)
    agent2.run()
    assert state2.rec("K2_DFA_SK", "facebook")["status"] == "verified"
    assert len([v for v in fake.fb_videos.values() if v["description"].startswith("Zahmlené")]) == 1


def test_rescheduled_fox_uses_new_time_without_workflow_change(env_setup, monkeypatch):
    """Nový termín (napr. štvrtok 3. 12. 18:30) stačí zmeniť v config.yaml – univerzálny workflow ho vybaví."""
    root, cfg, products, fake, sess, clock = env_setup
    cfg["one_off"] = [{**cfg["one_off_repo"][0], "at": "2026-12-03 18:30"}]
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    clock.t = datetime(2026, 12, 3, 15, 50, tzinfo=timezone.utc)      # prvý cron (16:50 v zime)
    agent, state = make_agent(root, cfg, products, sess, clock=clock)
    agent.run_once()
    t = datetime(2026, 12, 3, 17, 30, tzinfo=timezone.utc)
    assert list(fake.fb_videos.values())[0]["at"] == t
    assert t <= fake.publish_times[0] < t + timedelta(minutes=1)
    clock.t = datetime(2026, 12, 3, 16, 50, tzinfo=timezone.utc)      # druhý cron v ten deň
    make_agent(root, cfg, products, sess, clock=clock)[0].run_once()
    assert len(fake.fb_videos) == 1 and len(fake.publish_times) == 1


def test_once_workflow_runs_before_1830_in_winter_and_summer():
    from zoneinfo import ZoneInfo
    wf = yaml.safe_load(open(os.path.join(ROOT, ".github", "workflows", "once.yml"), encoding="utf-8"))
    on = wf.get("on") or wf.get(True)
    crons = [c["cron"] for c in on["schedule"]]
    assert all(c.endswith("* * 2,4") for c in crons)                  # každý utorok a štvrtok, bez dátumu
    tz = ZoneInfo("Europe/Bratislava")
    for day in (datetime(2026, 12, 3), datetime(2027, 6, 3)):         # zima, leto
        starts = []
        for c in crons:
            minute, hour = int(c.split()[0]), int(c.split()[1])
            starts.append(day.replace(hour=hour, minute=minute, tzinfo=timezone.utc).astimezone(tz))
        early = min(starts)
        assert early.hour * 60 + early.minute <= 18 * 60, (day, early)          # aspoň 30 min pred 18:30
    assert wf["jobs"]["once"]["timeout-minutes"] >= 180


def test_paused_sil_skipped_silently_queue_continues(env_setup, monkeypatch):
    """SIL je pozastavené → ticho sa preskočí (bez upozornenia), na rad príde ďalšie schválené video."""
    root, cfg, products, fake, sess, clock = env_setup
    products = full_catalog(root)
    all_inbox(root, monkeypatch, ["K2_SIL_SK", "K2_TIPSO_SK", "K2_TEFRO_SK"])
    cfg["one_off"] = []
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    clock.t = datetime(2026, 12, 10, 17, 40, tzinfo=timezone.utc)
    agent, state = make_agent(root, cfg, products, sess, clock=clock)
    res = agent.run()
    assert state.rec("K2_TEFRO_SK", "facebook")["status"] == "verified"
    assert "K2_SIL_SK" not in state.data["videos"] and "K2_TIPSO_SK" not in state.data["videos"]
    assert res["notifications"] == [] and res["ok"] is True


def test_unfinished_video_blocks_new_one(env_setup, monkeypatch):
    """Ak predchádzajúce video nie je dokončené (napr. IG zlyhal), ďalší beh dokončí ho a nové nezačne."""
    root, cfg, products, fake, sess, clock = env_setup
    products = full_catalog(root)
    all_inbox(root, monkeypatch, ["K2_DFA_SK", "K2_ALASKA_SK"])
    cfg["one_off"] = []
    for ch in ("youtube", "tiktok"):
        cfg["channels"][ch]["enabled"] = False
    fake.fail["POST https://graph.facebook.com/v27.0/222/media"] = [Resp(503, {"error": {"code": 2}})] * 3
    clock.t = datetime(2026, 12, 3, 17, 40, tzinfo=timezone.utc)
    make_agent(root, cfg, products, sess, clock=clock)[0].run()
    clock.t = datetime(2026, 12, 8, 17, 40, tzinfo=timezone.utc)      # utorok
    agent, state = make_agent(root, cfg, products, sess, clock=clock)
    agent.run()
    assert state.rec("K2_DFA_SK", "instagram")["status"] == "verified"
    assert "K2_ALASKA_SK" not in state.data["videos"]
