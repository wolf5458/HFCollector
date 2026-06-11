import json
from datetime import datetime, timezone

from hfc_collector.models import Article, DailyBriefItem, InformationSource, RunLog
from hfc_collector.schemas import ArticleRead, DailyBriefItemRead, RunRead, ScoreRead, SourceRead


def source_to_read(source: InformationSource) -> SourceRead:
    return SourceRead(
        id=source.id,
        industry_id=source.industry_id,
        type=source.type,
        name=source.name,
        url=source.url,
        external_id=source.external_id,
        priority=source.priority,
        status=source.status,
        discovered_from=source.discovered_from,
        score=ScoreRead(
            total=source.score_total,
            contentQuality=source.score_content_quality,
            updateFrequency=source.score_update_frequency,
            authority=source.score_authority,
            industryRelevance=source.score_industry_relevance,
            accuracy=source.score_accuracy,
            reason=source.score_reason,
        ),
        created_at=source.created_at,
        updated_at=source.updated_at,
        last_collected_at=source.last_collected_at,
    )


def article_to_read(article: Article) -> ArticleRead:
    return ArticleRead.model_validate(article)


def brief_item_to_read(item: DailyBriefItem) -> DailyBriefItemRead:
    content_length = len(item.article.content or "") if item.article else 0
    age_hours = None
    if item.article and item.article.publish_time:
        publish_time = item.article.publish_time
        if publish_time.tzinfo is None:
            publish_time = publish_time.replace(tzinfo=timezone.utc)
        age_hours = round((datetime.now(timezone.utc) - publish_time).total_seconds() / 3600, 1)
    return DailyBriefItemRead(
        id=item.id,
        industry_id=item.industry_id,
        article_id=item.article_id,
        source_id=item.source_id,
        source_name=item.source.name if item.source else "",
        source_type=item.source.type if item.source else "",
        brief_date=item.brief_date,
        rank=item.rank,
        score=item.score,
        relevance=item.relevance,
        title=item.title,
        summary=item.summary,
        why_it_matters=item.why_it_matters,
        key_points=json.loads(item.key_points_json or "[]"),
        tags=json.loads(item.tags_json or "[]"),
        source_signal=item.source_signal,
        source_url=item.article.source_url if item.article else None,
        publish_time=item.article.publish_time if item.article else None,
        content_length=content_length,
        has_full_content=content_length >= 500,
        age_hours=age_hours,
        created_at=item.created_at,
    )


def run_to_read(run: RunLog) -> RunRead:
    return RunRead(
        id=run.id,
        industry_id=run.industry_id,
        trigger=run.trigger,
        status=run.status,
        message=run.message,
        stats=json.loads(run.stats_json or "{}"),
        logs=json.loads(run.logs_json or "[]"),
        started_at=run.started_at,
        finished_at=run.finished_at,
    )
