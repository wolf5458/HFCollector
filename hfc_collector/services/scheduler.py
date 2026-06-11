from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from hfc_collector.config import get_settings
from hfc_collector.database import SessionLocal
from hfc_collector.services.orchestrator import CollectionOrchestrator


scheduler = BackgroundScheduler(timezone="Asia/Shanghai")


def weekly_job() -> None:
    db = SessionLocal()
    try:
        CollectionOrchestrator().run_phase1(db, trigger="scheduled")
    finally:
        db.close()


def configure_scheduler() -> None:
    settings = get_settings()
    scheduler.remove_all_jobs()
    minute, hour, day, month, day_of_week = settings.weekly_cron.split()
    scheduler.add_job(
        weekly_job,
        CronTrigger(
            minute=minute,
            hour=hour,
            day=day,
            month=month,
            day_of_week=day_of_week,
            timezone="Asia/Shanghai",
        ),
        id="weekly_collection",
        replace_existing=True,
    )


def start_scheduler() -> None:
    settings = get_settings()
    if not settings.enable_scheduler:
        return
    configure_scheduler()
    if not scheduler.running:
        scheduler.start()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)

