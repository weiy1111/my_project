---
name: a-share-news-research
description: "检索并标准化A股公告、新闻和事件证据，供股票推荐系统的消息面分析使用；只在需要可验证的个股消息时调用。"
---

# A股消息面研究

这个 skill 负责消息检索，不负责给出买卖建议。它应为候选股票查找最近窗口内的可验证公告、新闻、监管事件、订单、业绩和产品事件，并输出 JSONL 证据，交给项目的 `NewsResearchProvider` 和 MiMo 最终门禁。

## 工作边界

- 只引用真实可访问的来源；不能根据股票名称、常识或搜索摘要编造事件。
- 区分公告、公司新闻、监管/风险、研报和传闻。来源、标题或发布时间缺失时，`evidence_quality` 必须为 `unverified`，不能标记为 `live`。
- `sentiment` 只描述消息本身（`positive`、`neutral`、`negative`），不等于买入建议。
- 优先使用公司公告、交易所公告和主流财经媒体；传闻没有可核验原文时只作为低质量证据，默认不进入自动推送。
- 每个股票最多输出配置的条数，默认 5 条；同一标题和 URL 去重。
- 时间窗口默认最近 24 小时，若用户指定更长窗口，必须在结果中保留实际发布时间。
- 不能调用或启用当前项目中已关闭的 iFinD；该 skill 的来源由调用方显式提供。

## 输出

每行可以是单条证据，也可以是包含 `items` 数组的股票聚合记录。推荐使用聚合记录：

```json
{"code":"600519","name":"示例","fetched_at":"2026-09-24T08:30:00+08:00","items":[{"title":"...","source":"交易所公告","url":"https://...","published_at":"2026-09-24T07:55:00+08:00","event_types":["业绩增长"],"sentiment":"positive","news_score":8,"relevance":0.95,"evidence_quality":"live"}]}
```

完整字段和质量规则见 [references/evidence-schema.md](references/evidence-schema.md)。在交给项目读取前，可使用 [scripts/normalize_news.py](scripts/normalize_news.py) 进行去重、字段清理和 JSONL 输出：

```bash
python skills/a-share-news-research/scripts/normalize_news.py raw.jsonl -o data/news_research.jsonl
```

输出文件应配置到项目的 `NEWS_RESEARCH_PATH`。项目开启 `NEWS_RESEARCH_ENABLED=true` 后，会把证据写入快照的 `quote.metadata.news_evidence`、`recommendation_input.jsonl` 和日期归档；MiMo 只能依据这些字段判断，不能补充外部事实。

## 实时命令适配器

如果希望监控循环自动触发外部 MCP/CLI wrapper，可配置 `NEWS_RESEARCH_COMMAND`。程序不会经过 shell 执行命令，而是把候选股票数组写入标准输入；wrapper 必须把标准化 JSONL 写到标准输出：

```json
[{"code":"600519","name":"示例","price":100.0,"pct_change":1.2,"timestamp":"...","sector":"白酒","concepts":[]}]
```

```bash
export NEWS_RESEARCH_ENABLED=true
export NEWS_RESEARCH_COMMAND="python tools/news_skill_wrapper.py"
export NEWS_RESEARCH_TIMEOUT=60
export NEWS_RESEARCH_MAX_SYMBOLS=8
export NEWS_RESEARCH_REFRESH_SECONDS=900
```

默认每次只提交热度最高的 8 只候选，15 分钟内复用本地证据。wrapper 出错、超时、输出为空或 JSONL 无效时，旧证据不会被覆盖；旧证据仍需通过项目的 24 小时有效期检查。

项目自带巨潮资讯正式公告 wrapper，不调用东方财富或 iFinD：

```bash
export NEWS_RESEARCH_COMMAND="/home/mi/miniforge3/bin/python -m scripts.news_cninfo_wrapper --limit 5 --workers 4 --timeout 10"
```

它覆盖公司公告、业绩报告、减持、解禁、问询监管、诉讼、回购和订单等可从公告标题确认的事件。普通媒体新闻和社交舆情仍需接入另一个明确配置的 MCP/CLI wrapper；不得把公告源描述为全网舆情。
