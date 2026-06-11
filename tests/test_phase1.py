from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from hfc_collector.database import Base
from hfc_collector.models import Article, InformationSource
from hfc_collector.services.orchestrator import CollectionOrchestrator


def test_phase1_run_persists_sources_and_articles() -> None:
    test_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=test_engine)
    test_session = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    db = test_session()
    try:
        orchestrator = CollectionOrchestrator()
        orchestrator.settings.opencli_command = "__missing_opencli_for_tests__"
        orchestrator.settings.wechat_exporter_url = None
        orchestrator.settings.llm_api_key = None
        orchestrator.settings.enable_sample_fallback = True
        run = orchestrator.run_phase1(db, industry_name="羽绒", trigger="test")
        sources = db.query(InformationSource).all()
        articles = db.query(Article).all()
    finally:
        db.close()

    assert run.status == "success"
    assert len(sources) >= 3
    assert len(articles) >= 3
    assert all(source.score_total is not None for source in sources)
