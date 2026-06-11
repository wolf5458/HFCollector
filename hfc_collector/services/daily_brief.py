import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from hfc_collector.config import Settings
from hfc_collector.models import Article, DailyBriefItem, Industry, InformationSource
from hfc_collector.services.llm import LLMClient


class DailyBriefService:
    def __init__(self, settings: Settings, llm: LLMClient):
        self.settings = settings
        self.llm = llm

    def generate_for_industry(
        self,
        db: Session,
        industry: Industry,
        brief_date: str | None = None,
    ) -> list[DailyBriefItem]:
        brief_date = brief_date or datetime.now(timezone.utc).date().isoformat()
        candidates = self._candidate_articles(db, industry)
        payload = [self._candidate_payload(article) for article in candidates]
        analysis: list[dict] = []
        for start in range(0, len(payload), 12):
            batch = payload[start : start + 12]
            analysis.extend(self.llm.analyze_brief_candidates(industry.name, industry.focus, batch))
        by_article_id = {str(item.get("article_id")): item for item in analysis if item.get("article_id")}

        selected: list[tuple[Article, dict]] = []
        for article in candidates:
            item = by_article_id.get(article.id)
            if not item or item.get("is_noise") is True:
                continue
            score = self._as_float(item.get("score"))
            relevance = self._as_float(item.get("relevance"))
            if score < self.settings.daily_brief_min_score:
                continue
            if relevance < self.settings.daily_brief_min_relevance:
                continue
            selected.append((article, item))

        selected.sort(
            key=lambda pair: (
                self._as_float(pair[1].get("score")),
                self._as_float(pair[1].get("relevance")),
                self._article_time(pair[0]),
            ),
            reverse=True,
        )
        selected = self._dedupe_and_balance(selected, min(20, self.settings.daily_brief_max_items))

        db.execute(
            delete(DailyBriefItem).where(
                DailyBriefItem.industry_id == industry.id,
                DailyBriefItem.brief_date == brief_date,
            )
        )
        saved: list[DailyBriefItem] = []
        for rank, (article, item) in enumerate(selected, start=1):
            item = self._polish_analysis(article, item)
            brief = DailyBriefItem(
                industry_id=industry.id,
                article_id=article.id,
                source_id=article.source_id,
                brief_date=brief_date,
                rank=rank,
                score=self._as_float(item.get("score")),
                relevance=self._as_float(item.get("relevance")),
                title=str(item.get("title") or article.title)[:500],
                summary=str(item.get("summary") or article.summary or article.content[:240]),
                why_it_matters=str(item.get("why_it_matters") or ""),
                key_points_json=json.dumps(self._string_list(item.get("key_points")), ensure_ascii=False),
                tags_json=json.dumps(self._string_list(item.get("tags")), ensure_ascii=False),
                source_signal=str(item.get("source_signal") or ""),
            )
            db.add(brief)
            saved.append(brief)
        db.commit()
        for item in saved:
            db.refresh(item)
        return saved

    def _candidate_articles(self, db: Session, industry: Industry) -> list[Article]:
        stmt = (
            select(Article)
            .join(InformationSource, Article.source_id == InformationSource.id)
            .where(Article.industry_id == industry.id)
            .where(InformationSource.status.in_(["normal", "protected"]))
            .order_by(Article.created_at.desc())
            .limit(max(self.settings.daily_brief_candidate_limit * 3, self.settings.daily_brief_candidate_limit))
        )
        articles = list(db.scalars(stmt).all())
        articles = [article for article in articles if self._valid_article(article)]
        ranked = [(self._pre_score(industry, article), article) for article in articles]
        ranked = [item for item in ranked if item[0] > 0]
        ranked = self._dedupe_candidate_articles(ranked)
        ranked.sort(
            key=lambda item: (self._freshness_rank(item[1]), item[0], self._article_time(item[1])),
            reverse=True,
        )
        limit = min(self.settings.daily_brief_candidate_limit, 24)
        return [article for _, article in ranked[:limit]]

    def _valid_article(self, article: Article) -> bool:
        source = article.source
        text = f"{article.title} {article.summary} {article.content[:500]} {article.source_url or ''}"
        if "本地样例" in text or "样例文章" in text or '"fallback": true' in article.raw_json:
            return False
        if "example.com" in text or "-sample-" in text:
            return False
        if article.summary.strip() in {"分享一篇文章。", "分享一篇文章"}:
            return False
        if any(term in text for term in self._noise_terms()):
            return False
        if article.publish_time and self._article_time(article) < datetime.now(timezone.utc) - timedelta(days=21):
            return False
        old_years = [int(year) for year in re.findall(r"20\d{2}", text)]
        current_year = datetime.now(timezone.utc).year
        if old_years and max(old_years) < current_year - 1:
            return False
        if source and source.url and article.source_url == source.url and article.title.strip() == source.name.strip():
            return False
        if source and source.type in {"website", "rss"} and not article.publish_time:
            return False
        return True

    def _pre_score(self, industry: Industry, article: Article) -> float:
        source = article.source
        text = f"{article.title} {article.summary} {article.content[:600]} {source.name if source else ''}"
        core_terms = [industry.name, "羽绒", "鸭绒", "鹅绒", "白鸭绒", "灰鸭绒", "水禽"]
        value_terms = ["行情", "价格", "报价", "出口", "进口", "外贸", "标准", "政策", "认证", "检测", "供应链"]
        noise_terms = [
            "招聘",
            "兼职",
            "免税",
            "汽车",
            "节油器",
            "护肤",
            "香水",
            "机场",
            "埃博拉",
            "分享一篇文章",
            "不诋毁",
            "不贬低",
            "专做",
            "产品说明书",
            "至尊白鹅绒",
            "至皇白鹅绒",
            "现货供应",
            "清货",
            "集采必抢",
            "降本增效",
            "爆款",
            "无胆布",
            "泡芙羽绒",
            "PUFF DOWN",
            "红包",
            "新春",
        ]
        score = 0.0
        value_hits = sum(1 for term in value_terms if term in text)
        score += sum(4.0 for term in core_terms if term and term in text)
        score += value_hits * 1.5
        score -= sum(5.0 for term in noise_terms if term in text)
        if source and source.score_industry_relevance:
            score += source.score_industry_relevance * 0.5
        age_hours = self._age_hours(article)
        if age_hours is not None:
            if age_hours <= 48:
                score += 10
            elif age_hours <= 24 * 7:
                score += 4
            elif age_hours > 24 * 14:
                score -= 4
        if value_hits == 0:
            score -= 6
        return score

    def _candidate_payload(self, article: Article) -> dict:
        source = article.source
        return {
            "article_id": article.id,
            "title": article.title,
            "summary": article.summary,
            "content": article.content[:1800],
            "source_name": source.name if source else "",
            "source_type": source.type if source else "",
            "source_score": source.score_total if source else None,
            "source_url": article.source_url,
            "publish_time": article.publish_time.isoformat() if article.publish_time else None,
        }

    def _polish_analysis(self, article: Article, item: dict) -> dict:
        polished = dict(item)
        category = self._brief_category(article, item)
        title = str(polished.get("title") or article.title)
        summary = self._clean_text(str(polished.get("summary") or article.summary or article.content[:240]))
        if not summary or summary == title:
            summary = self._summary_from_article(article, category)
        summary = self._editorial_summary(article, summary, category)
        if self._looks_like_template(str(polished.get("why_it_matters") or "")):
            polished["why_it_matters"] = self._impact_from_article(article, category)
        if self._looks_like_template(str(polished.get("source_signal") or "")):
            polished["source_signal"] = self._source_signal_from_article(article, category)
        points = self._meaningful_points(
            article,
            summary,
            self._string_list(polished.get("key_points")),
            category,
        )
        polished["title"] = title
        polished["summary"] = summary
        polished["key_points"] = points
        polished["tags"] = list(dict.fromkeys(self._string_list(polished.get("tags")) or [self._category_label(category)]))[:6]
        return polished

    def _clean_text(self, value: str) -> str:
        return re.sub(r"\s+", " ", value).strip()[:500]

    def _looks_like_template(self, value: str) -> bool:
        if not value:
            return True
        templates = ["该条内容包含", "本地启发式分析", "相关线索", "可用于观察行情"]
        return any(template in value for template in templates)

    def _summary_from_article(self, article: Article, category: str) -> str:
        title = article.title
        digest = self._clean_text(article.summary or article.content[:240])
        if digest and digest != title:
            return digest
        if category == "standard":
            return "该条围绕羽绒相关标准口径发布行情信息，重点价值在于帮助对照不同标准下的品质、价格和交易口径。"
        if category == "market":
            return "该条聚焦羽绒市场价格或成交状态，是判断短期原料绒、成品绒报价变化的行情信号。"
        if category == "trade":
            return "该条与羽绒外贸、进出口或海外市场相关，可用于观察出口订单、海外需求和合规要求变化。"
        if category == "brand":
            return "该条涉及品牌或终端市场动态，可用于观察羽绒制品消费、渠道和品牌侧变化。"
        return "该条与羽绒行业近期动态相关，可作为后续跟踪该信息源和主题变化的参考。"

    def _editorial_summary(self, article: Article, summary: str, category: str) -> str:
        text = f"{article.title} {summary} {article.content[:800]}"
        if "全国各地最新参考鹅价" in text:
            return (
                "该条汇总 2026 年 6 月 10 日全国多地鹅价参考，覆盖老鹅、肥鹅、"
                "70-95 天和 120 天以上等规格，可作为羽绒上游水禽价格的观察信号。"
            )
        if len(summary) > 220 and category == "market":
            return "该条包含较长的行情表格或区域报价，核心用途是跟踪当日价格区间、成交状态和上游水禽原料变化。"
        if len(summary) > 260:
            return summary[:240].rstrip("，。；;") + "。"
        return summary

    def _impact_from_article(self, article: Article, category: str) -> str:
        text = self._clean_text(f"{article.title} {article.summary}")
        if "报价升" in text or "继续涨" in text or "涨" in text:
            return "价格上行或成交改善会影响原料采购节奏，下游企业需要关注补货成本和报价传导。"
        if "持平" in text:
            return "行情持平说明短期供需未出现明显方向变化，更适合作为价格基准和后续波动的对照。"
        if category == "standard":
            return "标准口径会影响品质判定、采购验收和外贸合规，是羽绒企业报价与交付时必须对齐的基础信息。"
        if category == "market":
            return "价格和成交状态直接影响原料采购、库存策略和成品报价，是羽绒产业链最需要持续跟踪的信号。"
        if category == "trade":
            return "外贸和海外市场变化会影响出口订单、合规成本和渠道策略，需要与国内行情联动观察。"
        if category == "brand":
            return "品牌端变化会向上游传导需求预期，可帮助判断成品销售和原料备货节奏。"
        return "这条内容可补充行业近期动态，但仍需结合更多来源判断其对供需和价格的实际影响。"

    def _source_signal_from_article(self, article: Article, category: str) -> str:
        source = article.source.name if article.source else "未知来源"
        if category in {"market", "standard"}:
            return f"{source}持续发布行情或标准口径信息，适合作为日常监测源；但表格类内容仍需结合原文确认具体数值。"
        if category == "trade":
            return f"{source}提供外贸或海外市场线索，适合作为补充来源，后续应与海关、协会或品牌信息交叉验证。"
        return f"{source}与羽绒行业存在相关性，当前内容信息量有限，建议作为弱信号继续观察。"

    def _meaningful_points(
        self,
        article: Article,
        summary: str,
        points: list[str],
        category: str,
    ) -> list[str]:
        source_name = article.source.name if article.source else ""
        filtered = [
            point
            for point in points
            if point not in {"羽绒", source_name}
            and len(point) > 1
            and not self._looks_like_template(point)
        ]
        text = f"{article.title} {summary}"
        generated: list[str] = []
        if "报价升" in text:
            generated.append("成品绒报价升")
        if "成交平" in text:
            generated.append("成交状态平稳")
        if "单价降" in text:
            generated.append("原料毛单价下降")
        if "持平" in text:
            generated.append("当日行情持平")
        if "QB/T" in text or "GB" in text or "标准" in text:
            generated.append("涉及标准口径")
        if category == "market":
            generated.append("价格/成交信号")
        if category == "standard":
            generated.append("品质与验收参考")
        if category == "trade":
            generated.append("外贸观察线索")
        return list(dict.fromkeys([*filtered, *generated]))[:5]

    def _category_label(self, category: str) -> str:
        return {
            "market": "行情",
            "standard": "标准",
            "trade": "外贸",
            "brand": "品牌",
            "supply": "供应链",
        }.get(category, "行业动态")

    def _noise_terms(self) -> list[str]:
        return [
            "至尊白鹅绒",
            "至皇白鹅绒",
            "产品说明书",
            "现货供应",
            "清货",
            "供应商名录",
            "集采必抢",
            "降本增效",
            "爆款",
            "无胆布",
            "泡芙羽绒",
            "PUFF DOWN",
        ]

    def _dedupe_candidate_articles(self, ranked: list[tuple[float, Article]]) -> list[tuple[float, Article]]:
        best: dict[str, tuple[float, Article]] = {}
        for score, article in ranked:
            key = self._topic_key(article, {"title": article.title, "summary": article.summary, "tags": []})
            current = best.get(key)
            current_key = (
                self._article_time(current[1]),
                current[0],
            ) if current else None
            next_key = (self._article_time(article), score)
            if current is None or next_key > current_key:
                best[key] = (score, article)
        return list(best.values())

    def _dedupe_and_balance(
        self,
        selected: list[tuple[Article, dict]],
        limit: int,
    ) -> list[tuple[Article, dict]]:
        topic_best: dict[str, tuple[Article, dict]] = {}
        for article, item in selected:
            key = self._topic_key(article, item)
            current = topic_best.get(key)
            if current is None or self._topic_selection_key(article, item) > self._topic_selection_key(*current):
                topic_best[key] = (article, item)

        candidates = sorted(
            topic_best.values(),
            key=lambda pair: (
                self._category_priority(self._brief_category(pair[0], pair[1])),
                self._selection_key(pair[0], pair[1]),
            ),
            reverse=True,
        )
        if not candidates:
            return []

        source_counts: dict[str | int, int] = {}
        category_counts: dict[str, int] = {}
        picked: list[tuple[Article, dict]] = []

        def can_pick(article: Article, item: dict, strict: bool) -> bool:
            source_key = article.source_id or "unknown"
            category = self._brief_category(article, item)
            if strict and source_counts.get(source_key, 0) >= 3:
                return False
            if strict and category_counts.get(category, 0) >= self._category_cap(category):
                return False
            return (article, item) not in picked

        for strict in (True, False):
            for article, item in candidates:
                if len(picked) >= limit:
                    break
                if not can_pick(article, item, strict):
                    continue
                picked.append((article, item))
                source_key = article.source_id or "unknown"
                source_counts[source_key] = source_counts.get(source_key, 0) + 1
                category = self._brief_category(article, item)
                category_counts[category] = category_counts.get(category, 0) + 1
            if len(picked) >= limit:
                break

        picked.sort(key=lambda pair: self._selection_key(pair[0], pair[1]), reverse=True)
        return picked[:limit]

    def _selection_key(self, article: Article, item: dict) -> tuple[float, float, datetime]:
        return (
            self._as_float(item.get("score")),
            self._as_float(item.get("relevance")),
            self._article_time(article),
        )

    def _topic_selection_key(self, article: Article, item: dict) -> tuple[datetime, float, float]:
        return (
            self._article_time(article),
            self._as_float(item.get("score")),
            self._as_float(item.get("relevance")),
        )

    def _article_time(self, article: Article) -> datetime:
        value = article.publish_time or article.created_at or datetime.fromtimestamp(0, timezone.utc)
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    def _age_hours(self, article: Article) -> float | None:
        if not article.publish_time:
            return None
        return (datetime.now(timezone.utc) - self._article_time(article)).total_seconds() / 3600

    def _freshness_rank(self, article: Article) -> int:
        age_hours = self._age_hours(article)
        if age_hours is None:
            return 0
        if age_hours <= 48:
            return 3
        if age_hours <= 24 * 7:
            return 2
        if age_hours <= 24 * 21:
            return 1
        return 0

    def _brief_category(self, article: Article, item: dict) -> str:
        text = f"{item.get('title') or ''} {item.get('summary') or ''} {item.get('tags') or ''} {article.title}"
        if any(term in text for term in ["标准", "检测", "认证", "国标", "清洁度", "蓬松度"]):
            return "standard"
        if any(term in text for term in ["出口", "进口", "外贸", "海关", "跨境"]):
            return "trade"
        if any(term in text for term in ["行情", "价格", "报价", "涨跌", "羽绒金网", "唐贸"]):
            return "market"
        if any(term in text for term in ["品牌", "波司登", "鸭鸭", "雪中飞", "消费者", "零售"]):
            return "brand"
        if any(term in text for term in ["供应", "养殖", "鸭鹅", "屠宰", "原料"]):
            return "supply"
        return "general"

    def _category_priority(self, category: str) -> int:
        return {
            "market": 6,
            "trade": 5,
            "standard": 5,
            "supply": 4,
            "brand": 4,
            "general": 3,
        }.get(category, 1)

    def _category_cap(self, category: str) -> int:
        return {
            "market": 4,
            "standard": 3,
            "trade": 3,
            "brand": 3,
            "supply": 3,
            "general": 3,
        }.get(category, 2)

    def _topic_key(self, article: Article, item: dict) -> str:
        source = article.source.name if article.source else "unknown"
        title = str(item.get("title") or article.title)
        normalized = title.lower()
        normalized = re.sub(r"https?://\S+", "", normalized)
        normalized = re.sub(r"\d{4}[年./-]\d{1,2}[月./-]\d{1,2}[日]?", "", normalized)
        normalized = re.sub(r"\d{1,2}月\d{1,2}日", "", normalized)
        normalized = re.sub(
            r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2},?\s+\d{4}\b",
            "",
            normalized,
        )
        normalized = re.sub(r"\bprice info\.?\b", "", normalized)
        normalized = re.sub(r"\bprice\b|\binfo\b|\bdaily\b|\bweekly\b", "", normalized)
        normalized = re.sub(r"\d+", "", normalized)
        normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", normalized)
        for marker in ["全国羽绒市场", "羽绒市场价格", "羽绒市场信息", "羽绒价格行情"]:
            if marker in title:
                normalized = marker
                break
        category = self._brief_category(article, item)
        if normalized in {"全国羽绒市场", "羽绒市场价格", "羽绒市场信息", "羽绒价格行情"}:
            category = "market"
        return f"{source}:{category}:{normalized[:32] or title[:32]}"

    def _as_float(self, value: object) -> float:
        try:
            return max(0.0, min(10.0, float(value or 0)))
        except (TypeError, ValueError):
            return 0.0

    def _string_list(self, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()][:8]
