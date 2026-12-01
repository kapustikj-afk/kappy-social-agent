"""HTTP vrstva: opakovanie pri výpadkoch, triedenie chýb, maskovanie tokenov."""
from __future__ import annotations

import json
import time

import requests

# Druhy chýb:
#   transient  – dočasný výpadok, skúsi sa pri ďalšom behu znova
#   rate_limit – prekročený limit, skúsi sa znova neskôr
#   auth       – vypršané/neplatné pripojenie účtu → treba zásah používateľa
#   invalid    – zlé dáta/video → treba zásah používateľa
NEEDS_HUMAN = {"auth", "invalid"}


class ApiError(Exception):
    def __init__(self, kind: str, message: str, status: int | None = None, network: str = ""):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.network = network

    @property
    def needs_human(self) -> bool:
        return self.kind in NEEDS_HUMAN

    def __str__(self) -> str:  # krátke, bez tokenov
        s = f"[{self.network}:{self.kind}"
        if self.status:
            s += f" {self.status}"
        return s + f"] {super().__str__()}"[:900]


def _meta_kind(status: int, err: dict) -> str:
    code = err.get("code")
    if code in (190, 102, 10, 200, 3) or err.get("type") == "OAuthException" and code not in (4, 17, 32, 613):
        return "auth"
    if code in (4, 17, 32, 613, 80001, 80002) or status == 429:
        return "rate_limit"
    if err.get("is_transient") or status >= 500 or code in (1, 2):
        return "transient"
    return "invalid"


def _google_kind(status: int, body: dict) -> str:
    err = body.get("error", {})
    if isinstance(err, str):  # OAuth token endpoint
        return "auth" if err in ("invalid_grant", "invalid_client", "unauthorized_client") else "invalid"
    reasons = {e.get("reason") for e in err.get("errors", [])}
    if status == 401:
        return "auth"
    if reasons & {"quotaExceeded", "rateLimitExceeded", "userRateLimitExceeded", "uploadLimitExceeded"}:
        return "rate_limit"
    if status == 403 and reasons & {"forbidden", "insufficientPermissions", "youtubeSignupRequired"}:
        return "auth"
    if status >= 500 or status == 429:
        return "transient"
    return "invalid"


def classify(resp: requests.Response, network: str) -> ApiError:
    try:
        body = resp.json()
    except ValueError:
        body = {"raw": resp.text[:300]}
    status = resp.status_code
    if network in ("facebook", "instagram"):
        err = body.get("error", {}) if isinstance(body, dict) else {}
        kind = _meta_kind(status, err)
        msg = err.get("error_user_msg") or err.get("message") or json.dumps(body)[:300]
    elif network in ("youtube", "google"):
        kind = _google_kind(status, body if isinstance(body, dict) else {})
        e = body.get("error") if isinstance(body, dict) else None
        msg = (e.get("message") if isinstance(e, dict) else body.get("error_description", e)) or str(body)[:300]
    else:
        if status in (401, 403):
            kind = "auth"
        elif status == 429:
            kind = "rate_limit"
        elif status >= 500:
            kind = "transient"
        else:
            kind = "invalid"
        msg = json.dumps(body, ensure_ascii=False)[:300]
    return ApiError(kind, str(msg), status, network)


class Http:
    """Tenký obal nad requests. Pri sieťovej chybe alebo 5xx skúsi požiadavku ešte 2×."""

    def __init__(self, session: requests.Session | None = None, sleep=time.sleep, retries: int = 3):
        self.s = session or requests.Session()
        self.sleep = sleep
        self.retries = retries

    def call(self, method: str, url: str, network: str, ok=(200, 201), retry_body_safe=True, **kw):
        last: Exception | None = None
        for attempt in range(self.retries if retry_body_safe else 1):
            try:
                r = self.s.request(method, url, timeout=kw.pop("timeout", 120), **kw)
            except requests.RequestException as e:  # výpadok siete
                last = ApiError("transient", f"sieťová chyba: {type(e).__name__}", None, network)
                self.sleep(2 ** attempt * 3)
                continue
            if r.status_code in ok:
                return r
            err = classify(r, network)
            if err.kind == "transient" and attempt + 1 < self.retries and retry_body_safe:
                last = err
                self.sleep(2 ** attempt * 3)
                continue
            raise err
        raise last  # type: ignore[misc]


def redact(d):
    """Skryje tokeny v náhľade požiadaviek."""
    secret_keys = {"access_token", "Authorization", "X-Mc-Auth", "refresh_token", "client_secret", "key"}
    if isinstance(d, dict):
        return {k: ("***" if k in secret_keys else redact(v)) for k, v in d.items()}
    if isinstance(d, list):
        return [redact(x) for x in d]
    return d
