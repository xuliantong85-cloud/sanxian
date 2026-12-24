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


def hk_valuation_series(symbol):
    """用已披露财报的 EPS_TTM / BPS 构造 [(公告日, EPS_TTM, BPS)]。

    东方财富没有港股历史 PE/PB 日线；用分红公告日推断中报/年报的披露日，
    从披露日起才换成新一期的财报口径。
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
    notice = {}
    for x in hk_dividend_data(symbol):
        d = ymd(x.get('NOTICE_DATE') or '')
        kind = x.get('REPORT_TYPE')
        if d and kind in ('年度分配', '中期分配'):
            notice[(str(x.get('YEAR') or ''), kind)] = d
    out = []
    for x in reports:
        d = ymd(x.get('REPORT_DATE') or '')
        month = d[5:7]
        kind = '年度分配' if month == '12' else '中期分配' if month == '06' else None
        eps, bps = x.get('EPS_TTM'), x.get('BPS')
        if not kind or eps is None or bps is None or eps == 0 or bps == 0:
            continue
        if x.get('CURRENCY') not in (None, 'HKD'):
            continue
        avail = notice.get((d[:4], kind))
        if not avail:
            avail = (date.fromisoformat(d) + timedelta(days=120 if kind == '年度分配' else 90)).isoformat()
        out.append((avail, float(eps), float(bps)))
    return sorted(out)


def update_valuation_hk(code, name, keep):
    symbol = code.split('.')[0].zfill(5)
    fname = f'val_{code}.txt'
    old = load(fname)
    series = hk_valuation_series(symbol)
    prices = hk_prices(symbol)
    new = {}
    i = -1
    for d, close in sorted(prices.items()):
        if d < START or not keep(d):
            continue
        while i + 1 < len(series) and series[i + 1][0] <= d:
            i += 1
        if i < 0:
            continue
        _, eps, bps = series[i]
        new[d] = [num(close, 3), num(close / eps), num(close / bps)]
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
        final = '1' if kind == '年度分配' else '0' if kind == '中期分配' else None
        amount = hk_amount_hkd(x.get('PLAN_EXPLAIN'))
        if ex >= '2016-01-01' and final is not None and amount is not None:
            rows[ex] = [num(amount), final]
    if not rows:
        return f'{name}分红：没有读到数据，沿用原数据'
    old = load(f'div_{code}.txt')
    save(f'div_{code}.txt', rows)
    added = sorted(set(rows) - set(old))
    return f'{name}分红：{len(rows)} 次' + (f'，新增除息日 {", ".join(added)}' if added and old else '')


def update_bond(keep):
    old = load('bond10y.txt')
    cols = 'SOLAR_DATE,EMM00166469'
    if old:
        data = query('RPTA_WEB_TREASURYYIELD', cols, '', 'SOLAR_DATE', size=30)['data']
    else:
        data = query_all('RPTA_WEB_TREASURYYIELD', cols, f"(SOLAR_DATE>='{START}')", 'SOLAR_DATE')
    new = {ymd(x['SOLAR_DATE']): [num(x['EMM00166469'])] for x in data
           if x.get('EMM00166469') and ymd(x['SOLAR_DATE']) >= START and keep(ymd(x['SOLAR_DATE']))}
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
    for s in json.loads((D / 'stocks.json').read_text(encoding='utf8')):
        for fn in (lambda: update_valuation(s['code'], s['name'], keep), lambda: update_dividends(s['code'], s['name'])):
            try:
                msgs.append(fn())
            except Exception as e:
                msgs.append(f'{s["name"]}：读取失败（{type(e).__name__}），沿用原数据')
    return msgs


if __name__ == '__main__':
    print('\n'.join(update_all(lambda d: True)))
