# 每日更新各市场数据快照，然后重新生成网页（build.py）
# 快照里已有约 10 年历史，这里补上新交易日（复权 ETF 每日全量重写）：
#   沪深300、科创50、恒生科技：腾讯行情日 K 线，读不到时改用东方财富
#   纳指100：腾讯行情日 K 线，读不到时改用 EODHD（需要 EODHD_KEY）
#   盈富基金、恒生高股息率 ETF：Yahoo Finance 复权日 K 线
#   标普500：FRED 不允许脚本访问，改用 EODHD
#            需要环境变量 EODHD_KEY；没有密钥时跳过标普，更新其它市场
import json, os, sys, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

D = Path(__file__).parent
EASTMONEY = ('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid={}'
             '&fields1=f1,f2,f3&fields2=f51,f53&klt=101&fqt=0&end=20500101&lmt=60')
TENCENT = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={},day,,,60,qfq'


# 各市场收盘后多久才认这一天的数据（数据源在盘中也会返回当天的行，那是盘中价不是收盘价）
CLOSE = {'US': ('America/New_York', 17, 0), 'CN': ('Asia/Shanghai', 15, 30), 'HK': ('Asia/Hong_Kong', 16, 40)}


def closed_only(rows, market):
    """去掉还没收盘的交易日"""
    tz, h, m = CLOSE[market]
    now = datetime.now(ZoneInfo(tz))
    today = now.date().isoformat()
    after_close = (now.hour, now.minute) >= (h, m)
    return {d: c for d, c in rows.items() if d < today or (d == today and after_close)}


def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode('utf8')


def load(name):
    """快照 -> {'2026-10-30': 3985.5, ...}"""
    out = {}
    for p in (D / name).read_text().strip().split(','):
        d, c = p.split(':')
        out['20' + d[:2] + '-' + d[2:4] + '-' + d[4:6]] = float(c)
    return out


def save(name, rows):
    num = lambda c: ('%.4f' % c).rstrip('0').rstrip('.')
    s = ','.join(d[2:].replace('-', '') + ':' + num(c) for d, c in sorted(rows.items()))
    (D / name).write_text(s + '\n')


def from_tencent(code):
    # 每项是 [日期, 开, 收, 高, 低, 量]
    d = json.loads(get(TENCENT.format(code)))['data'][code]
    return {r[0]: float(r[2]) for r in d['day']}


def from_eastmoney(secid):
    # 东方财富偶尔会临时拒绝连接，只作备用
    klines = json.loads(get(EASTMONEY.format(secid)))['data']['klines']
    return {k.split(',')[0]: float(k.split(',')[1]) for k in klines}


def from_yahoo_qfq(symbol):
    """Yahoo Finance chart API：用 adjclose（已按分红调整的收盘价）。"""
    now = int(datetime.now(timezone.utc).timestamp())
    url = (f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}'
           f'?period1=1451606400&period2={now + 86400}&interval=1d&events=div%7Csplit')
    r = (json.loads(get(url)).get('chart') or {}).get('result')[0]
    ts = r.get('timestamp') or []
    adj = (((r.get('indicators') or {}).get('adjclose') or [{}])[0].get('adjclose')) or []
    out = {}
    for t, c in zip(ts, adj):
        if c is None:
            continue
        out[datetime.fromtimestamp(t, timezone.utc).date().isoformat()] = float(c)
    return out


def from_eodhd(symbol):
    key = os.environ.get('EODHD_KEY', '').strip()
    if not key:
        raise RuntimeError('没有 EODHD_KEY')
    start = (date.today() - timedelta(days=30)).isoformat()
    data = json.loads(get(f'https://eodhd.com/api/eod/{symbol}?api_token={key}&fmt=json&from={start}'))
    if not isinstance(data, list) or not data:
        raise RuntimeError('EODHD 没有返回数据')
    return {r['date']: float(r['close']) for r in data if r.get('close')}


def update_cn(name, tencent, secid, label, market):
    """沪深300、恒生科技：腾讯为主，东方财富备用"""
    return update_append(name, label, [('腾讯', from_tencent, tencent), ('东方财富', from_eastmoney, secid)], market)


