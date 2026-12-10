# 操作手册

本文档描述 A 股实时监控项目的安装、配置、启动、回放和排障方法。

## 1. 运行前检查

项目目录：

```bash
cd /home/mi/PycharmProjects/a_stock_decision_monitor
```

当前项目要求 Python 3.10 或更高版本。工作区中可使用：

```bash
/home/mi/miniforge3/bin/python --version
/home/mi/miniforge3/bin/python -m pip install -r requirements.txt
```

如果项目根目录还没有 `.env`，再执行：

```bash
cp .env.example .env
```

不要覆盖已有 `.env`，其中包含本机认证配置。

## 2. 配置检查

```bash
/home/mi/miniforge3/bin/python -m scripts.check_config
```

输出只显示配置是否存在，不显示密钥。正式运行至少应确认：

```json
{
  "ifind_enabled": true,
  "ifind_auth_token_configured": true,
  "feishu_cli_profile_configured": true,
  "feishu_chat_id_configured": true,
  "mimo_opencode_config_exists": true
}
```

主要配置存放在 `.env`：

- `IFIND_ENABLED=true`：启用内置 iFinD MCP 增强。
- `IFIND_AUTH_TOKEN`：iFinD MCP 密钥。
- `DECISION_PROVIDER=mimo`：使用 MiMo 作为最终通知门禁。
- `MIMO_OPENCODE_CONFIG` 和 `MIMO_OPENCODE_PROVIDER`：读取 OpenCode 中的 MiMo 配置。
- `FEISHU_CLI_PROFILE`：飞书 CLI 的机器人 profile。
- `FEISHU_CHAT_ID`：目标群聊 ID，格式为 `oc_...`。
- `THEME_DETECTION_ENABLED=true`：启用由实时行情推导的板块/地域主题共振。
- `THEME_GROUPS_PATH=data/theme_groups.json`：维护本地主题别名和股票成员。

密钥、飞书 profile 和 webhook 只写入 `.env`，不要写入代码、快照、文档或 Git。

## 3. 飞书 CLI

首次安装官方 CLI：

```bash
npx @larksuite/cli@latest install
```

安装后确认可执行文件：

```bash
command -v lark-cli
lark-cli --help
```

机器人需要加入目标群聊，并拥有发送机器人消息的权限。项目发送消息时使用 `--as bot`、`--chat-id` 和幂等键；不要在项目中改用个人用户身份发送。

## 4. 单次扫描

扫描腾讯热门池，执行 iFinD 增强、推荐算法、MiMo 门禁，并尝试发送飞书消息：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_once \
  --universe-limit 300 \
  --channels console,feishu
```

只分析指定股票：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_once \
  --codes 600519,000001,300750 \
  --channels console,feishu
```

只在终端查看，不发送飞书：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_once \
  --universe-limit 100 \
  --channels console
```

输出快照会保存在：

```text
data/snapshots/<run_id>/
├── manifest.json
├── universe.jsonl
├── quotes.jsonl
└── recommendation_input.jsonl
```

## 5. 持续监控

推荐使用以下命令（会同时启动本地推送 dashboard）：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_monitor \
  --universe-limit 300 \
  --interval 60 \
  --auction-interval 60 \
  --channels console,feishu
```

网页地址为 `http://127.0.0.1:8765/`。如果端口已被占用，可改用 `--dashboard-port 8766`；只启动监控、不启动网页时增加 `--no-dashboard`。

网页首页的“指数环境”固定监控上证指数、沪深 300、创业板指和科创 50，权重分别为 30%、25%、25%、20%。指数数据采用腾讯公开日线接口的明确代码（科创 50 为 `sh000688`），盘中当天的未完成日线不会参与判断。盘中指数默认每 10 分钟刷新一次，并在每天 09:40 强制拉取一次四指数数据；可用 `INDEX_REFRESH_SECONDS` 调整。权重可由 `INDEX_WEIGHTS_JSON` 覆盖，但必须保留四个正权重。当前实现是可审计的 9 日 KDJ 区域规则，不宣称复刻图片中的专有指标公式。

科创 50 指数的采集与股票扫描是否使用 `--include-star` 无关；股票池可以按需排除 688/689，指数环境仍保留科创 50。

盘中指数区域会把腾讯 5 分钟数据聚合为 60 分钟 K 线，当前小时未完成时也会显示为“盘中预判”，用于及时观察金叉/死叉和超买超跌变化；它不会覆盖收盘日 K，也不会直接改变个股推送门槛。15:05 后日线重新纳入当日收盘数据，正式状态以日线为准。

