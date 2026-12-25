"""港股回购：从港交所每日《股份购回报告》取『拟注销』回购金额。

数据源：https://www3.hkexnews.hk/reports/sharerepur/documents/SRRPTYYYYMMDD.xls
文件 `val_hk_buyback.txt` 为 JSON（用 val_ 前缀让每日 workflow 的 git add 自动带上）。
行情日期是购回交易日；金额按当日实际支付金额、按注销股数占当日回购股数比例折算为港元。
"""
import json
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

D = Path(__file__).parent
sys.path.insert(0, str(D / 'vendor'))
import xlrd  # noqa: E402

SNAP = 'val_hk_buyback.txt'
URL = 'https://www3.hkexnews.hk/reports/sharerepur/documents/SRRPT{}.xls'
# 025?? 是双重上市：02423 是贝壳的港股代码，但看板用美股 BEKE.US。
HK_ALIAS = {'02423': 'BEKE.US'}


def _num(v):
    s = str(v or '').replace(',', '').strip()
    if not s or s == '-':
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_report(blob, wanted):
    """解析一份 SRRPT xls，返回 [(5位代码, 交易日, 注销金额HKD, 注销股数)]。"""
    book = xlrd.open_workbook(file_contents=blob)
    sheet = book.sheet_by_index(0)
    head, start = None, None
    for r in range(min(10, sheet.nrows)):
        hs = [' '.join(str(sheet.cell_value(r, c)).split()).lower() for c in range(sheet.ncols)]
        if any('company' == h for h in hs) and any('trading date' in h for h in hs):
            head, start = hs, r + 1
            break
    if head is None:
        return []
    code_col = next(i for i, h in enumerate(head) if h == 'stock code')
    date_col = next(i for i, h in enumerate(head) if h.startswith('trading date'))
    shares_col = next(i for i, h in enumerate(head)
                      if h.startswith('number of') and ('purchased' in h or 'repurchased' in h)
                      and not any(x in h for x in ('total', 'for ', 'on the', 'as a', 'such')))
    paid_col = next(i for i, h in enumerate(head)
                    if 'aggregate price paid' in h or 'total paid' in h)
    cancel_col = next((i for i, h in enumerate(head) if 'for cancellation' in h), None)
    treasury_col = next((i for i, h in enumerate(head) if 'holding as treasury' in h), None)
    rows = []
    for r in range(start, sheet.nrows):
        code = str(sheet.cell_value(r, code_col)).strip().replace('.0', '').zfill(5)
        if code not in wanted:
            continue
        try:
            d = datetime.strptime(str(sheet.cell_value(r, date_col)).strip(), '%Y/%m/%d').date().isoformat()
        except ValueError:
            continue
        total_sh = _num(sheet.cell_value(r, shares_col))
        cancel_sh = _num(sheet.cell_value(r, cancel_col)) if cancel_col is not None else total_sh
        treasury_sh = _num(sheet.cell_value(r, treasury_col)) if treasury_col is not None else 0.0
        if total_sh <= 0 or cancel_sh <= 0:
            continue
        paid_txt = str(sheet.cell_value(r, paid_col)).strip()
        paid = _num(paid_txt.split()[-1] if paid_txt else '')
        # 支付金额是当日整笔回购的金额：只按「为注销而购回」的股数比例计入。
        amount = paid * cancel_sh / total_sh
        if 'USD' in paid_txt[:8].upper():
            amount *= 7.8
        rows.append((code, d, round(amount, 2), round(cancel_sh, 0), round(treasury_sh, 0)))
    return rows


def hk_codes():
    stocks = json.loads((D / 'stocks.json').read_text(encoding='utf8'))
    codes = {s['code'].split('.')[0].zfill(5) for s in stocks if s['code'].endswith('.HK')}
    if any(s['code'] == 'BEKE.US' for s in stocks):
        codes.update(HK_ALIAS)
    return codes


def _fetch(dstr):
    req = urllib.request.Request(URL.format(dstr), headers={'User-Agent': 'Mozilla/5.0', 'Connection': 'close'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def load():
    if not (D / SNAP).exists():
        return {'checked_through': '', 'events': []}
    return json.loads((D / SNAP).read_text(encoding='utf8'))


def update():
    """补最近一周并推进到昨天（上海日期）。失败时保留原数据，下次再试。"""
    data = load()
    known = {(e['code'], e['date']): e for e in data.get('events', [])}
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    target = today - timedelta(days=1)
    prev = data.get('checked_through') or (target - timedelta(days=7)).isoformat()
    start = date.fromisoformat(prev) - timedelta(days=7)  # 重叠一周，容忍节假日/延迟
    wanted = hk_codes()
    checked = 0
    days = 0
    d = max(start, date(2020, 12, 25))
    while d <= target:
        if d.weekday() < 5:
            days += 1
            try:
                blob = _fetch(d.strftime('%Y%m%d'))
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    return f'港股回购：{d} 下载失败（HTTP {e.code}），沿用原数据'
                blob = b''
            except Exception as e:
                return f'港股回购：{d} 下载失败（{type(e).__name__}），沿用原数据'
            if len(blob) > 1000:
                try:
                    for code, dd, amt, sh, tr in parse_report(blob, wanted):
                        out_code = HK_ALIAS.get(code, code + '.HK')
                        if out_code.endswith('.US'):
                            amt = amt / 7.8     # parse_report 已把美元折成港元，美股口径换回美元
                        key = (out_code, dd)
                        old = known.get(key)
                        known[key] = {'code': out_code, 'date': dd, 'amount': round(amt, 2),
                                      'shares': int(sh), 'treasury_shares': int(tr)}
                        if old is None:
                            checked += 1
                except Exception:
                    pass
        d += timedelta(days=1)
    data['events'] = sorted(known.values(), key=lambda x: (x['date'], x['code']))
    data['checked_through'] = max(data.get('checked_through') or '', target.isoformat())
    data['updated'] = today.isoformat()
    data['source'] = 'HKEX daily Share Repurchase Report; 港股按购回交易日入账，金额为拟注销部分折算'
    (D / SNAP).write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    return f'港股回购：检查 {days} 天，新增 {checked} 条事件，共 {len(data["events"])} 条'


if __name__ == '__main__':
    print(update())
