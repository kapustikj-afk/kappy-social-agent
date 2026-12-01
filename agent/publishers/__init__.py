from .facebook import FacebookPublisher
from .instagram import InstagramPublisher
from .tiktok import TikTokManualPublisher, TikTokMetricoolPublisher
from .youtube import YouTubePublisher

ORDER = ["facebook", "instagram", "youtube", "tiktok"]


def build(channel: str, ch_cfg: dict, **kw):
    if channel == "facebook":
        return FacebookPublisher(ch_cfg, **kw)
    if channel == "instagram":
        return InstagramPublisher(ch_cfg, **kw)
    if channel == "youtube":
        return YouTubePublisher(ch_cfg, **kw)
    if channel == "tiktok":
        return (TikTokMetricoolPublisher if ch_cfg.get("backend") == "metricool" else TikTokManualPublisher)(ch_cfg, **kw)
    raise ValueError(channel)
