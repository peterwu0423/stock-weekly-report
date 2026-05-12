#!/usr/bin/env python3
"""
Stock PEG lookup - Peter edition
Usage: python3 peg_lookup.py <stock_code> [growth_rate] [ctype]
Examples:
  python3 peg_lookup.py MSFT              # just price/PE
  python3 peg_lookup.py MSFT 15           # MSFT with 15% growth → PEG analysis
  python3 peg_lookup.py 09988             # Alibaba HK (PE from ADR)
  python3 peg_lookup.py 601985 10         # A-share China Nuclear Power with 10% growth
"""
import sys
import time
import requests
import json

# ── Config ────────────────────────────────────────────────────────────────────
AV_KEY   = 'HC5ZTUQT2ASQTKNG'          # Alpha Vantage (25 calls/day, free)
FH_KEY   = ''                            # Finnhub (fill when available)
CACHE_FILE = '/tmp/av_growth_cache.json'

SINA_HDR = {'Referer': 'https://finance.sina.com.cn', 'User-Agent': 'Mozilla/5.0'}
EM_HDR   = {'Referer': 'https://www.eastmoney.com',   'User-Agent': 'Mozilla/5.0'}
AV_HDR   = {'User-Agent': 'Mozilla/5.0'}
FH_HDR   = {'User-Agent': 'Mozilla/5.0'}

# ── Market detection ─────────────────────────────────────────────────────────

def detect(code: str) -> str:
    c = code.strip()
    if c.isalpha(): return 'US'
    # HK: 4-5 digit numeric codes (e.g. 09988, 9618)
    if c.isdigit() and len(c) in (4, 5): return 'HK'
    if c.startswith('6'): return 'SH'
    return 'SZ'


# ── Alpha Vantage growth cache ────────────────────────────────────────────────

