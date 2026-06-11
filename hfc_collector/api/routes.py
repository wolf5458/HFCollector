import json
from http.cookies import SimpleCookie
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from hfc_collector.config import get_settings
from hfc_collector.database import SessionLocal, get_db
from hfc_collector.models import Article, DailyBriefItem, Industry, InformationSource, Keyword, LoginSession, RunLog
from hfc_collector.schemas import (
    ArticleRead,
    DailyBriefItemRead,
    IndustryCreate,
    IndustryRead,
    KeywordCreate,
    KeywordRead,
    LoginCreate,
    LoginRead,
    RunCreate,
    RunRead,
    SourceCreate,
    SourceRead,
)
from hfc_collector.seed import seed_default_industry
from hfc_collector.serializers import article_to_read, brief_item_to_read, run_to_read, source_to_read
from hfc_collector.services.daily_brief import DailyBriefService
from hfc_collector.services.llm import LLMClient
from hfc_collector.services.orchestrator import CollectionOrchestrator
from hfc_collector.services.pipeline import PipelineManager
from hfc_collector.integrations.wechat_exporter import WeChatExporterClient
from hfc_collector.services.scheduler import configure_scheduler, scheduler, start_scheduler, stop_scheduler
from hfc_collector.services.settings_store import get_app_setting, set_app_setting

router = APIRouter()


def normalize_focus(value: str) -> str:
    separators = ["\n", "\r", ",", "，", ";", "；"]
    normalized = value
    for separator in separators:
        normalized = normalized.replace(separator, "、")
    parts = [part.strip() for part in normalized.split("、") if part.strip()]
    return "、".join(parts)


@router.get("/health")
def health() -> dict:
    return {"ok": True, "service": "hfcollector"}


@router.post("/init", response_model=IndustryRead)
def init_default(db: Session = Depends(get_db)) -> Industry:
    return seed_default_industry(db)


@router.get("/industries", response_model=list[IndustryRead])
def list_industries(db: Session = Depends(get_db)) -> list[Industry]:
    industries = db.scalars(select(Industry).order_by(Industry.is_default.desc(), Industry.name)).all()
    return list(industries)


@router.post("/industries", response_model=IndustryRead)
def create_industry(payload: IndustryCreate, db: Session = Depends(get_db)) -> Industry:
    name = payload.name.strip()
    existing = db.scalar(select(Industry).where(Industry.name == name))
    if existing:
        raise HTTPException(status_code=409, detail="行业已存在")
    if payload.is_default:
        db.execute(select(Industry))
        for industry in db.scalars(select(Industry)).all():
            industry.is_default = False
    industry = Industry(name=name, focus=normalize_focus(payload.focus), is_default=payload.is_default)
    db.add(industry)
    db.flush()
    for value in payload.keywords:
        db.add(Keyword(industry_id=industry.id, value=value))
    db.commit()
    db.refresh(industry)
    return industry


@router.put("/industries/{industry_id}", response_model=IndustryRead)
def update_industry(
    industry_id: int, payload: IndustryCreate, db: Session = Depends(get_db)
) -> Industry:
    industry = db.get(Industry, industry_id)
    if not industry:
        raise HTTPException(status_code=404, detail="行业不存在")
    name = payload.name.strip()
    duplicate = db.scalar(select(Industry).where(Industry.name == name, Industry.id != industry_id))
    if duplicate:
        raise HTTPException(status_code=409, detail="行业名称已存在")
    if payload.is_default:
        for item in db.scalars(select(Industry).where(Industry.id != industry_id)).all():
            item.is_default = False
    industry.name = name
    industry.focus = normalize_focus(payload.focus)
    industry.is_default = payload.is_default
    industry.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(industry)
    return industry


@router.delete("/industries/{industry_id}")
def delete_industry(industry_id: int, db: Session = Depends(get_db)) -> dict:
    industry = db.get(Industry, industry_id)
    if not industry:
        raise HTTPException(status_code=404, detail="行业不存在")
    db.delete(industry)
    db.commit()
    return {"deleted": True}


@router.get("/industries/{industry_id}/keywords", response_model=list[KeywordRead])
def list_keywords(industry_id: int, db: Session = Depends(get_db)) -> list[Keyword]:
    return list(
        db.scalars(select(Keyword).where(Keyword.industry_id == industry_id).order_by(Keyword.id)).all()
    )


