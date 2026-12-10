# 依赖清单

本文件区分运行时依赖、外部 CLI/MCP、开发依赖和可选能力。不是所有条目都需要通过 `pip` 安装。

## 运行时基础

| 依赖 | 用途 | 必需 |
| --- | --- | --- |
| Python >= 3.10 | 项目运行；使用 `dataclass(slots=True)` | 是 |
| 网络访问 | 腾讯行情、iFinD MCP、MiMo API、飞书 CLI | 是 |
| Asia/Shanghai 时区数据 | A 股交易时段调度 | 是，系统通常自带 |
| SQLite | 推荐、决策、通知记录 | Python 标准库 |

Python 包来自 [requirements.txt](requirements.txt)：

| 包 | 用途 |
| --- | --- |
| `requests>=2.31` | 腾讯 HTTP 接口、内置 iFinD MCP HTTP 客户端、企微/钉钉 webhook |
| `openai>=1.68,<3` | MiMo/OpenAI-compatible 最终门禁 |
| `python-dotenv>=1.0,<2` | 从项目 `.env` 加载配置 |

安装：

```bash
/home/mi/miniforge3/bin/python -m pip install -r requirements.txt
```

测试环境还需要 `pytest`：

```bash
/home/mi/miniforge3/bin/python -m pip install pytest
```

## Node.js 和飞书 CLI

| 依赖 | 用途 | 必需 |
| --- | --- | --- |
| Node.js >= 18 | 执行 `npx` 和飞书 CLI 安装器 | 使用飞书推送时必需 |
| npm/npx | 安装官方 CLI | 使用飞书推送时必需 |
| `@larksuite/cli@latest` | 以应用机器人身份发送群消息 | 使用 `--channels feishu` 时必需 |
| `lark-cli` | 安装后的 CLI 可执行文件 | 使用飞书推送时必需 |

安装：

```bash
npx @larksuite/cli@latest install
```

配置由 `.env` 控制：

```text
FEISHU_CLI_PATH=lark-cli
FEISHU_CLI_PROFILE=<机器人 profile>
FEISHU_CHAT_ID=oc_<群聊ID>
```

机器人至少需要发送机器人消息的权限，并且必须加入目标群聊。

## 内置 iFinD MCP

项目已经把 iFinD 客户端和参考文档移植到 `ifind/`，不需要再安装外部 skill 目录。

| 组件 | 说明 |
| --- | --- |
| `ifind/client.py` | 内置 JSON-RPC/MCP HTTP 客户端 |
| `data/ifind.py` | 项目数据增强适配器 |
| `ifind/SKILL.md` | iFinD 能力和调用约束 |
| `ifind/references/` | 股票、实时行情、板块、新闻等参考文档 |
| `IFIND_AUTH_TOKEN` | iFinD MCP 认证密钥，放在 `.env` |
| `IFIND_BASE_URL` | 默认 `https://api-mcp.51ifind.com:8643/ds-mcp-servers` |
| `IFIND_QUOTE_ENABLED` | 是否额外请求 iFinD 实时报价，默认 `false`；腾讯已作为实时行情主源 |
| `MONITOR_ARCHIVE_DIR` | 全量实时数据按日期归档目录，默认 `data/market_data` |
| `THEME_GROUPS_PATH` | 本地市场主题成员和别名配置，默认 `data/theme_groups.json` |
| `SHORT_SENTIMENT_STATE_PATH` | 最近 20 分钟短线情绪状态，默认 `data/short_term_sentiment_state.json` |

当前流程使用的 MCP 工具：

| MCP 服务 | 工具 | 用途 |
| --- | --- | --- |
| `stock` | `stock_highfreq_quotes` | 实时价格、涨跌幅、成交量、成交额、换手率、量比 |
| `stock` | `get_stock_performance` | 主力资金、换手率、RSI、MACD 等技术/资金指标 |
| `stock` | `get_stock_info` | 行业和概念 |
| `news` | `search_news` | 新闻语义检索和情绪摘要 |

客户端还保留 `fund`、`index`、`bond`、`future`、`global_stock`、`edb`、`enterprise` 和 `law` 服务路由，后续可按模块扩展，当前推荐流程不会自动调用它们。

