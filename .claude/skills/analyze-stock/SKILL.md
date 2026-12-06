---
name: analyze-stock
description: 讲解与定位 daily_stock_analysis 仓库的股票分析逻辑（数据抓取、确定性趋势打分、LLM 决策仪表盘、后置护栏、大盘复盘）。用户询问「分析逻辑是什么」「怎么得出结论」或需要按现有链路修改分析行为时使用。
---

# Analyze Stock

规则真源：仓库根目录 [`AGENTS.md`](../../../AGENTS.md)。

- 输出语言：简洁中文。
- 产物策略：**默认直接在对话中输出**；仅当用户明确要求存档时写入 `.reviews/`（已在 `.gitignore`）。
- 不要凭记忆描述流程：结论必须能在下述 `path:line` 中找到对应实现。

## 核心结论（一句话）

技术规则引擎先做确定性打分兜底，LLM 结合新闻/基本面输出结论，最后护栏层把 LLM 的冲动建议拉回规则约束。规则分（`signal_score`）与 LLM 分（`sentiment_score`）是两套独立分数，不要混为一谈。

## Step 1: 主链路

```text
main.py run_full_analysis
  -> StockAnalysisPipeline.run            并发调度 + 预取
  -> StockAnalysisPipeline.analyze_stock  单股七步
  -> 报告渲染 / 历史入库 / DecisionSignal / 通知
```

