# intraday-data

盘中快照的结果（程序 tools/intraday_snapshot.py 和定时工作流 .github/workflows/intraday.yml 在 main 分支）。
只给“美股睡前趋势预判”读：开盘 30/60 分钟高低点、涨跌家数、上涨成交量占比、RSP、HYG、VIX、10 年美债、美元指数、行业涨跌。
不参与评分、风险等级、市场状态和仓位档位；和每日管线（daily-data）完全分开。
