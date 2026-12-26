# 估值看板的数据：每日估值（收盘价、市盈率 TTM、市净率）、分红记录、10 年期国债收益率
# 来源：东方财富数据中心 datacenter-web.eastmoney.com
# 文件格式（英文逗号分隔，日期 yymmdd）：
#   val_<代码>.txt   日期:收盘价:市盈率TTM:市净率
#   div_<代码>.txt   除息日:每股税前现金分红（元）:是否年度末期分红（1/0）
#   bond10y.txt      日期:10 年期国债收益率（%）
# stocks.json 里加一只股票，下次运行会自动拉取它的全部历史
import json, re, time, urllib.parse, urllib.request
from datetime import date, timedelta
from pathlib import Path

D = Path(__file__).parent
API = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
HK_API = 'https://datacenter.eastmoney.com/securities/api/data/v1/get'
START = '2018-01-01'


def query(report, columns, flt='', sort='', desc=True, page=1, size=500):
    params = {'reportName': report, 'columns': columns, 'pageSize': size, 'pageNumber': page,
              'sortColumns': sort, 'sortTypes': -1 if desc else 1}
    if flt:
        params['filter'] = flt
    url = API + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.loads(r.read().decode('utf8'))
    if not res.get('success') or not res.get('result'):
        raise RuntimeError(f'{report} 没有返回数据')
    return res['result']


def query_all(report, columns, flt, sort):
    rows, page = [], 1
    while True:
        r = query(report, columns, flt, sort, desc=False, page=page)
        rows += r['data']
        if page >= r['pages']:
            return rows
        page += 1
        time.sleep(0.3)


def get_json(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode('utf8'))


def ymd(s):
    return s[:10]


def compact(d):
    return d[2:].replace('-', '')


def num(x, nd=4):
    return ('%.*f' % (nd, x)).rstrip('0').rstrip('.')


def load(name):
    """文件 -> {'2026-10-30': [字段...]}"""
    p = D / name
    if not p.exists():
        return {}
    out = {}
    for item in p.read_text().strip().split(','):
        if item:
            k, *v = item.split(':')
            out['20' + k[:2] + '-' + k[2:4] + '-' + k[4:6]] = v
    return out


def save(name, rows):
    (D / name).write_text(','.join(compact(d) + ':' + ':'.join(v) for d, v in sorted(rows.items())) + '\n')


def update_valuation(code, name, keep):
    """keep(date) 判断某天是否已收盘；文件不存在时拉全部历史，否则只拉最近 30 天覆盖"""
    if code.upper().endswith('.HK'):
        return update_valuation_hk(code, name, keep)
    if code.upper().endswith('.US'):
        return update_valuation_us(code, name, keep)
    fname = f'val_{code}.txt'
    old = load(fname)
    # 第 4 个字段是总市值，用来算回购注销收益率（回购注销金额 ÷ 总市值）。
    # 旧文件只有 3 列时强制重拉全历史，补上总市值列。
    if old and any(len(v) < 4 for v in old.values()):
        old = {}
    cols = 'TRADE_DATE,CLOSE_PRICE,PE_TTM,PB_MRQ,TOTAL_MARKET_CAP'
    flt = f'(SECURITY_CODE="{code.split(".")[0]}")'
    if old:
        data = query('RPT_VALUEANALYSIS_DET', cols, flt, 'TRADE_DATE', size=30)['data']
    else:
        data = query_all('RPT_VALUEANALYSIS_DET', cols, flt, 'TRADE_DATE')
    new = {}
    for x in data:
        d = ymd(x['TRADE_DATE'])
        if d < START or not keep(d) or None in (x['CLOSE_PRICE'], x['PE_TTM'], x['PB_MRQ'], x['TOTAL_MARKET_CAP']):
            continue
        new[d] = [num(x['CLOSE_PRICE'], 3), num(x['PE_TTM']), num(x['PB_MRQ']), num(x['TOTAL_MARKET_CAP'])]
    if not new:
        return f'{name}估值：没有读到数据，沿用原数据'
    last = max(old) if old else '—'
    old.update(new)
    save(fname, old)
    return f'{name}估值：{last} → {max(old)}（共 {len(old)} 天）'


