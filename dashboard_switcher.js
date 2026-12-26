/* 共享的看板切换下拉菜单：在任何页面末尾加载后，会插到 .wrap 的第一项。 */
(() => {
  'use strict';
  if (document.getElementById('dsh-switcher')) return;

  const pages = [
    { href: 'index.html', label: '标普500 三线读盘' },
    { href: 'index_valuation.html', label: '指数估值温度' },
    { href: 'value.html', label: '31股大名单估值看板' },
    { href: 'dividend.html', label: '红利股估值看板' },
    { href: 'world-cities.html', label: '世界城市时差与距离' },
  ];
  const currentPath = (location.pathname.split('/').pop() || 'index.html').toLowerCase();
  const current = pages.find(page => page.href === currentPath) || pages[0];

  const style = document.createElement('style');
  style.textContent = `
    .dsh-switcher{display:flex;align-items:center;gap:9px;flex-wrap:wrap;align-self:flex-start;width:fit-content;max-width:100%;
      padding:7px 10px 7px 12px;border:1px solid var(--rule,var(--line,#d9dfe6));border-radius:10px;
      background:var(--sheet,var(--card,#fff));color:var(--ink,#17212b);
      font-family:var(--body,inherit);font-size:13px;line-height:1.3;
      box-shadow:0 1px 2px rgba(20,30,50,.04)}
    .dsh-switcher label{color:var(--muted,#667382);font-weight:600;letter-spacing:.04em;white-space:nowrap;cursor:pointer}
    .dsh-switcher select{max-width:min(72vw,340px);padding:5px 8px;border:1px solid var(--rule,var(--line,#d9dfe6));border-radius:7px;
      background:var(--paper,var(--bg,#f2f4f6));color:var(--ink,#17212b);font:700 14px/1.2 var(--body,inherit);cursor:pointer}
    .dsh-switcher select:focus-visible{outline:2px solid var(--accent,#23439c);outline-offset:2px}
  `;
  document.head.append(style);

  const host = document.querySelector('.wrap');
  if (!host) return;
  const bar = document.createElement('div');
  bar.id = 'dsh-switcher';
  bar.className = 'dsh-switcher';
  const label = document.createElement('label');
  label.htmlFor = 'dsh-switcher-select';
  label.textContent = '看板切换';
  const select = document.createElement('select');
  select.id = 'dsh-switcher-select';
  select.setAttribute('aria-label', '切换 Dashboard');
  pages.forEach(page => {
    const option = document.createElement('option');
    option.value = page.href;
    option.textContent = page.label;
    option.selected = page.href === current.href;
    if (page.href === current.href) option.setAttribute('selected', '');
    select.append(option);
  });
  select.addEventListener('change', () => {
    if (select.value !== currentPath) location.href = new URL(select.value, location.href).href;
  });
  bar.append(label, select);
  host.prepend(bar);
})();
