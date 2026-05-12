"""
恐慌指数双线叠加图
- 上半图：VIX（恐慌指数）+ S&P 500 走势（归一化到起始=100）
- 下半图：沪深300期权波动率 + 沪深300指数（归一化到起始=100）

用法：
  python3 fear_index_chart.py            # 生成日线图（最近60个交易日）
  python3 fear_index_chart.py --days 90  # 指定天数
"""

import argparse
import os
import numpy as np
import warnings
from datetime import datetime, timedelta

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.font_manager as fm

warnings.filterwarnings('ignore')

# ── 中文字体设置 ──────────────────────────────────────────
def get_chinese_font():
    font_candidates = [
        'Noto Sans CJK SC',
        'Noto Sans CJK TC',
        'Noto Sans CJK',
        'WenQuanYi Micro Hei',
        'WenQuanYi Zen Hei',
        'Source Han Sans SC',
        'Droid Sans Fallback',
    ]
    for f in fm.fontManager.ttflist:
        for cand in font_candidates:
            if cand.lower() in f.name.lower():
                return f.name
    return None

_CHN_FONT = get_chinese_font()
if _CHN_FONT:
    plt.rcParams['font.family'] = [_CHN_FONT, 'DejaVu Sans']
else:
    plt.rcParams['font.family'] = ['DejaVu Sans']
plt.rcParams['axes.unicode_minus'] = False

# ── 数据源 ────────────────────────────────────────────────

def get_vix():
    """yfinance 获取 VIX（CBOE恐慌指数），无需API key"""
    try:
        import yfinance as yf
        vix = yf.download('^VIX', period='3mo', auto_adjust=True, progress=False)
        if vix.empty:
            return None, None
        dates = [d.to_pydatetime() if hasattr(d, 'to_pydatetime') else d for d in vix.index]
        vals = vix['Close'].values.flatten().tolist()
        # 过滤 None
        valid = [(d, v) for d, v in zip(dates, vals) if v is not None and not np.isnan(v)]
        if not valid:
            return None, None
        dates, vals = zip(*valid)
        print(f"[VIX] {len(dates)} records, latest: {dates[-1].date()}")
        return list(dates), list(vals)
    except Exception as e:
        print(f"[VIX] yfinance failed: {e}")
        return None, None


def get_vix_fred():
    """FRED API 获取 VIX（备用，优先用 get_vix）"""
    key = os.environ.get('FRED_API_KEY', '')
    if not key:
        return None, None
    try:
        import urllib.request, json
        url = f'https://api.stlouisfed.org/fred/series/observations?series_id=^VIXCLS&api_key={key}&file_type=json&recent_days=90'
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read())
        dates, vals = [], []
        for obs in data.get('observations', []):
            if obs['value'] != '.':
                dates.append(datetime.strptime(obs['date'], '%Y-%m-%d'))
                vals.append(float(obs['value']))
        print(f"[VIX-FRED] {len(dates)} records, latest: {dates[-1].date() if dates else 'N/A'}")
        return dates, vals
    except Exception as e:
        print(f"[VIX-FRED] failed: {e}")
        return None, None


def get_sp500_yf():
    """yfinance 获取 S&P 500"""
    try:
        import yfinance as yf
        spy = yf.download('^GSPC', period='3mo', auto_adjust=True, progress=False)
        if spy.empty:
            return None, None
        dates = [d.to_pydatetime() if hasattr(d, 'to_pydatetime') else d for d in spy.index]
        vals = spy['Close'].values.flatten().tolist()
        print(f"[SPX] {len(dates)} records, latest: {dates[-1].date() if dates else 'N/A'}")
        return dates, vals
    except Exception as e:
        print(f"[SPX] yf failed: {e}")
        return None, None


def get_ivix_akshare():
    """AkShare 获取 沪深300波动率指数（iVIX近似）"""
    try:
        import akshare as ak
        df = ak.index_option_300index_qvix()
        df = df.dropna(subset=['close'])
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date')
        # 归一化到起始=100
        base = df['close'].iloc[0]
        if base == 0:
            return None, None
        # 只取最近90天
        cutoff = datetime.now() - timedelta(days=90)
        df = df[df['date'] >= cutoff]
        dates = df['date'].dt.to_pydatetime().tolist()
        vals = df['close'].tolist()
        print(f"[iVIX] {len(dates)} records, latest: {dates[-1].date() if dates else 'N/A'}")
        return dates, vals
    except Exception as e:
        print(f"[iVIX] akshare failed: {e}")
        return None, None


def get_csi300_akshare():
    """AkShare 获取 沪深300 历史日线"""
    try:
        import akshare as ak
        df = ak.stock_zh_index_daily(symbol='sh000300')
        if df is None or df.empty:
            return None, None
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date')
        cutoff = datetime.now() - timedelta(days=90)
        df = df[df['date'] >= cutoff]
        dates = df['date'].dt.to_pydatetime().tolist()
        vals = df['close'].astype(float).tolist()
        print(f"[CSI300] {len(dates)} records, latest: {dates[-1].date() if dates else 'N/A'}")
        return dates, vals
    except Exception as e:
        print(f"[CSI300] akshare failed: {e}")
        return None, None


