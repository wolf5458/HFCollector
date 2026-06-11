from hfc_collector.models import InformationSource
from hfc_collector.services.llm import LLMClient


WEIGHTS = {
    "contentQuality": 0.35,
    "updateFrequency": 0.10,
    "authority": 0.10,
    "industryRelevance": 0.25,
    "accuracy": 0.20,
}


class SourceScorer:
    def __init__(self, llm: LLMClient):
        self.llm = llm

    def score(self, industry: str, source: InformationSource, content_list: list[str]) -> dict:
        raw = self.llm.score_source(industry, source.name, source.type, content_list)
        normalized = {
            key: max(0.0, min(10.0, float(raw.get(key, 0) or 0))) for key in WEIGHTS
        }
        total = round(sum(normalized[key] * weight * 10 for key, weight in WEIGHTS.items()), 1)
        normalized["total"] = total
        normalized["reason"] = str(raw.get("reason", ""))
        return normalized

    def apply_score(self, source: InformationSource, score: dict) -> None:
        source.score_content_quality = score["contentQuality"]
        source.score_update_frequency = score["updateFrequency"]
        source.score_authority = score["authority"]
        source.score_industry_relevance = score["industryRelevance"]
        source.score_accuracy = score["accuracy"]
        source.score_total = score["total"]
        source.score_reason = score.get("reason", "")
        if source.status != "protected":
            source.status = (
                "pending"
                if source.score_total < 30 or source.score_industry_relevance < 3
                else "normal"
            )
