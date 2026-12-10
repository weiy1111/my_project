# A-Share Decision Monitor

面向 A 股大科技股票的实时监控、候选推荐、决策和多渠道通知服务。

操作命令见 [OPERATIONS.md](OPERATIONS.md)，完整 Python/CLI/MCP/Skill 依赖见 [DEPENDENCIES.md](DEPENDENCIES.md)。

第一版链路：

```text
腾讯代码扫描 -> 腾讯行情热门候选池 -> 数据标准化 -> 可选消息 skill 证据 -> 基线评分 -> MiMo 门禁 -> 去重/冷却 -> CLI/飞书/企微/钉钉
```

项目刻意将行情、特征、推荐算法、决策模型和通知渠道拆开。Jev 接入只需要实现 `decision.base.DecisionProvider`，不会改变推荐或通知模块。

## 市场阶段面板

首页顶部显示市场阶段，点击进入 `/market-phase`（数据接口 `/api/market-phase`）。
原 `scripts.run_monitor` 启动命令不变，修改代码后需重启监控与网页进程。

- 阶段规则：熊市下跌、筑底观察、趋势修复、趋势扩张、高位分化、趋势转弱、震荡。以已收盘日线和已完成周线计算，候选阶段连续3个交易日才切换；盘中KDJ不用于确认牛熊阶段。
- 趋势分：MA60站上/斜率20+15分、MA120站上/斜率15+15分、MA250站上/斜率15+10分、周线条件10分；五指数等权。页面展开显示各项得分、规则阈值、持续天数和窗口内历史回放。规则尚未回测校准，分数不是上涨概率。
- 数据：指数快照保留最多1200根真实日K及成交量供阶段分析，原KDJ仍取最近320根；至少270根日线才能计算长期均线斜率。ETF按行业分组等权统计，去除宽基、风格和商品ETF；覆盖不足70%时不判断高位分化。
- 宽度：全代码扫描在热门股筛选前统计涨跌家数、涨幅中位数、等权平均涨幅和样本成交额，写入 `MONITOR_UNIVERSE_CACHE_PATH` 同目录的 `.breadth.json` 文件。标注是否含科创、样本量、行情日期与请求完成度；样本不含北交所。需完成至少一次新版本全代码扫描，指定 `--codes` 或休市时不会新采集宽度。
- 数据边界：指数抓取失败或过期暂停当前综合阶段判断；缺失的量能、行业或宽度明确标注。全市场MA60/MA120站上比例、新高新低及累积涨跌线尚无完整历史，不伪造数值。量能/涨跌家数是辅助证据，不参与趋势分。
- 市场阶段页还展示 TRIN（Arms Index）：总样本、上证市场代码样本、深证市场代码样本、创业板（30开头）和科创板（68开头）分别计算。公式为（上涨家数/下跌家数）÷（上涨成交额/下跌成交额），成交额使用同一轮行情源；TRIN<1 表示成交额相对偏向上涨，TRIN>1 表示相对偏向下跌。统计剔除北交所（4/8开头）、停牌/无成交、过期和重复代码，不参与牛熊阶段评分。当前行情扫描没有官方指数成分股文件，因此页面标注为代码范围宽基样本代理，不冒充沪深300等官方成分口径。

面板只读已有快照，不在页面加载时扫描全市场或触发消息。休市数据截止上一交易日；交易日历沿用 `MONITOR_TRADING_HOLIDAYS`。阶段持续天数是当前历史窗口内的确认天数，不代表从牛熊周期起点计时。

详情页的「本轮牛市起点至今的阶段K线」使用上证指数真实OHLC作价格参照、五指数综合阶段作背景，并提供分段起止日期和交易日数。监控抓取最多1200根历史，为长期均线预热；原KDJ仍使用最近320根。规则启动日取最近一次已确认扩张之前、上次熊市之后首次确认修复/扩张的日期，不等于行情最低点。缺少前期边界时只展示可用窗口并注明未定位起点；旧快照缺少OHLC时不生成虚假蜡烛。阶段按当时确认日分段，历史分化阶段还取决于可用ETF数据覆盖。

## 指数与 ETF 多指标卡片