def update_dividends(code, name):
    if code.upper().endswith('.HK'):
        return update_dividends_hk(code, name)
    if code.upper().endswith('.US'):
        return update_dividends_us(code, name)
    cols = 'EX_DIVIDEND_DATE,PRETAX_BONUS_RMB,ASSIGN_PROGRESS,REPORT_DATE'
    flt = f'(SECURITY_CODE="{code.split(".")[0]}")'
    data = query('RPT_SHAREBONUS_DET', cols, flt, 'EX_DIVIDEND_DATE', size=100)['data']
    rows = {}
    for x in data:
        ex, amt = x.get('EX_DIVIDEND_DATE'), x.get('PRETAX_BONUS_RMB')
        # 只算已经实施、有除息日的现金分红；PRETAX_BONUS_RMB 是每 10 股派息
        if ex and amt and x.get('ASSIGN_PROGRESS') == '实施分配' and ymd(ex) >= '2016-01-01':
            # 第三个字段：1 = 年度末期分红（报告期 12-31），0 = 中期/季度分红
            final = '1' if (x.get('REPORT_DATE') or '')[5:10] == '12-31' else '0'
            rows[ymd(ex)] = [num(amt / 10), final]
    if not rows:
        return f'{name}分红：没有读到数据，沿用原数据'
    old = load(f'div_{code}.txt')
    save(f'div_{code}.txt', rows)
    added = sorted(set(rows) - set(old))
    return f'{name}分红：{len(rows)} 次' + (f'，新增除息日 {", ".join(added)}' if added and old else '')


def hk_dividend_data(symbol):
    """港股分红公告（02313 这类东方财富五位代码）。"""
    params = {
        'reportName': 'RPT_HKF10_MAIN_DIVBASIC',
        'columns': 'SECURITY_CODE,NOTICE_DATE,REPORT_TYPE,EX_DIVIDEND_DATE,YEAR,PLAN_EXPLAIN,IS_BFP',
        'filter': f'(SECURITY_CODE="{symbol}")(IS_BFP="0")',
        'pageNumber': 1, 'pageSize': 500,
        'sortColumns': 'NOTICE_DATE,EX_DIVIDEND_DATE', 'sortTypes': '-1,-1',
        'source': 'F10', 'client': 'PC',
    }
    res = get_json(HK_API + '?' + urllib.parse.urlencode(params)).get('result') or {}
    return res.get('data') or []


def hk_amount_hkd(plan):
    """从'每股派人民币…(相当于港币0.88元)'里取港币每股派息。"""
    m = re.search(r'港币\s*([0-9]+(?:\.[0-9]+)?)\s*元', plan or '')
    return float(m.group(1)) if m else None


def hk_prices(symbol):
    """港股不复权日线收盘价（腾讯行情，每次最多 640 条），返回 {YYYY-MM-DD: close}。"""
    tencent = 'hk' + symbol
    try:
        out = {}
        end = ''
        for _ in range(10):
            p = (f'{tencent},day,{START},{end},640,qfq' if end
                 else f'{tencent},day,,,640,qfq')
            url = ('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='
                   + urllib.parse.quote(p, safe=','))
            rows = ((get_json(url).get('data') or {}).get(tencent) or {}).get('day') or []
            if not rows:
                break
            for r in rows:
                if len(r) >= 3:
                    try:
                        out[r[0]] = float(r[2])
                    except ValueError:
                        pass
            if rows[0][0] <= START:
                break
            end = (date.fromisoformat(rows[0][0]) - timedelta(days=1)).isoformat()
        return out
    except Exception:
        # 腾讯行情偶发 501/限流时，用 Yahoo 的港股日线兜底。
        # Yahoo 港股代码是 4 位（00700 -> 0700.HK，09988 -> 9988.HK）。
        return _yahoo_chart(symbol.lstrip('0').zfill(4) + '.HK')[0]


def hk_result_dates(symbol):
    """港股业绩公告日（用于判断某一期财报何时可以进入历史序列）。"""
    dates = set()
    bad = ('日期', '會議', '会议', '预告', '預告', '盈喜', '警告', '澄清', '快报', '快報', '发布会', '發布會')
    for page in range(1, 30):
        params = {'sr': -1, 'page_size': 100, 'page_index': page, 'ann_type': 'H',
                  'client_source': 'web', 'stock_list': symbol, 'f_node': 0}
        url = 'https://np-anotice-stock.eastmoney.com/api/security/ann?' + urllib.parse.urlencode(params)
        rows = ((get_json(url).get('data') or {}).get('list') or [])
        if not rows:
            break
        for x in rows:
            title = x.get('title') or ''
            if ('业绩' in title or '業績' in title) and not any(w in title for w in bad):
                d = ymd(x.get('notice_date') or '')
                if d:
                    dates.add(d)
        if (rows[-1].get('notice_date') or '')[:10] < '2017-01-01':
            break
    return sorted(dates)


