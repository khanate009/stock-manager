// 일봉 차트. 25일선, 볼린저밴드(25일, 표준편차 2배), 25일선 이격율과 가격대별·날짜별 거래량을 그린다.
const MA = 25, BAND = 25, WIDTH = 2, LEVELS = [20, 35]; // LEVELS: 이격율 기준선(±%)
const ymd = d => `${d.slice(0, 4)}.${d.slice(4, 6)}.${d.slice(6)}`, md = d => `${+d.slice(4, 6)}/${+d.slice(6)}`;
const rateText = n => (n > 0 ? '+' : '') + n.toFixed(2) + '%';

// 각 날짜에 ma(25일 평균), gap(이격율 %), top·bottom(볼린저밴드)을 붙인다. 날짜가 모자라면 null.
function indicators(candles) {
  const close = candles.map(k => k[4]), mean = list => list.reduce((a, b) => a + b, 0) / list.length;
  return candles.map((k, i) => {
    const ma = i + 1 >= MA ? mean(close.slice(i + 1 - MA, i + 1)) : null;
    let top = null, bottom = null;
    if (i + 1 >= BAND) { const part = close.slice(i + 1 - BAND, i + 1), m = mean(part), dev = Math.sqrt(mean(part.map(x => (x - m) ** 2))); top = m + WIDTH * dev; bottom = m - WIDTH * dev; }
    return { date: k[0], o: k[1], h: k[2], l: k[3], c: k[4], v: k[5], ma, gap: ma && (k[4] / ma - 1) * 100, top, bottom };
  });
}
const niceSize = (span, parts) => { for (let size = 1; ; size *= 10) for (const u of [1, 2, 5]) if (span / (u * size) <= parts) return u * size; };
const DAILY = narrow => ({ left: narrow ? 62 : 130, right: narrow ? 52 : 66, top: 24, bottom: narrow ? 270 : 340, height: narrow ? 554 : 624, days: narrow ? 60 : 120 });

