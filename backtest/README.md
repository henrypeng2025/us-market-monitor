# 第三期：回测与校准

用管线现有的计分规则（`monitor/`，一行不改）把 1990 年以来每个交易日重新打分，再按说明书第 12 节检验各评分事后准不准，
并和三个朴素基准（200 日线规则、VIX 阈值规则、买入持有）比较。

## 现在做到哪一步

| 步骤 | 内容 | 状态 |
|---|---|---|
| 第 1 步 | 免费数据：历史数据层、重算引擎、检验模块、结果报告 | 2026-12-06 完成，结果见 `results/` |
| 第 2 步 | 读取 Norgate 数据的部分和 Windows 一键运行包，没有真实数据时先测通 | 2026-12-06 完成（用模拟的 norgatedata 测通） |
| 第 3 步 | 购买 Norgate Platinum，在用户电脑上运行，拿到含成分股宽度的完整结果 | 未开始 |
| 第 4 步 | 第一期过关后，拿着证据逐条讨论校准方案 | 未开始 |

## 规矩

- 不碰每日管线：代码在 `backtest/`，在 `backtest` 分支上开发和运行（工作流 `.github/workflows/backtest.yml`），不改 `monitor/`，不写 `data/`。
- 只检验，不调参：回测不改任何规则。改规则要等第一期过关，并且用户看过证据、同意之后。
- 公开仓库只放代码和汇总统计（`results/`）。原始数据和逐日结果只存在 Actions 缓存里；ICE 利差、以后的 Norgate 数据都有版权限制，不提交。
- 不用当时还不知道的数据：每条数据按公布日期入账（`data.py` 的发布滞后表），会被修订的序列用 ALFRED 的首次公布值。
- 缺数据就照实降低覆盖率，不回填、不拿别的东西硬凑；覆盖率低于管线门槛的日子不参与检验。

## 结果

- `results/none/`：不含成分股宽度（免费数据只有当前成分股，算历史有幸存者偏差，记为缺失）。
- `results/sector_proxy/`：宽度改用行业 SPDR 粗略代理（1999 年起）。

每个目录里 `报告.md` 是给人看的中文报告，`summary.json` 是同样内容的数字版。

## Norgate 版（只在用户自己的 Windows 电脑上跑）

Norgate 的许可规定数据只能留在用户电脑上，AI 不能接触；订阅到期后数据和由它算出的逐日指标都要删除；回测统计属于派生数据，可以保留。
所以 Norgate 版不在 GitHub 上跑，而是打成一键运行包，在用户电脑上运行：

- `norgate.py`：读取"S&P 500 Current & Past"名单里每只股票（含已退市的）的全部历史收盘价和逐日成分股记录，
  按管线同样的口径累加出成分股宽度（20/50/200 日线上方占比、52 周新高新低、涨跌家数）；按名称查找高收益 OAS、投资级 OAS、
  股票认沽/认购比、MOVE 的长历史。免费数据有的日子用免费数据（和管线一致），更早的历史用 Norgate 补。
- `local.py`：本机运行入口。屏幕上只打印进度和数量；结果文件夹"回测结果"里只有 `报告.md`、`summary.json`、`数据检查.md`，
  不含关键日期抽查、大跌期间月末读数这类逐日读数；写完先跑隐私检查。逐日中间结果只存在本机 `backtest/.cache/`。
- `windows/`：启动脚本（`RUN_BACKTEST.bat`、`RERUN_WITH_FRESH_DATA.bat`、`DELETE_NORGATE_DATA.bat`）和中文使用说明。
  `python tools/build_local_package.py` 打成 zip（只含代码和说明，文件名全英文）。
- 测试：`tests/test_norgate.py` 用模拟的 norgatedata 模块测通全过程，不需要 Norgate 软件。

用户发回的三个文件只含汇总统计，可以提交到 `results/norgate/`（提交前跑隐私检查）。

## 运行

```
FRED_API_KEY=... python -m backtest.run --variant all        # 首次会下载全部历史，之后用缓存
python -m backtest.run --variant none --refresh                # 重新下载
```
