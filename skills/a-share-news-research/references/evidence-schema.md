# 消息证据契约

## 外层记录

支持以下两种 JSONL 形式：

```json
{"code":"600519","name":"贵州茅台","fetched_at":"2026-09-24T08:30:00+08:00","items":[...]}
```

或每行一条证据：

```json
{"code":"600519","title":"...","source":"交易所公告","url":"https://...","published_at":"2026-09-24T07:55:00+08:00"}
```

## 证据字段

| 字段 | 必需 | 规则 |
| --- | --- | --- |
| `code` | 是 | 六位 A 股代码，允许带 `sh`/`sz` 前缀 |
| `title` | 是 | 原始标题，不能是模型生成的标题 |
| `source` | 是 | 来源名称 |
| `url` | 是 | 可访问的原文 URL；无 URL 不得标记 `live` |
| `published_at` | 建议 | ISO-8601 时间；缺失会降低质量 |
| `published_precision` | 否 | `datetime` 或 `date`；只有日期时按公告日结束时间计算有效期 |
| `event_types` | 否 | 事件标签数组 |
| `sentiment` | 否 | `positive`、`neutral` 或 `negative` |
| `news_score` | 否 | -40 到 40，消息强弱，不是收益概率 |
| `relevance` | 否 | 0 到 1，消息与该股票的相关度 |
| `evidence_quality` | 否 | `live`、`cached` 或 `unverified` |
| `evidence_type` | 否 | `official_announcement`、`news`、`research` 或 `rumor` |
| `category` | 否 | 来源返回的公告/新闻分类 |

只有同时具备标题、来源、URL、发布时间，且 `evidence_quality=live` 的证据才会进入 `news_quality=live`。过期、缺字段或无法验证的记录会被保留用于审计，但不会满足 MiMo 的自动推送门禁。
