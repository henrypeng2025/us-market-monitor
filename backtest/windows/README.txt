美股监控系统回测（Norgate 版）使用说明
================================================

这个文件夹是 Claude 写好的回测程序。它在你自己的电脑上读取 Norgate 数据，算完只留下汇总统计。
你只需要安装两个软件、双击一个文件，等它跑完，把结果文件发给 Claude。

一、只做一次的准备
------------------
1. 安装 Python 3.14（64 位）
   打开 https://www.python.org/downloads/windows/ ，在 Python 3.14 那一行点 "Windows installer (64-bit)"。
   （不要选 3.15，有的程序包可能还不支持；也不要选 "Python install manager"。）
   安装时第一页底部勾选 "Add python.exe to PATH"，再点 "Install Now"。

2. 安装并登录 Norgate Data Updater
   按 Norgate 的邮件下载安装，用订阅账号登录，等它第一次把美国股票数据下载完（可能要一两个小时）。
   免费试用版（只有近 2 年历史）也能跑：程序会自动识别，只用来测通安装和程序，
   结果写到"回测结果_试用"文件夹，不作结论。

3. 把这个文件夹放到一个简单的位置
   例如 C:\Backtest 或 D:\Backtest（路径里最好没有空格和中文）。
   重要：不要把这个文件夹连接给 Claude（不要在 Claude 里"添加文件夹"选它），
   因为跑完后这里会存有 Norgate 数据，按 Norgate 的规定不能让 AI 接触。

4. （可选）FRED 密钥
   如果你手边有 FRED 的 API 密钥，可以新建一个记事本文件，命名为 fred_key.txt，放在这个文件夹里，
   里面只写密钥。不放也能跑，只是三项会被修订的数据用修订后的数值。
   不要把密钥发到聊天里。

二、运行
--------
1. 先打开 Norgate Data Updater，确认它已登录、更新完毕，保持开着。
2. 双击 RUN_BACKTEST.bat。
   第一次会自动安装需要的程序包，然后下载免费数据、读取 Norgate、逐日计算。
   总共大约 1–3 小时，中途不要关窗口；电脑不要睡眠。
3. 窗口里只显示进度和数量，不显示任何数值。看到"完成"就好了，会自动打开"回测结果"文件夹。
4. 如果窗口里出现 [X] 或报错，截图发给 Claude。截图里没有 Norgate 数据，可以放心发。

三、把结果发给 Claude
--------------------
"回测结果"文件夹里有三个文件：报告.md、summary.json、数据检查.md。
在和 Claude 的对话里上传这三个文件就行。只发这三个，别的文件（尤其是 backtest\.cache 文件夹里的）不要发。

四、其他
--------
- RERUN_WITH_FRESH_DATA.bat：重新下载免费数据、重新读取 Norgate 再跑一遍（Claude 让你重跑时用）。
  平时直接双击 RUN_BACKTEST.bat，7 天内会直接用读过的数据，快很多。
- DELETE_NORGATE_DATA.bat：订阅到期时双击，删除这台电脑上本程序存的所有 Norgate 数据和由它算出的逐日结果。
  "回测结果"里的汇总统计按规定可以保留。删完再卸载 Norgate Data Updater。
