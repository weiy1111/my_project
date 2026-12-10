"""Descriptions saved alongside the actual feature calculations."""
from __future__ import annotations


GROUPS = (
    ("technical_score", "技术面原始分", (
        ("momentum", "涨跌动量", "限幅(50＋当日涨跌幅% × 5)"),
        ("position", "日内位置", "(现价－最低价)÷(最高价－最低价)；最高价≤最低价时取 0.5"),
        ("position_score", "位置分", "限幅(35＋日内位置 × 50)"),
        ("direction", "开盘后涨跌幅", "(现价－开盘价)÷开盘价 × 100；开盘价≤0 时取 0（单位：%）"),
        ("direction_score", "方向分", "限幅(50＋开盘后涨跌幅% × 8)"),
        ("base_technical", "实时基础技术分", "动量分 × 55%＋位置分 × 25%＋方向分 × 20%"),
        ("minute_input", "分钟趋势分来源", "腾讯分钟规则：限幅(50＋将(开盘后涨跌幅% × 8)限制在[-20,20]＋现价≥VWAP>0加15＋最近3根收盘价不下降加15)；VWAP＝Σ(收盘价×成交量)÷Σ成交量，无成交量时取现价"),
        ("minute", "分钟走势修正", "分钟趋势分 × 35%＋基础技术分 × 65%；仅实时分钟数据且趋势分存在时启用，否则保留基础分"),
        ("daily_input", "日 K 趋势分来源", "腾讯日 K 规则：限幅(45＋收盘≥MA20>0加20＋MA5≥MA10≥MA20>0加20＋MA20≥MA60>0加10＋限制在[-10,10]的20日涨跌幅%)；MA为对应天数收盘均值"),
        ("daily", "日 K 走势修正", "日 K 趋势分 × 70%＋上一步技术分 × 30%；仅趋势分存在且日 K 数量≥20时启用，否则保留上一步"),
    )),
    ("sentiment_score", "情绪面原始分", (
        ("heat", "市场热度分", "热度分>0 时使用输入热度；否则使用限幅(50＋|当日涨跌幅%| × 3)"),
        ("activity", "活跃度分", "限幅(45＋换手率% × 2＋min(|当日涨跌幅%|, 10))"),
        ("base_sentiment", "基础情绪分", "热度分 × 65%＋活跃度分 × 35%"),
        ("flow", "资金分", "实时资金：限幅(50＋主力净流入÷max(成交额, 1) × 100 × 8)；估算或缺失资金取中性 50 分"),
        ("breadth", "市场宽度分", "限幅(上涨股票比例 × 100)；比例缺失时取 0.5（50 分）"),
        ("context", "板块共振分", "max(有效板块热度, 有效主题热度, 有效短线情绪分)；无效或零值分项按 50 分处理，三者不叠加"),
        ("news", "消息分", "实时或缓存消息：限幅(50＋新闻评分 × 1.25)；其他情况取中性 50 分"),
        ("sentiment_total", "情绪合成", "基础情绪 × 40%＋资金 × 22%＋市场宽度 × 13%＋板块共振 × 13%＋消息 × 12%"),
    )),
    ("liquidity_score", "流动性原始分", (
        ("liquidity", "成交额评分", "限幅(成交额（元）÷1亿 × 20)；5亿元及以上为100分"),
    )),
    ("risk_score", "风险原始分与安全分", (
        ("rise_risk", "涨幅风险", "涨幅≥8% 加35分；否则涨幅≥5% 加15分；其余加0分"),
        ("fall_risk", "下跌风险", "跌幅达到5%：有承接加10分，否则加30分；承接＝实时主力净流入>0 或分钟趋势≥60 或日 K 趋势≥60"),
        ("range_risk", "振幅风险", "振幅＝(最高－最低)÷昨收 × 100；昨收≤0取0；振幅≥12% 加15分"),
        ("stale_risk", "缓存行情风险", "行情过期（stale）加45分"),
        ("amount_risk", "成交额缺失", "成交额≤0 加20分"),
        ("daily_risk_input", "日 K 风险分来源", "腾讯日 K 规则：跌破MA20加25；RSI≥75加30，否则RSI≥68加15；5日涨幅≥15%加25；5日/20日均量比>4加15；限制在0～100。RSI＝100－100÷(1＋近14次平均涨额÷平均跌额)"),
        ("daily_risk", "日 K 风险贡献", "min(35, 日 K 风险分 × 45%)；输入缺失按0处理"),
        ("minute_risk_input", "分钟风险分来源", "腾讯分钟规则：日内位置≥0.92加15；最近5根涨幅≥3%加15；最近5根均量/基准均量≥4加15；限制在0～100。超过10根时基准均量取前面除最近5根，否则取全部"),
        ("minute_risk", "分钟风险贡献", "min(20, 分钟风险分 × 35%)；输入缺失按0处理"),
        ("flow_risk", "资金流出风险", "实时主力净流入<0 加10分；估算资金不触发"),
        ("news_risk", "负面消息风险", "实时新闻评分≤－16 加15分"),
        ("short_risk", "短线退潮风险", "短线阶段为 exhaustion（退潮）加20分"),
        ("sector_risk", "弱板块风险", "板块股票数量≥2 且上涨比例<35% 加10分"),
        ("risk_total", "风险合计", "min(100, 上述风险加分之和)"),
        ("safety", "转为风险安全分", "100－风险原始分；此安全分再以10%计入本地总分"),
    )),
)


class ScoreTrace:
    def __init__(self):
        self.rows = {}

    def record(self, key, result, note="", **inputs):
        self.rows[key] = {"result": result, "inputs": inputs, "note": note}
        return result

    def groups(self, scores: dict, *, recorded: bool = True) -> list[dict]:
        groups = []
        for key, label, rules in GROUPS:
            steps = []
            for step_key, title, formula in rules:
                row = self.rows.get(step_key)
                if row is None and recorded and key == "risk_score" and not step_key.endswith("_input"):
                    row = {"result": 0, "inputs": {}, "note": "未触发，不加分"}
                steps.append({"key": step_key, "label": title, "formula": formula,
                              **(row or {"result": None, "inputs": {}, "note": "历史未记录此步骤；公式仅作当前规则参考"})})
            groups.append({"key": key, "label": label, "total": scores.get(key), "steps": steps})
        return groups
