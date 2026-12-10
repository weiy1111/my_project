# TODO

## P0: MVP hardening

- [x] 定义行情、特征、推荐、决策、通知领域模型
- [x] 腾讯实时行情 Provider
- [x] 腾讯行情批量扫描全市场热门股票池和科创板过滤
- [x] 生成版本化 MarketSnapshot 中间文件
- [x] 生成 recommendation_input.jsonl 合并输入
- [x] 推荐算法支持从 MarketSnapshot 离线回放
- [x] 可重复的低误报基线评分
- [x] 技术面/情绪面/风险分离的基线推荐算法
- [x] 腾讯日 K 指标增强（MA/RSI/收益率/量比）
- [x] 腾讯行情推导资金流代理并标记 estimated
- [x] 全市场上涨比例和平均涨跌幅情绪指标
- [x] 腾讯能力边界标记：个股行业/概念暂不可用
- [x] 板块上涨比例、平均涨跌幅和板块热度聚合
- [x] 腾讯能力边界标记：个股新闻/公告暂不可用
- [x] 板块涨停/跌停数量和扩散度
- [x] 规则决策 Provider
- [x] SQLite 推荐、决策、通知记录
- [x] CLI 通知和飞书/企微/钉钉 Webhook 适配器
- [x] 飞书官方 lark-cli bot 群消息适配器
- [x] 股票级信号去重和冷却
- [x] 增加交易时间段调度和盘前/盘后竞价观察窗口
- [ ] 增加结构化日志和服务健康状态
- [x] 接入板块名称/行业分类数据并参与推荐解释
- [x] 增加可选 iFinD MCP 增强适配器（实时指标、资金流、概念和新闻）
- [x] 用有效 iFinD 密钥完成线上字段连通性验证并校准自然语言指标映射

## P1: Recommendation quality

- [x] 接入独立日 K 线特征 Provider（MA5/MA10/MA20/MA60、RSI、收益率和量比）
- [x] 将历史技术特征与实时技术代理合并评分
- [x] 接入腾讯行情资金流代理特征
- [x] 增加板块涨跌家数、涨停/跌停扩散度和板块热度
- [x] 增加低误报 gate 和 reject reasons
- [x] 增加新闻/公告风险特征
- [ ] 增加算法配置版本和权重持久化
- [ ] 增加历史回放及次日/3日/5日收益评估

## P2: GPT / Jev / SemIf

- [x] 确认 SemIf（OpenJEV 开源实现）是本地模型推理器，不是远程 Jev API
- [x] 定义 Jev DecisionProvider 适配边界
- [x] 实现 SemIf 本地模型 adapter
- [x] 实现 GPT API 最终通知门禁（严格 JSON、超时、有限重试、失败关闭）
- [x] GPT 调用前增加本地预检，拒绝候选不产生 API 费用
- [x] 保存 SemIf 原始概率、门禁状态、权重和模型元数据到 SQLite 决策 raw
- [ ] 增加跨请求 circuit breaker
- [ ] 用自有历史样本验证 Brier、ECE 和阈值稳定性
- [x] 低置信度或 SemIf 不可用时失败关闭，不推送

## P3: Operations

- [ ] 接入飞书卡片消息
- [ ] 增加 webhook 签名校验支持
- [ ] 增加失败重试队列和死信记录
- [ ] 增加 Prometheus/简单健康接口
- [ ] 增加 Docker/conda 部署文档