## 消息面 Research Skill

项目内置 `skills/a-share-news-research/` 作为消息检索和标准化契约。它可以由 Codex、MCP 或其他受控检索器执行，输出 `NEWS_RESEARCH_PATH` 指定的 JSONL；监控程序只负责读取、校验、过滤和归档，不会因启用此 skill 而自动调用 iFinD。

```text
NEWS_RESEARCH_ENABLED=false
NEWS_RESEARCH_PATH=data/news_research.jsonl
NEWS_RESEARCH_LIMIT=5
NEWS_RESEARCH_MAX_AGE_SECONDS=86400
NEWS_RESEARCH_COMMAND=
NEWS_RESEARCH_TIMEOUT=60
NEWS_RESEARCH_MAX_SYMBOLS=8
NEWS_RESEARCH_REFRESH_SECONDS=900
```

当前 MiMo API 没有 Codex skill 工具调用接口，因此消息 skill 在 MiMo 之前运行，MiMo 只消费 `news_evidence`。详见 `skills/a-share-news-research/SKILL.md` 和其 `references/evidence-schema.md`。

市场联动信号由项目本地的 `features/theme.py` 直接计算，不需要额外包、MCP 或 API。它与 `news_evidence` 分开存储，并输出到每日 `theme_signals.jsonl`。

龙头点火和板块扩散由 `features/short_term_sentiment.py` 基于腾讯分钟级监控快照计算，同样不需要额外依赖或外部请求。

## MiMo / OpenCode

MiMo 不需要本地模型或 GPU。项目通过 OpenAI-compatible SDK 读取 OpenCode provider：

```text
MIMO_MODEL=xiaomi/mimo-v2.6-pro
MIMO_EXPECTED_MODEL=mimo-v2.6-pro
MIMO_OPENCODE_CONFIG=~/.config/opencode/opencode.json
MIMO_OPENCODE_PROVIDER=Mify-Xiaomi
```

要求 OpenCode 配置中存在对应 provider、API base URL 和密钥。项目不会把 OpenCode 密钥复制进 `.env`、快照或 SQLite。

## 开发和运维 Skill

这些是 Codex/本地智能体使用的工作流说明，不是 Python 运行时包：

| Skill | 作用 | 运行时是否必需 |
| --- | --- | --- |
| `stock-discovery-analysis` | 资金流、低误报筛选、板块和 Mimo 分析方法 | 否；用于开发和迁移约束 |
| `ifind/SKILL.md` | 项目内置 iFinD MCP 调用规范 | 否；已随项目提供，扩展 iFinD 时应遵循 |
| `lark-shared` / `lark-im` | 飞书认证、群聊和消息操作参考 | 否；飞书 CLI 运行时由 `lark-cli` 执行 |
| `openai-docs` | OpenAI SDK/API 配置参考 | 否；仅用于开发维护 |

## 可选 SemIf / OpenJEV

默认 `DECISION_PROVIDER=mimo`，不需要安装 SemIf、本地模型、PyTorch 或 GPU。

只有切换为：

```text
DECISION_PROVIDER=semif
SEMIF_SOURCE_PATH=<SemIf源码目录>
```

才需要按 OpenJEV/SemIf 项目要求安装其 Python、PyTorch、Transformers 和模型依赖，并准备本地模型权重。SemIf 加载是延迟执行的，不应为了默认 MiMo 流程提前安装大型本地模型环境。

## 可选通知渠道

企微和钉钉不需要额外 Python 包，使用 `requests` 调 webhook：

```text
WECOM_WEBHOOK_URL=<企业微信机器人 webhook>
DINGTALK_WEBHOOK_URL=<钉钉机器人 webhook>
```

飞书优先使用 `lark-cli`；只有未配置 `FEISHU_CHAT_ID` 时才使用 `FEISHU_WEBHOOK_URL` 回退。

## 最小验收

```bash
cd /home/mi/PycharmProjects/a_stock_decision_monitor
/home/mi/miniforge3/bin/python -m scripts.check_config
/home/mi/miniforge3/bin/python -m pytest -q
```

外部服务连通性测试应使用小范围单股票，不要直接对全市场逐股请求 iFinD 或 MiMo。