import pandas as pd


# ── 绘图 ──────────────────────────────────────────────────

def normalize(arr, base=None):
    """归一化到 base（默认第一个有效值）= 100"""
    if not arr or len(arr) < 2:
        return None
    b = arr[0] if base is None else base
    if b == 0:
        return None
    return [v / b * 100 for v in arr]


def fear_level(vix_val):
    """根据 VIX 值返回恐慌等级"""
    if vix_val is None:
        return '未知', '#888'
    if vix_val < 15:
        return '极度恐慌', '#ff3333'
    elif vix_val < 25:
        return '恐慌', '#ff8800'
    elif vix_val < 35:
        return '中性', '#ffcc00'
    else:
        return '贪婪', '#44cc44'


def draw_chart(vix_dates, vix_vals,
               spx_dates, spx_vals,
               ivix_dates, ivix_vals,
               csi_dates, csi_vals,
               output_path, days=60):

    # 过滤到指定天数
    cutoff = datetime.now() - timedelta(days=days)

    def filter_(dates, vals):
        if not dates:
            return None, None
        filtered = [(d, v) for d, v in zip(dates, vals) if d >= cutoff]
        if not filtered:
            return None, None
        return zip(*filtered)

    vix_dates, vix_vals = filter_(vix_dates, vix_vals)
    spx_dates, spx_vals = filter_(spx_dates, spx_vals)
    ivix_dates, ivix_vals = filter_(ivix_dates, ivix_vals)
    csi_dates, csi_vals = filter_(csi_dates, csi_vals)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 8), facecolor='#0d1117')
    fig.subplots_adjust(hspace=0.30, left=0.07, right=0.93, top=0.93, bottom=0.08)

    BG = '#f8f9fa'
    GRID = '#e0e0e0'
    TEXT_COLOR = '#1a1a2e'

    for ax in (ax1, ax2):
        ax.set_facecolor(BG)

    # ══════════════════════════════════════════════════
    # 上图：VIX + S&P 500
    # ══════════════════════════════════════════════════
    if vix_dates and vix_vals:
        vix_list = list(vix_vals)
        vix_date_list = list(vix_dates)
        ax1.fill_between(vix_date_list, vix_list, alpha=0.25, color='#e74c3c')
        ax1.plot(vix_date_list, vix_list, color='#e74c3c', linewidth=1.8, label='VIX')

        curr_vix = vix_list[-1]
        prev_vix = vix_list[-2] if len(vix_list) > 1 else vix_list[-1]
        chg_vix = curr_vix - prev_vix

        level_text, level_color = fear_level(curr_vix)
        ax1.text(0.02, 0.92,
                 f'VIX: {curr_vix:.1f}  ({chg_vix:+.1f})  {level_text}',
                 transform=ax1.transAxes, fontsize=11, color=level_color,
                 va='top',
                 bbox=dict(boxstyle='round,pad=0.4', facecolor='#1c2128', alpha=0.85,
                           edgecolor=level_color, linewidth=1))

    # SPX 归一化叠加（右Y轴）
    if spx_dates and spx_vals:
        spx_norm = normalize(list(spx_vals))
        spx_date_list = list(spx_dates)
        if spx_norm:
            ax1_r = ax1.twinx()
            ax1_r.set_facecolor(BG)
            ax1_r.plot(spx_date_list, spx_norm, color='#60a5fa', linewidth=1.5,
                       alpha=0.85, label='S&P 500 (norm=100)')
            ax1_r.set_ylabel('S&P 500 (base=100)', color='#60a5fa', fontsize=9)
            ax1_r.tick_params(axis='y', labelcolor='#60a5fa')
            ax1_r.spines['right'].set_color('#60a5fa')

    ax1.set_ylabel('VIX', color='#e74c3c', fontsize=10)
    ax1.tick_params(axis='y', labelcolor='#e74c3c')
    ax1.set_ylim(bottom=0)

    # 图例
    lines1, labels1 = ax1.get_legend_handles_labels()
    try:
        lines1r, labels1r = ax1_r.get_legend_handles_labels()
        ax1.legend(lines1 + lines1r, labels1 + labels1r,
                   loc='upper right', fontsize=8.5, framealpha=0.3,
                   facecolor='#1c2128', edgecolor='none')
    except:
        ax1.legend(loc='upper right', fontsize=8.5, framealpha=0.3,
                    facecolor='#1c2128', edgecolor='none')

    ax1.xaxis.set_major_formatter(mdates.DateFormatter('%m/%d'))
    ax1.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO, interval=1))
    plt.setp(ax1.xaxis.get_majorticklabels(), rotation=45, fontsize=8)
    ax1.grid(True, alpha=0.12, color='gray', linestyle='--')
    ax1.tick_params(colors='#444', labelsize=8)
    for spine in ax1.spines.values():
        spine.set_color('#ccc')
    ax1.set_title('VIX & S&P 500', color='#1a1a2e', fontsize=10, loc='left', pad=6)

    # ══════════════════════════════════════════════════
    # 下图：iVIX + 沪深300
    # ══════════════════════════════════════════════════
    if ivix_dates and ivix_vals:
        ivix_list = list(ivix_vals)
        ivix_date_list = list(ivix_dates)
        ax2.fill_between(ivix_date_list, ivix_list, alpha=0.25, color='#ff8800')
        ax2.plot(ivix_date_list, ivix_list, color='#ff8800', linewidth=1.8, label='iVIX (沪深300期权波动率)')

        curr_ivix = ivix_list[-1]
        prev_ivix = ivix_list[-2] if len(ivix_list) > 1 else ivix_list[-1]
        chg_ivix = curr_ivix - prev_ivix

        # A股恐慌等级（阈值比美股略低）
        if curr_ivix < 15:
            ivix_level, ivix_color = '极度恐慌', '#ff3333'
        elif curr_ivix < 22:
            ivix_level, ivix_color = '恐慌', '#ff8800'
        elif curr_ivix < 30:
            ivix_level, ivix_color = '中性', '#ffcc00'
        else:
            ivix_level, ivix_color = '贪婪', '#44cc44'

        ax2.text(0.02, 0.92,
                 f'iVIX: {curr_ivix:.2f}  ({chg_ivix:+.2f})  {ivix_level}',
                 transform=ax2.transAxes, fontsize=11, color=ivix_color,
                 va='top',
                 bbox=dict(boxstyle='round,pad=0.4', facecolor='#1c2128', alpha=0.85,
                           edgecolor=ivix_color, linewidth=1))

    # CSI300 归一化叠加（右Y轴）
    if csi_dates and csi_vals:
        csi_norm = normalize(list(csi_vals))
        csi_date_list = list(csi_dates)
        if csi_norm:
            ax2_r = ax2.twinx()
            ax2_r.set_facecolor(BG)
            ax2_r.plot(csi_date_list, csi_norm, color='#34d399', linewidth=1.5,
                        alpha=0.85, label='CSI 300 (norm=100)')
            ax2_r.set_ylabel('CSI 300 (base=100)', color='#34d399', fontsize=9)
            ax2_r.tick_params(axis='y', labelcolor='#34d399')
            ax2_r.spines['right'].set_color('#34d399')

    ax2.set_ylabel('iVIX', color='#ff8800', fontsize=10)
    ax2.tick_params(axis='y', labelcolor='#ff8800')
    ax2.set_ylim(bottom=0)

    lines2, labels2 = ax2.get_legend_handles_labels()
    try:
        lines2r, labels2r = ax2_r.get_legend_handles_labels()
        ax2.legend(lines2 + lines2r, labels2 + labels2r,
                   loc='upper right', fontsize=8.5, framealpha=0.3,
                   facecolor='#1c2128', edgecolor='none')
    except:
        ax2.legend(loc='upper right', fontsize=8.5, framealpha=0.3,
                    facecolor='#1c2128', edgecolor='none')

    ax2.xaxis.set_major_formatter(mdates.DateFormatter('%m/%d'))
    ax2.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO, interval=1))
    plt.setp(ax2.xaxis.get_majorticklabels(), rotation=45, fontsize=8)
    ax2.grid(True, alpha=0.12, color='gray', linestyle='--')
    ax2.tick_params(colors='#444', labelsize=8)
    for spine in ax2.spines.values():
        spine.set_color('#ccc')
    ax2.set_title('iVIX & 沪深300', color='#1a1a2e', fontsize=10, loc='left', pad=6)

    # 共享X轴标签
    ax2.set_xlabel('Date', color='#888', fontsize=9)

    # 总标题
    ts = datetime.now().strftime('%Y-%m-%d %H:%M')
    fig.text(0.5, 0.975, f'恐慌指数双线图  |  近{days}交易日  |  {ts}',
             ha='center', va='top', fontsize=11, color='#1a1a2e', fontweight='bold')

    plt.savefig(output_path, dpi=130, bbox_inches='tight',
                facecolor=BG, edgecolor='none')
    print(f"✅ Saved: {output_path}")
    plt.close()
    return True


def main():
    parser = argparse.ArgumentParser(description='恐慌指数双线叠加图')
    parser.add_argument('--days', type=int, default=60, help='显示最近N个交易日')
    parser.add_argument('--output', default='/root/.hermes/fear_index_chart.png')
    args = parser.parse_args()

    os.makedirs(os.path.dirname(args.output), exist_ok=True)

    print(f"[{datetime.now().strftime('%H:%M')}] Fetching data...")
    vix_dates, vix_vals = get_vix()
    spx_dates, spx_vals = get_sp500_yf()
    ivix_dates, ivix_vals = get_ivix_akshare()
    csi_dates, csi_vals = get_csi300_akshare()

    draw_chart(vix_dates, vix_vals,
               spx_dates, spx_vals,
               ivix_dates, ivix_vals,
               csi_dates, csi_vals,
               args.output, days=args.days)


if __name__ == '__main__':
    main()