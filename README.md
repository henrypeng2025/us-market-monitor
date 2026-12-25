# us-market-monitor

美股战略趋势监控系统的数据管线：自动采集公开市场数据，按评分规则算出全部读数、风险等级、市场状态和报告判定，结果保存在本仓库，四份定时报告直接采用。

设计说明书见 Claude 文档「美股战略趋势监控系统 · 设计说明书」：https://claude.ai/artifact/CJKEtRz4X8P3348AhJJSY7

## 每样东西只在一个地方定

| 内容 | 以哪里为准 | 其他地方 |
| --- | --- | --- |
| 评分规则的数字（锚点、权重、阈值） | `monitor/rules.py`（程序执行的就是它） | 说明书"评分规则"标签页是给人看的说明，数字必须与之一致；`docs/design/评分规则_程序版.md` 由程序生成，用来逐项核对 |
| 每天的读数、风险等级、市场状态、报告判定 | `data/latest.json`、`data/history/readings.csv`（管线计算） | 报告和说明书"评分日志"原样抄录，不另算 |
| 每份报告写什么、怎么交付 | 四个定时任务各自的指令 | `docs/tasks/` 是指令的备份；说明书第 15 节只有分工和时间表 |
| 仓位档位表和上限表（用户自己定的仓位纪律） | `monitor/rules.py` 的 `POSITION_TIERS`、`POSITION`，由 `monitor/position.py` 查表 | 说明书"评分规则"页"仓位档位"一节；报告照 `brief` 的输出转述 |
| 设计思路、指标含义、局限 | 说明书主标签页 | `docs/design/` 是备份 |

改规则的顺序：改 `monitor/rules.py` 并升级 `RULES_VERSION` → `python tools/render_rules.py` → 改说明书"评分规则"标签页并写变更记录 → 跑测试 → 备份标签页。

## 运行时间

GitHub 的定时用 UTC，不随夏令时变化，还经常延迟，甚至整次漏掉（2026-12-04 的 9 个时间点只启动了 2 个）。所以每个时段留得很宽，每 15 分钟排一个时间点（补跑时段每 30 分钟），每次启动先由 `tools/should_run.py` 按实际的美东时间判断要不要运行。

| 时段（美东） | 用途 | 说明 |
| --- | --- | --- |
| 周一至周五 06:00–08:45 | 盘前报告（08:59） | 补跑时段：上一次运行不完整，或结果没有更新到上一个交易日（前一晚没跑成）时才跑；平时盘前报告用前一晚的结果 |
| 周一至周五 10:35–15:45 | 睡前报告（11:45） | 每天一次，尽量赶在睡前报告之前；前一交易日的 SOFR 和 ICE BofA 信用利差这时已公布，前一交易日的记录到此定格。晚到的运行赶不上睡前报告，但会把记录补齐 |
| 周一至周五 17:00–24:00 | 盘后报告（23:00；2026-12-08 起，原为 20:15） | 每天一次，尽量赶在盘后报告之前：当天收盘价、VIX、成分股宽度、认沽/认购比；不完整时由后面的时间点重跑（至少隔 40 分钟） |
| 周六 02:00–04:45 | 周度报告（04:59） | 补跑时段，条件同早上 |

美东 16:30 之前运行时，当天未收盘的日线不参与计算。国债收益率（2 年期、10 年 TIPS）在 FRED 上要到下一个交易日下午才公布，所以收盘后的读数用的是前一交易日的收益率，每个指标都带数据日期。

## 目录

