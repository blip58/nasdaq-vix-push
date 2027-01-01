# 收盘后纳指做多观察

这是研究工具。只给出 QQQ 或现金两种模型状态，不接券商，不下单。默认关闭。原有阈值、盘中通知、各推送渠道、恢复通知、定时播报及纳指回撤显示独立保留。

## 启用与预览

安装原项目依赖后，运行 `python close_signal.py` 只读预览。美股交易日以美国日期标记。若希望本地自动运行时附带新提醒，可在私有 `config.yaml` 设置 `timing_enabled: true`，或将环境变量 `VIX_TIMING_ENABLED` 设为 `true`。配置只对使用该版本代码的任务有效。GitHub 的定时任务使用默认分支。

定时提醒在北京时间 07:00 至 21:00 前检查前一自然日的收盘数据，首次启用、模型状态改变、反弹窗口开始和结束时才推送。只在前一日有美股数据时更新。休市、日期错位、合约缺失或抓取报错时不把旧数据当成新信号。独立预览可显示最近可用日，请核对日期。数据若在下一开盘前仍不可用，历史次日开盘价不一定能实现。模型不跟踪个人持仓。

- 趋势状态取纳斯达克 100 收盘点位是否高于含当日在内的 200 个交易日均值。
- 情绪提醒取 VIX 收盘大于 30，或第二个月的标准 VX 期货收盘价比第一个月低至少 5%。只在合并条件从否转为是时记录，距上次有效触发至少 10 个交易日。两个阈值为研究假设。盘中告警阈值的个性化设置不改变研究规则。
- 趋势为真或触发后五个交易日内，模型持有 QQQ，其余持有现金。信号日收盘确定状态，下一交易日开盘调整。若第 t 日触发，独立反弹窗口从 t+1 开盘到 t+6 开盘。趋势持有期间不重复加仓，不做空，不使用杠杆。
- 没有把顶部猜测作为强制退出条件。信号不等同于底部，可能过早，也可能在下跌后才出现。

## 手动测试

本分支手动选择测试时，调用 `python main.py test --timing`，明确标注测试，行情不完整时显示暂无结论。原来的 `test --force` 命令仍可用。只看文字不发信可用 `python main.py test --timing --dry`。手动测试不保存状态、不触发副本。

此收盘测试只通过 Server 酱发送一条微信，其他渠道的正式配置保持不变。

## 可选的独立邮件副本

用环境变量或 GitHub Actions Secrets 设置 `VIX_COPY_HOST`、`VIX_COPY_PORT`（缺省 465）、`VIX_COPY_USER`、`VIX_COPY_PASS` 和单个 `VIX_COPY_TO`。副本使用独立的 SMTP 连接。没有收件地址时完全关闭。请勿将收件人、账号或授权码提交到公开仓库。若使用 GitHub Actions，需在实际运行的工作流中将这些 Secrets 映射到同名环境变量。新策略开关为仓库变量 `VIX_TIMING_ENABLED`。

只复制至少一个主渠道发送成功的正式行情告警、恢复通知、定时行情和做多观察。测试、预览和故障信息不复制。副本故障只记录异常类型，不重复发送原报告。服务器接收不代表收件箱保证送达。

## 复现日线研究

```sh
python -m pip install -r requirements-study.txt
python study_data.py study-cache
python study.py study-cache study-results
python validate.py study-cache study-results
python -m unittest discover
```

数据可由 [Cboe VIX](https://www.cboe.com/tradable_products/vix/vix_historical_data)、[CFE 标准月合约](https://www.cboe.com/en/markets/us/futures/market-statistics/historical-data/futures/)、[纳斯达克 100](https://finance.yahoo.com/quote/%5ENDX/history/) 和 [QQQ](https://finance.yahoo.com/quote/QQQ/history/) 复现。只使用每个交易日尚未到期的最近两个标准月合约，在到期日上午切换。价差基于 Close，另用 Settle 检验。到期日节假日例外覆盖 2013 至 2030，遇临时休市需复核。下载文件按名称缓存，manifest 记录地址与 SHA-256。历史数据可能被修订，复现实验请保留快照。

主样本为 2013 至 2026。2001 至 2012 只用于不需要期货的对照。全部为回顾性观察，分年表不能充当真实样本外业绩。QQQ 用复权日线，单边摩擦 0.10%，无税、现金收益为零，期末按最后开盘强制结算。最大回撤检查每日开盘及收盘，不包括日内所有低点。固定持有期研究允许不同规则之间有同一日期，不能把它们相加当独立样本。

- `forward.csv` 按期限单独计数。方向比较从纳指信号日收盘至第 k 日收盘，QQQ 从下一开盘持有 k 天，要求两者都可观察。基准为全体可用交易日，存在重叠。
- `events.csv` 和 `turns.csv` 要求有完整 15 日观察期。转折点为严格低于或高于前后各十个交易日的收盘价，随后十天内反向移动至少 3%。只统计提前一至五天的提醒。转折仅用于事后评价。故样本数可能小于方向表。
- `policies.csv` 对比买入持有、均线、情绪及组合策略，含成本和执行延迟。各子期单独开平仓。`settings.csv` 包含全部邻近参数，`settlement.csv` 对比结算价口径。
- `watch.csv` 逐次记录。`intervals.csv` 按年份整组重抽，区间没有校正候选方案筛选。不要根据表现最好的参数推断未来收益。