def hk_valuation_series(symbol):
    """用已披露财报的 EPS_TTM / BPS 构造 [(公告日, EPS_TTM, BPS)]。

    东方财富没有港股历史 PE/PB 日线；使用 F10 财报指标，并按实际
    业绩公告日期切换季度、中报和年报口径。
    """
    params = {
        'reportName': 'RPT_HKF10_FN_MAININDICATOR',
        'columns': 'REPORT_DATE,REPORT_TYPE,EPS_TTM,BPS,CURRENCY',
        'filter': f'(SECUCODE="{symbol}.HK")',
        'pageNumber': 1, 'pageSize': 500,
        'sortColumns': 'REPORT_DATE', 'sortTypes': '-1',
        'source': 'F10', 'client': 'PC',
    }
    reports = (get_json(HK_API + '?' + urllib.parse.urlencode(params)).get('result') or {}).get('data') or []
    # 指标接口没有可靠的公告日；从港股公告中取“业绩公告”的实际发布日期。
    try:
        result_dates = hk_result_dates(symbol)
    except Exception:
        result_dates = []
    out = []
    for x in sorted(reports, key=lambda r: r.get('REPORT_DATE') or ''):
        d = ymd(x.get('REPORT_DATE') or '')
        eps, bps = x.get('EPS_TTM'), x.get('BPS')
        if eps is None or bps is None or eps == 0 or bps == 0:
            continue
        end = (date.fromisoformat(d) + timedelta(days=180)).isoformat()
        avail = next((x for x in result_dates if d < x <= end), None)
        if not avail:
            avail = (date.fromisoformat(d) + timedelta(days=120)).isoformat()
        out.append((avail, d, float(eps), float(bps)))
    out.sort()
    return [(avail, eps, bps) for avail, _, eps, bps in out]


