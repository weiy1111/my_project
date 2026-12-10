from __future__ import annotations

import importlib
import math
import sys
from dataclasses import dataclass
from typing import Any, Callable

from domain.models import Decision, Recommendation

from .base import BaseDecisionProvider


@dataclass(frozen=True)
class SemIfGateConfig:
    """Auditable final-gate policy for SemIf's conditional probabilities."""

    model_weight: float = 0.70
    baseline_weight: float = 0.30
    min_pass_probability: float = 0.70
    min_combined_score: float = 0.68
    max_risk_score: float = 45.0
    temperature: float = 1.0
    require_technical_sentiment: bool = False
    min_quality_tier: str = "technical_core"
    min_quality_score: float = 60.0
    reject_limit_move: bool = True
    core_min_pass_probability: float = 0.85
    core_min_combined_score: float = 0.80

    def __post_init__(self) -> None:
        if self.model_weight < 0 or self.baseline_weight < 0 or self.model_weight + self.baseline_weight <= 0:
            raise ValueError("SemIf gate weights must be nonnegative and not both zero")
        if self.min_pass_probability < 0 or self.min_pass_probability > 1:
            raise ValueError("min_pass_probability must be between 0 and 1")
        if self.min_combined_score < 0 or self.min_combined_score > 1:
            raise ValueError("min_combined_score must be between 0 and 1")
        if self.max_risk_score < 0 or self.max_risk_score > 100:
            raise ValueError("max_risk_score must be between 0 and 100")
        if self.temperature <= 0 or not math.isfinite(self.temperature):
            raise ValueError("temperature must be positive")
        if self.min_quality_tier not in {"realtime", "technical_core", "technical_enriched", "technical_full"}:
            raise ValueError("min_quality_tier is invalid")
        if self.min_quality_score < 0 or self.min_quality_score > 100:
            raise ValueError("min_quality_score must be between 0 and 100")
        for value, label in ((self.core_min_pass_probability, "core_min_pass_probability"), (self.core_min_combined_score, "core_min_combined_score")):
            if value < 0 or value > 1:
                raise ValueError(f"{label} must be between 0 and 1")

    @property
    def normalized_weights(self) -> tuple[float, float]:
        total = self.model_weight + self.baseline_weight
        return self.model_weight / total, self.baseline_weight / total


