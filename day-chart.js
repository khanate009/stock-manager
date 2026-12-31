// 하루 5분봉 차트. 왼쪽은 가격대별 거래량, 아래는 시간별 거래량, 가로 점선은 장 시작 30분의 최고·최저, 세로 점선은 그 30분이 끝나는 시각.
const clock = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
const short = n => n >= 1e8 ? +(n / 1e8).toFixed(1) + '억' : n >= 1e4 ? +(n / 1e4).toFixed(n < 1e5 ? 1 : 0) + '만' : n.toLocaleString('ko-KR');

function drawDayChart(box, c, name) {
  const NS = 'http://www.w3.org/2000/svg', W = Math.max(300, box.clientWidth), narrow = W < 560;
  const left = narrow ? 62 : 130, right = narrow ? 52 : 66, x0 = left + 10, x1 = W - right;
  const top = 24, bottom = narrow ? 270 : 340, vTop = bottom + 40, vBottom = vTop + 80, H = vBottom + 24;
  const slots = (c.end - c.start) / 5 + 1, gap = (x1 - x0) / slots, x = m => x0 + ((m - c.start) / 5 + .5) * gap;
  const high = Math.max(...c.candles.map(k => k[2])), low = Math.min(...c.candles.map(k => k[3]));
  const pad = Math.max((high - low) * .06, high * .001), y = p => bottom - (p - low + pad) / (high - low + pad * 2) * (bottom - top);
  const maxV = Math.max(1, ...c.candles.map(k => k[5])), maxP = Math.max(1, ...c.volumes.map(v => v[1]));
  const key = box.dataset.code === c.code; box.dataset.code = c.code; if (!key) box.spot = null;

  const svg = document.createElementNS(NS, 'svg');
  const add = (tag, at, text) => { const n = document.createElementNS(NS, tag); for (const k in at) n.setAttribute(k, at[k]); if (text != null) n.textContent = text; svg.append(n); return n; };
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('height', H); svg.setAttribute('tabindex', '0'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `${name} 5분봉 차트. 왼쪽·오른쪽 화살표로 시간별 값을 볼 수 있습니다.`);

  add('text', { x: 0, y: 12 }, narrow ? '가격대별' : '가격대별 거래량'); add('text', { x: x1 + 6, y: 12 }, '가격(원)'); add('text', { x: x0, y: vTop - 8 }, '시간별 거래량(주)');
  // 가격 눈금
  let step = 1; for (let size = 1, found = false; !found; size *= 10) for (const u of [1, 2, 5]) if (!found && (high - low + pad * 2) / (u * size) <= 6) { step = u * size; found = true; }
  for (let p = Math.ceil((low - pad) / step) * step; p <= high + pad; p += step) {
    add('line', { x1: x0, x2: x1, y1: y(p), y2: y(p), class: 'grid' }); add('text', { x: x1 + 6, y: y(p) + 4 }, p.toLocaleString('ko-KR'));
  }
  for (let m = Math.ceil(c.start / 60) * 60; m <= c.end; m += narrow ? 120 : 60) {
    add('line', { x1: x(m), x2: x(m), y1: top, y2: bottom, class: 'grid' }); add('text', { x: x(m), y: vBottom + 16, 'text-anchor': 'middle' }, clock(m));
  }
  add('line', { x1: x0, x2: x1, y1: vBottom, y2: vBottom, class: 'grid' }); add('text', { x: x1 + 6, y: vTop + 8 }, short(maxV));
  // 가격대별 거래량: 가격 축을 차트와 함께 쓴다.
  const bars = c.volumes.map(([price, volume]) => {
    const a = Math.max(top, y(price + c.step)), b = Math.min(bottom, y(price));
    return { price, volume, a, b, el: add('rect', { x: 0, y: a + .75, width: Math.max(1, volume / maxP * left), height: Math.max(1, b - a - 1.5), rx: 1.5, class: 'profile' }) };
  });
  // 5분봉과 시간별 거래량
  const body = Math.max(1, Math.min(12, gap - (gap > 5 ? 2 : .8)));
  for (const [m, o, h, l, e, v] of c.candles) {
    const kind = e > o ? 'rise' : e < o ? 'fall' : 'flat', cx = x(m);
    add('line', { x1: cx, x2: cx, y1: y(h), y2: y(l), class: kind });
    add('rect', { x: cx - body / 2, y: y(Math.max(o, e)), width: body, height: Math.max(1, Math.abs(y(o) - y(e))), class: kind, 'stroke-width': 0 });
    const t = v / maxV * (vBottom - vTop); add('rect', { x: cx - body / 2, y: vBottom - t, width: body, height: t, class: kind, 'stroke-width': 0 });
  }
  // 장 시작 30분의 최고·최저
  if (c.opening) {
    const mark = (p, word, dy) => { add('line', { x1: x0, x2: x1, y1: y(p), y2: y(p), class: 'opening' }); add('text', { x: x1 - 4, y: y(p) + dy, 'text-anchor': 'end', class: 'strong halo' }, `시초 30분 ${word} ${p.toLocaleString('ko-KR')}`); };
    if (c.opening.high === c.opening.low) mark(c.opening.high, '최고·최저', -6);
    else { mark(c.opening.high, '최고', -6); mark(c.opening.low, '최저', 15); }
    // 30분이 끝나는 시각(보통 09:30). 바로 앞 봉까지가 최고·최저를 정하므로 두 봉 사이에 긋는다.
    const until = c.start + 30, edge = x(until) - gap / 2;
    add('line', { x1: edge, x2: edge, y1: top, y2: bottom, class: 'opening' }); add('text', { x: edge, y: top - 5, 'text-anchor': 'middle', class: 'strong halo' }, clock(until));
  }

  // 가리키는 곳의 값
  const cross = add('line', { y1: top, y2: vBottom, class: 'cross', visibility: 'hidden' }), tip = document.createElement('div'); tip.className = 'tip'; tip.hidden = true;
  const spot = s => {
    box.spot = s; cross.setAttribute('visibility', 'hidden'); for (const b of bars) b.el.classList.remove('on');
    tip.hidden = !s; if (!s) return;
    let at;
    if (s.price != null) {
      const b = bars.find(b => b.price === s.price); if (!b) { tip.hidden = true; return; }
      b.el.classList.add('on'); at = left; tip.style.top = Math.min(b.a, bottom - 60) + 'px';
      tip.textContent = `${b.price.toLocaleString('ko-KR')}~${(b.price + c.step - 1).toLocaleString('ko-KR')}원\n약 ${b.volume.toLocaleString('ko-KR')}주`;
    } else {
      const k = c.candles.find(k => k[0] === s.minute); if (!k) { tip.hidden = true; return; }
      at = x(k[0]); cross.setAttribute('x1', at); cross.setAttribute('x2', at); cross.setAttribute('visibility', 'visible'); tip.style.top = top + 'px';
      const n = i => k[i].toLocaleString('ko-KR');
      tip.textContent = `${clock(k[0])}\n시가 ${n(1)}\n고가 ${n(2)}\n저가 ${n(3)}\n종가 ${n(4)}\n거래량 ${n(5)}주`;
    }
    const w = tip.offsetWidth; tip.style.left = (at + 12 + w > W ? Math.max(0, at - 12 - w) : at + 12) + 'px';
  };
  const point = e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * W / r.width, py = (e.clientY - r.top) * H / r.height;
    if (px <= left) { const b = bars.find(b => py >= b.a && py < b.b); return spot(b ? { price: b.price } : null); }
    const near = c.candles.reduce((a, b) => Math.abs(x(b[0]) - px) < Math.abs(x(a[0]) - px) ? b : a); spot({ minute: near[0] });
  };
  svg.onpointermove = point; svg.onpointerdown = point; svg.onpointerleave = e => { if (e.pointerType === 'mouse') spot(null); };
  svg.onkeydown = e => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (e.key === 'Escape') spot(null); if (!move) return;
    e.preventDefault(); const i = c.candles.findIndex(k => k[0] === box.spot?.minute);
    spot({ minute: c.candles[i < 0 ? c.candles.length - 1 : Math.max(0, Math.min(c.candles.length - 1, i + move))][0] });
  };
  const focused = box.contains(document.activeElement); box.replaceChildren(svg, tip); if (focused) svg.focus({ preventScroll: true });
  spot(box.spot);
  box.redraw = () => drawDayChart(box, c, name);
}
// 차트가 없을 때 같은 크기의 빈 틀을 보여준다.
function drawEmptyChart(box, message, daily = false) {
  const W = Math.max(300, box.clientWidth), narrow = W < 560, H = (narrow ? 414 : 484) + (daily ? 140 : 0), bottom = narrow ? 270 : 340, vBottom = bottom + (daily ? 104 : 120);
  const x0 = narrow ? 72 : 140, x1 = W - (narrow ? 52 : 66), NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  const add = (tag, at, text) => { const n = document.createElementNS(NS, tag); for (const k in at) n.setAttribute(k, at[k]); if (text) n.textContent = text; svg.append(n); };
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('height', H); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', message);
  for (let i = 0; i < 5; i++) { const y = 24 + (bottom - 24) * i / 4; add('line', { x1: x0, x2: x1, y1: y, y2: y, class: 'grid' }); }
  if (!daily) for (let m = 540; m <= 900; m += narrow ? 120 : 60) { const x = x0 + ((m - 540) / 5 + .5) * (x1 - x0) / 79; add('line', { x1: x, x2: x, y1: 24, y2: bottom, class: 'grid' }); add('text', { x, y: vBottom + 16, 'text-anchor': 'middle' }, clock(m)); }
  add('line', { x1: x0, x2: x1, y1: vBottom, y2: vBottom, class: 'grid' });
  add('text', { x: 0, y: 12 }, narrow ? '가격대별' : '가격대별 거래량'); add('text', { x: x1 + 6, y: 12 }, '가격(원)'); add('text', { x: x0, y: bottom + 32 }, daily ? '날짜별 거래량(주)' : '시간별 거래량(주)');
  if (daily) { add('text', { x: x0, y: vBottom + 24 }, '25일선 이격율(%)'); const mid = (vBottom + 32 + H - 24) / 2; add('line', { x1: x0, x2: x1, y1: mid, y2: mid, class: 'grid' }); }
  add('text', { x: (x0 + x1) / 2, y: bottom / 2 + 16, 'text-anchor': 'middle', class: 'empty halo' }, message);
  box.replaceChildren(svg); box.spot = null; box.redraw = () => drawEmptyChart(box, message, daily);
}
addEventListener('resize', () => { for (const box of document.querySelectorAll('.chart')) if (box.redraw && box.firstChild) box.redraw(); });
