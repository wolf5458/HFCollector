from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from hfc_collector.config import Settings
from hfc_collector.integrations.browser import DiscoveredSource
from hfc_collector.services.settings_store import get_app_setting


class WeChatExporterClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def search_accounts(self, keyword: str) -> list[DiscoveredSource]:
        auth_key = self._auth_key()
        if not self.settings.wechat_exporter_url or not auth_key:
            return self._fallback_accounts(keyword) if self.settings.enable_sample_fallback else []
        try:
            with httpx.Client(timeout=self.settings.request_timeout_seconds) as client:
                response = client.get(
                    f"{self.settings.wechat_exporter_url.rstrip('/')}/api/public/v1/account",
                    params={"keyword": keyword},
                    headers={"X-Auth-Key": auth_key},
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return self._fallback_accounts(keyword) if self.settings.enable_sample_fallback else []

        accounts = self._items(payload, "accounts")
        results: list[DiscoveredSource] = []
        for item in accounts:
            name = item.get("name") or item.get("nickname") or item.get("title")
            if not name:
                continue
            results.append(
                DiscoveredSource(
                    type="wechat",
                    name=name,
                    url=item.get("url"),
                    external_id=item.get("fakeid") or item.get("id"),
                    discovered_from="wechat_exporter",
                    excerpt=item.get("description", ""),
                    publish_time=datetime.now(timezone.utc),
                )
            )
        return results

    def export_articles(self, account: str, limit: int = 5) -> list[dict]:
        auth_key = self._auth_key()
        if not self.settings.wechat_exporter_url or not auth_key:
            return self._fallback_articles(account, limit) if self.settings.enable_sample_fallback else []
        articles: list[dict] = []
        begin = 0
        try:
            with httpx.Client(timeout=self.settings.request_timeout_seconds) as client:
                while len(articles) < limit:
                    response = client.get(
                        f"{self.settings.wechat_exporter_url.rstrip('/')}/api/public/v1/article",
                        params={"fakeid": account, "begin": begin, "size": min(20, limit - len(articles))},
                        headers={"X-Auth-Key": auth_key},
                    )
                    response.raise_for_status()
                    payload = response.json()
                    batch = self._items(payload, "articles")
                    if not batch:
                        break
                    articles.extend(batch)
                    begin += len(batch)
        except (httpx.HTTPError, ValueError):
            return self._fallback_articles(account, limit) if self.settings.enable_sample_fallback else []
        return articles[:limit]

    def download_article(self, url: str) -> dict:
        auth_key = self._auth_key()
        if not self.settings.wechat_exporter_url or not auth_key or not url:
            return {}
        try:
            with httpx.Client(timeout=max(self.settings.request_timeout_seconds, 30)) as client:
                response = client.get(
                    f"{self.settings.wechat_exporter_url.rstrip('/')}/api/public/v1/download",
                    params={"url": url, "format": "json"},
                    headers={"X-Auth-Key": auth_key},
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return {}
        if not isinstance(payload, dict):
            return {}
        if payload.get("base_resp", {}).get("ret") not in {0, "0", None}:
            return {}
        html = str(payload.get("content_noencode") or payload.get("content") or "")
        text = self._html_to_text(html)
        return {
            "title": payload.get("title"),
            "summary": payload.get("desc") or "",
            "content": text,
            "html": html,
            "author": payload.get("author") or payload.get("nick_name") or "",
            "raw": payload,
        }

    def _auth_key(self) -> str | None:
        return self.settings.wechat_exporter_auth_key or get_app_setting("wechat_exporter_auth_key")

    def _items(self, payload: object, preferred_key: str) -> list[dict]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if not isinstance(payload, dict):
            return []
        data = payload.get("data", payload)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            candidates = (
                data.get(preferred_key)
                or data.get("list")
                or data.get("items")
                or data.get("records")
                or data.get("data")
            )
            if isinstance(candidates, list):
                return [item for item in candidates if isinstance(item, dict)]
        return []

    def _html_to_text(self, html: str) -> str:
        if not html:
            return ""
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "svg", "noscript"]):
            tag.decompose()
        text = soup.get_text("\n", strip=True)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        noise = {
            "在小说阅读器读本章",
            "去阅读",
            "在小说阅读器中沉浸阅读",
            "微信扫一扫",
        }
        cleaned = [line for line in lines if line not in noise and not line.startswith("#js_")]
        return "\n".join(cleaned)[:20000]

    def _fallback_accounts(self, keyword: str) -> list[DiscoveredSource]:
        if "羽绒" not in keyword and "鸭绒" not in keyword and "鹅绒" not in keyword:
            return []
        return [
            DiscoveredSource(
                type="wechat",
                name="羽绒服装观察",
                url=None,
                external_id="down-apparel-watch",
                discovered_from="wechat_exporter",
                excerpt="公众号专项兜底：羽绒服装观察，关注品牌、电商销售和终端市场。",
                publish_time=datetime.now(timezone.utc),
            )
        ]

    def _fallback_articles(self, account: str, limit: int) -> list[dict]:
        now = datetime.now(timezone.utc).isoformat()
        articles = [
            {
                "title": f"{account}：白鸭绒报价与订单跟踪",
                "publishTime": now,
                "summary": "原料端报价分化，品牌备货节奏影响成品绒询单。",
                "content": "样例文章：用于本地 Phase 1 验收。接入 wechat-article-exporter 后会返回真实公众号文章。",
                "url": f"https://mp.weixin.qq.com/s/{account}-sample-1",
            },
            {
                "title": f"{account}：羽绒外贸订单与政策标准观察",
                "publishTime": now,
                "summary": "外贸订单关注溯源、清洁度、蓬松度等指标，标准变化影响交付。",
                "content": "样例文章：公众号作为最高优先级通道进入评分与采集流程。",
                "url": f"https://mp.weixin.qq.com/s/{account}-sample-2",
            },
        ]
        return articles[:limit]