function drawDailyChart(box, c, name) {
  const NS = 'http://www.w3.org/2000/svg', W = Math.max(300, box.clientWidth), narrow = W < 560, size = DAILY(narrow);
  const { left, top, bottom, height: H } = size, x0 = left + 10, x1 = W - size.right, vTop = bottom + 40, vBottom = vTop + 64, gTop = vBottom + 32, gBottom = H - 24;
  const days = indicators(c.candles).slice(-size.days), slot = (x1 - x0) / days.length, x = i => x0 + (i + .5) * slot;
  const known = days.flatMap(d => [d.h, d.l, d.ma, d.top, d.bottom]).filter(n => n != null), high = Math.max(...known), low = Math.min(...known);
  const pad = (high - low) * .04 || high * .01, y = p => bottom - (p - low + pad) / (high - low + pad * 2) * (bottom - top);
  const maxV = Math.max(1, ...days.map(d => d.v)), gaps = days.map(d => d.gap).filter(n => n != null), far = Math.max(...LEVELS, ...gaps.map(Math.abs)) * 1.1, gy = g => (gTop + gBottom) / 2 - g / far * (gBottom - gTop) / 2;
  if (box.dataset.code !== c.code) box.spot = null; box.dataset.code = c.code;

  const svg = document.createElementNS(NS, 'svg');
  const add = (tag, at, text) => { const n = document.createElementNS(NS, tag); for (const k in at) n.setAttribute(k, at[k]); if (text != null) n.textContent = text; svg.append(n); return n; };
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('height', H); svg.setAttribute('tabindex', '0'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `${name} 일봉 차트. 왼쪽·오른쪽 화살표로 날짜별 값을 볼 수 있습니다.`);
  add('text', { x: 0, y: 12 }, narrow ? '가격대별' : '가격대별 거래량'); add('text', { x: x1 + 6, y: 12 }, '가격(원)');
  add('text', { x: x0, y: vTop - 8 }, '날짜별 거래량(주)'); add('text', { x: x1 + 6, y: vTop + 8 }, short(maxV)); add('text', { x: x0, y: gTop - 8 }, '25일선 이격율(%)');
  const step = niceSize(high - low + pad * 2, 6);
  for (let p = Math.ceil(Math.max(0, low - pad) / step) * step; p <= high + pad; p += step) { add('line', { x1: x0, x2: x1, y1: y(p), y2: y(p), class: 'grid' }); add('text', { x: x1 + 6, y: y(p) + 4 }, p.toLocaleString('ko-KR')); }
  let lastLabel = -99;
  days.forEach((d, i) => { // 달이 바뀌는 첫 거래일에 세로선
    if (!i || d.date.slice(0, 6) === days[i - 1].date.slice(0, 6) || x(i) - lastLabel < 40 || x(i) > x1 - 10) return;
    lastLabel = x(i); add('line', { x1: x(i), x2: x(i), y1: top, y2: bottom, class: 'grid' }); add('text', { x: x(i), y: H - 6, 'text-anchor': 'middle' }, md(d.date));
  });
  add('line', { x1: x0, x2: x1, y1: vBottom, y2: vBottom, class: 'grid' });
  // 가격대별 거래량: 하루 거래량을 그날 저가~고가에 고르게 나눈다.
  const span = niceSize(Math.max(...days.map(d => d.h)) - Math.min(...days.map(d => d.l)), 24), volumes = new Map();
  for (const d of days) { const a = Math.floor(d.l / span), b = Math.floor(d.h / span); for (let i = a; i <= b; i++) volumes.set(i, (volumes.get(i) || 0) + d.v / (b - a + 1)); }
  const maxP = Math.max(1, ...volumes.values());
  const bars = [...volumes].map(([i, volume]) => {
    const price = i * span, a = Math.max(top, y(price + span)), b = Math.min(bottom, y(price));
    return { price, volume, a, b, el: add('rect', { x: 0, y: a + .75, width: Math.max(1, volume / maxP * left), height: Math.max(1, b - a - 1.5), rx: 1.5, class: 'profile' }) };
  });
  // 볼린저밴드를 맨 뒤에, 일봉을 그 위에, 25일선을 맨 앞에 그린다.
  const path = (key, at = y) => days.map((d, i) => d[key] == null ? '' : `${x(i).toFixed(1)},${at(d[key]).toFixed(1)}`).filter(Boolean);
  const upper = path('top'), lower = path('bottom');
  if (upper.length) { add('polygon', { points: [...upper, ...[...lower].reverse()].join(' '), class: 'bandArea' }); for (const p of [upper, lower]) add('polyline', { points: p.join(' '), class: 'band' }); }
  const body = Math.max(1, Math.min(12, slot - (slot > 5 ? 2 : .8)));
  days.forEach((d, i) => {
    const kind = d.c > d.o ? 'rise' : d.c < d.o ? 'fall' : 'flat', cx = x(i), t = d.v / maxV * (vBottom - vTop);
    add('line', { x1: cx, x2: cx, y1: y(d.h), y2: y(d.l), class: kind });
    add('rect', { x: cx - body / 2, y: y(Math.max(d.o, d.c)), width: body, height: Math.max(1, Math.abs(y(d.o) - y(d.c))), class: kind, 'stroke-width': 0 });
    add('rect', { x: cx - body / 2, y: vBottom - t, width: body, height: t, class: kind, 'stroke-width': 0 });
  });
  if (gaps.length) add('polyline', { points: path('ma').join(' '), class: 'ma' });
  // 이격율: 0%는 종가가 25일선과 같은 자리
  add('line', { x1: x0, x2: x1, y1: gy(0), y2: gy(0), class: 'zero' }); add('text', { x: x1 + 6, y: gy(0) + 4 }, '0%');
  LEVELS.forEach((level, i) => {
    const near = Math.abs(gy(level) - gy(i ? LEVELS[i - 1] : 0)) < 12; // 좁으면 글자가 겹치므로 선만 그린다.
    for (const g of [level, -level]) { add('line', { x1: x0, x2: x1, y1: gy(g), y2: gy(g), class: 'level' + (i ? ' far' : '') }); if (!near) add('text', { x: x1 + 6, y: gy(g) + 4 }, (g > 0 ? '+' : '') + g + '%'); }
  });
  if (gaps.length) {
    add('polyline', { points: path('gap', gy).join(' '), class: 'ma' });
  }

  const cross = add('line', { y1: top, y2: gBottom, class: 'cross', visibility: 'hidden' }), tip = document.createElement('div'); tip.className = 'tip'; tip.hidden = true;
  const spot = s => {
    box.spot = s; cross.setAttribute('visibility', 'hidden'); for (const b of bars) b.el.classList.remove('on');
    tip.hidden = true; if (!s) return;
    const n = v => v == null ? '-' : Math.round(v).toLocaleString('ko-KR'); let at;
    if (s.price != null) {
      const b = bars.find(b => b.price === s.price); if (!b) return;
      b.el.classList.add('on'); at = left; tip.style.top = Math.min(b.a, bottom - 60) + 'px'; tip.textContent = `${n(b.price)}~${n(b.price + span - 1)}원\n약 ${n(b.volume)}주`;
    } else {
      const i = days.findIndex(d => d.date === s.date), d = days[i]; if (!d) return;
      at = x(i); cross.setAttribute('x1', at); cross.setAttribute('x2', at); cross.setAttribute('visibility', 'visible'); tip.style.top = top + 'px';
      tip.textContent = `${ymd(d.date)}\n시가 ${n(d.o)}\n고가 ${n(d.h)}\n저가 ${n(d.l)}\n종가 ${n(d.c)}\n거래량 ${n(d.v)}주\n25일선 ${n(d.ma)}\n이격율 ${d.gap == null ? '-' : rateText(d.gap)}\n밴드 상단 ${n(d.top)}\n밴드 하단 ${n(d.bottom)}`;
    }
    tip.hidden = false; const w = tip.offsetWidth; tip.style.left = (at + 12 + w > W ? Math.max(0, at - 12 - w) : at + 12) + 'px';
  };
  const point = e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * W / r.width, py = (e.clientY - r.top) * H / r.height;
    if (px <= left) { const b = bars.find(b => py >= b.a && py < b.b); return spot(b ? { price: b.price } : null); }
    spot({ date: days[Math.max(0, Math.min(days.length - 1, Math.floor((px - x0) / slot)))].date });
  };
  svg.onpointermove = point; svg.onpointerdown = point; svg.onpointerleave = e => { if (e.pointerType === 'mouse') spot(null); };
  svg.onkeydown = e => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (e.key === 'Escape') spot(null); if (!move) return;
    e.preventDefault(); const i = days.findIndex(d => d.date === box.spot?.date); spot({ date: days[i < 0 ? days.length - 1 : Math.max(0, Math.min(days.length - 1, i + move))].date });
  };
  const focused = box.contains(document.activeElement); box.replaceChildren(svg, tip); if (focused) svg.focus({ preventScroll: true });
  spot(box.spot); box.redraw = () => drawDailyChart(box, c, name);
  return days;
}