规则要求至少 60 根已完成日线；综合底部观察要求至少两个指数连续超跌两日且加权低位强度达到 60，综合确认要求近期区域记录与加权交叉权重达到 50。数据抓取失败会保留缓存供页面查看，但缓存不会被标记为当前新鲜数据；四指数无法在同一交易日对齐时不输出综合方向。由于项目不依赖交易所日历库，法定调休和节假日请维护 `MONITOR_TRADING_HOLIDAYS`。

监控程序只在 A 股请求窗口访问行情和增强接口：盘前竞价、上午连续竞价、下午连续竞价、收盘竞价和盘后观察。非交易时段会等待到下一个请求窗口。

停止监控：

```text
Ctrl+C
```

## 6. 本地推送 dashboard

如果不启动监控，也可以在另一个终端单独启动 dashboard：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_dashboard \
  --host 127.0.0.1 \
  --port 8765
```

打开 `http://127.0.0.1:8765/`。页面从 `data/monitor.db` 读取成功推送记录，分为符合推送要求和人工复核两类；股票详情会按首次推送日期截取腾讯日 K 数据。停止 dashboard 使用 `Ctrl+C`。网络暂时不可用时，列表仍可打开，详情页会显示日 K 数据暂不可用。

调试时可忽略交易时段限制，但不建议长期使用：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_monitor \
  --codes 600519 \
  --channels console \
  --ignore-market-hours
```

## 6. 离线测试和历史回放

使用夹具验证推荐算法，不访问腾讯、iFinD、MiMo 或飞书：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_once \
  --fixture tests/fixtures/quotes.json \
  --codes 600519,000001 \
  --channels console
```

运行测试：

```bash
/home/mi/miniforge3/bin/python -m pytest -q
```

对已经生成的快照重新运行推荐和决策：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_once \
  --from-snapshot data/snapshots/<run_id> \
  --channels console
```

## 7. 数据和推送流程

```text
腾讯全市场扫描
  -> 热门候选池
  -> 腾讯实时行情和日 K
  -> 市场主题共振 / 可选消息 skill 证据 / iFinD 增强
  -> recommendation_input.jsonl
  -> 技术面与情绪面推荐
  -> MiMo 最终门禁
  -> 去重和冷却
  -> 飞书 CLI / 企微 / 钉钉 / Console
```

iFinD 失败时会标记 `unavailable` 并保留腾讯结果，不会伪造资金流、概念或新闻。MiMo 的本地硬门槛或 API 调用失败时默认关闭自动推送；MiMo 返回 `review` 时会发送人工复核提醒，其中包含状态、模型理由和具体复核建议，但不会作为自动重点观察信号。

### 7.1 市场主题信号

主题检测不依赖新闻。它使用当前热门池中同一板块/地域股票的上涨比例、强势股数、涨停扩散、相对市场涨幅、领涨股和相邻监控轮次加速度。默认配置：

```bash
export THEME_DETECTION_ENABLED=true
export THEME_GROUPS_PATH=data/theme_groups.json
export THEME_MIN_MEMBERS=3
export THEME_MIN_HEAT_SCORE=70
export SHORT_SENTIMENT_ENABLED=true
export SHORT_SENTIMENT_HISTORY_MINUTES=20
export SHORT_SENTIMENT_MIN_FOLLOWERS=2
export SHORT_SENTIMENT_IGNITION_RETURN_3M=2.0
export SHORT_SENTIMENT_IGNITION_AMOUNT_RATIO=1.8
export SHORT_SENTIMENT_MIN_CONFIDENCE=0.70
export SHORT_SENTIMENT_STATE_PATH=data/short_term_sentiment_state.json
```

腾讯公开行情没有稳定的地域/行业字段，因此 `data/theme_groups.json` 用于补齐重点主题成员。例如“福建/海峡两岸”可以同时由成员代码及“海峡两岸、福建自贸区、福建基建”等别名命中。该文件是慢变化本地配置，不产生 iFinD 请求。

`theme_signals` 是 `market_derived` 行情证据，不是新闻事实。没有可验证新闻不会单独导致 MiMo 拒绝；但在 `catalyst_status=unverified` 时，推送只会说明板块共振和“催化原因待核实”，不能归因为会晤、政策或传闻。

当消息 skill 没有可用新闻时，系统仍会生成大盘代理判断。`market_regime`、`market_context_summary`、`market_advice` 和 `market_relative_strength` 来自当轮热门池的上涨比例、平均/中位数涨跌幅、涨跌停与强弱分布，范围标记为 `hot_universe_proxy`。大盘偏弱时，飞书推荐和人工复核消息会给出控制追涨、等待止跌和板块宽度确认等建议；这些建议是风险提示，不是交易指令。

短线情绪状态默认保留最近 20 分钟，并原子写入 `data/short_term_sentiment_state.json`，监控进程重启后可以继续判断扩散链。`ignition` 不直接加分，`diffusion/confirmation` 达到置信阈值后才参与推荐，`exhaustion` 会增加风险。修改主题成员仍使用 `data/theme_groups.json`。

主题配置中的种子股票会在 300 只热门池之外常驻监控，以免热门池 5 分钟刷新间隔错过龙头点火。它们与热门池自动去重，当前配置约增加一个腾讯批量行情请求。

### 7.2 消息面 skill

消息 skill 的说明和 schema 在 `skills/a-share-news-research/`。由于 MiMo API 本身没有 Codex skill 工具接口，消息检索应在 MiMo 之前执行：将标准化 JSONL 写入 `data/news_research.jsonl`，再开启：

```bash
export NEWS_RESEARCH_ENABLED=true
export NEWS_RESEARCH_PATH=data/news_research.jsonl
export NEWS_RESEARCH_LIMIT=5
export NEWS_RESEARCH_MAX_AGE_SECONDS=86400
```

标准化示例：

```bash
/home/mi/miniforge3/bin/python skills/a-share-news-research/scripts/normalize_news.py \
  raw_news.jsonl -o data/news_research.jsonl
