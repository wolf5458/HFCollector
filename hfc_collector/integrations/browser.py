import json
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone

from hfc_collector.config import Settings


@dataclass
class DiscoveredSource:
    type: str
    name: str
    url: str | None
    external_id: str | None = None
    discovered_from: str = "browser_ai"
    excerpt: str = ""
    publish_time: datetime | None = None


class BrowserAutomationClient:
    """OpenCLI-first browser automation, with Playwright CLI and local fallback."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def ask_industry_ai(self, industry: str, focus: str, keywords: list[str]) -> list[DiscoveredSource]:
        prompt = self._build_prompt(industry, focus, keywords)
        sources = self._ask_with_opencli(prompt)
        if sources:
            return self._dedupe_sources(sources)
        text = self._ask_with_playwright(prompt)
        if text:
            extracted = self._extract_sources_from_text(text, "playwright")
            if extracted:
                return self._dedupe_sources(extracted)
        return self._fallback_sources(industry) if self.settings.enable_sample_fallback else []

    def _build_prompt(self, industry: str, focus: str, keywords: list[str]) -> str:
        keyword_text = "、".join(keywords[:12])
        return (
            f"请给出最近 48 小时{industry}行业相关的新闻信息，关注：{focus}。"
            f"关键词包括：{keyword_text}。每条请同时提供引用信息源、URL或公众号名称、发布时间。"
        )

    def _ask_with_opencli(self, prompt: str) -> list[DiscoveredSource]:
        if not shutil.which(self.settings.opencli_command):
            return []
        providers = [
            provider.strip()
            for provider in self.settings.opencli_ai_providers.split(",")
            if provider.strip()
        ]
        sources: list[DiscoveredSource] = []
        for provider in providers:
            command = self._opencli_command(provider, prompt)
            text = self._run_command(command)
            parsed = self._extract_text_from_opencli_output(text)
            if parsed:
                sources.extend(self._extract_sources_from_text(parsed, provider))
        return sources

    def _opencli_command(self, provider: str, prompt: str) -> list[str]:
        command = [self.settings.opencli_command]
        if self.settings.opencli_profile:
            command.extend(["--profile", self.settings.opencli_profile])
        command.extend(
            [
                provider,
                "ask",
                prompt,
                "--timeout",
                str(self.settings.opencli_timeout_seconds),
                "-f",
                "json",
                "--window",
                self.settings.opencli_window,
            ]
        )
        if provider in {"deepseek", "doubao", "qwen"}:
            command.append("--new")
        if provider == "deepseek":
            command.append("--search")
        if provider == "yuanbao":
            command.extend(["--search", "true"])
        if provider == "gemini":
            command.extend(["--new", "true"])
        return command

    def _ask_with_playwright(self, prompt: str) -> str | None:
        if not shutil.which(self.settings.playwright_cli_command):
            return None
        payload = json.dumps({"note": "playwright-cli fallback needs site adapter", "prompt": prompt})
        script = f"console.log(JSON.stringify({payload}));"
        command = [self.settings.playwright_cli_command, "eval", self.settings.deepseek_url, script]
        return self._run_command(command)

    def _run_command(self, command: list[str]) -> str | None:
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=max(self.settings.request_timeout_seconds, self.settings.opencli_timeout_seconds + 10),
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if completed.returncode != 0:
            return None
        return completed.stdout.strip() or None

    def _extract_text_from_opencli_output(self, text: str | None) -> str | None:
        if not text:
            return None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(payload, str):
            return payload
        if isinstance(payload, list):
            parts: list[str] = []
            for item in payload:
                if isinstance(item, dict):
                    parts.append(str(item.get("Text") or item.get("text") or item.get("content") or ""))
                else:
                    parts.append(str(item))
            return "\n".join(part for part in parts if part.strip())
        if isinstance(payload, dict):
            return str(
                payload.get("Text")
                or payload.get("text")
                or payload.get("content")
                or payload.get("answer")
                or payload
            )
        return text

    def _extract_sources_from_text(self, text: str, provider: str = "browser_ai") -> list[DiscoveredSource]:
        sources: list[DiscoveredSource] = []
        for line in text.splitlines():
            if "http://" not in line and "https://" not in line and "公众号" not in line:
                continue
            url = None
            for token in line.replace(")", " ").replace("]", " ").split():
                if token.startswith(("http://", "https://")):
                    url = token.strip("，。；;")
                    break
            name = line[:80].strip(" -:：")
            source_type = "wechat" if "公众号" in line else "website"
            sources.append(
                DiscoveredSource(
                    type=source_type,
                    name=name or url or "AI 引用信息源",
                    url=url,
                    excerpt=f"[{provider}] {line}",
                    discovered_from=f"browser_ai:{provider}",
                    publish_time=datetime.now(timezone.utc),
                )
            )
        return sources[:12]

    def _dedupe_sources(self, sources: list[DiscoveredSource]) -> list[DiscoveredSource]:
        seen: set[tuple[str, str, str]] = set()
        unique: list[DiscoveredSource] = []
        for source in sources:
            key = (source.type, source.name.strip(), source.url or source.external_id or "")
            if key in seen:
                continue
            seen.add(key)
            unique.append(source)
        return unique[:24]

    def _fallback_sources(self, industry: str) -> list[DiscoveredSource]:
        now = datetime.now(timezone.utc)
        if industry != "羽绒":
            return [
                DiscoveredSource("website", f"{industry}行业观察", f"https://example.com/{industry}", publish_time=now),
                DiscoveredSource("rss", f"{industry}资讯 RSS", f"https://example.com/{industry}/rss.xml", publish_time=now),
                DiscoveredSource("wechat", f"{industry}情报局", None, external_id=f"{industry}-wechat", publish_time=now),
            ]
        return [
            DiscoveredSource(
                "wechat",
                "羽绒金网",
                None,
                external_id="down-jinwang",
                excerpt="公众号：羽绒金网，跟踪原料绒价格、供需和行业行情。",
                publish_time=now,
            ),
            DiscoveredSource(
                "website",
                "中国羽绒信息网",
                "https://www.cfd.com.cn",
                excerpt="行业网站：中国羽绒信息网，覆盖羽绒原料、成品和标准资讯。",
                publish_time=now,
            ),
            DiscoveredSource(
                "website",
                "中国纺织品进出口商会",
                "https://www.ccct.org.cn",
                excerpt="机构网站：中国纺织品进出口商会，提供外贸政策与进出口动态。",
                publish_time=now,
            ),
            DiscoveredSource(
                "rss",
                "纺织服装周刊 RSS",
                "https://example.com/textile-apparel-weekly.xml",
                excerpt="RSS：纺织服装周刊，追踪品牌市场与服装消费新闻。",
                publish_time=now,
            ),
        ]
