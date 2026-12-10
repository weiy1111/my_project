from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .semif import SemIfDecisionProvider


class MiMoDecisionProvider(SemIfDecisionProvider):
    """OpenAI-compatible MiMo implementation of the final notification gate."""

    name = "mimo-gate-v1"
    gate_label = "MiMo API"
    uses_remote_model = True

    def __init__(
        self,
        model: str = "xiaomi/mimo-v2.6-pro",
        expected_model: str = "mimo-v2.6-pro",
        api_key: str = "",
        base_url: str = "",
        opencode_config_path: str = "~/.config/opencode/opencode.json",
        opencode_provider: str = "Mify-Xiaomi",
        timeout: float = 60.0,
        retries: int = 1,
        max_tokens: int = 1024,
        extra_headers: dict[str, str] | None = None,
        client: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(model=model, **kwargs)
        self.expected_model = expected_model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.opencode_config_path = opencode_config_path
        self.opencode_provider = opencode_provider
        self.timeout = max(1.0, float(timeout))
        self.retries = max(0, min(int(retries), 3))
        self.max_tokens = max(128, int(max_tokens))
        self.extra_headers = dict(extra_headers or {})
        self.client = client

    def _opencode_connection(self) -> tuple[str, str]:
        path = Path(self.opencode_config_path).expanduser()
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            provider = config["provider"][self.opencode_provider]
            options = provider["options"]
            api_key = str(options["apiKey"])
            base_url = str(options["baseURL"]).rstrip("/")
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"OpenCode provider {self.opencode_provider!r} is unavailable in {path}"
            ) from exc
        if not api_key or not base_url:
            raise RuntimeError(f"OpenCode provider {self.opencode_provider!r} has incomplete credentials")
        return api_key, base_url

    def _ensure_scorer(self) -> None:
        if self._scorer is not None:
            return
        if self.client is None:
            api_key = self.api_key
            base_url = self.base_url
            if not api_key or not base_url:
                config_key, config_url = self._opencode_connection()
                api_key = api_key or config_key
                base_url = base_url or config_url
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise RuntimeError("OpenAI SDK is missing; install project requirements") from exc
            self.client = OpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=self.timeout,
                max_retries=self.retries,
                default_headers=self.extra_headers or None,
            )
        self._scorer = self._score_mimo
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

    def _score_mimo(self, row: dict[str, Any]) -> dict[str, Any]:
        response = self.client.chat.completions.create(
            model=self.model_source,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是A股实时推荐系统的最终通知门禁。只根据输入的结构化证据判断，不要补充外部行情，"
                        "不要承诺收益。消息面只能引用输入中的news_evidence/news_events，必须关注source、url、published_at和evidence_quality；"
                        "market_context_summary、market_regime和market_advice是由当前行情横截面推导的大盘代理判断，不是新闻事实；"
                        "market_context_scope可能是hot_universe_proxy，不能把它表述成官方指数结论。大盘偏弱时应提高放行要求，"
                        "只有个股相对强度、板块宽度和承接证据明确时才考虑allow；大盘建议只能作为风险和仓位提示，不能补充外部原因。"
                        "theme_signals中evidence_type=market_derived表示由板块宽度、领涨、涨停扩散、相对市场强度和加速度推导的独立行情证据。"
                        "short_sentiment_signals用于描述龙头先加速、跟随股后扩散的时间关联：confirmation可作为短线情绪证据，"
                        "ignition仍待确认，exhaustion是退潮风险；不得把时间先后表述成因果。"
                        "缺少新闻本身不是拒绝理由，强主题共振可支持allow；但catalyst_status=unverified时不得猜测或陈述上涨原因。"
                        "没有可验证消息时不得自行猜测或把常识当作消息。证据充分且风险受控才选择allow；证据不足选择review；风险明显选择reject。"
                        "rationale必须简洁且不超过120个汉字。"
                    ),
                },
                {"role": "user", "content": json.dumps(row, ensure_ascii=False, allow_nan=False)},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "stock_notification_gate",
                    "strict": True,
                    "schema": self._schema(),
                },
            },
            max_tokens=self.max_tokens,
            temperature=0,
        )
        actual_model = str(getattr(response, "model", "") or "")
        if self.expected_model and actual_model != self.expected_model:
            raise RuntimeError(
                f"MiMo API returned unexpected model {actual_model!r}; expected {self.expected_model!r}"
            )
        choice = response.choices[0]
        result = json.loads(str(choice.message.content or ""))
        decision = str(result.get("decision", "reject"))
        confidence = max(0.0, min(1.0, float(result.get("confidence", 0.0))))
        if decision == "allow":
            probabilities = [confidence, (1 - confidence) * 0.5, (1 - confidence) * 0.5]
        elif decision == "review":
            probabilities = [(1 - confidence) * 0.5, confidence, (1 - confidence) * 0.5]
        else:
            decision = "reject"
            probabilities = [(1 - confidence) * 0.5, (1 - confidence) * 0.5, confidence]
        usage = getattr(response, "usage", None)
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
            "api_finish_reason": getattr(choice, "finish_reason", ""),
            "api_usage": usage.model_dump(mode="json") if hasattr(usage, "model_dump") else {},
        }