```

监控进程不会从标题推断不存在的事实；来源、URL 或时间缺失的记录只保留审计信息，不满足 MiMo 自动推送门禁。

需要每轮自动触发外部消息 wrapper 时，再显式配置：

```bash
export NEWS_RESEARCH_COMMAND="python tools/news_skill_wrapper.py"
export NEWS_RESEARCH_TIMEOUT=60
export NEWS_RESEARCH_MAX_SYMBOLS=8
export NEWS_RESEARCH_REFRESH_SECONDS=900
```

wrapper 从 stdin 读取候选股票 JSON 数组，向 stdout 输出标准化消息 JSONL。命令为空时不会执行外部程序。默认只请求热度最高的 8 只，并在 15 分钟内复用证据，避免一分钟一次重复搜索。

项目已提供不依赖东方财富和 iFinD 的巨潮正式公告 wrapper：

```bash
export NEWS_RESEARCH_COMMAND="/home/mi/miniforge3/bin/python -m scripts.news_cninfo_wrapper --limit 5 --workers 4 --timeout 10"
```

它使用巨潮公开股票 `orgId` 映射查询正式公告，并把原文 PDF、发布时间和事件分类交给 MiMo。股票映射缓存为 `data/cninfo_stock_map.json`，默认一天刷新一次。

只运行消息阶段、不调用 MiMo 和飞书：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_news_research --force
```

指定股票测试：

```bash
/home/mi/miniforge3/bin/python -m scripts.run_news_research \
  --codes 301699,600664 --force --json
```

### 7.3 当日分时回测

使用当天已经归档的腾讯快照，按时间顺序重建当日分时和短线情绪状态；不会调用 MiMo、发送飞书或写入监控 SQLite：

```bash
/home/mi/miniforge3/bin/python -m scripts.backtest_intraday \
  --date 2026-09-24 \
  --top 200 \
  --output data/market_data/2026-09-24/backtest_intraday.json
```

回测中的 `candidate_count` 是通过本地推荐和稳定性门槛、等待最终模型门禁的次数，不等同于已推送数量。`forward` 字段只用于事后评估 5/15/30 分钟及收盘表现，不能作为盘中决策输入。

## 8. 常见问题

### iFinD 返回 401

确认 `.env` 中 `IFIND_AUTH_TOKEN` 是正式 MCP 密钥，并确认：

```bash
/home/mi/miniforge3/bin/python -m scripts.check_config
```

`ifind_auth_token_configured=true` 只表示存在值，不能替代线上权限验证。

### 飞书发送失败

检查 `lark-cli` 是否在 PATH 中、profile 是否属于目标机器人、机器人是否已加入群聊，以及 `FEISHU_CHAT_ID` 是否为 `oc_...` 群聊 ID。

### MiMo 不推送

检查 OpenCode 配置文件和 provider 名称。推荐先使用 `--channels console` 查看推荐、数据质量和门禁结果，再决定是否启用飞书。

### 需要临时关闭外部服务

```bash
IFIND_ENABLED=false DECISION_PROVIDER=rule \
  /home/mi/miniforge3/bin/python -m scripts.run_once \
  --codes 600519 --channels console
```

这只对当前命令生效，不修改 `.env`。

## 9. 安全边界

本项目是研究辅助和消息提醒系统，不是自动交易系统。推荐、MiMo 判断和飞书消息都不能替代人工复核。不要把密钥提交到 Git，不要把 `data/snapshots/` 中的敏感字段上传到公共位置。
