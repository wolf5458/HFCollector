import json
import time
import warnings
from typing import Any

import httpx
import typer
import uvicorn
from rich import print
from rich.console import Console
from rich.table import Table

from hfc_collector.api.app import app as fastapi_app
from hfc_collector.config import get_settings

app = typer.Typer(help="HFCollector 行业信息采集 CLI")
console = Console()


def request(method: str, path: str, payload: dict | None = None) -> Any:
    settings = get_settings()
    url = f"{settings.api_url.rstrip('/')}/api{path}"
    try:
        with httpx.Client(timeout=120) as client:
            response = client.request(method, url, json=payload)
            response.raise_for_status()
            return response.json()
    except (httpx.ConnectError, httpx.ConnectTimeout):
        warnings.filterwarnings(
            "ignore",
            message="Using `httpx` with `starlette.testclient` is deprecated.*",
            category=DeprecationWarning,
        )
        from starlette.testclient import TestClient

        with TestClient(fastapi_app) as client:
            response = client.request(method, f"/api{path}", json=payload)
            response.raise_for_status()
            return response.json()


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000, reload: bool = False) -> None:
    """启动 FastAPI 服务和 Web 管理界面。"""
    uvicorn.run("hfc_collector.api.app:app", host=host, port=port, reload=reload)


@app.command("init")
def init_project() -> None:
    """初始化 SQLite 表和默认羽绒行业。"""
    industry = request("POST", "/init")
    print(f"[green]已初始化默认行业：[/green]{industry['name']}")


@app.command("run")
def run_once(
    industry: str = typer.Option("羽绒", help="行业名称"),
    keyword: list[str] = typer.Option(None, "--keyword", "-k", help="追加关键词，可重复传入"),
    wait: bool = typer.Option(True, help="同步等待执行完成"),
    poll_seconds: int = typer.Option(5, help="等待模式下的轮询间隔秒数"),
    timeout_seconds: int = typer.Option(1800, help="等待模式下的最长等待秒数"),
) -> None:
    """一键执行 Phase 1：扩词、发现、评分、采集、持久化。"""
    payload = {"industry": industry, "keywords": keyword or [], "trigger": "cli"}
    run = request("POST", "/runs?async_run=true", payload)
    if not wait:
        print(f"[cyan]后台任务已创建：[/cyan]{run['id']}")
        return
    deadline = time.monotonic() + timeout_seconds
    last_message = ""
    while run["status"] in {"queued", "running"}:
        message = run.get("message", "")
        if message and message != last_message:
            print(f"[cyan]{message}[/cyan]")
            last_message = message
        if time.monotonic() >= deadline:
            print(f"[yellow]等待超时，后台任务仍在运行：[/yellow]{run['id']}")
            return
        time.sleep(max(1, poll_seconds))
        run = request("GET", f"/runs/{run['id']}")
    render_run(run)


@app.command("sources")
def list_sources(industry_id: int | None = None, status: str | None = None) -> None:
    """查看信息源列表和评分。"""
    params = []
    if industry_id:
        params.append(f"industry_id={industry_id}")
    if status:
        params.append(f"status={status}")
    data = request("GET", f"/sources?{'&'.join(params)}")
    table = Table(title="信息源")
    for column in ["名称", "类型", "总分", "五维评分", "状态", "来源"]:
        table.add_column(column)
    for item in data:
        score = item["score"]
        detail = (
            f"质{score.get('contentQuality')} 频{score.get('updateFrequency')} "
            f"权{score.get('authority')} 关{score.get('industryRelevance')} 准{score.get('accuracy')}"
        )
        table.add_row(
            item["name"],
            item["type"],
            str(score.get("total")),
            detail,
            item["status"],
            item["discovered_from"],
        )
    console.print(table)


@app.command("articles")
def list_articles(limit: int = 20) -> None:
    """查看最近采集结果。"""
    data = request("GET", f"/articles?limit={limit}")
    for item in data:
        print(f"[bold]{item['title']}[/bold]")
        print(f"  {item['summary']}")
        print(f"  {item['source_url'] or ''}\n")


@app.command("brief")
def daily_brief(
    industry_id: int | None = typer.Option(None, help="行业 ID，不填则使用默认行业"),
    generate: bool = typer.Option(False, help="先基于已采集文章重新生成行业简报"),
) -> None:
    """查看或生成行业简报。"""
    path = "/briefs/daily"
    if industry_id:
        path += f"?industry_id={industry_id}"
    if generate:
        path = "/briefs/daily/generate" + (f"?industry_id={industry_id}" if industry_id else "")
        data = request("POST", path)
    else:
        data = request("GET", path)
    for item in data:
        print(f"[bold]{item['rank']}. {item['title']}[/bold] [cyan]{item['score']}/10[/cyan]")
        print(f"  {item['summary']}")
        print(f"  为什么重要：{item['why_it_matters']}")
        print(f"  来源：{item['source_name']} · {item['source_url'] or ''}\n")


@app.command("runs")
def list_runs(limit: int = 10) -> None:
    """查看执行记录。"""
    data = request("GET", f"/runs?limit={limit}")
    for item in data:
        render_run(item, compact=True)


@app.command("login")
def login(provider: str = typer.Argument(..., help="deepseek/doubao/qwen/yuanbao/gemini/wechat")) -> None:
    """创建二维码/网页登录会话。"""
    session = request("POST", "/logins", {"provider": provider})
    print(f"[cyan]{session['provider']} 登录页：[/cyan]{session['login_url']}")
    print(session["note"])


@app.command("scheduler")
def scheduler(action: str = typer.Argument("status", help="status/enable/disable/reload")) -> None:
    """查看或切换每周定时任务。"""
    if action == "status":
        data = request("GET", "/scheduler")
    elif action in {"enable", "disable", "reload"}:
        data = request("POST", f"/scheduler/{action}")
    else:
        raise typer.BadParameter("action 必须是 status/enable/disable/reload")
    print(json.dumps(data, ensure_ascii=False, indent=2))


def render_run(run: dict, compact: bool = False) -> None:
    status = run["status"]
    color = "green" if status == "success" else "red" if status == "failed" else "cyan"
    print(f"[{color}]{status}[/{color}] {run['id']} {run['message']}")
    if not compact:
        stats = run.get("stats", {})
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        for line in run.get("logs", []):
            print(f"  - {line}")


if __name__ == "__main__":
    app()