- 入口：[main.py](file:///Users/hanter/opt/open/daily_stock_analysis/main.py#L1123) `run_full_analysis`（交易日过滤、持仓解析、个股 + 大盘编排）。
- 批量：[pipeline.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/core/pipeline.py#L4156) `run`：`MAX_WORKERS` 默认 3（防封禁），`PER_STOCK_TIMEOUT_SECONDS` 默认 300 做单股超时隔离，先做 `_prefetch_batch_data`。
- 单股：[pipeline.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/core/pipeline.py#L744) `analyze_stock`，异常只影响本股（返回 `None`）。

单股七步（与 `analyze_stock` docstring 一致）：

1. 日线入库，断点续传：目标交易日已有数据直接跳过（`has_today_data`），否则按 `days=30` 拉取并按交易日过滤未收盘 bar。
2. 实时行情（价格/量比/换手率）与筹码分布（获利比例、90% 集中度），失败降级不阻断。
3. 基本面聚合（资金流/板块/龙虎榜/公司事件），带 `budget_seconds` 预算。
4. 趋势规则分析（见 Step 2）。
5. 新闻情报检索（最多 5 次）+ 美股社媒情绪 + 历史情报上下文。
6. 组装上下文：实时、筹码、趋势、基本面、市场阶段、当日大盘上下文、跨资产、持仓、市场结构。
7. LLM 生成决策仪表盘（或走 Agent 路径），再做后置护栏与狙击价校验。

## Step 2: 确定性趋势打分（核心，不依赖 LLM）

实现：[stock_analyzer.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/stock_analyzer.py#L211) `StockTrendAnalyzer.analyze`。

- 数据门槛：少于 20 根 bar 直接判「数据不足」；不足 60 根时 `MA60` 用 `MA20` 代替。
- 逐项计算：均线排列 → 乖离率 → 量能 → 支撑压力 → MACD(12/26/9) → RSI(6/12/24)。
- 趋势 7 档：强势多头 / 多头 / 弱势多头 / 盘整 / 弱势空头 / 空头 / 强势空头。
- 量能 5 档：当日量 ÷ 5 日均量，`<0.7` 缩量、`>1.5` 放量；缩量回调（`SHRINK_VOLUME_DOWN`）得分最高。
- 乖离率：`(Close - MA5) / MA5`，阈值取 `BIAS_THRESHOLD`（默认 5%）；`STRONG_BULL` 且趋势强度 ≥ 70 时阈值放宽 1.5 倍；乖离过大扣分并记「严禁追高」。
- 支撑判定：价格距 MA5/MA10 在 2% 内视为有效支撑。

打分权重（[_generate_signal](file:///Users/hanter/opt/open/daily_stock_analysis/src/stock_analyzer.py#L586)）：

| 维度 | 满分 | 说明 |
|---|---|---|
| 趋势 | 30 | 强势多头 30 / 多头 26 / 弱势多头 18 / 盘整 12 / 弱势空头 8 / 空头 4 / 强势空头 0 |
| 乖离率 | 20 | 回踩买点高，追高仅 4 分 |
| 量能 | 15 | 缩量回调 15、放量上涨 12、放量下跌 0 |
| 支撑 | 10 | MA5、MA10 各 5 分 |
| MACD | 15 | 零轴上金叉 15，死叉/下穿零轴 0 |
| RSI | 10 | 超卖 10、超买 0 |

信号生成不是纯按分数：`signal_key_for_score(score)` 取档后还要用趋势状态二次门控 —— 只有多头/弱势多头才可能给「买入」，盘整降为观望，空头直接给「强烈卖出」。档位真源见 [decision_scale.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/schemas/decision_scale.py#L25-L31)。

补充量化快照：同一次 `analyze` 末尾调用 [compute_quant_factors](file:///Users/hanter/opt/open/daily_stock_analysis/src/quant_factors.py#L273)，产出布林带收口、Donchian、ATR 止损/2R 止盈、KDJ、ADX、OBV 背离、MFI、ROC、60 日回撤、Sharpe。**该结果只作为 LLM 输入，不改变 `signal_score`**。

## Step 3: LLM 决策仪表盘

实现：[analyzer.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/analyzer.py#L4681) `GeminiAnalyzer.analyze`，Prompt 组装见 [`_format_prompt`](file:///Users/hanter/opt/open/daily_stock_analysis/src/analyzer.py#L5044)，输出结构见 [系统提示词](file:///Users/hanter/opt/open/daily_stock_analysis/src/analyzer.py#L2397)。

输出为固定 JSON：`core_conclusion` / `data_perspective` / `intelligence` / `battle_plan` / `phase_decision`，落到 `AnalysisResult.dashboard`。

统一评分口径（[canonical decision scale](file:///Users/hanter/opt/open/daily_stock_analysis/src/schemas/decision_scale.py#L34-L43)）：

| sentiment_score | 信号 | action | decision_type |
|---|---|---|---|
| 80-100 | 强烈买入 | buy | buy |
| 60-79 | 买入 | buy | buy |
| 40-59 | 观望 | watch | hold |
| 20-39 | 减仓 | reduce | sell |
| 0-19 | 卖出 | sell | sell |

分数与最终 `action` 不一致时，必须在 `guardrail_reason` 或 `dashboard.decision_stability.reason` 写明降级原因。

LLM 不可用（未配 Key、后端不可用）时返回 `success=False` 的兜底结果（50 分 / 持有 / 低置信），不抛异常中断批量。

## Step 4: 后置护栏（LLM 输出不可直接采信）

在 [pipeline.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/core/pipeline.py#L1275-L1311) 依序执行：

1. [stabilize_decision_with_structure](file:///Users/hanter/opt/open/daily_stock_analysis/src/analyzer.py#L1468)：资金流不可用或方向不支持、价格破支撑、逼近压力位时，把买入降级为持有/观望并写原因。
2. `apply_phase_decision_guardrails`：按市场阶段（盘前/盘中/午间/尾盘/盘后/非交易日）约束「今日走势已发生」类表述与立即行动建议。
3. `apply_daily_market_context_guardrail`：用当日大盘结论二次修正个股结论。
4. `validate_sniper_price_sanity`：校验理想买点/次优买点/止损/目标位与均线、支撑压力是否自洽，方向反了会修正并告警。
5. 兜底补齐：`fill_price_position_if_needed`、`normalize_chip_structure_availability`、趋势结果回填 dashboard 字段。

## Step 5: 两条分析路径

- 普通路径（默认）：单次 LLM 调用。
- Agent 路径：命中 `AGENT_MODE=true`、请求携带 skills、或 `AGENT_SKILLS` 非 `all` 时自动切换（[pipeline.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/core/pipeline.py#L893-L903)）。
  - 编排：[orchestrator.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/agent/orchestrator.py#L1090) `_build_agent_chain`，`AGENT_ORCHESTRATOR_MODE` 默认 `standard`。
  - 链：`quick`=技术+决策；`standard`=技术+情报+决策；`full`=技术+情报+风控+决策；`specialist`=先跑基础链再按路由插入专家。
  - 技术 + 情报首波可并行；`AGENT_DEBATE_ENABLED=true` 时在高分歧/高信心买入场景追加多空辩论。
  - 策略库：[strategies/](file:///Users/hanter/opt/open/daily_stock_analysis/strategies) 下的 YAML（多头趋势、缠论、龙头、VCP 突破等），默认启用 [bull_trend.yaml](file:///Users/hanter/opt/open/daily_stock_analysis/strategies/bull_trend.yaml)。

## Step 6: 数据源可靠性

[DataFetcherManager](file:///Users/hanter/opt/open/daily_stock_analysis/data_provider/base.py#L647) 按优先级选择并自动 fallback，`CircuitBreaker(failure_threshold=3, cooldown_seconds=300)` 熔断；各源可用市场见 `_DAILY_MARKET_FETCHER_SUPPORT`，`*_PRIORITY` 环境变量可调顺序。单一源失败不阻断主流程，全部失败才返回失败。

## Step 7: 大盘复盘（独立链路）

[run_market_review](file:///Users/hanter/opt/open/daily_stock_analysis/src/core/market_review.py#L182) → [MarketAnalyzer.generate_market_review](file:///Users/hanter/opt/open/daily_stock_analysis/src/market_analyzer.py#L938)：指数行情 + 涨跌家数/涨跌停/成交额 + 行业概念排名 + 新闻，输出市场温度、市场状态、建议仓位、核心结论；报告尾部附结构化 JSON 附录供 Web 渲染，解析失败逐字段降级不中断。多区域时按市场顺序生成再合并。

## Step 8: 输出与落库

- 渲染：[report_renderer.py](file:///Users/hanter/opt/open/daily_stock_analysis/src/services/report_renderer.py#L121) + `templates/report_*.j2`。
- 入库：`save_analysis_history`（含 context snapshot），随后提取 DecisionSignal 用于后续回测与绩效评估。
- 通知：[NotificationService](file:///Users/hanter/opt/open/daily_stock_analysis/src/notification.py#L257) 多渠道路由，支持单股推送、合并推送（个股 + 大盘）。

## 排查与验证

```bash
python main.py --dry-run --stocks 600519      # 只取数不入 LLM
python main.py --debug --stocks 600519        # 单股全链路日志
python main.py --doctor                        # 配置/LLM/存储自检
python -m pytest tests/ -k "trend or analyzer or pipeline" -m "not network"
```

定位建议：分数异常先看 `signal_score` 与 `trend_status`（规则层），再看 `sentiment_score` 与 `guardrail_reason`（LLM + 护栏层），最后看 `dashboard.decision_stability`。
