from sqlalchemy import select
from sqlalchemy.orm import Session

from hfc_collector.models import Industry, Keyword


DEFAULT_FOCUS = "行情走势、价格、上下游重点新闻、国内市场及外贸进出口、核心品牌、政策标准"
DEFAULT_KEYWORDS = [
    "羽绒",
    "羽绒价格",
    "白鸭绒",
    "灰鸭绒",
    "鹅绒",
    "水禽养殖",
    "原料绒",
    "成品羽绒",
    "羽绒服品牌",
    "羽绒外贸出口",
    "羽绒行业标准",
    "羽绒电商销售",
]


def seed_default_industry(db: Session) -> Industry:
    industry = db.scalar(select(Industry).where(Industry.name == "羽绒"))
    if industry:
        return industry

    industry = Industry(name="羽绒", focus=DEFAULT_FOCUS, is_default=True)
    db.add(industry)
    db.flush()
    for value in DEFAULT_KEYWORDS:
        db.add(Keyword(industry_id=industry.id, value=value))
    db.commit()
    db.refresh(industry)
    return industry