市场阶段页的 TRIN 卡片另提供联合观察清单：成交额版 TRIN<1、上涨家数>下跌家数、对应指数收盘站上 MA5。只在同日有效收盘数据下判断，并区分今日收复和此前已站上；总市场不虚构唯一对应指数。低 TRIN 但跌多涨少明确提示分化，盘中、部分或过期数据暂停联合确认。条件满足仅表示进入观察，尚未回测验证，不等于买入或底部确认；不发送额外飞书消息。

首页“指数行情快照”每个指数增加今日条件建议：显示等待止跌、等待回踩、条件满足后小仓试仓或减仓观察，以及指数支撑位、MA5/MA10确认位、反弹压力位和失效参考。建议同时读取KDJ、RSI、趋势、威克夫和对应宽基TRIN；TRIN低但跌多涨少不会触发试仓。首页打开期间每30分钟重新读取市场快照并刷新建议，盘中预估和收盘确认分开标记；点位是指数点数，不自动换算成ETF价格，也不发送交易指令。

盘中若日线源只返回昨收，指数提供器使用腾讯5分钟数据（保留在小时聚合中的原始时间戳）补算当日日线预估。要求已收盘历史最新、开盘以来5分钟样本完整、行情时间有效；缺样或过期时仍暂停补算。网页另列预估K/D/J、参考点位的行情时间和价格源；建议优先使用日线预估K/D，趋势、RSI及威克夫仍以已收盘日线为依据，不把60分钟KDJ直接当日线。已有今日日线预估时优先保留原来源。

当指数建议进入“条件配合，等待回踩确认后小仓试仓”或“减仓观察”状态时，监控会通过已配置的 `feishu`/`feishu-cli` 通知发送指数提示。消息按指数、交易日、盘中预估/收盘确认和方向去重，30分钟刷新不会重复刷屏；数据过期或条件未齐时不发送。需要在启动命令中保留 `--channels console,feishu`，并提前配置 `FEISHU_CHAT_ID` + `FEISHU_CLI_PROFILE`，或 `FEISHU_WEBHOOK_URL`。

首页五个大盘指数及 `/etf` 的全部 ETF 卡片汇总日线 KDJ、RSI14、均线趋势和威克夫量价候选；展开后分别查看 K/D、RSI、威克夫价格结构、相对成交量图。图表支持逐日悬停和点击放大，新分图按需展开加载。

- RSI14 使用 Wilder 平滑，30/50/70 为观察参考。趋势由收盘与 MA20/MA60 排列及两条均线的5日斜率确定；上行趋势中的持续超买不直接作为卖出依据，下行中的超卖或金叉不直接认定底部。
- 威克夫是可解释的量价候选识别，不自动确认完整 A—E 吸筹/派发阶段。以此前40日有效区间、此前20日平均成交量及当日价格位置识别 Spring、UT、SOS、SOW，再观察缩量测试/Test、回踩/LPS。页面提供具体阈值、事件日期、依据和失效参考；历史计算只使用当时及之前数据。这些启发式阈值尚未经过收益回测校准。
- 新增 RSI 和威克夫只使用已收盘日线（15:05 后纳入当日），不混入60分钟数据；原 KDJ 的日线盘中预估仍以末端虚线展示。指数分图显示最近180日，ETF显示最近360日，计算保留更长窗口预热。
- ETF 各备用源保留真实成交量，量比按同源序列计算，避免直接比较不同来源的手数/份数。ETF成交量只代表产品场内交易活跃度，不等于成分股资金流或主力净流入。缺少量能时仍可展示 RSI，威克夫标为不可用；抓取失败或日期滞后时保留历史图、暂停当前总结。
- 原有 KDJ 排序和飞书通知条件保持独立。大盘完整图表保存在指数快照，个股快照只携带摘要，避免每只股票重复保存多份长历史。

重启原 `scripts.run_monitor` 进程后生效，无需新增启动参数。旧指数快照有真实日K时可直接补算；旧 ETF 缓存缺 OHLC/成交量时需成功更新一次才能补齐量价图。

## 数据与推荐的中间产物

每一轮数据输入会生成一个不可变 `MarketSnapshot`：