@router.post("/industries/{industry_id}/keywords", response_model=KeywordRead)
def create_keyword(
    industry_id: int, payload: KeywordCreate, db: Session = Depends(get_db)
) -> Keyword:
    if not db.get(Industry, industry_id):
        raise HTTPException(status_code=404, detail="行业不存在")
    keyword = Keyword(industry_id=industry_id, value=payload.value, enabled=payload.enabled)
    db.add(keyword)
    db.commit()
    db.refresh(keyword)
    return keyword


@router.put("/keywords/{keyword_id}", response_model=KeywordRead)
def update_keyword(keyword_id: int, payload: KeywordCreate, db: Session = Depends(get_db)) -> Keyword:
    keyword = db.get(Keyword, keyword_id)
    if not keyword:
        raise HTTPException(status_code=404, detail="关键词不存在")
    keyword.value = payload.value
    keyword.enabled = payload.enabled
    db.commit()
    db.refresh(keyword)
    return keyword


@router.delete("/keywords/{keyword_id}")
def delete_keyword(keyword_id: int, db: Session = Depends(get_db)) -> dict:
    keyword = db.get(Keyword, keyword_id)
    if not keyword:
        raise HTTPException(status_code=404, detail="关键词不存在")
    db.delete(keyword)
    db.commit()
    return {"deleted": True}


