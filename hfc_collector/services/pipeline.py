import json
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import feedparser
import httpx
from bs4 import BeautifulSoup
from dateutil.parser import parse as parse_datetime
from sqlalchemy import select
from sqlalchemy.orm import Session

from hfc_collector.config import Settings
from hfc_collector.integrations.wechat_exporter import WeChatExporterClient
from hfc_collector.models import Article, InformationSource


class PipelineManager:
    def __init__(self, settings: Settings, wechat: WeChatExporterClient):
        self.settings = settings
        self.wechat = wechat

    def collect(self, db: Session, source: InformationSource) -> list[Article]:
        if source.type == "wechat":
            items = self._collect_wechat(source)
        elif source.type == "rss":
            items = self._collect_rss(source)
        else:
            items = self._collect_website(source)

        articles: list[Article] = []
        for item in items:
            existing = self._existing_article(db, source, item)
            if existing:
                continue
            article = Article(
                industry_id=source.industry_id,
                source_id=source.id,
                title=item["title"][:500],
                publish_time=item.get("publish_time"),
                summary=item.get("summary", ""),
                content=item.get("content", ""),
                source_url=item.get("source_url"),
                raw_json=json.dumps(item.get("raw", item), ensure_ascii=False, default=str),
            )
            db.add(article)
            articles.append(article)
        source.last_collected_at = datetime.now(timezone.utc)
        return articles

    def _existing_article(
        self, db: Session, source: InformationSource, item: dict
    ) -> Article | None:
        source_url = item.get("source_url")
        if source_url:
            return db.scalar(
                select(Article).where(
                    Article.source_id == source.id,
                    Article.source_url == source_url,
                )
            )
        title = item.get("title")
        if title:
            return db.scalar(
                select(Article).where(
                    Article.source_id == source.id,
                    Article.title == str(title)[:500],
                )
            )
        return None

    def _collect_wechat(self, source: InformationSource) -> list[dict]:
        raw_articles = self.wechat.export_articles(source.external_id or source.name, limit=5)
        collected: list[dict] = []
        for item in raw_articles:
            publish_time = self._parse_time(
                item.get("publishTime")
                or item.get("publish_time")
                or item.get("update_time")
                or item.get("create_time")
            )
            source_url = item.get("url") or item.get("sourceUrl") or item.get("link")
            summary = item.get("summary") or item.get("digest") or ""
            content = item.get("content") or ""
            downloaded: dict = {}
            if source_url and self._should_download_wechat_body(publish_time, content, summary):
                downloaded = self.wechat.download_article(source_url)
            content = downloaded.get("content") or content or summary
            summary = summary or downloaded.get("summary") or content[:240]
            raw = dict(item)
            if downloaded:
                raw["downloaded"] = {
                    "title": downloaded.get("title"),
                    "summary": downloaded.get("summary"),
                    "author": downloaded.get("author"),
                    "content_chars": len(downloaded.get("content") or ""),
                }
            collected.append(
                {
                    "title": downloaded.get("title") or item.get("title") or "未命名公众号文章",
                    "publish_time": publish_time,
                    "summary": summary,
                    "content": content,
                    "source_url": source_url,
                    "raw": raw,
                }
            )
        return collected

    def _should_download_wechat_body(
        self,
        publish_time: datetime | None,
        content: str,
        summary: str,
    ) -> bool:
        if len((content or "").strip()) >= 500:
            return False
        if publish_time:
            value = publish_time if publish_time.tzinfo else publish_time.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - value <= timedelta(hours=48):
                return True
        return len((summary or "").strip()) < 500

    def _collect_rss(self, source: InformationSource) -> list[dict]:
        if not source.url:
            return self._sample_articles(source) if self.settings.enable_sample_fallback else []
        try:
            parsed = feedparser.parse(source.url)
        except Exception:
            return self._sample_articles(source) if self.settings.enable_sample_fallback else []
        items = []
        for entry in parsed.entries[:5]:
            published = entry.get("published") or entry.get("updated")
            items.append(
                {
                    "title": entry.get("title", "未命名 RSS 条目"),
                    "publish_time": self._parse_time(published),
                    "summary": BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True),
                    "content": BeautifulSoup(entry.get("content", [{}])[0].get("value", ""), "html.parser").get_text(
                        " ", strip=True
                    ),
                    "source_url": entry.get("link"),
                    "raw": dict(entry),
                }
            )
        return items or (self._sample_articles(source) if self.settings.enable_sample_fallback else [])

    def _collect_website(self, source: InformationSource) -> list[dict]:
        if not source.url or "example.com" in source.url:
            return self._sample_articles(source) if self.settings.enable_sample_fallback else []
        try:
            with httpx.Client(timeout=self.settings.request_timeout_seconds, follow_redirects=True) as client:
                response = client.get(source.url)
                response.raise_for_status()
        except httpx.HTTPError:
            return self._sample_articles(source) if self.settings.enable_sample_fallback else []
        soup = BeautifulSoup(response.text, "html.parser")
        title = (soup.title.string if soup.title else source.name).strip()
        description = ""
        meta = soup.find("meta", attrs={"name": "description"})
        if meta and meta.get("content"):
            description = str(meta["content"])
        text = soup.get_text(" ", strip=True)[:1200]
        return [
            {
                "title": title,
                "publish_time": datetime.now(timezone.utc),
                "summary": description or text[:240],
                "content": text,
                "source_url": source.url,
                "raw": {"fetched": True},
            }
        ]

    def _sample_articles(self, source: InformationSource) -> list[dict]:
        now = datetime.now(timezone.utc)
        return [
            {
                "title": f"{source.name}：羽绒行情与上下游动态样例",
                "publish_time": now,
                "summary": "本地样例采集结果，覆盖行情走势、价格、外贸、品牌和政策标准。",
                "content": "用于无外部服务时跑通 Pipeline。接入真实网站/RSS/公众号后会替换为真实内容。",
                "source_url": source.url,
                "raw": {"fallback": True},
            }
        ]

    def _parse_time(self, value: str | int | float | None) -> datetime | None:
        if not value:
            return None
        if isinstance(value, int | float):
            try:
                return datetime.fromtimestamp(float(value), tz=timezone.utc)
            except (ValueError, TypeError, OverflowError, OSError):
                return None
        value = str(value).strip()
        if value.isdigit():
            try:
                timestamp = int(value)
                if timestamp > 10_000_000_000:
                    timestamp = timestamp / 1000
                return datetime.fromtimestamp(timestamp, tz=timezone.utc)
            except (ValueError, TypeError, OverflowError, OSError):
                return None
        try:
            return parse_datetime(value)
        except (ValueError, TypeError, OverflowError):
            try:
                return parsedate_to_datetime(value)
            except (ValueError, TypeError, OverflowError):
                return None