```text
data/snapshots/<run_id>/
├── manifest.json    # schema、时间、数量、来源、运行模式
├── universe.jsonl   # 本轮热门候选及热度排序信息
├── quotes.jsonl     # 腾讯标准化行情
├── recommendation_input.jsonl # 推荐模块的合并输入
├── news_evidence.jsonl # 消息 skill 证据（有消息时）
├── theme_signals.jsonl # 行情推导的板块/主题共振
└── short_term_sentiment.jsonl # 龙头点火、板块扩散与退潮
```

运行时还会按本地日期持续归档所有扫描数据：

```text
data/market_data/2026-09-23/
├── quotes.jsonl                # 每轮全量实时行情及已获取的增强字段
├── universe.jsonl              # 每轮热门股票池
├── recommendation_input.jsonl  # 每轮交给推荐算法的完整输入
├── news_evidence.jsonl         # 每轮消息来源和原文链接（有消息时）
├── theme_signals.jsonl         # 每轮去重后的市场主题信号
├── short_term_sentiment.jsonl  # 短线情绪时序信号
└── runs.jsonl                  # 每轮时间、运行 ID 和数量统计
```

`quotes.jsonl`、`recommendation_input.jsonl` 和 `news_evidence.jsonl` 是追加写入，同一天多次扫描不会覆盖之前的数据；每行包含 `run_id`、`observed_at` 和日期，后续可以按运行批次回放或导入分析工具。归档目录可通过 `MONITOR_ARCHIVE_DIR` 修改，默认是 `data/market_data`。

推荐算法只消费 `quotes.jsonl` 和 `universe.jsonl`，不直接调用任何行情供应商。历史快照可以独立重跑：

```bash
python -m scripts.run_once --from-snapshot data/snapshots/<run_id>
```

当天分时回测使用 `scripts.backtest_intraday` 顺序重放本地快照，并将结果保存到日期目录；它不调用最终模型或通知渠道：

```bash
python -m scripts.backtest_intraday --date 2026-09-24 --top 200 \
  --output data/market_data/2026-09-24/backtest_intraday.json
```

`recommendation_input.jsonl` 每行关联一只股票的行情和候选池信息，推荐模块优先消费它，不需要自己拼接多个数据文件。JSONL 适合当前每轮几百到几千只股票，方便检查、流式读取和回放；如果未来扩展到十万级行情，再增加 Parquet 适配器，不改变 `MarketSnapshot` 契约。

### 消息面 skill 桥接

消息检索 skill 位于 `skills/a-share-news-research/`。它不直接参与 MiMo API 调用，而是先把可验证的公告/新闻证据标准化为 `data/news_research.jsonl`，监控进程再将其放入 `quote.metadata.news_evidence`。开启方式：

```bash
export NEWS_RESEARCH_ENABLED=true
export NEWS_RESEARCH_PATH=data/news_research.jsonl
export NEWS_RESEARCH_LIMIT=5
export NEWS_RESEARCH_MAX_AGE_SECONDS=86400
```

文件不存在、消息过期或缺少来源时会安全降级；MiMo 只能引用输入中的来源、URL、发布时间和证据质量，不能自行补充外部事实。

新闻不是唯一的消息面证据。系统同时从当轮行情横截面计算板块宽度、强势股/涨停扩散、相对市场强度、领涨股和相邻轮次加速度，生成 `evidence_type=market_derived` 的 `theme_signals`。它可以在没有新闻时支持推荐，但 `catalyst_status=unverified` 时只表述“行情检测到板块共振，催化原因待核实”，不会把传闻或宏观事件写成已证实原因。`data/theme_groups.json` 可维护腾讯元数据未覆盖的地域或产业映射。

当消息 skill 没有返回有效证据时，系统仍会根据当轮热门股票横截面计算大盘代理状态：上涨比例、平均涨跌幅、中位数涨跌幅、涨跌停数量和强弱分布。结果写入 `recommendation_input.jsonl` 的 `market_regime`、`market_context_summary` 和 `market_advice` 字段，并展示在飞书消息中。该结果范围标记为 `hot_universe_proxy`，不是上证指数或全市场指数的官方数值；大盘偏弱时会提示降低追涨频率、等待止跌和板块宽度确认。

短线情绪模块进一步保留最近 20 分钟的快照，识别 `ignition`（单一龙头点火）、`diffusion`（跟随扩散）、`confirmation`（宽度和第二梯队确认）与 `exhaustion`（退潮）。只有达到置信门槛的扩散/确认会进入情绪评分；点火只记录，退潮只增加风险。系统只描述“龙头先加速、板块随后扩散”的时间关联，不把它表述为因果。

