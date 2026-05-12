#!/usr/bin/env python3
"""
ETF 信号快速回测脚本 — 绕过 min_age_days=14 限制
评估信号发出后 5/10/20 交易日的方向正确性、止损/止盈触发、最大/最低价。

用法：
  /usr/bin/python3 /root/.hermes/scripts/etf_backtest.py

依赖：
  - /root/daily_stock_analysis/data/stock_analysis.db（SQLite）
  - stock_daily 表（含 date/close/high/low）
  - analysis_history 表（含 created_at/operation_advice/ideal_buy/stop_loss/take_profit）

输出：各信号在 5/10/20 日窗口的表现
"""
import sqlite3
from datetime import date, datetime
from typing import Optional

DB = "/root/daily_stock_analysis/data/stock_analysis.db"
NOW = date(2026, 5, 11)
WINDOWS = [5, 10, 20]


def get_forward_bars(code: str, start_date: date, window: int):
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("""
        SELECT date, close, high, low, volume_ratio, pct_chg
        FROM stock_daily
        WHERE code=? AND date > ?
        ORDER BY date ASC
        LIMIT ?
    """, (code, start_date.isoformat(), window))
    rows = cur.fetchall()
    conn.close()
    return rows


def evaluate_signal(code, signal_date, advice, stop_loss, take_profit, close_at_signal):
    results = {}
    for w in WINDOWS:
        bars = get_forward_bars(code, signal_date, w)
        if not bars:
            results[w] = None
            continue

        highs   = [b[2] for b in bars]
        lows    = [b[3] for b in bars]
        end_close = bars[-1][1]
        end_date = bars[-1][0]
        max_high = max(highs)
        min_low  = min(lows)

        hit_sl = any(low  <= stop_loss  for low  in lows) if stop_loss  else False
        hit_tp = any(high >= take_profit for high in highs) if take_profit else False

        first_hit, first_hit_date, first_hit_days = None, None, None
        for i, (d, c, h, l, vr, p) in enumerate(bars, 1):
            if stop_loss  and l <= stop_loss:
                first_hit, first_hit_date, first_hit_days = "止损", d, i
                break
            if take_profit and h >= take_profit:
                first_hit, first_hit_date, first_hit_days = "止盈", d, i
                break

        stock_return = (end_close - close_at_signal) / close_at_signal * 100

        if advice in ("买入", "加仓", "持有"):
            direction_correct = stock_return > 0
            simulated_return = stock_return
        elif advice in ("卖出", "减仓"):
            direction_correct = stock_return < 0
            simulated_return = -stock_return
        else:
            direction_correct = abs(stock_return) < 2
            simulated_return = 0

        results[w] = {
            "end_date": end_date,
            "end_close": round(end_close, 3),
            "max_high": round(max_high, 3),
            "min_low": round(min_low, 3),
            "stock_return": round(stock_return, 2),
            "direction_correct": direction_correct,
            "hit_sl": hit_sl,
            "hit_tp": hit_tp,
            "first_hit": first_hit,
            "first_hit_date": first_hit_date,
            "first_hit_days": first_hit_days,
            "simulated_return": round(simulated_return, 2),
        }
    return results


def main():
    conn = sqlite3.connect(DB)
    cur = conn.cursor()

    targets = [
        ("159980", "大成有色金属ETF"),
        ("516850", "华夏新能源ETF"),
    ]

    print("=" * 70)
    print(f"ETF 信号回测报告  |  评估日期: {NOW}  |  窗口: 5/10/20 交易日")
    print("=" * 70)

    for code, name in targets:
        print(f"\n{'━'*70}")
        print(f"【{name}】({code})")
        print(f"{'━'*70}")

        cur.execute("""
            SELECT id, created_at, operation_advice, ideal_buy, stop_loss, take_profit, sentiment_score
            FROM analysis_history WHERE code=? ORDER BY created_at DESC
        """, (code,))
        signals = cur.fetchall()

        for sig in signals:
            sid, created_at, advice, ib, sl, tp, score = sig
            sig_date = datetime.fromisoformat(created_at).date()

            cur.execute("""
                SELECT close FROM stock_daily
                WHERE code=? AND date <= ? ORDER BY date DESC LIMIT 1
            """, (code, sig_date.isoformat()))
            r = cur.fetchone()
            if not r:
                continue
            close_price = r[0]

            print(f"\n  信号 #{sid} | {sig_date} | {advice} | 评分{score}")
            print(f"  买入:{ib} 止损:{sl} 目标:{tp} | 信号日收盘:{close_price:.3f}")

            ev = evaluate_signal(code, sig_date, advice, sl, tp, close_price)
            if not ev or all(v is None for v in ev.values()):
                print(f"  → 暂无足够后续数据")
                continue

            for w in WINDOWS:
                e = ev.get(w)
                if e is None:
                    continue
                dc   = "✅" if e["direction_correct"] else "❌"
                sl_s = "⚡SL" if e["hit_sl"] else "  "
                tp_s = "💰TP" if e["hit_tp"] else "   "
                if e["first_hit"]:
                    print(f"  [{w}日] 终价${e['end_close']} 涨跌{e['stock_return']:+.2f}% | "
                          f"方向{dc} {sl_s}{tp_s} | "
                          f"最大${e['max_high']} 最低${e['min_low']} | "
                          f"{e['first_hit']}@{e['first_hit_date']}({e['first_hit_days']}天)")
                else:
                    print(f"  [{w}日] 终价${e['end_close']} 涨跌{e['stock_return']:+.2f}% | "
                          f"方向{dc} | 未触发SL/TP")

    conn.close()
    print("\n" + "=" * 70)
    print("说明: ✅=方向正确  ❌=方向错误  ⚡SL=触发止损  💰TP=触发止盈")
    print("=" * 70)


if __name__ == "__main__":
    main()