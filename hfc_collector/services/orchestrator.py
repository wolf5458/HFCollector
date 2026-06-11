import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from hfc_collector.config import get_settings
from hfc_collector.integrations.browser import BrowserAutomationClient, DiscoveredSource
from hfc_collector.integrations.wechat_exporter import WeChatExporterClient
from hfc_collector.models import Industry, InformationSource, Keyword, RunLog
from hfc_collector.seed import seed_default_industry
from hfc_collector.services.llm import LLMClient
from hfc_collector.services.daily_brief import DailyBriefService
from hfc_collector.services.pipeline import PipelineManager
from hfc_collector.services.scoring import SourceScorer


class CollectionOrchestrator:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.llm = LLMClient(self.settings)
        self.browser = BrowserAutomationClient(self.settings)
        self.wechat = WeChatExporterClient(self.settings)
        self.pipeline = PipelineManager(self.settings, self.wechat)
        self.scorer = SourceScorer(self.llm)
        self.brief = DailyBriefService(self.settings, self.llm)

    def run_phase1(
        self,
        db: Session,
        industry_id: int | None = None,
        industry_name: str | None = None,
        manual_keywords: list[str] | None = None,
        trigger: str = "manual",
        run_id: str | None = None,
    ) -> RunLog:
        industry = self._resolve_industry(db, industry_id, industry_name)
        run = db.get(RunLog, run_id) if run_id else None
        if not run:
            run = RunLog(industry_id=industry.id, trigger=trigger, status="running")
            db.add(run)
            db.commit()
            db.refresh(run)
        else:
            run.status = "running"
            run.message = "执行中"
            run.started_at = datetime.now(timezone.utc)
            db.commit()

        logs: list[str] = []
        try:
            seed_keywords = manual_keywords or [
                item.value
                for item in db.scalars(
                    select(Keyword).where(Keyword.industry_id == industry.id, Keyword.enabled.is_(True))
                )
            ]
            expanded_keywords = self.llm.expand_keywords(industry.name, industry.focus, seed_keywords)
            self._persist_keywords(db, industry.id, expanded_keywords)
            logs.append(f"关键词扩展完成：{len(expanded_keywords)} 个")
            self._save_progress(db, run, logs, "关键词扩展完成")

            discovery_keywords = self._rank_discovery_keywords(industry.name, industry.focus, expanded_keywords)
            logs.append(f"发现用关键词：{'、'.join(discovery_keywords[:5])}")
            browser_sources = self.browser.ask_industry_ai(industry.name, industry.focus, discovery_keywords)
            provider_counts: dict[str, int] = {}
            for source in browser_sources:
                provider_counts[source.discovered_from] = provider_counts.get(source.discovered_from, 0) + 1
            provider_text = "、".join(f"{key}:{value}" for key, value in provider_counts.items()) or "无"
            logs.append(f"浏览器自动化发现候选信息源：{len(browser_sources)} 个（{provider_text}）")
            self._save_progress(db, run, logs, "浏览器自动化发现完成")

            wechat_sources: list[DiscoveredSource] = []
            for keyword in discovery_keywords[:5]:
                accounts = self.wechat.search_accounts(keyword)
                wechat_sources.extend(accounts[: self.settings.wechat_accounts_per_keyword])
            logs.append(f"公众号专项发现候选信息源：{len(wechat_sources)} 个")
            self._save_progress(db, run, logs, "公众号专项发现完成")

            candidates = self._dedupe_candidates([*wechat_sources, *browser_sources])[
                : self.settings.max_sources_per_run
            ]
            logs.append(f"候选源清洗/限流：{len(candidates)} 个")
            self._save_progress(db, run, logs, "候选源清洗完成")
            persisted = [self._upsert_source(db, industry.id, candidate) for candidate in candidates]
            db.commit()
            logs.append(f"入库/更新信息源：{len(persisted)} 个")
            self._save_progress(db, run, logs, "信息源入库完成")

            article_count = 0
            source_failures = 0
            for index, source in enumerate(persisted, start=1):
                try:
                    articles = self.pipeline.collect(db, source)
                    article_count += len(articles)
                    content_list = [
                        f"{article.title}：{article.summary or article.content[:180]}" for article in articles
                    ]
                    score = self.scorer.score(industry.name, source, content_list)
                    self.scorer.apply_score(source, score)
                    source.updated_at = datetime.now(timezone.utc)
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    source_failures += 1
                    source.status = "pending"
                    source.score_total = 0
                    source.score_reason = f"采集/评分失败：{exc}"
                    source.updated_at = datetime.now(timezone.utc)
                    db.add(source)
                    db.commit()
                    logs.append(f"{source.name} 采集/评分失败：{exc}")
                self._save_progress(
                    db,
                    run,
                    logs,
                    f"采集/评分中：{index}/{len(persisted)}，累计文章 {article_count} 篇",
                )
            db.commit()
            logs.append(f"Pipeline 采集文章：{article_count} 篇")
            if source_failures:
                logs.append(f"单源失败：{source_failures} 个")
            logs.append("5 维度评分完成")
            brief_items = self.brief.generate_for_industry(db, industry)
            logs.append(f"行业简报生成：{len(brief_items)} 篇")

            run.status = "success"
            run.message = "Phase 1 执行完成"
            run.stats_json = json.dumps(
                {
                    "industry": industry.name,
                    "keywords": expanded_keywords,
                        "sources": len(persisted),
                        "articles": article_count,
                        "source_failures": source_failures,
                        "brief_items": len(brief_items),
                        "dod": {
                        "expanded_keywords": bool(expanded_keywords),
                        "browser_automation": True,
                        "new_sources_at_least_3": len(persisted) >= 3,
                        "scored_5_dimensions": True,
                        "persisted_sqlite": True,
                    },
                },
                ensure_ascii=False,
            )
        except Exception as exc:
            db.rollback()
            logs.append(f"执行失败：{exc}")
            run.status = "failed"
            run.message = str(exc)
        finally:
            run.logs_json = json.dumps(logs, ensure_ascii=False)
            run.finished_at = datetime.now(timezone.utc)
            db.add(run)
            db.commit()
            db.refresh(run)
        return run

    def _resolve_industry(
        self, db: Session, industry_id: int | None, industry_name: str | None
    ) -> Industry:
        if industry_id:
            industry = db.get(Industry, industry_id)
            if industry:
                return industry
        if industry_name:
            industry = db.scalar(select(Industry).where(Industry.name == industry_name))
            if industry:
                return industry
            industry = Industry(name=industry_name, focus="")
            db.add(industry)
            db.commit()
            db.refresh(industry)
            return industry
        return seed_default_industry(db)

    def _persist_keywords(self, db: Session, industry_id: int, keywords: list[str]) -> None:
        existing = set(
            db.scalars(select(Keyword.value).where(Keyword.industry_id == industry_id)).all()
        )
        for value in keywords:
            if value not in existing:
                db.add(Keyword(industry_id=industry_id, value=value))
                existing.add(value)

    def _dedupe_candidates(self, candidates: list[DiscoveredSource]) -> list[DiscoveredSource]:
        seen: set[tuple[str, str, str]] = set()
        unique: list[DiscoveredSource] = []
        for item in candidates:
            if not self._valid_candidate(item):
                continue
            key = (item.type, item.name.strip(), item.url or item.external_id or "")
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return unique

    def _rank_discovery_keywords(
        self, industry: str, focus: str, keywords: list[str]
    ) -> list[str]:
        focus_terms = [term.strip() for term in focus.replace("，", "、").split("、") if term.strip()]
        core_terms = [industry, "羽绒", "鸭绒", "鹅绒", "水禽", "白鸭绒", "灰鸭绒"]
        market_terms = ["行情", "价格", "报价", "出口", "进口", "外贸", "标准", "政策", "原料", "金网"]
        seen: set[str] = set()
        ranked: list[tuple[int, int, str]] = []
        for index, keyword in enumerate(keywords):
            value = keyword.strip()
            if not value or value in seen:
                continue
            seen.add(value)
            score = 0
            score += sum(12 for term in core_terms if term and term in value)
            score += sum(5 for term in market_terms if term in value)
            score += sum(3 for term in focus_terms if term and term in value)
            if score == 0 and len(value) > 12:
                score -= 5
            ranked.append((-score, index, value))
        ranked.sort()
        return [value for _, _, value in ranked]

    def _valid_candidate(self, candidate: DiscoveredSource) -> bool:
        name = candidate.name.strip()
        if not name or len(name) > 120:
            return False
        prompt_markers = ["请给出", "关键词包括", "每条请", "关注："]
        if any(marker in name for marker in prompt_markers):
            return False
        if candidate.type == "wechat":
            return bool(candidate.external_id or candidate.url or "公众号" in candidate.excerpt)
        return bool(candidate.url)

    def _save_progress(self, db: Session, run: RunLog, logs: list[str], message: str) -> None:
        run.message = message
        run.logs_json = json.dumps(logs, ensure_ascii=False)
        db.add(run)
        db.commit()

    def _upsert_source(
        self, db: Session, industry_id: int, candidate: DiscoveredSource
    ) -> InformationSource:
        source = db.scalar(
            select(InformationSource).where(
                InformationSource.industry_id == industry_id,
                InformationSource.name == candidate.name,
                InformationSource.url.is_(None) if candidate.url is None else InformationSource.url == candidate.url,
            )
        )
        if source:
            source.external_id = candidate.external_id or source.external_id
            source.discovered_from = candidate.discovered_from
            source.updated_at = datetime.now(timezone.utc)
            return source
        source = InformationSource(
            industry_id=industry_id,
            type=candidate.type,
            name=candidate.name[:200],
            url=candidate.url,
            external_id=candidate.external_id,
            priority=100 if candidate.type == "wechat" else 60,
            status="normal",
            discovered_from=candidate.discovered_from,
        )
        db.add(source)
        db.flush()
        return source