为了避免 300 只热门池的 5 分钟缓存错过点火，`data/theme_groups.json` 中的种子成员会常驻加入每轮腾讯行情请求。目前内置福建/海峡两岸、医药/创新药、粮食/种业三组；常驻成员与热门池合并去重，通常只增加一个腾讯批次，不会触发 iFinD。

内置 `scripts.news_cninfo_wrapper` 使用巨潮资讯正式公告，不调用东方财富或 iFinD。默认配置每 15 分钟只检查热度最高的 8 只候选。该来源覆盖公告事件，不等同于全网新闻或社交舆情；后两者应通过同一个 `NEWS_RESEARCH_COMMAND` 协议接入单独的搜索 MCP/CLI。

可以用 `/home/mi/miniforge3/bin/python -m scripts.run_news_research --force` 独立运行消息阶段；它默认读取最新行情快照，不会执行推荐、MiMo 或通知。

## 推荐算法 v2

当前基线在 `features/realtime.py` 和 `recommendation/baseline.py` 中实现，输出技术、情绪、流动性和风险四类分数：

```text
综合分 = 技术分 × 45% + 情绪分 × 35% + 流动性分 × 10% + (100 - 风险分) × 10%
```

技术分默认使用实时涨跌幅、开盘到现价方向、日内高低位位置；历史增强成功时，再融合 MA、RSI、收益率和量比。情绪分使用热门池热度、换手率、资金流、全市场上涨比例、板块/主题热度和新闻情绪。主题与行业热度共用一个有界权重槽，不会重复加分。实时涨幅超过 8%、日内波动过大、缓存行情、主力净流出或利空新闻等情况会增加风险分。

决策顺序是硬门槛优先：

1. 缓存数据只能进入 `人工复核`。
2. 涨跌幅只作为风险因子，不再单独限制推荐；下跌中的股票如果分时、日线、资金和板块结构显示承接，仍可进入 `观察`。
3. 风险分过高、结构证据不足或数据质量不够时，输出 `等待回踩` / `不追高`。
4. 技术分、情绪分、趋势结构和综合分同时达标，才输出 `观察`。

数据质量现在分层标记：`realtime`（只有实时行情）、`technical_core`（实时行情、日线和分时）、`technical_enriched`（再加至少一种有效增强数据）以及 `technical_full`（资金流、板块和消息均有效）。腾讯资金流仍保留为 `estimated` 审计字段，但不会作为真实主力流入参与加分；概念不可用时不再把“其他”当成真实板块热度。`estimated` 或 `unavailable` 不会被伪装成完整证据。

最终门禁默认允许 `technical_core` 进入 MiMo，由模型结合缺失证据做 `allow/review/reject`；仍会在本地硬拦截过期行情、成交额缺失、接近涨跌停和可验证重大负面公告。模型调用还要求候选在最近 5 轮中至少确认 3 次，并按每轮最多 3 只、单只 30 分钟冷却执行，冷却记录保存在 SQLite，避免实时轮询重复消耗模型额度。需要恢复最严格模式时设置 `DECISION_REQUIRE_TECHNICAL_SENTIMENT=true`。

当历史增强成功时，系统会对热度最高的候选同时补充腾讯日 K 和 1 分钟分时 K，并在输入中增加 `ma5/ma10/ma20/ma60`、`rsi14`、`ret5/ret20`、`volume_ratio`、`intraday_vwap`、`intraday_ret_from_open`、`intraday_volume_ratio`、`intraday_trend_score`、`main_net`、`main_pct`、板块上涨比例、涨停/跌停扩散度等字段。腾讯接口即使返回多个交易日，计算前也只保留最新交易日，并写入 `intraday_trade_date`；分时数据不可用时会明确标记 `intraday_quality=unavailable`，不会伪造实时证据。

行业和概念属于慢变化数据，系统会优先读取 `data/stock_sector_cache.json`，避免每分钟重复请求。首次迁移已有归档时可执行：

```bash
python -m scripts.build_sector_cache
```

