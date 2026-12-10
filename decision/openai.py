from __future__ import annotations

import json
from typing import Any

from .semif import SemIfDecisionProvider


class OpenAIDecisionProvider(SemIfDecisionProvider):
    """OpenAI Python SDK implementation of the final notification gate."""

    name = "openai-gate-v1"
    gate_label = "GPT API"
    uses_remote_model = True

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-5.2",
        expected_model: str = "gpt-5.6-luna",
        base_url: str = "https://api-router.evad.mioffice.cn/v1",
        timeout: float = 20.0,
        retries: int = 2,
        reasoning_effort: str = "xhigh",
        extra_headers: dict[str, str] | None = None,
        client: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(model=model, **kwargs)
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.expected_model = expected_model
        self.timeout = max(1.0, float(timeout))
        self.retries = max(0, min(int(retries), 3))
        self.reasoning_effort = reasoning_effort
        self.extra_headers = dict(extra_headers or {})
        self.client = client

    def _ensure_scorer(self) -> None:
        if self._scorer is not None:
            return
        if not self.api_key and self.client is None:
            raise RuntimeError("OPENAI_API_KEY or CODEX_GATE_API_KEY is not configured")
        if self.client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise RuntimeError("OpenAI SDK is missing; install project requirements") from exc
            self.client = OpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=self.timeout,
                max_retries=self.retries,
                default_headers=self.extra_headers or None,
            )
        self._scorer = self._score_openai
        self._loaded = True

    @staticmethod
    def _schema() -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "decision": {"type": "string", "enum": ["allow", "review", "reject"]},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "risk_level": {"type": "string", "enum": ["低", "中", "中高", "高"]},
                "rationale": {"type": "string"},
            },
            "required": ["decision", "confidence", "risk_level", "rationale"],
        }

    @staticmethod
    def _dump(value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if hasattr(value, "model_dump"):
            return dict(value.model_dump(mode="json"))
        if isinstance(value, dict):
            return dict(value)
        return {}

    def _score_openai(self, row: dict[str, Any]) -> dict[str, Any]:
        response = self.client.responses.create(
            model=self.model_source,
            instructions=(
                "你是A股实时推荐系统的最终通知门禁。只根据输入的结构化证据判断，不要补充外部行情，"
                "不要承诺收益。可核验新闻与market_derived主题信号是两条独立证据链；缺少新闻本身不是拒绝理由。"
                "market_context_summary、market_regime和market_advice是当前行情横截面的大盘代理判断，不是新闻事实；"
                "大盘偏弱时提高放行要求，只有个股相对强度、板块宽度和承接证据明确才考虑allow。"
                "强板块宽度、领涨、涨停扩散、相对市场强度和加速度可支持allow，但catalyst_status=unverified时"
                "不得猜测或陈述催化原因。short_sentiment_signals中的confirmation可作为短线扩散证据，"
                "ignition仍待确认，exhaustion表示退潮风险，且时间先后不等于因果。"
                "证据充分且风险受控才选择allow；证据不足选择review；风险明显选择reject。"
            ),
            input=json.dumps(row, ensure_ascii=False, allow_nan=False),
            reasoning={"effort": self.reasoning_effort},
            text={
                "format": {
                    "type": "json_schema",
                    "name": "stock_notification_gate",
                    "strict": True,
                    "schema": self._schema(),
                }
            },
        )
        actual_model = str(getattr(response, "model", "") or "")
        if self.expected_model and actual_model != self.expected_model:
            raise RuntimeError(
                f"API Router returned unexpected model {actual_model!r}; expected {self.expected_model!r}"
            )
        result = json.loads(str(getattr(response, "output_text", "") or ""))
        decision = str(result.get("decision", "reject"))
        confidence = max(0.0, min(1.0, float(result.get("confidence", 0.0))))
        if decision == "allow":
            probabilities = [confidence, (1 - confidence) * 0.5, (1 - confidence) * 0.5]
        elif decision == "review":
            probabilities = [(1 - confidence) * 0.5, confidence, (1 - confidence) * 0.5]
        else:
            decision = "reject"
            probabilities = [(1 - confidence) * 0.5, (1 - confidence) * 0.5, confidence]
        return {
            "option_ids": ["allow", "review", "reject"],
            "probabilities": probabilities,
            "api_decision": decision,
            "api_confidence": confidence,
            "api_risk_level": result.get("risk_level", "高"),
            "api_rationale": result.get("rationale", ""),
            "api_model": actual_model,
            "api_response_id": getattr(response, "id", ""),
            "api_request_id": getattr(response, "_request_id", ""),
            "api_usage": self._dump(getattr(response, "usage", None)),
        }