@router.get("/sources", response_model=list[SourceRead])
def list_sources(
    industry_id: int | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> list[SourceRead]:
    stmt = select(InformationSource).order_by(
        InformationSource.priority.desc(), InformationSource.updated_at.desc()
    )
    if industry_id:
        stmt = stmt.where(InformationSource.industry_id == industry_id)
    if status:
        stmt = stmt.where(InformationSource.status == status)
    return [source_to_read(item) for item in db.scalars(stmt).all()]


@router.post("/sources", response_model=SourceRead)
def create_source(payload: SourceCreate, db: Session = Depends(get_db)) -> SourceRead:
    source = InformationSource(**payload.model_dump())
    db.add(source)
    db.commit()
    db.refresh(source)
    return source_to_read(source)


@router.patch("/sources/{source_id}/status", response_model=SourceRead)
def update_source_status(
    source_id: str, status: str = Query(..., pattern="^(normal|pending|eliminated|protected|blocked)$"), db: Session = Depends(get_db)
) -> SourceRead:
    source = db.get(InformationSource, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="信息源不存在")
    source.status = status
    source.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(source)
    return source_to_read(source)


@router.post("/sources/{source_id}/collect", response_model=list[ArticleRead])
def collect_source(source_id: str, db: Session = Depends(get_db)) -> list[ArticleRead]:
    source = db.get(InformationSource, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="信息源不存在")
    settings = get_settings()
    pipeline = PipelineManager(settings, WeChatExporterClient(settings))
    articles = pipeline.collect(db, source)
    db.commit()
    return [article_to_read(item) for item in articles]


@router.get("/articles", response_model=list[ArticleRead])
def list_articles(
    industry_id: int | None = None,
    source_id: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[ArticleRead]:
    stmt = select(Article).order_by(Article.created_at.desc()).limit(limit)
    if industry_id:
        stmt = stmt.where(Article.industry_id == industry_id)
    if source_id:
        stmt = stmt.where(Article.source_id == source_id)
    return [article_to_read(item) for item in db.scalars(stmt).all()]


@router.get("/briefs/daily", response_model=list[DailyBriefItemRead])
def list_daily_brief(
    industry_id: int | None = None,
    brief_date: str | None = None,
    limit: int = Query(20, ge=1, le=20),
    db: Session = Depends(get_db),
) -> list[DailyBriefItemRead]:
    date_value = brief_date or datetime.now(timezone.utc).date().isoformat()
    stmt = (
        select(DailyBriefItem)
        .where(DailyBriefItem.brief_date == date_value)
        .order_by(DailyBriefItem.rank)
        .limit(limit)
    )
    if industry_id:
        stmt = stmt.where(DailyBriefItem.industry_id == industry_id)
    return [brief_item_to_read(item) for item in db.scalars(stmt).all()]


@router.post("/briefs/daily/generate", response_model=list[DailyBriefItemRead])
def generate_daily_brief(
    industry_id: int | None = None,
    brief_date: str | None = None,
    db: Session = Depends(get_db),
) -> list[DailyBriefItemRead]:
    industry = db.get(Industry, industry_id) if industry_id else seed_default_industry(db)
    if not industry:
        raise HTTPException(status_code=404, detail="行业不存在")
    settings = get_settings()
    service = DailyBriefService(settings, LLMClient(settings))
    items = service.generate_for_industry(db, industry, brief_date=brief_date)
    return [brief_item_to_read(item) for item in items]


def _run_background(run_id: str, payload: RunCreate) -> None:
    db = SessionLocal()
    try:
        CollectionOrchestrator().run_phase1(
            db,
            industry_id=payload.industry_id,
            industry_name=payload.industry,
            manual_keywords=payload.keywords,
            trigger=payload.trigger,
            run_id=run_id,
        )
    finally:
        db.close()


@router.post("/runs", response_model=RunRead)
def create_run(
    payload: RunCreate,
    background_tasks: BackgroundTasks,
    async_run: bool = False,
    db: Session = Depends(get_db),
) -> RunRead:
    if async_run:
        run = RunLog(industry_id=payload.industry_id, trigger=payload.trigger, status="queued")
        db.add(run)
        db.commit()
        db.refresh(run)
        background_tasks.add_task(_run_background, run.id, payload)
        return run_to_read(run)
    run = CollectionOrchestrator().run_phase1(
        db,
        industry_id=payload.industry_id,
        industry_name=payload.industry,
        manual_keywords=payload.keywords,
        trigger=payload.trigger,
    )
    return run_to_read(run)


@router.get("/runs", response_model=list[RunRead])
def list_runs(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)) -> list[RunRead]:
    runs = db.scalars(select(RunLog).order_by(RunLog.started_at.desc()).limit(limit)).all()
    return [run_to_read(item) for item in runs]


@router.get("/runs/{run_id}", response_model=RunRead)
def get_run(run_id: str, db: Session = Depends(get_db)) -> RunRead:
    run = db.get(RunLog, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    return run_to_read(run)


@router.get("/scheduler")
def scheduler_status() -> dict:
    jobs = [{"id": job.id, "next_run_time": str(job.next_run_time)} for job in scheduler.get_jobs()]
    return {"running": scheduler.running, "jobs": jobs}


@router.post("/scheduler/enable")
def enable_scheduler() -> dict:
    start_scheduler()
    return scheduler_status()


@router.post("/scheduler/disable")
def disable_scheduler() -> dict:
    stop_scheduler()
    return scheduler_status()


@router.post("/scheduler/reload")
def reload_scheduler() -> dict:
    configure_scheduler()
    if not scheduler.running:
        scheduler.start()
    return scheduler_status()


PROVIDER_URLS = {
    "deepseek": "https://chat.deepseek.com",
    "doubao": "https://www.doubao.com/chat",
    "qwen": "https://chat.qwen.ai",
    "yuanbao": "https://yuanbao.tencent.com/chat",
    "gemini": "https://gemini.google.com/app",
    "wechat": "http://127.0.0.1:3000",
}


def provider_login_url(provider: str) -> str:
    settings = get_settings()
    configured_urls = {
        "deepseek": settings.deepseek_url,
        "doubao": settings.doubao_url,
        "qwen": settings.qwen_url,
        "yuanbao": settings.yuanbao_url,
        "gemini": settings.gemini_url,
    }
    if provider == "wechat":
        return settings.wechat_exporter_url or PROVIDER_URLS["wechat"]
    return configured_urls.get(provider) or PROVIDER_URLS[provider]


@router.post("/logins", response_model=LoginRead)
def create_login(payload: LoginCreate, db: Session = Depends(get_db)) -> dict:
    provider = payload.provider.lower()
    if provider not in PROVIDER_URLS:
        raise HTTPException(status_code=400, detail="不支持的登录平台")
    settings = get_settings()
    cookie_path = settings.data_dir / "cookies" / f"{provider}.json"
    cookie_path.parent.mkdir(parents=True, exist_ok=True)
    existing = _current_login_session(db, provider)
    if existing:
        if existing.status == "authenticated":
            existing.note = "已确认登录。真实 Cookie 捕获状态见下方 Cookie 状态；再次点击不会创建新的等待记录。"
        else:
            existing.note = "已有等待中的登录会话，请打开登录页完成登录后点击已完成。"
        existing.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(existing)
        return login_to_read(existing)
    session = LoginSession(
        provider=provider,
        status="waiting",
        login_url=provider_login_url(provider),
        cookie_path=str(cookie_path),
        note=(
            "请在公众号导出服务页面扫码登录，然后点击“检测并保存授权”。"
            if provider == "wechat"
            else "请打开登录页扫码/登录。完成后点击已完成；系统会记录确认状态，真实 Cookie 由 OpenCLI/Playwright 或 wechat-exporter 捕获。"
        ),
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return login_to_read(session)


@router.get("/logins", response_model=list[LoginRead])
def list_logins(db: Session = Depends(get_db)) -> list[dict]:
    _supersede_stale_login_sessions(db)
    sessions = []
    for provider in PROVIDER_URLS:
        session = _current_login_session(db, provider)
        if session:
            sessions.append(login_to_read(session))
    return sessions


@router.post("/logins/{session_id}/complete", response_model=LoginRead)
def complete_login(session_id: str, db: Session = Depends(get_db)) -> dict:
    session = db.get(LoginSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="登录会话不存在")
    cookie_path = Path(session.cookie_path)
    cookie_path.parent.mkdir(parents=True, exist_ok=True)
    if _cookie_state(cookie_path)["cookie_state"] in {"missing", "placeholder"}:
        cookie_path.write_text(
            json.dumps(
                {
                    "provider": session.provider,
                    "status": "login-confirmed",
                    "cookie_capture": "not-yet-captured",
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    for item in db.scalars(
        select(LoginSession).where(
            LoginSession.provider == session.provider,
            LoginSession.id != session.id,
            LoginSession.status == "waiting",
        )
    ).all():
        item.status = "superseded"
        item.updated_at = datetime.now(timezone.utc)
    session.status = "authenticated"
    session.updated_at = datetime.now(timezone.utc)
    session.note = "已确认登录。当前写入的是确认标记；真实 Cookie 捕获需要 OpenCLI/Playwright 或 wechat-exporter 接管。"
    db.commit()
    db.refresh(session)
    return login_to_read(session)


def _current_login_session(db: Session, provider: str) -> LoginSession | None:
    sessions = list(
        db.scalars(
            select(LoginSession)
            .where(LoginSession.provider == provider)
            .order_by(LoginSession.updated_at.desc(), LoginSession.created_at.desc())
        ).all()
    )
    authenticated = [item for item in sessions if item.status == "authenticated"]
    if authenticated:
        return authenticated[0]
    active = [item for item in sessions if item.status != "superseded"]
    return active[0] if active else None


def _supersede_stale_login_sessions(db: Session) -> None:
    changed = False
    for provider in PROVIDER_URLS:
        sessions = list(
            db.scalars(
                select(LoginSession)
                .where(LoginSession.provider == provider)
                .order_by(LoginSession.updated_at.desc(), LoginSession.created_at.desc())
            ).all()
        )
        authenticated = [item for item in sessions if item.status == "authenticated"]
        keep = authenticated[0] if authenticated else next(
            (item for item in sessions if item.status == "waiting"),
            None,
        )
        for item in sessions:
            if keep and item.id == keep.id:
                continue
            if item.status == "waiting":
                item.status = "superseded"
                item.updated_at = datetime.now(timezone.utc)
                changed = True
    if changed:
        db.commit()


def _cookie_state(cookie_path: Path) -> dict:
    if not cookie_path.exists():
        return {"cookie_exists": False, "cookie_bytes": 0, "cookie_state": "missing"}
    size = cookie_path.stat().st_size
    try:
        payload = json.loads(cookie_path.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError):
        return {"cookie_exists": True, "cookie_bytes": size, "cookie_state": "unknown"}
    if payload == {}:
        state = "placeholder"
    elif isinstance(payload, list) and payload:
        state = "captured"
    elif isinstance(payload, dict) and payload.get("cookies"):
        state = "captured"
    elif isinstance(payload, dict) and payload.get("cookie_capture") == "not-yet-captured":
        state = "confirmed_only"
    else:
        state = "unknown"
    return {"cookie_exists": True, "cookie_bytes": size, "cookie_state": state}


def login_to_read(session: LoginSession) -> dict:
    if session.provider == "wechat":
        auth_key = get_app_setting("wechat_exporter_auth_key")
        cookie = {
            "cookie_exists": bool(auth_key),
            "cookie_bytes": len(auth_key or ""),
            "cookie_state": "captured" if auth_key else "missing",
        }
        cookie_path = "app_settings:wechat_exporter_auth_key"
    else:
        cookie = _cookie_state(Path(session.cookie_path))
        cookie_path = session.cookie_path
    note = session.note
    if session.provider == "wechat" and session.status == "authenticated" and cookie["cookie_state"] == "captured":
        note = "已保存公众号导出服务 auth-key，后续公众号搜索和文章获取会自动使用它。"
    elif session.status == "authenticated" and cookie["cookie_state"] != "captured":
        note = "已确认浏览器登录。AI 平台由 OpenCLI 复用本机 Chrome 会话，HFCollector 当前未单独保存该平台 Cookie 文件。"
    elif session.status == "authenticated":
        note = "已确认登录，且检测到真实 Cookie 数据。"
    return {
        "id": session.id,
        "provider": session.provider,
        "status": session.status,
        "login_url": session.login_url,
        "cookie_path": cookie_path,
        **cookie,
        "current": True,
        "note": note,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


@router.get("/integrations/wechat-exporter")
def wechat_exporter_status() -> dict:
    settings = get_settings()
    auth_key = settings.wechat_exporter_auth_key or get_app_setting("wechat_exporter_auth_key")
    service_ok = False
    auth_valid = False
    message = "公众号导出服务未连接"
    try:
        with httpx.Client(timeout=5) as client:
            response = client.get(settings.wechat_exporter_url or "")
            service_ok = response.status_code < 500
            if auth_key:
                auth_response = client.get(
                    f"{(settings.wechat_exporter_url or '').rstrip('/')}/api/public/v1/authkey",
                    headers={"X-Auth-Key": auth_key},
                )
                payload = auth_response.json()
                auth_valid = payload.get("code") == 0
                message = "auth-key 有效" if auth_valid else payload.get("msg", "auth-key 无效或已过期")
            elif service_ok:
                message = "服务已运行，尚未保存 auth-key"
    except (httpx.HTTPError, ValueError):
        message = "无法访问 wechat-article-exporter 服务"
    return {
        "url": settings.wechat_exporter_url,
        "service_ok": service_ok,
        "auth_key_saved": bool(auth_key),
        "auth_key_valid": auth_valid,
        "message": message,
    }


@router.post("/integrations/wechat-exporter/auth-key")
def save_wechat_exporter_auth_key(
    payload: dict | None = None,
    cookie: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict:
    auth_key = ""
    if payload:
        auth_key = str(payload.get("auth_key") or "").strip()
    if not auth_key and cookie:
        parsed = SimpleCookie()
        parsed.load(cookie)
        if "auth-key" in parsed:
            auth_key = parsed["auth-key"].value
    if not auth_key:
        raise HTTPException(
            status_code=400,
            detail="没有检测到 auth-key。请先在公众号导出服务页面扫码登录，再回到这里检测。",
        )

    settings = get_settings()
    try:
        with httpx.Client(timeout=10) as client:
            response = client.get(
                f"{(settings.wechat_exporter_url or '').rstrip('/')}/api/public/v1/authkey",
                headers={"X-Auth-Key": auth_key},
            )
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"验证 auth-key 失败：{exc}") from exc
    if payload.get("code") != 0:
        raise HTTPException(status_code=400, detail=payload.get("msg", "auth-key 无效或已过期"))

    set_app_setting(db, "wechat_exporter_auth_key", auth_key)
    session = _current_login_session(db, "wechat")
    if not session:
        session = LoginSession(
            provider="wechat",
            status="authenticated",
            login_url=provider_login_url("wechat"),
            cookie_path="",
            note="已从公众号导出服务检测并保存 auth-key。",
        )
        db.add(session)
    else:
        session.status = "authenticated"
        session.login_url = provider_login_url("wechat")
        session.note = "已从公众号导出服务检测并保存 auth-key。"
        session.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {
        "saved": True,
        "auth_key_valid": True,
        "message": "已保存公众号导出服务 auth-key，后续公众号搜索和文章获取会自动使用它。",
    }


@router.delete("/articles")
def clear_articles(db: Session = Depends(get_db)) -> dict:
    db.execute(delete(Article))
    db.commit()
    return {"deleted": True}
