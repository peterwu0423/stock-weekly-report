#!/usr/bin/env python3
"""
Unified Stock Report Generator
合并两个分析系统的统一报告：
  - System A: peg_lookup (实时行情 → 估值判断)
  - System B: daily_stock_analysis DB (AI评分/技术面)
输出: Excel，按市场分组（美股｜港股｜A股）
"""
import sys
import json
import os
import sqlite3
import requests
from datetime import date, timedelta

# ── Proxy (optional — Tencent qt.gtimg.cn is directly accessible) ────────────
# os.environ.setdefault('HTTP_PROXY',   'http://172.29.64.1:10809')
# os.environ.setdefault('HTTPS_PROXY',  'http://172.29.64.1:10809')

# ── Paths ──────────────────────────────────────────────────────────────────
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.chart import LineChart, Reference
from openpyxl.utils import get_column_letter

SKILL_DIR = '/root/.hermes/skills/investment/stock-analysis/scripts'
PEG_LOOKUP = os.path.join(SKILL_DIR, 'peg_lookup.py')
CACHE_DIR = '/root/.hermes/stock_cache'
DSA_DB = '/root/daily_stock_analysis/data/stock_analysis.db'
os.makedirs(CACHE_DIR, exist_ok=True)

# ── 10 Core Stocks ──────────────────────────────────────────────────────────
# market: US / HK / A
# code: ticker used in peg_lookup
# db_code: code as stored in DB (some HK have HK prefix)
STOCKS = [
    # ── US ───────────────────────────────────────────────────────────────────
    {'code': 'MSFT',   'name': '微软',         'market': 'US',  'db_code': 'MSFT',   'ctype': 'mature'},
    {'code': 'QCOM',   'name': '高通',         'market': 'US',  'db_code': 'QCOM',   'ctype': 'ai_chip'},
    {'code': 'ADBE',   'name': 'Adobe',        'market': 'US',  'db_code': 'ADBE',   'ctype': 'growth'},
    {'code': 'SBET',   'name': 'SharpLink',    'market': 'US',  'db_code': 'SBET',   'ctype': 'early'},
    {'code': 'RGTI',   'name': 'Rigetti',      'market': 'US',  'db_code': 'RGTI',   'ctype': 'early'},
    {'code': 'INTC',   'name': '英特尔',       'market': 'US',  'db_code': 'INTC',   'ctype': 'mature'},
    {'code': 'DELL',   'name': '戴尔科技',     'market': 'US',  'db_code': 'DELL',   'ctype': 'mature'},
    {'code': 'TSLA',   'name': '特斯拉',       'market': 'US',  'db_code': 'TSLA',   'ctype': 'growth'},
    # ── HK ──────────────────────────────────────────────────────────────────
    {'code': '09988',  'name': '阿里巴巴',     'market': 'HK',  'db_code': 'HK09988','ctype': 'growth'},
    {'code': '00700',  'name': '腾讯控股',     'market': 'HK',  'db_code': 'HK00700','ctype': 'mature'},
    {'code': '01810',  'name': '小米集团',     'market': 'HK',  'db_code': 'HK01810','ctype': 'growth'},
    {'code': '06680',  'name': '金力永磁',     'market': 'HK',  'db_code': 'HK06680','ctype': 'mature'},
    {'code': '09660',  'name': '地平线机器人', 'market': 'HK',  'db_code': 'HK09660','ctype': 'early'},
    # ── A股 ─────────────────────────────────────────────────────────────────
    {'code': '601985', 'name': '中国核电',     'market': 'A',   'db_code': 'SH601985','ctype': 'mature'},
    {'code': '603889', 'name': '新澳股份',     'market': 'A',   'db_code': 'SH603889','ctype': 'growth'},
    {'code': '600517', 'name': '国网英大',     'market': 'A',   'db_code': 'SH600517','ctype': 'value'},
    {'code': '600262', 'name': '北方股份',     'market': 'A',   'db_code': 'SH600262','ctype': 'value'},
]

TODAY = date.today().isoformat()
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()