class SemIfDecisionProvider(BaseDecisionProvider):
    """Use the local SemIf scorer as a fail-closed final notification gate.

    SemIf is intentionally loaded lazily. Installing the optional SemIf
    package/model is only required when this provider is enabled. A scorer can
    be injected in tests or supplied by an application-specific server.
    """

    name = "semif-gate-v1"
    gate_label = "SemIf"
    OPTIONS = (
        {"id": "allow", "description": "证据充分，允许将该股票推荐推送到飞书。"},
        {"id": "review", "description": "证据不足或存在冲突，只允许人工复核，不应自动推送。"},
        {"id": "reject", "description": "风险或证据问题明显，不允许推送。"},
    )

    def __init__(
        self,
        model: str = "Qwen/Qwen3.5-4B",
        revision: str = "",
        device: str = "auto",
        dtype: str = "bfloat16",
        max_tokens: int = 4096,
        config: SemIfGateConfig | None = None,
        scorer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        source_path: str = "",
    ) -> None:
        self.model_source = model
        self.revision = revision
        self.device = device
        self.dtype = dtype
        self.max_tokens = max_tokens
        self.config = config or SemIfGateConfig()
        self._scorer = scorer
        self._source_path = source_path
        self._loaded = False
        self._model = None
        self._tokenizer = None
        self._metadata: dict[str, Any] = {}

    def _ensure_scorer(self) -> None:
        if self._scorer is not None:
            return
        if self._loaded:
            return
        if self._source_path and self._source_path not in sys.path:
            sys.path.insert(0, self._source_path)
        try:
            core = importlib.import_module("semif_phase1.core")
            direct = importlib.import_module("semif_phase1.direct")
            self._model, self._tokenizer, self._metadata = core.load_causal_model(
                self.model_source, self.revision, self.device, self.dtype
            )
            self._scorer = lambda row: direct.score(
                self._model, self._tokenizer, row, self._metadata, self.max_tokens
            )
            self._loaded = True
        except Exception as exc:
            raise RuntimeError(
                "SemIf is unavailable; install SemIf and configure a pinned model revision"
            ) from exc

    @staticmethod
    def _temperature_probabilities(raw: dict[str, Any], temperature: float) -> dict[str, float]:
        option_ids = list(raw.get("option_ids") or [])
        logits = raw.get("option_logits")
        if isinstance(logits, list) and len(logits) == len(option_ids):
            values = [float(value) / temperature for value in logits]
            maximum = max(values)
            weights = [math.exp(value - maximum) for value in values]
            total = sum(weights)
            return {option_id: weight / total for option_id, weight in zip(option_ids, weights)}
        probabilities = raw.get("probabilities") or []
        if len(probabilities) != len(option_ids):
            raise ValueError("SemIf response must contain option_ids and matching probabilities/logits")
        values = [max(0.0, float(value)) for value in probabilities]
        total = sum(values)
        if total <= 0:
            raise ValueError("SemIf probabilities have no positive mass")
        return {option_id: value / total for option_id, value in zip(option_ids, values)}

    def _request(self, recommendation: Recommendation) -> dict[str, Any]:
        # Display-only calculation steps should not expand or alter model input.
        payload = recommendation.to_dict()
        payload["features"].pop("raw_score_trace", None)
        return {
            "id": f"stock-gate-{recommendation.code}",
            "state": {
                "recommendation": payload,
                "gate_policy": {
                    "model_weight": self.config.normalized_weights[0],
                    "baseline_weight": self.config.normalized_weights[1],
                    "min_pass_probability": self.config.min_pass_probability,
                    "min_combined_score": self.config.min_combined_score,
                    "max_risk_score": self.config.max_risk_score,
                    "require_technical_sentiment": self.config.require_technical_sentiment,
                    "min_quality_tier": self.config.min_quality_tier,
                    "min_quality_score": self.config.min_quality_score,
                    "reject_limit_move": self.config.reject_limit_move,
                    "core_min_pass_probability": self.config.core_min_pass_probability,
                    "core_min_combined_score": self.config.core_min_combined_score,
                },
            },
            "question": (
                "这是推荐系统的最后一道通知门禁。综合技术面、情绪面、资金流、板块、新闻、风险和数据质量，"
                "判断这只股票是否允许自动推送到飞书。只有证据充分且风险受控时选择 allow；证据不足选择 review；"
                "风险明显或不符合门禁时选择 reject。新闻只能引用 state.recommendation.features 中的 news_evidence/news_events，"
                "market_derived 类型的 theme_signals 是由当轮板块宽度、领涨、涨停扩散和相对市场强度计算出的独立行情证据；"
                "market_context_summary/market_regime/market_advice 是由当前行情横截面推导的大盘代理判断，不是新闻事实；"
                "若 market_regime 为 broad_weak、weak 或 mixed_weak，应提高放行要求，除非个股相对强度、板块宽度和承接证据明确。"
                "short_sentiment_signals描述龙头先加速后板块扩散的时间关联，confirmation可作为短线情绪证据，"
                "ignition尚未确认，exhaustion表示退潮风险；时间先后不等于因果。"
                "没有新闻本身不是否决理由，强主题共振可支持 allow，但 catalyst_status=unverified 时不得猜测或陈述催化原因。"
                "不要因为单只股票热门就放行，也不要补充输入之外的外部事实。"
                "index_regime 是已收盘指数日K的独立上下文，不是热门股票样本宽度。"
                "仅quality=fresh时参考其区域状态；超跌不代表见底，低位金叉不替代个股确认，"
                "不得因指数超跌或底部确认降低风险/质量/推送门槛；高位区域注意追高风险；"
                "缓存、缺失或过期指数不可当作当前信号。"
            ),
            "options": list(self.OPTIONS),
        }

    @staticmethod
    def _quality_rank(value: Any) -> int:
        return {
            "invalid": -1,
            "realtime": 0,
            "realtime_proxy": 0,
            "technical_core": 1,
            "technical_proxy": 1,
            "technical_enriched": 2,
            "technical_full": 3,
            "technical_sentiment": 3,
        }.get(str(value or "realtime"), -1)

    def _precheck(self, recommendation: Recommendation) -> dict[str, Any]:
        features = recommendation.features
        quality_tier = str(features.get("quality_tier") or features.get("data_quality") or "realtime")
        quality_ok = self._quality_rank(quality_tier) >= self._quality_rank(self.config.min_quality_tier)
        if self.config.require_technical_sentiment:
            quality_ok = quality_tier in {"technical_full", "technical_sentiment"}
        quality_ok = quality_ok and float(features.get("quality_score", 100.0) or 0.0) >= self.config.min_quality_score
        risk_ok = float(features.get("risk_score", 100.0) or 100.0) <= self.config.max_risk_score
        recommendation_ok = recommendation.action == "观察"
        reject_reasons = list(features.get("execution_reject_reasons") or []) if self.config.reject_limit_move else []
        return {
            "quality_ok": quality_ok,
            "risk_ok": risk_ok,
            "recommendation_ok": recommendation_ok,
            "quality_tier": quality_tier,
            "reject_reasons": reject_reasons,
        }

    def cooldown_decision(self, recommendation: Recommendation, reason: str = "model_cooldown") -> Decision:
        return Decision(
            code=recommendation.code,
            action="不推送",
            confidence=0.0,
            risk_level=recommendation.risk_level,
            rationale="模型调用冷却或本轮调用预算已用尽，暂不重复请求",
            provider=self.name,
            raw={"gate_status": reason, "notification_allowed": False, "model_called": False},
        )

    def precheck(self, recommendation: Recommendation) -> dict[str, Any]:
        return self._precheck(recommendation)

    def _thresholds(self, quality_tier: str) -> tuple[float, float]:
        if self._quality_rank(quality_tier) <= self._quality_rank("technical_core"):
            return self.config.core_min_pass_probability, self.config.core_min_combined_score
        return self.config.min_pass_probability, self.config.min_combined_score

    def decide(self, recommendation: Recommendation) -> Decision:
        precheck = self._precheck(recommendation)
        quality_ok = precheck["quality_ok"]
        risk_ok = precheck["risk_ok"]
        recommendation_ok = precheck["recommendation_ok"]
        reject_reasons = precheck["reject_reasons"]
        if not (quality_ok and risk_ok and recommendation_ok and not reject_reasons):
            return Decision(
                code=recommendation.code,
                action="不推送",
                confidence=0.0,
                risk_level=recommendation.risk_level,
                rationale="本地硬门槛未通过，未调用最终模型门禁",
                provider=self.name,
                raw={
                    "gate_status": "precheck_reject",
                    "notification_allowed": False,
                    "model_called": False,
                    "quality_ok": quality_ok,
                    "risk_ok": risk_ok,
                    "recommendation_ok": recommendation_ok,
                    "quality_tier": precheck["quality_tier"],
                    "quality_score": recommendation.features.get("quality_score"),
                    "reject_reasons": reject_reasons,
                },
            )
        try:
            self._ensure_scorer()
            raw = dict(self._scorer(self._request(recommendation)))
            probabilities = self._temperature_probabilities(raw, self.config.temperature)
            pass_probability = probabilities.get("allow", 0.0)
            model_weight, baseline_weight = self.config.normalized_weights
            baseline_signal = max(0.0, min(1.0, recommendation.score / 100.0))
            combined_score = model_weight * pass_probability + baseline_weight * baseline_signal
            min_pass_probability, min_combined_score = self._thresholds(precheck["quality_tier"])
            allowed = (
                pass_probability >= min_pass_probability
                and combined_score >= min_combined_score
                and quality_ok
                and risk_ok
                and recommendation_ok
            )
            action = "重点观察" if allowed else "不推送"
            rationale = f"{self.gate_label} 门禁通过，允许推送" if allowed else f"{self.gate_label} 门禁未通过，禁止自动推送"
            if raw.get("api_rationale"):
                rationale = f"{rationale}：{raw['api_rationale']}"
            raw.update({
                "gate_status": "allow" if allowed else "reject",
                "notification_allowed": allowed,
                "model_called": True,
                "probabilities": probabilities,
                "pass_probability": round(pass_probability, 6),
                "baseline_signal": round(baseline_signal, 6),
                "combined_score": round(combined_score, 6),
                "quality_ok": quality_ok,
                "risk_ok": risk_ok,
                "recommendation_ok": recommendation_ok,
                "quality_tier": precheck["quality_tier"],
                "quality_score": recommendation.features.get("quality_score"),
                "reject_reasons": reject_reasons,
                "effective_min_pass_probability": min_pass_probability,
                "effective_min_combined_score": min_combined_score,
                "gate_config": {
                    "model_weight": model_weight,
                    "baseline_weight": baseline_weight,
                    "min_pass_probability": self.config.min_pass_probability,
                    "min_combined_score": self.config.min_combined_score,
                    "temperature": self.config.temperature,
                    "effective_min_pass_probability": min_pass_probability,
                    "effective_min_combined_score": min_combined_score,
                },
            })
            return Decision(
                code=recommendation.code,
                action=action,
                confidence=round(pass_probability, 4),
                risk_level=recommendation.risk_level,
                rationale=rationale,
                provider=self.name,
                raw=raw,
            )
        except Exception as exc:
            return Decision(
                code=recommendation.code,
                action="不推送",
                confidence=0.0,
                risk_level="高",
                rationale=f"{self.gate_label} 不可用或推理失败，失败关闭并禁止推送",
                provider=self.name,
                raw={"gate_status": "unavailable", "notification_allowed": False, "model_called": True, "error": str(exc)},
            )