盘前 `09:15-09:25` 还会启用独立的腾讯竞价输入：当普通行情没有有效最新价时，系统保留竞价参考价、前收、竞价量、观察时间和 `auction_price_source`，并在快照元数据中写入 `market_mode=auction`。竞价数据和开盘后实时行情分开标记，不会把竞价参考价伪装成正式成交价。

### 可选的同花顺 iFinD 增强

项目已内置 iFinD MCP 客户端和参考文档（`ifind/`）。运行时不再依赖 `/home/mi/下载/ifind-finance-data-1.5.0` 外部目录；客户端只从项目 `.env` 读取密钥，也不替换腾讯实时价格。默认只对已经选出的热门候选请求技术/资金指标（每批最多 5 只）、行业概念（每批最多 5 只）和限量新闻（默认 5 只）。iFinD 实时报价请求默认关闭，因为腾讯已是实时行情主源，且这样可以把免费 MCP 配额留给最终门禁所需的资金和概念证据；需要时可显式设置 `IFIND_QUOTE_ENABLED=true`。

```bash
export IFIND_ENABLED=true
export IFIND_AUTH_TOKEN='在 iFinD MCP 控制台生成的密钥'
export IFIND_AGENT_NAME=codex
export IFIND_NEWS_LIMIT=5
export IFIND_PERFORMANCE_ENABLED=true
export IFIND_QUOTE_ENABLED=false
```

iFinD 数据会写入同一条 `recommendation_input.jsonl` 的 `quote.metadata`：有效的主力资金字段标记为 `flow_quality=live`，行业/概念和新闻仅在解析到内容时标记为 `live`。认证失败、无权限、网络错误或自然语言查询无结果时标记为 `unavailable`，继续使用腾讯数据并保持门禁失败关闭。iFinD MCP 免费版并发上限较低，不建议对全市场逐股请求；应先由腾讯完成热门池筛选，再做增强。

## 快速开始

推荐使用 Python 3.10+ 环境：

```bash
cd /home/mi/PycharmProjects/a_stock_decision_monitor
/home/mi/miniforge3/bin/python -m scripts.run_once --codes 600519,000001
```

不传 `--codes` 时，系统用腾讯行情接口批量扫描沪深 A 股代码范围，按成交额、成交量和涨跌幅在本地选出热门候选。扫描结果只缓存腾讯来源；网络不可用且没有腾讯缓存时返回空候选，不会回退其他供应商。网络不可用时可以用夹具运行：

```bash
python -m scripts.run_once --fixture tests/fixtures/quotes.json --codes 600519,000001
```

持续监控（默认同时启动本地推送 dashboard）：

```bash
python -m scripts.run_monitor --universe-limit 300 --interval 60 --auction-interval 60
```

浏览器打开 <http://127.0.0.1:8765/>。首页按“符合推送要求”和“人工复核”展示成功推送过的股票卡片，卡片显示推送次数和最后推送时间；点击卡片可查看首次推送日期以来的日 K 走势和推送历史。需要只运行监控时增加 `--no-dashboard`；也可以用 `--dashboard-host` 和 `--dashboard-port` 修改监听地址和端口。独立启动 dashboard 仍可使用 `python -m scripts.run_dashboard`。

首页还会显示四个指数的收盘日 K 区域判断：上证指数（30%）、沪深 300（25%）、创业板指（25%）和科创 50（20%）。计算使用公开透明的 9 日 RSV/KDJ（初始 K、D、RSV 为 50），至少 60 根已完成日线后才给出状态；K、D 同时低于 20 或高于 80 连续 2 个交易日进入观察，最近 5 个交易日的区域记录叠加低位金叉/高位死叉用于确认。四个指数缺失、过期或日期不一致时暂停综合判断。日线在北京时间 15:05 后才纳入，节假日请通过 `MONITOR_TRADING_HOLIDAYS` 配置。指数环境只作为独立上下文，不直接增加个股评分或降低推送门槛。

科创 50 指数的监控与股票池的 `--include-star` 选项独立，即使股票扫描不纳入 688/689 股票，指数环境仍会采集 `sh000688`。

盘中还会读取四个指数的 5 分钟数据并聚合为 60 分钟 K 线，刷新时展示“盘中预判”和各指数的 K/D 值。盘中当前小时可能尚未收完，因此该状态只用于及时观察，页面会明确标注为盘中预判；收盘后的日线状态仍是正式确认结果。

