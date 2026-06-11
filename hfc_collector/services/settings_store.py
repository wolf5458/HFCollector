from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from hfc_collector.database import SessionLocal
from hfc_collector.models import AppSetting


def get_app_setting(key: str) -> str | None:
    db = SessionLocal()
    try:
        item = db.get(AppSetting, key)
        return item.value if item and item.value else None
    except SQLAlchemyError:
        return None
    finally:
        db.close()


def set_app_setting(db: Session, key: str, value: str) -> AppSetting:
    item = db.get(AppSetting, key)
    if item:
        item.value = value
        item.updated_at = datetime.now(timezone.utc)
    else:
        item = AppSetting(key=key, value=value)
        db.add(item)
    db.commit()
    db.refresh(item)
    return item


def list_app_settings(db: Session) -> dict[str, str]:
    return {item.key: item.value for item in db.scalars(select(AppSetting)).all()}