def _load_cache() -> dict:
    try:
        with open(CACHE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def _save_cache(cache: dict):
    with open(CACHE_FILE, 'w') as f:
        json.dump(cache, f)

# ── Separate cache files to keep concerns distinct ───────────────────────────
_EPS_CACHE_FILE = '/tmp/av_eps_cache.json'

def _load_eps_cache() -> dict:
    try:
        with open(_EPS_CACHE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def _save_eps_cache(cache: dict):
    with open(_EPS_CACHE_FILE, 'w') as f:
        json.dump(cache, f)

def get_quarterly_eps_av(symbol: str) -> dict | None:
    """
    Fetch quarterly EPS from Alpha Vantage EARNINGS API.
    Caches for 7 days. Returns {'quarterly': [(date, eps), ...], 'annual': {date: eps}}.
    """
    cache = _load_eps_cache()
    now = time.time()
    entry = cache.get(symbol)

    if entry and (now - entry.get('ts', 0)) < 7 * 86400:
        return entry.get('data')

    try:
        r = requests.get(
            'https://www.alphavantage.co/query'
            f'?function=EARNINGS&symbol={symbol}&apikey={AV_KEY}',
            headers=AV_HDR, timeout=20
        )
        d = r.json()
        if 'Note' in d:
            # Rate limited — return stale cache if available
            if entry:
                return entry.get('data')
            print(f"  [AV EARNINGS] {symbol} rate limited", file=sys.stderr)
            return None

        quarterly = []
        for r_ep in d.get('quarterlyEarnings', []):
            date = r_ep.get('fiscalDateEnding', '')
            eps_str = r_ep.get('reportedEPS', '')
            if date and eps_str not in ('', 'None'):
                try:
                    quarterly.append((date, float(eps_str)))
                except ValueError:
                    pass

        annual = {}
        for r_ep in d.get('annualEarnings', []):
            date = r_ep.get('fiscalDateEnding', '')
            eps_str = r_ep.get('reportedEPS', '')
            if date and eps_str not in ('', 'None'):
                try:
                    annual[date] = float(eps_str)
                except ValueError:
                    pass

        result = {'quarterly': quarterly, 'annual': annual}
        cache[symbol] = {'data': result, 'ts': now}
        _save_eps_cache(cache)
        print(f"  [AV EARNINGS] {symbol}: {len(quarterly)} quarters, {len(annual)} annual", file=sys.stderr)
        return result
    except Exception as e:
        print(f"  [AV EARNINGS] {symbol} failed: {e}", file=sys.stderr)
        if entry:
            return entry.get('data')
        return None


def get_growth_av(symbol: str) -> dict | None:
    """
    Fetch YOY revenue & netincome growth from Alpha Vantage INCOME_STATEMENT.
    Caches for 7 days (respects 25 calls/day limit).
    Returns {revenue_growth, netincome_growth} or None.
    """
    cache = _load_cache()
    now = time.time()
    entry = cache.get(symbol)

    if entry and (now - entry.get('ts', 0)) < 7 * 86400:
        return entry.get('data')

    try:
        r = requests.get(
            'https://www.alphavantage.co/query'
            f'?function=INCOME_STATEMENT&symbol={symbol}&apikey={AV_KEY}',
            headers=AV_HDR, timeout=20
        )
        d = r.json()
        reports = d.get('annualReports', [])
        if len(reports) < 2:
            return None

        # Most recent year vs prior year
        curr = reports[0]
        prev = reports[1]

        rev_growth = None
        if float(prev['totalRevenue']) > 0:
            rev_growth = (float(curr['totalRevenue']) - float(prev['totalRevenue'])) \
                         / float(prev['totalRevenue']) * 100

        ni_growth = None
        if float(prev['netIncome']) > 0:
            ni_growth = (float(curr['netIncome']) - float(prev['netIncome'])) \
                        / float(prev['netIncome']) * 100

        result = {'revenue_growth': rev_growth, 'netincome_growth': ni_growth}
        cache[symbol] = {'data': result, 'ts': now}
        _save_cache(cache)
        print(f"  [AV] {symbol}: rev={rev_growth:.1f}%  ni={ni_growth:.1f}%", file=sys.stderr)
        return result
    except Exception as e:
        print(f"  [AV] {symbol} failed: {e}", file=sys.stderr)
        if entry:
            return entry.get('data')
        return None


# ── Data fetchers ─────────────────────────────────────────────────────────────

def fetch_us(code: str) -> dict:
    """Sina US stock (gb_ prefix). Fields: [0]name [1]price [2]chg% [3]time
    [4]chg_amt [5]open [6]high [7]low [8]52w_high [9]52w_low
    [13]PE [14]EPS [15]cap [16]chg_amt2"""
    r = requests.get(f'https://hq.sinajs.cn/list=gb_{code.lower()}', headers=SINA_HDR, timeout=10)
    r.encoding = 'gbk'
    r.raise_for_status()
    fields = r.text.split('"')[1].split(',')
    n = len(fields)
    return {
        'name':    fields[0],
        'price':   float(fields[1])  if n > 1 and fields[1]  else None,
        'chg_pct': float(fields[2])  if n > 2 and fields[2]  else None,
        'pe':      float(fields[13]) if n > 13 and fields[13] else None,
        'eps':     float(fields[14]) if n > 14 and fields[14] else None,
        'high52w': float(fields[8])  if n > 8  and fields[8]  else None,
        'low52w':  float(fields[9])  if n > 9  and fields[9]  else None,
    }


def fetch_hk(code: str) -> dict:
    """HK stock via Sina hk_ + Tencent + US ADR fallback for PE/PB.
    Sina uses 5-digit codes (09618 not 9618)."""
    code = code.strip().zfill(5)

    # Sina price + 52w data
    r = requests.get(f'https://hq.sinajs.cn/list=hk{code}', headers=SINA_HDR, timeout=10)
    r.raise_for_status()
    t = r.text.split('"')[1]
    if not t.strip():
        raise ValueError(f"Empty response for HK code {code}")
    fields = t.split(',')
    name = fields[1]
    price = float(fields[2])

    pe, pb, eps = None, None, None

    # 1. US ADR PE for dual-listed stocks (more reliable via US GAAP)
    adr_map = {'09988': 'baba', '09618': 'jd', '03690': 'jkd', '01810': 'xiaomi'}
    if code in adr_map:
        try:
            r3 = requests.get(
                f'https://hq.sinajs.cn/list=gb_{adr_map[code]}',
                headers=SINA_HDR, timeout=10
            )
            r3.encoding = 'gbk'
            adr = r3.text.split('"')[1].split(',')
            if len(adr) > 14 and adr[13]:
                pe = float(adr[13])
            if len(adr) > 14 and adr[14]:
                eps = float(adr[14])
        except Exception:
            pass

    # 2. Tencent for PB (Tencent field 56 is generally reliable)
    try:
        r2 = requests.get(
            f'https://qt.gtimg.cn/q=r_hk{code}',
            headers={'Referer': 'https://finance.qq.com', 'User-Agent': 'Mozilla/5.0'},
            timeout=10
        )
        r2.encoding = 'gbk'
        tf = r2.text.split('~')
        if len(tf) > 56 and tf[56]:
            pb = float(tf[56])
    except Exception:
        pass

    return {
        'name':    name,
        'price':   price,
        'pe':      pe,
        'pb':      pb,
        'eps':     eps,
        'high52w': float(fields[15]) if len(fields) > 15 and fields[15] else None,
        'low52w':  float(fields[16]) if len(fields) > 16 and fields[16] else None,
    }


def fetch_cn(code: str) -> dict:
    """A-share via Sina (sh6xxxxxx / sz0xxxxxx)."""
    prefix = 'sh' if detect(code) == 'SH' else 'sz'
    r = requests.get(f'https://hq.sinajs.cn/list={prefix}{code}', headers=SINA_HDR, timeout=10)
    r.raise_for_status()
    fields = r.text.split('"')[1].split(',')
    name = fields[0]
    price = float(fields[3])

    pe, pb = None, None

    # Eastmoney PE/PB (secid format: 1.SH / 0.SZ)
    em_secid = '1.' + code if prefix == 'sh' else '0.' + code
    try:
        r2 = requests.get(
            f'https://push2.eastmoney.com/api/qt/stock/get?secid={em_secid}'
            '&fields=f57,f58,f162,f167,f168',
            headers=EM_HDR, timeout=10
        )
        d2 = r2.json()
        raw = (d2.get('data') or {})

        def f162():
            v = raw.get('f162')
            return float(v) / 100 if v and v not in (0, '0', '') else None

        def f167():
            v = raw.get('f167')
            return float(v) / 100 if v and v not in (0, '0', '') else None

        def f168():
            v = raw.get('f168')
            return float(v) / 100 if v and v not in (0, '0', '') else None

        pe = f167()
        pb = f168()
    except Exception:
        pass

    return {'name': name, 'price': price, 'pe': pe, 'pb': pb}


# ── Valuation judge ───────────────────────────────────────────────────────────

def judge(pe: float, growth: float, ctype: str = 'growth') -> dict:
    """Peter's PEG framework."""
    type_labels = {
        'growth':  '成长型（PE 30-50）',
        'mature':  '成熟型（PE 20-30）',
        'ai_chip': 'AI半导体（PE 40-80）',
        'early':   '早期（亏损/高增长）',
    }
    pe_ranges = {
        'growth':  '30 – 50',
        'mature':  '20 – 30',
        'ai_chip': '40 – 80',
        'early':   '> 80（PS 看）',
    }

    peg = round(pe / growth, 2) if growth and growth > 0 else None

    def peg_status(g, p):
        if p is None:
            if g < 0: return '⚠️ 负增长，PE/PEG参考性弱'
            return '无法判断'
        if g <= 5: return '低速增长，PEG参考性弱'
        if p < 0.8: return '严重低估 📈'
        if p < 1.1: return '合理区间 ✅'
        if p < 1.5: return '略高 🙁'
        return '严重高估 🔴'

    def pe_status(p, rng):
        lo, hi = map(int, rng.split(' – '))
        if p < lo * 0.8:   return '低估 📈'
        if p <= hi * 1.2:  return '合理区间 ✅'
        return '高估 🔴'

    return {
        'pe':          pe,
        'growth':      growth,
        'peg':         peg,
        'peg_status':  peg_status(growth, peg),
        'pe_status':   pe_status(pe, pe_ranges.get(ctype, '30 – 50')),
        'type_label':  type_labels.get(ctype, '成长型'),
        'pe_range':    pe_ranges.get(ctype, '30 – 50'),
    }


# ── Auto-growth lookup ────────────────────────────────────────────────────────

def auto_growth(code: str, market: str) -> float | None:
    """Try to get growth rate for a stock. Returns growth % or None.

    For US/HK: uses Alpha Vantage INCOME_STATEMENT NI growth, but guards against
    depressed-base artifacts (>100% NI growth typically means base year was weak).
    When NI growth is unreliable, falls back to revenue growth and adds a note.
    """
    note = None  # extra context to print later

    # US: use Alpha Vantage
    if market == 'US':
        g = get_growth_av(code.upper())
        if g:
            ni_g = g['netincome_growth']
            rev_g = g['revenue_growth']
            # Guard: >100% NI growth usually means prior year was abnormally low
            if ni_g is not None and ni_g > 100:
                note = (
                    f"  ⚠️ NI增长{ni_g:.0f}%因2024年基数异常低({rev_g:.1f}%营收增长更可靠)\n"
                    f"    已改用营收增长用于PEG计算\n"
                )
                ni_g = None   # discard inflated NI growth
            else:
                note = None
            if ni_g is not None:
                return (ni_g, None)
            if rev_g is not None:
                return (rev_g, note)  # note is None unless we set it above

    # HK: use US ADR for dual-listed stocks
    if market == 'HK':
        adr_map = {'09988': 'baba', '09618': 'jd', '03690': 'jkd', '01810': 'xiaomi'}
        normalized = code.strip().zfill(5)
        if normalized in adr_map:
            g = get_growth_av(adr_map[normalized].upper())
            if g:
                ni_g = g['netincome_growth']
                rev_g = g['revenue_growth']
                if ni_g is not None and ni_g > 100:
                    ni_g = None
                return (ni_g or rev_g), None

    # A-share: Finnhub fallback when key available
    # (not implemented yet — FH_KEY not set)
    return (None, None)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return

    code   = sys.argv[1]
    growth = float(sys.argv[2]) if len(sys.argv) > 2 else None
    ctype  = sys.argv[3] if len(sys.argv) > 3 else 'growth'
    market = detect(code)

    print(f"\n{'='*50}")
    print(f"📊 {code} ({market}股)")
    print(f"{'='*50}")

    try:
        if market == 'US':
            d = fetch_us(code)
        elif market == 'HK':
            d = fetch_hk(code)
        else:
            d = fetch_cn(code)

        name = d.get('name', '?')
        price = d.get('price')
        sym = '$' if market == 'US' else ('HK$' if market == 'HK' else '¥')
        print(f"公司：{name}")
        print(f"现价：{sym}{price:.2f}" if price else "现价：暂无")

        chg = d.get('chg_pct')
        if chg is not None:
            print(f"涨跌：{'+' if chg > 0 else ''}{chg:.2f}%")

        pe = d.get('pe')
        if pe:
            print(f"PE(TTM)：{pe:.2f}")
        else:
            print("PE：暂无（需财报）")

        if d.get('eps') and market == 'US':
            print(f"EPS(TTM)：${d['eps']:.2f}")

        # ── Quarterly EPS from Alpha Vantage EARNINGS API ──────────────────
        # Also compute a TTM EPS from 4 most recent quarters (avoids Sina stale data)
        eps_data = None
        if market == 'US':
            eps_data = get_quarterly_eps_av(code.upper())
            q_eps = eps_data.get('quarterly', []) if eps_data else []
            if q_eps:
                # Show up to 8 quarters
                print(f"\n季度EPS（近8季）：")
                for date, eps in q_eps[:8]:
                    bar = '█' * int(eps * 10) if eps > 0 else '░' * int(abs(eps) * 10)
                    print(f"  {date[:7]}: ${eps:.2f} {bar}")

                # Compute TTM EPS from 4 most recent quarters
                if len(q_eps) >= 4:
                    ttm_eps = sum(e for _, e in q_eps[:4])
                    q_yoy = None
                    if len(q_eps) >= 8:
                        prev_4q = sum(e for _, e in q_eps[4:8])
                        if prev_4q != 0:
                            q_yoy = (sum(e for _, e in q_eps[:4]) - prev_4q) / abs(prev_4q) * 100
                    print(f"  → 近4季EPS TTM: ${ttm_eps:.2f}（from AV EARNINGS, 更准确）")
                    if q_yoy is not None:
                        print(f"  → 近4季YoY增长: {q_yoy:+.1f}%")
                    # Override Sina EPS/PE with our TTM computation
                    if ttm_eps > 0 and price:
                        pe_ttm = price / ttm_eps
                        print(f"\n⚠️ 注意：PE已用AV季度EPS重新计算（Sina数据可能过时）")
                        print(f"  Sina PE: {pe:.2f} | AV TTM PE: {pe_ttm:.2f}")
                        pe = pe_ttm

        if d.get('high52w'):
            print(f"52W区间：{d['low52w']} – {d['high52w']}")

        if d.get('pb'):
            print(f"PB：{d['pb']:.2f}")

    except Exception as e:
        import traceback
        print(f"获取数据失败: {e}")
        traceback.print_exc()
        return

    # Auto-grow if not provided
    if growth is None:
        print(f"\n⏳ 尝试自动获取增长率 ...", file=sys.stderr)
        growth, growth_note = auto_growth(code, market)
        if growth is not None:
            print(f"  → 自动获取到增长率: {growth:.1f}%（如需调整请重新运行并指定）", file=sys.stderr)
            if growth_note:
                print(growth_note, file=sys.stderr)
            print(f"\n⚠️ 自动增长率仅供参考，建议核实后自行判断", file=sys.stderr)
        else:
            print(f"\n⚠️ 需要增长率才能算PEG")
            print(f"  用法: python3 peg_lookup.py {code} <增长率> [类型]")
            print(f"  类型: growth(默认) / mature / ai_chip / early")
            return

    if growth and pe:
        j = judge(pe, growth, ctype)
        print(f"\n{'='*50}")
        print(f"📈 估值分析（增长率: {growth:.1f}%）")
        print(f"{'='*50}")
        print(f"PE(TTM)：{j['pe']} → {j['pe_status']}")
        print(f"预期增速：{growth:.1f}%")
        print(f"PEG：{j['peg']} → {j['peg_status']}")
        print(f"估值类型：{j['type_label']}")
        print(f"合理PE区间：{j['pe_range']}")


if __name__ == '__main__':
    main()