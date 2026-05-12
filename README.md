# Stock Weekly Report - 股票周报系统

Peter 个人投资组合的自动化周报生成工具。包含 PEG 估值 + AI 技术评分双系统对比、恐慌指数可视化。

## 股票池（10只）

| 市场 | 代码 | 名称 |
|------|------|------|
| 美股 | MSFT | 微软 |
| 美股 | QCOM | 高通 |
| 美股 | ADBE | Adobe |
| 美股 | SBET | SharpLink |
| 美股 | RGTI | Rigetti |
| 港股 | 09988 | 阿里巴巴 |
| 港股 | 00700 | 腾讯控股 |
| 港股 | 01810 | 小米集团 |
| 港股 | 06680 | 金力永磁 |
| 港股 | 09660 | 地平线机器人 |

## 核心脚本

| 脚本 | 作用 |
|------|------|
| `unified_report.py` | **主入口**：合并 PEG 估值 + AI 评分，输出 Excel |
| `peg_lookup.py` | 实时行情 + PEG 计算（腾讯数据源） |
| `fear_index_chart.py` | 恐慌指数双线叠加图（VIX + S&P500 / iVIX + 沪深300） |
| `etf_backtest.py` | ETF 信号回测（5/10/20日窗口） |

## 依赖

```bash
pip install yfinance akshare pandas openpyxl matplotlib pillow
```

## 使用方法

```bash
# 生成周报 Excel
cd scripts
python3 unified_report.py

# 生成恐慌指数图
python3 fear_index_chart.py
```

## 数据源

- 实时行情：腾讯 `qt.gtimg.cn`（无需 API key）
- AI 评分：`daily_stock_analysis` 数据库
- VIX：`yfinance ^VIX`
- iVIX：AkShare `index_option_300index_qvix()`
- 沪深300：AkShare `stock_zh_index_daily(symbol='sh000300')`