# ── Load peg_lookup functions ────────────────────────────────────────────────
import importlib.util
spec = importlib.util.spec_from_file_location('peg_lookup', PEG_LOOKUP)
peg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(peg)

# ── Tencent data source (replaces Sina which is blocked) ─────────────────────
TENcent_HDR = {
    'Referer': 'https://finance.qq.com',
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
}

def fetch_us_tencent(code: str) -> dict:
    """US stock via Tencent qt.gtimg.cn.
    Fields: [3]price [4]prev_close [31]chg_amt [32]chg_pct [33]high [34]low
            [39]PE [43]PB [47]52w_high [48]52w_low"""
    r = requests.get(f'https://qt.gtimg.cn/q=us{code}', headers=TENcent_HDR, timeout=10)
    r.encoding = 'utf-8'
    fields = r.text.split('"')[1].split('~')
    def flt(idx, default=None):
        try:
            v = fields[idx] if idx < len(fields) else ''
            return float(v) if v and v not in ('0', '') else default
        except (ValueError, IndexError):
            return default
    return {
        'name':       fields[1],
        'price':      flt(3),
        'prev_close': flt(4),
        'chg_pct':    flt(32),
        'pe':         flt(39),
        'pb':         flt(43),
        'high52w':    flt(47),
        'low52w':     flt(48),
    }

def fetch_hk_tencent(code: str) -> dict:
    """HK stock via Tencent qt.gtimg.cn.
    Code must be 5-digit zero-padded.
    Fields: [3]price [4]prev_close [31]chg_amt [32]chg_pct [33]high [34]low
            [39]PE [43]PB"""
    code = str(code).strip().lstrip('hk').zfill(5)
    r = requests.get(f'https://qt.gtimg.cn/q=r_hk{code}', headers=TENcent_HDR, timeout=10)
    r.encoding = 'utf-8'
    fields = r.text.split('"')[1].split('~')
    def flt(idx, default=None):
        try:
            v = fields[idx] if idx < len(fields) else ''
            return float(v) if v and v not in ('0', '') else default
        except (ValueError, IndexError):
            return default
    return {
        'name':  fields[1],
        'price': flt(3),
        'prev_close': flt(4),
        'chg_pct': flt(32),
        'pe':    flt(39),
        'pb':    flt(43),
    }

def fetch_cn_tencent(code: str) -> dict:
    """A-share via Tencent qt.gtimg.cn.
    Exchange prefix: sh (SSE) or sz (SZSE).
    Fields: [3]price [4]prev_close [32]chg_pct [39]PE [43]PB"""
    code = str(code).strip().lstrip('sh').lstrip('sz')
    prefix = 'sh' if code.startswith(('6', '5')) else 'sz'
    r = requests.get(f'https://qt.gtimg.cn/q={prefix}{code}', headers=TENcent_HDR, timeout=10)
    r.encoding = 'utf-8'
    raw = r.text
    if 'none_match' in raw or '"' not in raw:
        raise ValueError(f"A-share {prefix}{code} not found")
    fields = raw.split('"')[1].split('~')
    def flt(idx, default=None):
        try:
            v = fields[idx] if idx < len(fields) else ''
            return float(v) if v and v not in ('0', '') else default
        except (ValueError, IndexError):
            return default
    return {
        'name':  fields[1],
        'price': flt(3),
        'prev_close': flt(4),
        'chg_pct': flt(32),
        'pe':    flt(39),
        'pb':    flt(43),
    }

# ── Helpers ─────────────────────────────────────────────────────────────────

