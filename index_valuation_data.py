"""指数估值温度的数据：近 5 年 PE、股息率的历史分位。

PE / 股息率历史来自公开项目 zedmon3tr/index-valuation 的指数聚合数据；
恒生高股息率指数（恒生高股息 ETF 3110 的底层指数）用乐咕乐股的月度 hsidata 接口。
输出 snap_index_valuation.txt（JSON），由 update.py 每日刷新、build.py 注入网页。
"""
import hashlib
import http.cookiejar
import json
import urllib.request
from bisect import bisect_right
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

D = Path(__file__).parent
SNAP = 'snap_index_valuation.txt'
YEARS = 5
UPSTREAM = 'https://raw.githubusercontent.com/zedmon3tr/index-valuation/main/data/{}.json'
HS_PAGE = 'https://legulegu.com/stockdata/sz50-ttm-lyr'
HS_URL = 'https://legulegu.com/api/stockdata/hsidata?indexCode=HSHDYI&token={}'

# key 与三线读盘的 MKT key 对齐；code 是在数据源里的代码。
INDICES = [
    {'key': 'spx', 'name': '标普500', 'code': 'SPX', 'label': 'SPX'},
    {'key': 'ndx', 'name': '纳指100', 'code': 'NDX', 'label': 'NDX'},
    {'key': 'csi300', 'name': '沪深300', 'code': '000300', 'label': '000300'},
    {'key': 'kc50', 'name': '科创50', 'code': '000688', 'label': '000688'},
    {'key': 'hstech', 'name': '恒生科技', 'code': 'HSTECH', 'label': 'HSTECH'},
    {'key': 'hk2800', 'name': '盈富基金', 'code': 'HSI', 'label': '2800.HK', 'underlying': '恒生指数'},
    {'key': 'hk3110', 'name': '恒生高股息', 'code': 'HSHDYI', 'label': '3110.HK', 'underlying': '恒生高股息率指数', 'freq': '月'},
]


def _get_json(url, opener=None, headers=None):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', **(headers or {})})
    with (opener.open(req, timeout=40) if opener else urllib.request.urlopen(req, timeout=40)) as r:
        return json.loads(r.read().decode('utf-8'))


def _from_github(code):
    j = _get_json(UPSTREAM.format(code))
    return j.get('dates') or [], j.get('pe') or [], j.get('dy') or []


def _from_legulegu():
    """乐咕只提供月度 PE/股息率；先访问普通页面拿 cookie，token 是上海日期的 MD5。"""
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [('User-Agent', 'Mozilla/5.0')]
    opener.open(HS_PAGE, timeout=40).read()
    token = hashlib.md5(datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat().encode()).hexdigest()
    j = _get_json(HS_URL.format(token), opener, {'Referer': HS_PAGE})
    rows = j.get('data') or []
    return ([str(x.get('date', ''))[:10] for x in rows],
            [x.get('pe') for x in rows], [x.get('dv') for x in rows])


def _pct(sorted_values, value):
    return bisect_right(sorted_values, value) / len(sorted_values) if sorted_values else None


def _years_ago(d):
    try:
        return d.replace(year=d.year - YEARS)
    except ValueError:                    # 2 月 29 日
        return d.replace(year=d.year - YEARS, day=28)


def summarize(dates, pe, dy):
    """返回一个指数的近 5 年估值温度和必要的数据。"""
    n = min(len(dates), len(pe), len(dy))
    valid = [i for i in range(n) if pe[i] is not None and dy[i] is not None]
    if not valid:
        raise ValueError('no PE/dividend-yield observations')
    last = valid[-1]
    end = date.fromisoformat(dates[last])
    cutoff = _years_ago(end).isoformat()
    window = [i for i in valid if dates[i] >= cutoff]
    pe_sorted = sorted(pe[i] for i in window)
    dy_sorted = sorted(dy[i] for i in window)

    def temp_at(i):
        p = _pct(pe_sorted, pe[i])
        q = _pct(dy_sorted, dy[i])
        return (p + 1 - q) * 50

    temp = temp_at(last)
    history = [[dates[i], round(temp_at(i), 1)] for i in window]
    return {
        'asof': dates[last],
        'since': dates[window[0]],
        'samples': len(window),
        'pe': round(pe[last], 2),
        'pe_pct': round(_pct(pe_sorted, pe[last]), 4),
        'dy': round(dy[last], 2),
        'dy_pct': round(_pct(dy_sorted, dy[last]), 4),
        'temp': round(temp, 1),
        'history': history,
    }


def update():
    """抓取所有指数并写 snap_index_valuation.txt；单只失败时保留旧数据。"""
    old = {}
    if (D / SNAP).exists():
        try:
            old = {x['key']: x for x in json.loads((D / SNAP).read_text(encoding='utf8')).get('indices', [])}
        except Exception:
            old = {}
    result = []
    msgs = []
    for item in INDICES:
        try:
            if item['key'] == 'hk3110':
                dates, pe, dy = _from_legulegu()
            else:
                dates, pe, dy = _from_github(item['code'])
            rec = {'key': item['key'], 'name': item['name'], 'code': item['code'], 'label': item['label'],
                   'freq': item.get('freq', '日'), **summarize(dates, pe, dy)}
            if item.get('underlying'):
                rec['underlying'] = item['underlying']
            result.append(rec)
            msgs.append(f"{item['name']}估值：截至 {rec['asof']}，温度 {round(rec['temp'])}")
        except Exception as e:
            if item['key'] in old:
                result.append(old[item['key']])
            msgs.append(f"{item['name']}估值：读取失败（{type(e).__name__}），沿用原数据")
    payload = {'saved': datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat(),
               'window_years': YEARS, 'indices': result}
    (D / SNAP).write_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    return msgs


if __name__ == '__main__':
    print('\n'.join(update()))