持续监控只在以下请求窗口访问行情接口，其他时间会睡眠到下一窗口，不会产生行情、资金流或新闻请求：

| 时段 | 时间（北京时间） | 用途 |
| --- | --- | --- |
| 盘前集合竞价 | 09:15-09:25 | 竞价涨跌、成交量和热门度观察 |
| 上午连续竞价 | 09:30-11:30 | 实时扫描 |
| 下午连续竞价 | 13:00-14:57 | 实时扫描 |
| 收盘集合竞价 | 14:57-15:00 | 收盘竞价观察 |
| 盘后定价观察 | 15:00-15:05 | 创业板/科创板盘后价格观察 |

周末默认关闭。中国法定节假日可通过 `MONITOR_TRADING_HOLIDAYS=2026-10-01,2026-10-02` 配置；`--auction-interval` 可单独控制竞价/盘后观察频率；`--ignore-market-hours` 仅用于调试或离线夹具运行。

消息渠道通过环境变量配置：

```bash
export FEISHU_WEBHOOK_URL='https://open.feishu.cn/open-apis/bot/v2/hook/xxx'
export WECOM_WEBHOOK_URL='https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx'
export DINGTALK_WEBHOOK_URL='https://oapi.dingtalk.com/robot/send?access_token=xxx'
```

默认只输出 CLI。使用 `--channels console,feishu` 等参数选择渠道。

### 飞书 CLI 机器人

项目优先使用官方 `@larksuite/cli` 以应用机器人身份向指定群聊发送消息。安装：

```bash
npx @larksuite/cli@latest install
```

运行时配置：

```bash
export FEISHU_CLI_PATH=lark-cli
export FEISHU_CLI_PROFILE=cli_xxx
export FEISHU_CHAT_ID=oc_xxx
export FEISHU_CLI_TIMEOUT=20
```

机器人应用必须开通 `im:message:send_as_bot`；如果需要通过 CLI 枚举群聊，还需开通任一可用的群信息读取权限，例如 `im:chat:read`。机器人必须已经加入目标群。配置 `FEISHU_CHAT_ID` 后，`--channels feishu` 会优先使用 CLI；未配置时才回退到 `FEISHU_WEBHOOK_URL`。

发送命令由 `notification/feishu_cli.py` 封装，固定使用 `--as bot`、`--chat-id` 和事件幂等键。CLI 返回非零状态、无效 JSON 或 `ok != true` 时均记录为发送失败。

## MiMo API 最终通知门禁

默认使用 OpenCode 中 `Mify-Xiaomi` provider 的 MiMo API 作为推荐后的最后一道门禁。项目只读取
OpenCode 配置中的网关和密钥，不会把密钥复制到项目文件。MiMo 使用 Chat Completions 和严格
JSON Schema 返回 `allow`、`review`、`reject`；任何配置、网络、解析或模型校验失败都会关闭推送。

`allow` 会进入自动重点观察通知；`review` 会发送一条“人工复核提醒”到已配置的通知渠道，消息包含模型理由和复核建议，但不会标记为自动放行；`reject`、模型调用失败和本地硬门槛失败保持静默。

```bash
export DECISION_PROVIDER=mimo
export MIMO_MODEL=xiaomi/mimo-v2.6-pro
export MIMO_EXPECTED_MODEL=mimo-v2.6-pro
export MIMO_OPENCODE_CONFIG=~/.config/opencode/opencode.json
export MIMO_OPENCODE_PROVIDER=Mify-Xiaomi
export MIMO_TIMEOUT=60
export MIMO_RETRIES=1
export MIMO_MAX_TOKENS=1024
export MIMO_EXTRA_HEADERS_JSON='{}'
```

`MIMO_API_KEY` 和 `MIMO_BASE_URL` 仅用于显式覆盖 OpenCode 配置，默认留空。最终放行仍需同时满足
本地数据质量、风险、推荐动作、模型置信度和融合分门槛。

## GPT API 备用门禁

GPT Responses API 保留为备用 provider，不需要本地模型、GPU 或 SemIf 运行环境。模型严格返回 `allow`、`review`、`reject` 之一；只有 `allow` 且所有硬门槛同时通过时，股票才会进入飞书、企微或钉钉通知。