def update_append(name, label, sources, market, max_jump=0.5):
    """依次尝试各数据源，在已有历史后面补上新交易日（只要已收盘的）"""
    old = load(name)
    last = max(old)
    errs = []
    for src, fn, arg in sources:
        try:
            fresh = closed_only(fn(arg), market)
        except Exception as e:
            # 只记录异常类型和自定义说明，不打印原文，避免带密钥的网址进日志
            errs.append(f'{src} {e}' if isinstance(e, RuntimeError) else f'{src} {type(e).__name__}')
            continue
        # 和已有历史重叠的日期对一下，防止数据源口径不同
        common = [d for d in fresh if d in old][-5:]
        if any(abs(fresh[d] / old[d] - 1) > 0.002 for d in common):
            errs.append(f'{src} 数据与已有历史对不上')
            continue
        added = {d: c for d, c in fresh.items() if d > last}
        # 新数据单日涨跌超过 50%，多半是数据源串了代码（例如腾讯 us.NDX 的当日行情曾是另一只股票）
        # 不设得更低：恒生科技 2022-03-16 真实上涨过 22%
        prev, jump = old[last], None
        for d in sorted(added):
            if abs(added[d] / prev - 1) > max_jump:
                jump = d
                break
            prev = added[d]
        if jump:
            errs.append(f'{src} {jump} 价格异常（{added[jump]}）')
            continue
        if not added:
            return f'{label}：没有新的已收盘交易日（最新 {last}，来自{src}）'
        old.update(added)
        save(name, old)
        return f'{label}：{last} → {max(old)}（来自{src}）'
    return f'{label}：读取失败（{"；".join(errs)}），沿用原数据'


def update_yahoo_full(name, label, symbol, market):
    """复权价会因新的分红而整体重算，所以用 Yahoo 全量重写快照。"""
    try:
        fresh = closed_only(from_yahoo_qfq(symbol), market)
    except Exception as e:
        return f'{label}：读取失败（{type(e).__name__}），沿用原数据'
    if len(fresh) < 500:
        return f'{label}：只读到 {len(fresh)} 天，沿用原数据'
    old = load(name)
    save(name, fresh)
    return f'{label}：已更新至 {max(fresh)}（共 {len(fresh)} 天）'


def update_spx():
    key = os.environ.get('EODHD_KEY', '').strip()
    if not key:
        return '标普500：没有设置 EODHD_KEY，跳过'
    old = load('snap.txt')
    last = max(old)
    start = (date.fromisoformat(last) - timedelta(days=10)).isoformat()
    try:
        data = json.loads(get(f'https://eodhd.com/api/eod/GSPC.INDX?api_token={key}&fmt=json&from={start}'))
    except Exception as e:
        # 不打印异常原文，避免把带密钥的网址写进日志
        return f'标普500：EODHD 读取失败（{type(e).__name__}），沿用原数据'
    if not isinstance(data, list) or not data:
        return '标普500：EODHD 没有返回数据（可能是密钥无效或额度用完），沿用原数据'
    fresh = closed_only({r['date']: float(r['close']) for r in data if r.get('close')}, 'US')
    added = {d: c for d, c in fresh.items() if d > last}
    if not added:
        return f'标普500：没有新交易日（EODHD 读到 {len(fresh)} 个已收盘交易日，最新 {max(fresh) if fresh else "—"}）'
    old.update(added)
    save('snap.txt', old)
    return f'标普500：{last} → {max(old)}'


if __name__ == '__main__':
    msgs = [update_spx(),
            update_append('snap_ndx.txt', '纳指100', [('腾讯', from_tencent, 'us.NDX'), ('EODHD', from_eodhd, 'NDX.INDX')], 'US'),
            update_cn('snap_csi300.txt', 'sh000300', '1.000300', '沪深300', 'CN'),
            update_cn('snap_kc50.txt', 'sh000688', '1.000688', '科创50', 'CN'),
            update_cn('snap_hstech.txt', 'hkHSTECH', '124.HSTECH', '恒生科技', 'HK'),
            update_yahoo_full('snap_2800.txt', '盈富基金', '2800.HK', 'HK'),
            update_yahoo_full('snap_3110.txt', '恒生高股息ETF', '3110.HK', 'HK')]
    print('\n'.join(msgs))
    # 估值看板：每日估值、分红、国债收益率（东方财富数据中心），只要 A 股已收盘的日子
    import value_data
    a_share_closed = lambda d: bool(closed_only({d: 0}, 'CN'))
    print('\n'.join(value_data.update_all(a_share_closed)))
    import index_valuation_data
    print('\n'.join(index_valuation_data.update()))
    import hk_buyback_data
    print(hk_buyback_data.update())
    import build
    build.main()
    if all('沿用原数据' in m or '跳过' in m for m in msgs):
        sys.exit('行情数据源都没有更新成功')
