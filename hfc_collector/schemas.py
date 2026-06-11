from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class IndustryCreate(BaseModel):
    name: str
    focus: str = ""
    is_default: bool = False
    keywords: list[str] = Field(default_factory=list)


class IndustryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    focus: str
    is_default: bool
    created_at: datetime
    updated_at: datetime


class KeywordCreate(BaseModel):
    value: str
    enabled: bool = True


class KeywordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    industry_id: int
    value: str
    enabled: bool
    created_at: datetime


class ScoreRead(BaseModel):
    total: float | None = None
    contentQuality: float | None = None
    updateFrequency: float | None = None
    authority: float | None = None
    industryRelevance: float | None = None
    accuracy: float | None = None
    reason: str = ""


class SourceCreate(BaseModel):
    industry_id: int
    type: str
    name: str
    url: str | None = None
    external_id: str | None = None
    priority: int = 50
    status: str = "normal"
    discovered_from: str = "manual"


class SourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    industry_id: int
    type: str
    name: str
    url: str | None
    external_id: str | None
    priority: int
    status: str
    discovered_from: str
    score: ScoreRead
    created_at: datetime
    updated_at: datetime
    last_collected_at: datetime | None


class ArticleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    industry_id: int
    source_id: str
    title: str
    publish_time: datetime | None
    summary: str
    content: str
    source_url: str | None
    created_at: datetime


class DailyBriefItemRead(BaseModel):
    id: str
    industry_id: int
    article_id: str
    source_id: str
    source_name: str
    source_type: str
    brief_date: str
    rank: int
    score: float
    relevance: float
    title: str
    summary: str
    why_it_matters: str
    key_points: list[str]
    tags: list[str]
    source_signal: str
    source_url: str | None
    publish_time: datetime | None
    content_length: int = 0
    has_full_content: bool = False
    age_hours: float | None = None
    created_at: datetime


class RunCreate(BaseModel):
    industry_id: int | None = None
    industry: str | None = None
    keywords: list[str] = Field(default_factory=list)
    trigger: str = "manual"


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    industry_id: int | None
    trigger: str
    status: str
    message: str
    stats: dict
    logs: list[str]
    started_at: datetime
    finished_at: datetime | None


class LoginCreate(BaseModel):
    provider: str


class LoginRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider: str
    status: str
    login_url: str
    cookie_path: str
    cookie_exists: bool = False
    cookie_bytes: int = 0
    cookie_state: str = "missing"
    current: bool = True
    note: str
    created_at: datetime
    updated_at: datetime