def hk_total_shares(symbol):
    """腾讯行情 HK quote 第 69 个字段为总股本（用于估算回购注销收益率的分母）。"""
    req = urllib.request.Request('https://qt.gtimg.cn/q=hk' + symbol,
                                 headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        parts = r.read().decode('gbk', 'ignore').split('~')
    if len(parts) <= 69:
        raise RuntimeError('腾讯行情没有总股本字段')
    shares = float(parts[69])
    if shares <= 0:
        raise RuntimeError('腾讯行情总股本为空')
    return shares


def update_valuation_hk(code, name, keep):
    symbol = code.split('.')[0].zfill(5)
    fname = f'val_{code}.txt'
    old = load(fname)
    series = hk_valuation_series(symbol)
    prices = hk_prices(symbol)
    shares = hk_total_shares(symbol)
    new = {}
    i = -1
    cny, hkd = sorted(_usd_cny().items()), sorted(_usd_hkd().items())
    ci = hi = -1
    cv = hv = None
    for d, close in sorted(prices.items()):
        if d < START or not keep(d):
            continue
        while i + 1 < len(series) and series[i + 1][0] <= d:
            i += 1
        if i < 0:
            continue
        while ci + 1 < len(cny) and cny[ci + 1][0] <= d:
            ci += 1; cv = cny[ci][1]
        while hi + 1 < len(hkd) and hkd[hi + 1][0] <= d:
            hi += 1; hv = hkd[hi][1]
        _, eps, bps = series[i]
        # 东财港股 F10 的 EPS_TTM / BPS 统一按人民币列示；行情价格是港元。
        # 用当日 USDCNY 与 USDHKD 把人民币折成港元（CURRENCY 字段写的是行情币种）。
        if not (cv and hv):
            continue
        eps *= hv / cv
        bps *= hv / cv
        # 第 4 列交总市值。股本用最新总股本近似，便于用同一个公式算港股的
        # 「过去 12 个月回购注销金额 ÷ 总市值」；与 A 股的逐日市值列兼容。
        new[d] = [num(close, 3), num(close / eps), num(close / bps), num(close * shares)]
    if not new:
        return f'{name}估值：没有读到数据，沿用原数据'
    last = max(old) if old else '—'
    old.update(new)
    save(fname, old)
    return f'{name}估值：{last} → {max(old)}（共 {len(old)} 天，港股按财报换算）'


def update_dividends_hk(code, name):
    symbol = code.split('.')[0].zfill(5)
    rows = {}
    for x in hk_dividend_data(symbol):
        ex = (x.get('EX_DIVIDEND_DATE') or '').replace('/', '-')
        kind = x.get('REPORT_TYPE')
        final = '1' if kind == '年度分配' else '0' if kind in ('中期分配', '特别分配') else None
        amount = hk_amount_hkd(x.get('PLAN_EXPLAIN'))
        if ex >= '2016-01-01' and final is not None and amount is not None:
            # 特别股息可能与年度末期息同一天除息：按除息日合并求和，不能覆盖。
            if ex in rows:
                rows[ex][0] += amount
                if final == '1':
                    rows[ex][1] = '1'
            else:
                rows[ex] = [amount, final]
    if not rows:
        return f'{name}分红：没有读到数据，沿用原数据'
    old = load(f'div_{code}.txt')
    save(f'div_{code}.txt', {d: [num(v[0]), v[1]] for d, v in rows.items()})
    added = sorted(set(rows) - set(old))
    return f'{name}分红：{len(rows)} 次' + (f'，新增除息日 {", ".join(added)}' if added and old else '')


# 美股：财报里的 EPS 是每普通股，价格是每 ADS。每 ADS 对应的普通股数量。
US_ADS = {'PDD': 4, 'TCOM': 1, 'BEKE': 3, 'RERE': 2 / 3}
_USD_CNY = None


def _yahoo_chart(symbol):
    """Yahoo 日线（含除息事件）。"""
    url = ('https://query1.finance.yahoo.com/v8/finance/chart/'
           + urllib.parse.quote(symbol)
           + '?range=10y&interval=1d&events=div%2Csplits')
    result = get_json(url)['chart']['result'][0]
    prices = {}
    for ts, close in zip(result.get('timestamp') or [], result['indicators']['quote'][0].get('close') or []):
        if close is not None:
            prices[date.fromtimestamp(ts).isoformat()] = float(close)
    divs = {}
    for x in (result.get('events') or {}).get('dividends', {}).values():
        divs[date.fromtimestamp(int(x['date'])).isoformat()] = float(x['amount'])
    return prices, divs


def _usd_cny():
    global _USD_CNY
    if _USD_CNY is None:
        _USD_CNY = _yahoo_chart('CNY=X')[0]
    return _USD_CNY


_USD_HKD = None


def _usd_hkd():
    global _USD_HKD
    if _USD_HKD is None:
        _USD_HKD = _yahoo_chart('HKD=X')[0]
    return _USD_HKD


def us_total_shares(ticker):
    """腾讯美股行情第 62 个字段是总股本（ADS/普通股，按该股行情口径）。"""
    req = urllib.request.Request('https://qt.gtimg.cn/q=us' + ticker,
                                 headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        parts = r.read().decode('gbk', 'ignore').split('~')
    if len(parts) <= 62:
        raise RuntimeError('腾讯美股行情没有总股本字段')
    n = float(parts[62])
    if n <= 0:
        raise RuntimeError('腾讯美股行情总股本为空')
    return n


def us_valuation_series(ticker):
    """美股季度指标 → [(可用日期, 每ADS的TTM EPS, TTM ROE)]。

    东方财富美股 F10 的基本 EPS 是每普通股；用四个单季相加得 TTM。
    TTM ROE 用四个单季 ROE_AVG 相加（近似年化）。PE/PB 会再用 ADS 比例和汇率换算。
    """
    suffix = 'O' if ticker in ('PDD', 'TCOM') else 'N'
    params = {
        'reportName': 'RPT_USF10_FN_GMAININDICATOR',
        'columns': 'REPORT_DATE,REPORT_TYPE,DATE_TYPE_CODE,BASIC_EPS,ROE_AVG,NOTICE_DATE,CURRENCY_ABBR',
        'filter': f'(SECUCODE="{ticker}.{suffix}")',
        'pageNumber': 1, 'pageSize': 500,
        'sortColumns': 'REPORT_DATE', 'sortTypes': '-1', 'source': 'SECURITIES', 'client': 'PC',
    }
    rows = ((get_json(HK_API + '?' + urllib.parse.urlencode(params)).get('result') or {}).get('data') or [])
    q = {}
    for x in rows:
        if x.get('DATE_TYPE_CODE') not in ('003', '006', '008', '007'):
            continue
        if x.get('BASIC_EPS') is None or x.get('ROE_AVG') is None:
            continue
        d = (x.get('REPORT_DATE') or '')[:10]
        notice = (x.get('NOTICE_DATE') or '')[:10] or (date.fromisoformat(d) + timedelta(days=120)).isoformat()
        # 同一报告期保留公告日期最新的版本
        if d not in q or notice > q[d][0]:
            q[d] = (notice, float(x['BASIC_EPS']), float(x['ROE_AVG']))
    qs = sorted((d, *v) for d, v in q.items())
    out = {}
    ads = US_ADS.get(ticker, 1)
    for i in range(3, len(qs)):
        chunk = qs[i - 3:i + 1]
        avail = max(x[1] for x in chunk)
        eps = sum(x[2] for x in chunk) * ads
        roe = sum(x[3] for x in chunk)
        out[avail] = (eps, roe)
    return sorted((d, eps, roe) for d, (eps, roe) in out.items())


def update_valuation_us(code, name, keep):
    ticker = code.split('.')[0]
    prices, _ = _yahoo_chart(ticker)
    fx = _usd_cny()
    series = us_valuation_series(ticker)
    shares = us_total_shares(ticker)
    fxd = sorted(fx)
    fi, fv = -1, None
    new, i = {}, -1
    for d, close in sorted(prices.items()):
        if d < START or not keep(d):
            continue
        # 用不晚于当天的最近汇率（港股用 HK 数据；美股中概股财报是人民币）
        while fi + 1 < len(fxd) and fxd[fi + 1] <= d:
            fi += 1; fv = fx[fxd[fi]]
        while i + 1 < len(series) and series[i + 1][0] <= d:
            i += 1
        if i < 0 or fv is None:
            continue
        _, eps_ads, roe = series[i]
        if not eps_ads:
            continue
        pe = close * fv / eps_ads
        pb = pe * roe / 100
        new[d] = [num(close, 3), num(pe), num(pb), num(close * shares)]
    if not new:
        return f'{name}估值：没有读到数据，沿用原数据'
    old = load(f'val_{code}.txt')
    last = max(old) if old else '—'
    old.update(new)
    save(f'val_{code}.txt', old)
    return f'{name}估值：{last} → {max(old)}（共 {len(old)} 天，美股按季度财报 TTM）'


def update_dividends_us(code, name):
    ticker = code.split('.')[0]
    _, divs = _yahoo_chart(ticker)
    rows = {d: [num(amt, 4), '1'] for d, amt in divs.items() if d >= '2016-01-01'}
    if not rows:
        return f'{name}分红：没有股息记录'
    old = load(f'div_{code}.txt')
    save(f'div_{code}.txt', rows)
    added = sorted(set(rows) - set(old))
    return f'{name}分红：{len(rows)} 次' + (f'，新增除息日 {", ".join(added)}' if added and old else '')


def update_bond(keep):
    old = load('bond10y.txt')
    cols = 'SOLAR_DATE,EMM00166466'
    if old:
        data = query('RPTA_WEB_TREASURYYIELD', cols, '', 'SOLAR_DATE', size=30)['data']
    else:
        data = query_all('RPTA_WEB_TREASURYYIELD', cols, f"(SOLAR_DATE>='{START}')", 'SOLAR_DATE')
    new = {ymd(x['SOLAR_DATE']): [num(x['EMM00166466'])] for x in data
           if x.get('EMM00166466') and ymd(x['SOLAR_DATE']) >= START and keep(ymd(x['SOLAR_DATE']))}
    if not new:
        return '10 年期国债：没有读到数据，沿用原数据'
    last = max(old) if old else '—'
    old.update(new)
    save('bond10y.txt', old)
    return f'10 年期国债：{last} → {max(old)}'


def update_all(keep):
    try:
        msgs = [update_bond(keep)]
    except Exception as e:
        msgs = [f'10 年期国债：读取失败（{type(e).__name__}），沿用原数据']
    seen = set()
    for fname in ('stocks.json', 'dividend_stocks.json'):
        p = D / fname
        if not p.exists():
            continue
        for s in json.loads(p.read_text(encoding='utf8')):
            if s['code'] in seen:
                continue
            seen.add(s['code'])
            for fn in (lambda: update_valuation(s['code'], s['name'], keep), lambda: update_dividends(s['code'], s['name'])):
                try:
                    msgs.append(fn())
                except Exception as e:
                    msgs.append(f'{s["name"]}：读取失败（{type(e).__name__}），沿用原数据')
    return msgs


if __name__ == '__main__':
    print('\n'.join(update_all(lambda d: True)))