```bash
export DECISION_PROVIDER=openai
export OPENAI_API_KEY='<API key>'
export OPENAI_MODEL=gpt-5.2
export OPENAI_EXPECTED_MODEL=gpt-5.6-luna
export OPENAI_BASE_URL=https://api-router.evad.mioffice.cn/v1
export OPENAI_TIMEOUT=20
export OPENAI_RETRIES=2
export OPENAI_REASONING_EFFORT=xhigh
export OPENAI_EXTRA_HEADERS_JSON='{}'

export DECISION_MODEL_WEIGHT=0.70
export DECISION_BASELINE_WEIGHT=0.30
export DECISION_MIN_CONFIDENCE=0.70
export DECISION_MIN_COMBINED_SCORE=0.68
export DECISION_MAX_RISK_SCORE=45
export DECISION_REQUIRE_TECHNICAL_SENTIMENT=false
export DECISION_MIN_QUALITY_TIER=technical_core
export DECISION_MIN_QUALITY_SCORE=60
export DECISION_REJECT_LIMIT_MOVE=true
export DECISION_MODEL_COOLDOWN_SECONDS=1800
export DECISION_MODEL_MAX_CALLS_PER_CYCLE=3
export DECISION_MODEL_STABILITY_WINDOW=5
export DECISION_MODEL_STABILITY_MINIMUM=3
export DECISION_CORE_MIN_CONFIDENCE=0.85
export DECISION_CORE_MIN_COMBINED_SCORE=0.80
```

先执行本地硬门槛，只有基线动作是 `观察`、风险分不超过阈值且数据质量合格的候选才调用 GPT API，避免对明显不合格的股票产生调用费用。最终融合分为：

```text
combined_score = GPT confidence × 70% + 基线综合分 × 30%
```

当前调用使用 OpenAI Python SDK、Responses API、API Router、Bearer 鉴权和 `xhigh` reasoning effort。该网关通过请求别名 `gpt-5.2` 路由到实际模型 `gpt-5.6-luna`；Provider 会校验响应中的模型名，不符合 `OPENAI_EXPECTED_MODEL` 时失败关闭。Codex 自身托管的秘钥不会暴露给项目进程，需要显式设置 `OPENAI_API_KEY` 或 `CODEX_GATE_API_KEY`；如网关还需要额外请求头，可用 `OPENAI_EXTRA_HEADERS_JSON` 配置。

项目启动时会自动加载根目录 `.env`（已被 `.gitignore` 排除）。可以用以下命令安全检查配置状态，输出只包含布尔值，不会显示秘钥或 Webhook：

```bash
python -m scripts.check_config
```

GPT 的 `confidence` 是模型自评，不是经过统计校准的真实概率，因此它不能单独放行股票；`DECISION_MIN_CONFIDENCE`、融合分、风险分、数据质量和基线动作必须全部通过。API 未配置、超时、限流、服务错误或结构化结果解析失败时，系统失败关闭并禁止推送。请求 ID、token usage、模型判断、门禁参数和最终结果会保存在决策记录中，API Key 不会写入快照或数据库。

本地 SemIf 仍作为可选后备实现保留。未来具备本地模型后可设置 `DECISION_PROVIDER=semif` 并配置 `SEMIF_SOURCE_PATH`、`SEMIF_MODEL`、`SEMIF_REVISION` 和 `SEMIF_DEVICE`。不使用模型时可显式设置 `DECISION_PROVIDER=rule`。

## 设计约束

- 默认扫描所有行业的热门股票，不再局限于大科技股票池；默认排除 `688/689` 科创板代码，可用 `--include-star` 显式纳入。
- 推荐结果是研究辅助，不构成确定性买卖承诺。
- Jev 概率在完成自有数据校准前只能作为决策参考，不能直接触发真实交易。
- 行情、推荐、决策和通知均可单独替换和测试。

## 目录

- `data/`：腾讯全市场热门候选发现、行情标准化、缓存和 MarketSnapshot 中间产物
- `features/`：实时行情特征
- `recommendation/`：基线低误报推荐算法
- `decision/`：规则、Mock 和 Jev 适配接口
- `notification/`：Console、飞书、企微、钉钉
- `storage/`：SQLite 推荐、决策和推送记录
- `scripts/`：单次扫描与持续监控入口
