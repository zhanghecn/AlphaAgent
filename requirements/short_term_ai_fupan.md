# AI 短线推荐（龙头接力复盘）与短线页清理契约

## 1. 短线研究页结构（`/short-term`）

- 顶层只保留两个页签：
  - `AI 短线推荐`（默认落地，`research` 缺省或 `research=ai`），渲染 `AiFupanPage`；
  - `高位接力`（`research=high-relay`），子视图参数 `view` 沿用原高位接力约定。
- 旧书签 `?research=overview/j12/fanbao/erbo` 一律无 404 回落 `AI 短线推荐`。
- 一接二（`j12` / `first_relay` / `/api/first-relay`）与断板反包（`fanbao` / `fbb` / `/api/fanbao`）产品代码、页面、API、调度批次、定时扫描与专属测试全部移除，不做备份；遗留数据表经 `legacy_product_cleanup.LEGACY_TABLES` 在 `create_schema` 时 `DROP TABLE IF EXISTS ... CASCADE` 单向清理，DB 中旧 `sync_job_definitions` / `sync_batch_schedules` 行由 `RETIRED_DEFAULT_JOB_IDS` / `LEGACY_DEFAULT_BATCH_SCHEDULE_IDS` 在 seed 时删除。
- 高位接力原复用的 `first_relay.execution`（`limit_10pct`/`trigger_9pct`/`open9_entry`）逐字迁移到 `alphaagent/server/services/high_relay/open9.py`，判定口径零改动。

## 2. 报告生成机制

- 运行时：后端容器内子进程调用 `pi`（`@earendil-works/pi-coding-agent`），模型 `SUB2API_MODEL`（默认 `k3.2-flash`），网关 `SUB2API_BASE_URL`（默认 `http://sub2api.yantiandao.com`），密钥 `SUB2API_API_KEY` 仅来自环境变量（本地放 gitignored `.env`），运行时写入数据卷内的独立 agent 目录（`0600`）。
- 思考模式：`compat.forceAdaptiveThinking: true` + `thinkingLevelMap.off: null`，请求不发送 `budget_tokens`、不发送 `thinking: disabled`。
- 工具白名单：10 个只读取数工具（`lianban_review`, `limit_pools`, `stock_bars`, `stock_quotes`, `stock_announcements`, `stock_lhb`, `stock_candidates`, `sector_fund_flow`, `pre_reversal_pool`, `news_search`），不给 `bash/edit/write`；`stdin=DEVNULL` 防阻塞，独立进程组超时（默认 1500s）整组终止。
- 模板参数：`/daban-fupan YYYY-MM-DD`，提示词内通过 `${1:-未指定}` 接收基准日。
- 落库校验：正文需 ≥1500 字、含首行「数据截至」、`## 1.`～`## 7.` 七节与固定风险提示尾句，否则记为 `failed`（不冒充成功报告）。
- 并发控制：`ai_shortline_reports` 以 `trade_date` 为主键，`ON CONFLICT ... DO UPDATE ... WHERE` 原子抢占 `running` 状态（超过 30 分钟未完成视为僵死可接管）。

## 3. 调度与兜底

- 常规批次 `ai_fupan_1835`：cron `35 18 * * 1-5`，执行 job `ai_daban_fupan`，目标日期为最新完整日线交易日（未强制重算已有成功报告）。
- worker 内 `_start_ai_fupan_reconcile` 线程：每 30 分钟自检（首轮延后 10 分钟），仅在北京时间周一~周五 17:30 后且最新完整交易日无成功报告、无在跑任务、`attempts < 3` 时自动补跑。

## 4. API 契约（前缀 `/api/short-term-ai`）

统一 `{success, data, error, request_id}` 包络；写操作遵循网关 `PublicReadOrAuth` 规则（匿名只读模式下需管理员 JWT，否则网关返回 401/403）。

- `GET /reports?limit=60` → `{ items: ReportMeta[], running: ReportMeta|null, latest: Report|null }`（`items` 仅含已成功报告、不含正文）。
- `GET /reports/latest` → `{ report: Report|null, running: ReportMeta|null }`。
- `GET /reports/{trade_date}` → `{ report: Report|null }`（日期非法返回 400）。
- `POST /reports/generate` body `{"trade_date": "YYYY-MM-DD"|null, "force": bool}`：
  - 202 `{ trade_date, status, already_running, triggered }`（已在跑或已成功且未 force 时不重复触发）；
  - 503 未配置 `SUB2API_API_KEY` 或环境缺少 `pi` / 扩展文件。

数据结构：
- `ReportMeta`: `trade_date, status(running|succeeded|failed), source, model, attempts, as_of, summary, picks[], duration_seconds, usage, error, started_at, finished_at`。
- `Report` = `ReportMeta` + `report_md`。
- `picks[]` 元素：`{ kind("主选 1"|"主选 2"|"替代标的"), name, code, vt_symbol, role, score, limit_price, auction_range }`，由第 4 节表格解析（空仓计划时为空数组，前端展示空仓提示并仍展示全文）。

## 5. 精炼输出、历史交割单与执行轨迹（2026-12-29 第二轮迭代）