```
monitor/
  rules.py        评分规则：指标、锚点、权重、硬触发、市场状态、报告判定的全部数字
  sources.py      FRED、Cboe 波动率指数、Yahoo 日线
  recent.py       最近几根日线的小缓存：Yahoo 这次给的日线比以前取到过的旧时，用以前取到的补上
  calendar_us.py  纽交所交易日历：判断数据应该更新到哪一天
  external.py     AAII、Cboe 认沽/认购比、Shiller CAPE、FactSet Earnings Insight、FINRA 融资余额（人工录入）、
                  道富 SPDR 基金的净值历史文件（每日份额，用来算 ETF 资金流）
  indicators.py   由原始数据算出每个指标的数值
  scoring.py      计分、覆盖率、风险等级与硬触发
  state.py        市场状态（逐日推算）
  judge.py        报告判定（涨跌、倾向、盘中验证、错误复盘、标签）
  position.py     仓位档位：按市场状态 × 风险等级查用户确认的上限表（不读持仓）
  r5.py           R5 下跌确认提示：从历史表逐日推算，只作提示，不改变档位
  observe.py      观察数据，只记录、不计分（latest.json 的 observations）：美元兑日元、CFTC 资管机构标普 500 期货净多头
  run.py          主程序
tools/
  report_tool.py  报告用：brief / premarket / intraday / logrow / changes / review / rescore
  should_run.py   定时采集的闸门
  add_manual.py   录入 FINRA 融资余额（周度报告用）
  render_rules.py 生成 docs/design/评分规则_程序版.md
  check_rules_doc.py 核对说明书"评分规则"页（备份的 PDF）与 rules.py 是否逐项一致
  gen_task_prompts.py 生成四个定时任务的指令文本（docs/tasks/）
  privacy_check.py   隐私检查（公开仓库里不能有财产、持仓、账户、密钥、身份信息）
  backup_doc.py、backup_report.py   说明书与报告的备份（要推送，只在有写入权限的对话里用）
  analyze_thresholds.py  2026-12-04 调整规则时用的取证分析
  analyze_flows.py       SPY 资金流指标的历史分布（定锚点的依据；dev 分支试跑时会运行）
  intraday_snapshot.py   盘中快照（睡前报告用；工作流 intraday.yml，结果在 intraday-data 分支，不参与评分）
  leveraged_flows.py     杠杆 ETF 资金流（周度报告用；工作流 leveraged.yml，从 ProShares、Direxion 官网的每日份额算净流入，
                         结果在 leveraged-data 分支，不参与评分）
data/
  latest.json             最新交易日的完整结果
  daily/                  每个交易日一份
  history/readings.csv    逐日读数历史（live=1 为当时的实时记录，live=0 为事后回填）
  manual/finra_margin.csv FINRA 融资余额
  cache/                  Cboe 与 FactSet 的解析缓存；recent_bars.json 是各代码最近 4 个交易日的日线（公开行情，成分股只有收盘价）
  logs/                   采集日志与取证分析结果
docs/design/   说明书备份      docs/tasks/   四个定时任务指令的备份      reports/   报告备份（定时任务对仓库只读，目前不写入）
```

## 改程序的做法

先推到 `dev` 分支：`.github/workflows/dev-test.yml` 会用真实数据跑测试和一次完整采集，结果只写回 `dev`，不影响 `main` 和四份报告。核对无误后再合并到 `main`。

## 本地运行

```
pip install -r requirements.txt pytest
python -m pytest -q
FRED_API_KEY=... python -m monitor.run
python tools/report_tool.py brief
```

FRED 密钥只存在仓库的加密设置 `FRED_API_KEY` 里。仓库只有公开市场数据，没有任何账户或持仓信息。

## 仓库是公开的

2026-12-05 起本仓库公开：定时报告任务每次运行都是新的云端会话，没有 GitHub 凭据，只能读公开仓库
（经过见 `docs/tasks/README.md`）。仓库里只有公开市场数据、评分程序、说明书备份和报告指令，没有账户和持仓。
FRED 密钥只存在仓库的 Actions 密钥里；自动流程只由定时和仓库所有者的推送触发。

## 隐私规则（用户 2026-12-05 要求）

用户的财产、持仓、账户和个人身份信息绝不能出现在任何公开的地方：本仓库的文件、提交历史、Actions 运行日志都算。

1. 资产、持仓、余额、成本、盈亏、账户号码、券商接口的 id 和密钥、邮箱、电话、证件号码，一律不进本仓库，也不打印到运行日志。
   将来接入券商持仓时，持仓数据只放在私有的地方；接口密钥只放在 Actions 密钥里，并且程序不打印持仓。
2. `tools/privacy_check.py` 自动检查：管线提交结果之前、备份脚本推送之前、测试里各跑一次，查出问题就停下，不提交、不推送。
3. 会改变"什么内容公开"的改动（新的数据来源、新的输出文件、新的日志内容），先告诉用户哪些会公开，用户同意后再做。

已经公开、用户决定保留的一般描述（所在城市、使用的券商、交易风格、仓位纪律的规则本身）里没有金额、号码或可识别身份的信息。
