# 由模板 page.html、计算逻辑 core.js 和数据快照生成网页
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

D = Path(__file__).parent

# 公开版没有 claude.ai 运行环境，隐藏刷新、密钥和 Claude 解读
PUBLIC_CSS = ('<style>#refresh,#eod-toggle,#eod-form,#src+.sep,'
              'section.panel:has(#ai-btn){display:none!important}</style>\n')


def main():
    s = (D / 'page.html').read_text(encoding='utf8')
    s = (s.replace('/*__CORE__*/', (D / 'core.js').read_text(encoding='utf8'))
          .replace('__SNAP_CSI__', (D / 'snap_csi300.txt').read_text().strip())
          .replace('__SNAP_KC50__', (D / 'snap_kc50.txt').read_text().strip())
          .replace('__SNAP_HST__', (D / 'snap_hstech.txt').read_text().strip())
          .replace('__SNAP_NDX__', (D / 'snap_ndx.txt').read_text().strip())
          .replace('__SNAP_2800__', (D / 'snap_2800.txt').read_text().strip())
          .replace('__SNAP_3110__', (D / 'snap_3110.txt').read_text().strip())
          .replace('__SNAP__', (D / 'snap.txt').read_text().strip()))
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    s = re.sub(r'const SNAP_SAVED = "[^"]*";', f'const SNAP_SAVED = "{today}";', s)
    assert '__SNAP' not in s and '/*__CORE__*/' not in s
    (D / 'index.html').write_text(s, encoding='utf8')

    # page.html 本身没有 <html>/<head> 骨架（claude.ai 发布时会自动加），公开版要补上
    p = ('<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
         '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n'
         + s.replace('</style>\n', '</style>\n' + PUBLIC_CSS + '</head>\n<body>\n', 1)
         + '\n</body>\n</html>\n')
    p = (p.replace("'内置快照（FRED + 补充报价）'", "'每日自动更新（FRED / EODHD）'")
          .replace("'内置快照（东方财富）'", "'每日自动更新（腾讯行情 / 东方财富）'")
          .replace("'内置快照（腾讯行情）'", "'每日自动更新（腾讯行情）'")
          .replace("'内置快照（Yahoo Finance）'", "'每日自动更新（Yahoo Finance）'"))
    (D / 'public').mkdir(exist_ok=True)
    (D / 'public' / 'index.html').write_text(p, encoding='utf8')
    shutil.copyfile(D / 'world-cities.html', D / 'public' / 'world-cities.html')
    shutil.copyfile(D / 'dashboard_switcher.js', D / 'public' / 'dashboard_switcher.js')
    build_value(today)
    build_value(today, stock_file='dividend_stocks.json', out='dividend.html',
                title='红利股估值看板', eyebrow='红利股 · 估值看板')
    build_index_valuation()
    print('index.html、public/index.html、public/value.html、public/dividend.html、public/index_valuation.html 和 public/world-cities.html 已生成')


def build_value(today, stock_file='stocks.json', out='value.html',
                title='31股大名单估值看板', eyebrow='31 股大名单 · 估值看板'):
    """估值看板：value_page.html + valuecore.js + stocks.json 里每只股票的估值/分红 + 国债收益率"""
    import json
    rd = lambda n: (D / n).read_text().strip() if (D / n).exists() else ''
    stocks = [{**s, 'val': rd(f'val_{s["code"]}.txt'), 'div': rd(f'div_{s["code"]}.txt')}
              for s in json.loads((D / stock_file).read_text(encoding='utf8'))]
    stocks = [s for s in stocks if s['val']]
    events = json.loads((D / 'buyback_events.json').read_text(encoding='utf8')).get('events', [])
    if (D / 'val_hk_buyback.txt').exists():
        events += json.loads((D / 'val_hk_buyback.txt').read_text(encoding='utf8')).get('events', [])
    # 事件有时只写六位代码（600096），股票表里写 600096.SH；统一按去掉交易所后缀匹配。
    def code_key(c):
        return c.split('.')[0].upper()
    by_code = {}
    for e in events:
        by_code.setdefault(code_key(e['code']), []).append({'d': e['date'], 'amount': e['amount']})
    known = set()
    for f in ('stocks.json', 'dividend_stocks.json'):
        if (D / f).exists():
            known |= {code_key(s['code']) for s in json.loads((D / f).read_text(encoding='utf8'))}
    unknown = sorted(set(by_code) - known)
    assert not unknown, f'buyback_events 中有找不到对应股票的代码: {unknown}'
    for s in stocks:
        s['buybacks'] = by_code.get(code_key(s['code']), [])
    data = json.dumps({'saved': today, 'bond': rd('bond10y.txt'), 'stocks': stocks}, ensure_ascii=False)
    v = (D / 'value_page.html').read_text(encoding='utf8')
    v = v.replace('/*__VALUECORE__*/', (D / 'valuecore.js').read_text(encoding='utf8')).replace('__VALUE_DATA__', script_safe(data))
    v = v.replace('31股大名单估值看板', title).replace('31 股大名单 · 估值看板', eyebrow)
    assert '__VALUE_DATA__' not in v and '/*__VALUECORE__*/' not in v
    (D / 'public' / out).write_text(v, encoding='utf8')


def build_index_valuation():
    """指数估值温度：index_valuation_page.html + snap_index_valuation.txt。"""
    import json
    data = json.loads((D / 'snap_index_valuation.txt').read_text(encoding='utf8'))
    page = (D / 'index_valuation_page.html').read_text(encoding='utf8')
    page = page.replace('__INDEX_VALUATION_DATA__', script_safe(json.dumps(data, ensure_ascii=False)))
    assert '__INDEX_VALUATION_DATA__' not in page
    (D / 'public' / 'index_valuation.html').write_text(page, encoding='utf8')


def script_safe(s):
    return s.replace('</', '<\\/')


if __name__ == '__main__':
    main()
