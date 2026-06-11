import json
import re

import httpx

from hfc_collector.config import Settings


class LLMClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def expand_keywords(self, industry: str, focus: str, seeds: list[str]) -> list[str]:
        if self.settings.llm_api_key:
            prompt = (
                f"请为{industry}行业生成信息采集关键词，关注：{focus}。"
                f"已有关键词：{', '.join(seeds)}。只输出 JSON 数组。"
            )
            try:
                text = self._chat(prompt, timeout_seconds=min(self.settings.request_timeout_seconds, 30))
                parsed = self._parse_json_array(text)
                if parsed:
                    return self._unique([*seeds, *parsed])
            except httpx.HTTPError:
                pass
        return self._fallback_keywords(industry, seeds)

    def score_source(self, industry: str, source_name: str, source_type: str, content_list: list[str]) -> dict:
        if self.settings.llm_api_key:
            prompt = self._score_prompt(industry, source_name, source_type, content_list)
            try:
                text = self._chat(prompt, timeout_seconds=min(self.settings.request_timeout_seconds, 30))
                parsed = self._parse_json_object(text)
                if parsed:
                    return parsed
            except httpx.HTTPError:
                pass
        return self._heuristic_score(industry, source_name, source_type, content_list)

    def analyze_brief_candidates(
        self,
        industry: str,
        focus: str,
        candidates: list[dict],
    ) -> list[dict]:
        if self.settings.llm_api_key and candidates:
            prompt = self._brief_prompt(industry, focus, candidates)
            try:
                text = self._chat(prompt, timeout_seconds=min(self.settings.request_timeout_seconds, 25))
                parsed = self._parse_json_list(text)
                if parsed:
                    return parsed
            except httpx.HTTPError:
                pass
        return [self._heuristic_article_analysis(industry, candidate) for candidate in candidates]

    def _chat(self, prompt: str, timeout_seconds: float | None = None) -> str:
        headers = {"Authorization": f"Bearer {self.settings.llm_api_key}"}
        payload = {
            "model": self.settings.llm_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }
        with httpx.Client(timeout=timeout_seconds or self.settings.request_timeout_seconds) as client:
            response = client.post(
                f"{self.settings.llm_base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        return data["choices"][0]["message"]["content"]

    def _score_prompt(
        self, industry: str, source_name: str, source_type: str, content_list: list[str]
    ) -> str:
        contents = "\n".join(f"- {item}" for item in content_list[:8])
        return f"""
你是一个行业信息评估专家。请对以下微信公众号/网站/RSS 信息源进行评分。

行业：{industry}
信息源：{source_name}
类型：{source_type}

维度说明：
1. 内容质量（35%）：近两天发布内容的信息密度、专业度、原创性
2. 更新频率（10%）：发布频次，每天/每周更新量
3. 权威性（10%）：运营方背景，官方/专业机构 vs 个人自媒体
4. 行业相关度（25%）：与目标行业的相关程度
5. 准确性（20%）：数据准确性、信息来源可信度

以下是该信息源近两天发布的内容摘要：
{contents}

请按 0-10 分制对每个维度打分，并简要说明理由。
输出 JSON 格式：{{"contentQuality": x, "updateFrequency": x, "authority": x, "industryRelevance": x, "accuracy": x, "reason": "..."}}
""".strip()

    def _brief_prompt(self, industry: str, focus: str, candidates: list[dict]) -> str:
        payload = json.dumps(candidates, ensure_ascii=False)
        return f"""
你是{industry}行业情报编辑，不是泛资讯摘要工具。请从候选文章中筛选适合“行业简报”的内容。

行业关注点：{focus}

筛选原则：
- 优先：行情走势、原料价格、鸭绒/鹅绒/白鸭绒/灰鸭绒、上下游供需、国内市场、外贸进出口、核心品牌、政策标准、认证与质量检测。
- 降权：招聘、促销、门店活动、泛品牌宣传、情绪文章、与羽绒无关的海外/汽车/美妆/机场/社群新闻。
- 去重：同一来源连续多天重复发布的同类价格表、标准宣传、模板化标题，只保留信息更新量最大的一条。
- 多样性：不要让简报被单一来源或单一主题占满，应覆盖行情、价格、供需、外贸、品牌、政策标准等不同角度。
- 只保留有行业信息密度的 item。宁缺毋滥。

请逐条分析候选文章，输出 JSON 数组。每个元素必须包含：
{{
  "article_id": "候选中的 article_id",
  "score": 0-10,
  "relevance": 0-10,
  "title": "更适合简报阅读的中文标题，准确但不要夸张",
  "summary": "2-3 句中文摘要，说明发生了什么，不要复制标题",
  "why_it_matters": "1-2 句说明它对{industry}行业的意义",
  "key_points": ["关键事实1", "关键事实2"],
  "tags": ["行情/价格/外贸/品牌/政策/标准/供应链等"],
  "source_signal": "为什么这个来源/内容值得或不值得关注",
  "is_noise": true/false
}}

候选文章：
{payload}

只输出 JSON 数组，不要输出其他文字。
""".strip()

    def _parse_json_array(self, text: str) -> list[str]:
        try:
            value = json.loads(self._extract_json(text))
        except (TypeError, ValueError):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    def _parse_json_list(self, text: str) -> list[dict]:
        try:
            value = json.loads(self._extract_json(text))
        except (TypeError, ValueError):
            return []
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    def _parse_json_object(self, text: str) -> dict:
        try:
            value = json.loads(self._extract_json(text))
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _extract_json(self, text: str) -> str:
        text = text.strip()
        fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
        if fenced:
            return fenced.group(1).strip()
        start = min([idx for idx in [text.find("{"), text.find("[")] if idx >= 0], default=0)
        end = max(text.rfind("}"), text.rfind("]"))
        return text[start : end + 1] if end >= start else text

    def _fallback_keywords(self, industry: str, seeds: list[str]) -> list[str]:
        down_defaults = [
            "白鸭绒 90% 报价",
            "灰鸭绒 价格走势",
            "鹅绒 原料行情",
            "水禽养殖 鸭鹅出栏",
            "羽绒服 品牌 销售",
            "羽绒 出口 数据",
            "RDS 羽绒 认证",
            "羽绒 国家标准",
            "羽绒 清洁度 蓬松度",
            "跨境电商 羽绒服",
        ]
        generic = [industry, f"{industry}价格", f"{industry}政策", f"{industry}进出口", f"{industry}品牌"]
        return self._unique([*seeds, *(down_defaults if industry == "羽绒" else generic)])

    def _heuristic_score(
        self, industry: str, source_name: str, source_type: str, content_list: list[str]
    ) -> dict:
        joined = f"{source_name} {' '.join(content_list)}"
        relevance_terms = [industry, "羽绒", "鸭绒", "鹅绒", "羽绒服", "外贸", "标准", "价格"]
        relevance_hits = sum(1 for term in relevance_terms if term and term in joined)
        authority_terms = ["中国", "协会", "商会", "信息网", "标准", "海关", "官方"]
        authority_hits = sum(1 for term in authority_terms if term in source_name)
        content_quality = min(10, 5.5 + min(len(content_list), 5) * 0.7 + relevance_hits * 0.25)
        update_frequency = min(10, 4 + len(content_list) * 1.3)
        authority = min(10, 5 + authority_hits * 1.2 + (1 if source_type == "wechat" else 0))
        industry_relevance = min(10, 4.5 + relevance_hits * 0.8)
        accuracy = min(10, 5.5 + authority_hits * 0.8 + min(len(content_list), 3) * 0.4)
        return {
            "contentQuality": round(content_quality, 1),
            "updateFrequency": round(update_frequency, 1),
            "authority": round(authority, 1),
            "industryRelevance": round(industry_relevance, 1),
            "accuracy": round(accuracy, 1),
            "reason": "本地启发式评分：根据行业关键词命中、内容数量和权威性词汇计算。配置 LLM API 后将改为模型评分。",
        }

    def _heuristic_article_analysis(self, industry: str, candidate: dict) -> dict:
        text = " ".join(
            str(candidate.get(key) or "") for key in ("title", "summary", "content", "source_name")
        )
        core_terms = [industry, "羽绒", "鸭绒", "鹅绒", "白鸭绒", "灰鸭绒", "水禽"]
        value_terms = ["行情", "价格", "报价", "出口", "进口", "外贸", "标准", "政策", "认证", "检测", "供应链"]
        noise_terms = ["招聘", "兼职", "免税", "汽车", "节油器", "护肤", "香水", "机场", "新闻资讯"]
        relevance_hits = sum(1 for term in core_terms if term and term in text)
        value_hits = sum(1 for term in value_terms if term in text)
        noise_hits = sum(1 for term in noise_terms if term in text)
        relevance = max(0, min(10, relevance_hits * 2.2 + value_hits * 0.8 - noise_hits * 2))
        score = max(0, min(10, 4 + relevance * 0.45 + value_hits * 0.35 - noise_hits * 1.2))
        summary = str(candidate.get("summary") or candidate.get("content") or "").strip()[:220]
        if not summary:
            summary = f"该条围绕“{candidate.get('title', '未命名资讯')}”提供羽绒行业相关信息，正文仍需进一步抓取后补充。"
        tags = [term for term in value_terms if term in text][:4]
        if "标准" in tags:
            why = "标准口径会影响品质判定、采购验收和外贸合规，需要与企业实际交付要求对照。"
            signal = "当前信息以标准或行情口径为主，适合作为监测线索；具体数值仍需回到原文确认。"
        elif "价格" in tags or "报价" in tags or "行情" in tags:
            why = "价格和成交状态会直接影响原料采购、库存策略和下游报价，是短期行情判断的重要信号。"
            signal = "当前信息源提供行情线索，适合作为日常跟踪源；若只有摘要，应补抓正文后再做深度判断。"
        else:
            why = "该内容可补充行业动态，但需要结合更多来源判断其对供需、价格或品牌侧的实际影响。"
            signal = "当前内容信息量有限，建议作为弱信号观察。"
        return {
            "article_id": candidate.get("article_id"),
            "score": round(score, 1),
            "relevance": round(relevance, 1),
            "title": candidate.get("title", "未命名资讯"),
            "summary": summary,
            "why_it_matters": why,
            "key_points": [term for term in tags if term in text][:4],
            "tags": tags,
            "source_signal": signal,
            "is_noise": noise_hits > 0 or relevance < 3,
        }

    def _unique(self, values: list[str]) -> list[str]:
        seen: set[str] = set()
        unique: list[str] = []
        for value in values:
            normalized = value.strip()
            if normalized and normalized not in seen:
                seen.add(normalized)
                unique.append(normalized)
        return unique