def get_peg_data(code: str, market: str, ctype: str) -> dict:
    """Fetch real-time price/PE/growth/PEG via peg_lookup functions.
    No cache fallback — real-time data only. Failure shows error."""
    try:
        if market == 'US':
            info = fetch_us_tencent(code)
        elif market == 'HK':
            info = fetch_hk_tencent(code)
        else:  # A share
            info = fetch_cn_tencent(code)

        price = info.get('price')
        pe = info.get('pe')

        # Get growth rate (normalize: tuple -> first element, None -> None)
        raw_growth = peg.auto_growth(code, market)
        if isinstance(raw_growth, tuple):
            growth = raw_growth[0] if raw_growth else None
        else:
            growth = raw_growth

        # Calculate PEG
        result = peg.judge(pe, growth, ctype) if (pe and isinstance(growth, (int, float)) and growth > 0) else {}

        # Sina PE can be stale for US stocks; try AV quarterly EPS override
        if market == 'US' and pe and pe < 5 and growth:
            av_eps = peg.get_quarterly_eps_av(code)
            if av_eps and av_eps.get('ttm_eps'):
                ttm_eps = av_eps['ttm_eps']
                if ttm_eps > 0 and price:
                    real_pe = price / ttm_eps
                    result = peg.judge(real_pe, growth, ctype)
                    result['pe'] = real_pe
                    result['note'] = f'PE用AV季度EPS重算(TTM EPS={ttm_eps:.2f})'
                    return {
                        'price': price,
                        'pe': round(real_pe, 2),
                        'growth': growth,
                        'peg': round(real_pe / growth, 2) if growth else None,
                        'verdict': result.get('peg_status', '—'),
                        'note': result.get('note', ''),
                        'chg_pct': info.get('chg_pct'),
                    }

        # Compute chg% from price vs prev_close
        chg_pct = None
        prev = info.get('prev_close')
        if price and prev and prev > 0:
            chg_pct = round((price - prev) / prev * 100, 2)

        return {
            'price': price,
            'pe': pe,
            'growth': growth,
            'peg': result.get('peg'),
            'verdict': result.get('peg_status', '—'),
            'note': result.get('note', ''),
            'chg_pct': chg_pct,
        }
    except Exception as e:
        return {'price': None, 'pe': None, 'growth': None, 'peg': None,
                'verdict': f'获取失败({e})', 'note': ''}


def get_db_data(db_code: str) -> dict:
    """Query DSA DB for latest AI analysis."""
    try:
        conn = sqlite3.connect(DSA_DB)
        cur = conn.cursor()
        cur.execute("""
            SELECT operation_advice, sentiment_score, trend_prediction,
                   ideal_buy, secondary_buy, stop_loss, take_profit, analysis_summary
            FROM analysis_history
            WHERE code = ?
            ORDER BY created_at DESC
            LIMIT 1
        """, (db_code,))
        row = cur.fetchone()
        conn.close()
        if row:
            return {
                'advice':    row[0] or '—',
                'score':     row[1],
                'trend':     row[2] or '—',
                'ideal_buy': row[3],
                '2nd_buy':   row[4],
                'stop_loss': row[5],
                'target':    row[6],
                'summary':   (row[7][:80] + '...') if row[7] and len(str(row[7])) > 80 else (row[7] or ''),
            }
    except Exception as e:
        pass
    return {'advice': '—', 'score': None, 'trend': '—', 'ideal_buy': None,
            '2nd_buy': None, 'stop_loss': None, 'target': None, 'summary': ''}


def detect_resonance(verdict: str, score: int, trend: str) -> str:
    """Detect when PEG and AI systems agree."""
    if not score:
        return '—'

    # PEG bullish signals
    peg_bullish = any(k in verdict for k in ['📈', '低估', '合理'])
    peg_bearish = any(k in verdict for k in ['🔴', '高估', '略高'])

    # AI bullish signals
    ai_bullish = trend in ['看多', '震荡偏多'] and score >= 60
    ai_bearish = trend in ['看空'] or score < 45

    if peg_bullish and ai_bullish:
        return '✅ 共振买入'
    elif peg_bearish and ai_bearish:
        return '❌ 共振离场'
    elif peg_bullish and score >= 70:
        return '💡 估值+AI双强'
    elif peg_bearish and score < 45:
        return '⚠️ 估值+AI双弱'
    return '—'


# ── Styles ───────────────────────────────────────────────────────────────────