- **精炼输出**：pi 调用额外传 `--append-system-prompt CONCISE_APPEND_PROMPT`（不改 `.pi/prompts/daban-fupan.md` 主纪律），要求正文 2200～3500 字（硬上限 4200 字）、保留 7 节标题与固定尾句、第 1 节含 `**一句话结论**：`（≤80 字）、第 4 节保留五列解析表头且每票执行要点 ≤4 行。前端在「推荐报告」子页签展示精炼推荐卡片与正文。
- **历史交割单**：表 `ai_shortline_trades`（主键 `d_date, vt_symbol, kind`）存推荐快照；每次报告成功和每次查询 `get_ledger()` 都会从全部 `succeeded` 报告幂等重建快照（不留旧改票残行）。收益不落库固化，查询时实时读 `stock_daily_bars` 按零未来函数口径复算（非一字触 B 即按 B 成交；开盘一字需盘中开板才成交，全天一字未开板与盘中未触 B 均记未成交；卖出复用高位接力 `exit_rules.e3_exit`；不含手续费滑点）。列表首列主日期为买入日 `buy_date`，附 T 日开/高/低/收、结构徽章（连板/反包/首板，由 D 日 lbc 与近 10 日涨停记录机器分类）与分组统计。前端子页签「历史交割单」（`?view=ledger`）提供全部/仅主选切换与汇总指标。
- **执行过程**：表 `ai_shortline_runs`（每次执行一条，含失败/超时/退出码/token 用量/work_dir 路径）与 `ai_shortline_run_events`（思考、工具入参 JSON+返回预览+耗时+is_error、正文、状态、错误事件）。运行期间后台 tail 线程每 2 秒从 `pi.jsonl` 字节偏移增量入库，结束后最终 flush，因此失败和超时也保留现场。
- **新增 API**：
  - `GET /api/short-term-ai/ledger?limit_days=120&rule=strict&sell=e3` → `{ rule_note, rule, sell, summary, main_summary, items }`（前端交割单页面固定唯一口径 `rule=strict&sell=e3`，不提供口径切换按钮：买入零未来函数口径：只用盘中价格轨迹（最高≥B 且最低<B）判定成交，不看竞价区间、不用收盘是否封死/全天炸板次数/末封时间/收盘换手决定成交（买入后当天炸板亏损如实计入）；卖出复用高位接力 `exit_rules.e3_exit`。后端保留 `rule`/`sell` 参数仅作调试；item 首列主日期为买入日 `buy_date`，另附复盘日 `d_date`）
  - `GET /api/short-term-ai/runs?limit=30&trade_date=YYYY-MM-DD` → `{ items: Run[] }`
  - `GET /api/short-term-ai/runs/{run_id}` → `{ run, events }`（不存在 404）
- 前端「推荐报告 / 历史交割单 / 执行过程」子页签 URL 参数：`/short-term?view=ledger`、`/short-term?view=trace[&run=<id>]`。


## 6. 取数 SOP、历史截断与硬规则复核（2026-12-29 第三轮迭代）

- **日期解耦**：提示词 `0.1` 区分接口抓取时间 `as_of` 与复盘基准日 D；指定 D 时锁定 D=≤参数日最近交易日，所有池/深查工具显式传 `date=D`，T/T+1 从 D 向后顺延。
- **扩展历史截断（防未来函数）**：
  - `limit_pools(date=D)` 当 D < 今天时，`overview` 的昨日涨停均/中位涨、断板大面/跌停改由 `prevZt` 个股 D 日真实日K计算（不再用当日实时现价），`turnover_sh_sz.today_yi` 取 D 日指数成交额、`avg5_yi` 取 D 之前 5 日均值；东财池返回按股票代码去重（保留最大 `lbc`）。
  - `stock_candidates(..., date=D)` 与 `stock_bars(..., date=D)` 日K 只取 `d <= D` 计算结构与 `limit_up_next`；历史模式下 `stock_candidates` 将 `quote` 置空（附说明），公告与龙虎榜限定落款在 `[D-days, D]` 内。
- **固定三步 SOP**：第 1 轮并发 4 个市场工具（直接采用 overview 预计算指标）→ 第 2 轮一次 `stock_candidates`（≤12 只）→ 第 3 轮直接成稿（目标 3～4 工具回合、最多 5 轮）；公告无正文与无新闻源的降级规则、标签冲突一句话处理写进提示词 `0.0`。
- **代码硬规则复核（落库前）**：`parser.validate_picks_hard_rules` 检查主板 60/00、非 ST/非退、评分 ≥80、打板价 B == D 收×1.10（Decimal ROUND_HALF_UP，D 收读 `stock_daily_bars`）、空仓/开关关闭结论与名单一致、总数 ≤3；不通过在写报告前记 `failed` 并写入 `error` 事件到执行轨迹（不写交割单）。
- **交割单口径**：不使用竞价区间过滤、收盘是否封死、全天炸板次数或收盘换手率等未来数据决定买入成交；非一字盘中最高≥B 且最低<B 即按 B 成交，附 `t1_max_pct`/`t1_close_pct` 参考溢价。提示词买入触发统一为「非一字触板即买，回封仅用于开盘一字特例」。历史回放注意东财涨停池接口仅覆盖最近约 20 个自然日，超窗日期的 `limit_pools` 池列表会为空（模型仍可依赖 `lianban_review` 本地归档取数）。

## 7. 主线显式展示与历史批量复盘（2026-12-29 第四轮迭代）

- `ai_shortline_reports` 与 `ai_shortline_trades` 增加 `main_line` 字段（`parser.parse_main_line` 从第 3 节「绝对主线/相对主线」提取，旧报告读取时实时回退解析）；「推荐报告」推荐区顶部与「历史交割单」每行均展示主线方向。
- 交割单统计新增 `avg_t1_max_pct`（平仓样本 T+1 最高较 B 的平均溢价%），前端提供「全部推荐 / 仅看主选」联动的已平仓单利累计收益曲线（`buildEquityCurve` 按 `exit_date` 归集）。
- 历史补跑使用 `service.run_blocking(trade_date, source="backfill", force=True)`，与定时批次共用同一套截断取数、三步 SOP、代码硬规则复核和落库逻辑（东财 ZTPool 历史窗口实测约 20 个自然日，超窗日期池返回空）。