def hdr(cell, bg='1F4E79'):
    cell.font = Font(bold=True, color='000000', size=10)  # black text on dark bg
    cell.fill = PatternFill('solid', fgColor=bg)
    cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)

def dat(cell, bold=False, align='center'):
    cell.font = Font(bold=bold, size=10)
    cell.alignment = Alignment(horizontal=align, vertical='center', wrap_text=True)
    thin = Side(style='thin', color='BFBFBF')
    cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)

def score_bg(score):
    if score is None: return None
    if score >= 70: return 'E2EFDA'
    if score >= 50: return 'FFF2CC'
    return 'FCE4D6'

def verdict_bg(verdict):
    if any(k in verdict for k in ['📈', '低估', '合理✅']): return 'E2EFDA'
    if any(k in verdict for k in ['🔴', '高估']): return 'FCE4D6'
    if any(k in verdict for k in ['略高', '略高估', '🙁']): return 'FFF2CC'
    return None


# ── Main build ───────────────────────────────────────────────────────────────

def build_workbook(out_path: str):
    # 1. Gather all data
    rows_data = []
    for s in STOCKS:
        peg_data = get_peg_data(s['code'], s['market'], s['ctype'])
        db_data = get_db_data(s['db_code'])
        resonance = detect_resonance(
            peg_data.get('verdict', ''),
            db_data.get('score'),
            db_data.get('trend', '')
        )
        rows_data.append({**s, **peg_data, **db_data, 'resonance': resonance})

    # 2. Build workbook
    wb = Workbook()

    # ── Sheet 1: 按市场分组汇总 ───────────────────────────────────────────────
    ws = wb.active
    ws.title = '📊 估值+AI汇总'
    ws.freeze_panes = 'A2'

    cols = [
        '代码', '名称', '市场',
        '现价', '涨跌幅%', 'PE(TTM)', '增速%', 'PEG',
        '估值判断', 'AI评分', '趋势',
        '理想买价', '止损价', '目标价',
        '共振建议', '备注'
    ]
    widths = [9, 12, 7, 9, 8, 8, 7, 6, 18, 7, 9, 9, 9, 9, 12, 35]

    for c, (label, w) in enumerate(zip(cols, widths), 1):
        cell = ws.cell(row=1, column=c, value=label)
        hdr(cell)
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.row_dimensions[1].height = 28

    # ── Market group rows ──────────────────────────────────────────────────
    market_order = ['US', 'HK', 'A']
    market_labels = {'US': '🌎 美股', 'HK': '🇭🇰 港股', 'A': '🇨🇳 A股'}

    row_idx = 2
    for mkt in market_order:
        mkt_stocks = [r for r in rows_data if r['market'] == mkt]
        if not mkt_stocks:
            continue

        # Market header row (merged across all columns)
        cell = ws.cell(row=row_idx, column=1, value=market_labels[mkt])
        hdr(cell, bg='2E75B6')
        for c in range(2, len(cols) + 1):
            cell2 = ws.cell(row=row_idx, column=c)
            hdr(cell2, bg='2E75B6')
        ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=len(cols))
        row_idx += 1

        for r in mkt_stocks:
            peg_v = r.get('verdict', '—')
            score_v = r.get('score')
            chg_v = r.get('chg_pct')  # from fetch_us/hk

            row_vals = [
                r['code'], r['name'], market_labels[mkt].split()[1],
                f"{r['price']:.2f}" if isinstance(r.get('price'), (int,float)) else '—',  # 现价
                f"{chg_v:+.2f}%" if chg_v is not None else '—',  # 涨跌幅
                f"{r['pe']:.2f}" if isinstance(r.get('pe'), (int,float)) else '—',    # PE
                f"{r['growth']:.1f}" if isinstance(r.get('growth'), (int, float)) else '—',  # 增速
                f"{r['peg']:.2f}" if isinstance(r.get('peg'), (int,float)) else '—',  # PEG
                peg_v,                                        # 估值判断
                score_v if score_v else '—',                # AI评分
                r.get('trend', '—'),                        # 趋势
                r['ideal_buy'] if r.get('ideal_buy') else '—',  # 理想买价
                r['stop_loss'] if r.get('stop_loss') else '—',  # 止损价
                r['target'] if r.get('target') else '—',    # 目标价
                r['resonance'],                              # 共振建议
                r.get('note', '') or r.get('summary', ''),  # 备注
            ]

            for c, val in enumerate(row_vals, 1):
                numeric_cols = {4, 5, 6, 7, 8}  # price, chg%, PE, growth, PEG
                cell = ws.cell(row=row_idx, column=c, value=val)
                dat(cell, align='right' if c in numeric_cols else ('left' if c == 16 else 'center'))

            # Color verdict cell (col 9)
            bg = verdict_bg(peg_v)
            if bg:
                ws.cell(row=row_idx, column=9).fill = PatternFill('solid', fgColor=bg)

            # Color score cell (col 10)
            if score_v is not None:
                sc_bg = score_bg(score_v)
                if sc_bg:
                    ws.cell(row=row_idx, column=10).fill = PatternFill('solid', fgColor=sc_bg)
                ws.cell(row=row_idx, column=10).font = Font(bold=True, size=11)

            # Color resonance cell (col 15)
            res = r['resonance']
            if res == '✅ 共振买入':
                ws.cell(row=row_idx, column=15).fill = PatternFill('solid', fgColor='E2EFDA')
                ws.cell(row=row_idx, column=15).font = Font(bold=True, color='375623')
            elif res == '❌ 共振离场':
                ws.cell(row=row_idx, column=15).fill = PatternFill('solid', fgColor='FCE4D6')
                ws.cell(row=row_idx, column=15).font = Font(bold=True, color='C00000')
            elif res != '—':
                ws.cell(row=row_idx, column=15).fill = PatternFill('solid', fgColor='FFF2CC')

            row_idx += 1

    # ── Sheet 2: 原始AI数据 ──────────────────────────────────────────────────
    ws2 = wb.create_sheet(title='🤖 AI分析明细')
    ws2.freeze_panes = 'A2'

    cols2 = ['代码', '名称', '操作建议', 'AI评分', '趋势', '理想买价', '次佳买价', '止损价', '目标价', '分析摘要', '更新时间']
    widths2 = [9, 16, 12, 7, 9, 9, 9, 9, 9, 50, 18]

    for c, (label, w) in enumerate(zip(cols2, widths2), 1):
        cell = ws2.cell(row=1, column=c, value=label)
        hdr(cell)
        ws2.column_dimensions[get_column_letter(c)].width = w
    ws2.row_dimensions[1].height = 28

    # Get all DB records for our 10 stocks from the last 7 days
    conn = sqlite3.connect(DSA_DB)
    cur = conn.cursor()
    codes = [s['db_code'] for s in STOCKS]
    placeholders = ','.join(['?']*len(codes))
    cur.execute(f"""
        SELECT code, name, operation_advice, sentiment_score, trend_prediction,
               ideal_buy, secondary_buy, stop_loss, take_profit, substr(analysis_summary,1,120), created_at
        FROM analysis_history
        WHERE code IN ({placeholders})
          AND created_at >= '{YESTERDAY} 00:00:00'
        ORDER BY sentiment_score DESC, created_at DESC
    """, codes)
    db_rows = cur.fetchall()
    conn.close()

    for r in db_rows:
        next_row = ws2.max_row + 1
        for c, val in enumerate(r, 1):
            cell = ws2.cell(row=next_row, column=c, value=val)
            dat(cell, align='left' if c == 10 else 'center')
        # Color score
        score = r[3]
        if score is not None:
            sc_bg = score_bg(score)
            if sc_bg:
                ws2.cell(row=next_row, column=4).fill = PatternFill('solid', fgColor=sc_bg)
                ws2.cell(row=next_row, column=4).font = Font(bold=True, size=11)

    wb.save(out_path)
    print(f"✅ 统一报告已生成: {out_path} ({len(rows_data)} 只股票)")


# ── CLI ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else '/root/hermes-stock-report-unified.xlsx'
    build_workbook(out)