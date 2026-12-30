// Vercel 함수: GET /api/chart?code=005930&market=코스피 (일봉은 &type=day, 지난 날의 5분봉은 &date=20261201)
// PC에 연결되지 않을 때 쓰는 예비 5분봉과 일봉. Yahoo Finance의 비공식 주소라 시세가 늦고, 예고 없이 막힐 수 있다.
// 키나 로그인 정보는 쓰지 않는다. 응답 형식은 search.py의 chart()와 같다.
const OPENING = 30, KST = 9 * 3600;

function opensLate(date) { // search.py의 opens_late와 같다.
  const at = (y, m, d) => new Date(Date.UTC(y, m - 1, d)), y = +date.slice(0, 4), m = +date.slice(4, 6), d = +date.slice(6), first = at(y, 1, 2);
  while ([0, 6].includes(first.getUTCDay())) first.setUTCDate(first.getUTCDate() + 1);
  return +at(y, m, d) === +first || (m === 11 && at(y, m, d).getUTCDay() === 4 && d >= 12 && d <= 20);
}
function niceStep(span, parts) {
  for (let size = 1; ; size *= 10) for (const unit of [1, 2, 5]) if (span / (unit * size) <= parts) return unit * size;
}
const kst = seconds => { const s = new Date((seconds + KST) * 1000).toISOString(); return { date: s.slice(0, 10).replaceAll('-', ''), minute: +s.slice(11, 13) * 60 + +s.slice(14, 16) }; };

function convert(data, code, now = Date.now() / 1000, only = '') { // only를 주면 그날의 봉만 쓴다.
  const r = data?.chart?.result?.[0], q = r?.indicators?.quote?.[0];
  if (!r?.timestamp || !q || (r.meta?.dataGranularity || '5m') !== '5m') return null; // 5분봉이 없으면 일봉을 대신 보내기도 한다.
  let bars = r.timestamp.map((t, i) => ({ ...kst(t), v: [q.open[i], q.high[i], q.low[i], q.close[i]], n: q.volume[i] || 0 })).filter(b => b.v.every(x => x > 0) && (!only || b.date === only));
  if (!bars.length) return null;
  const date = bars.reduce((a, b) => b.date > a ? b.date : a, '');
  bars = bars.filter(b => b.date === date);
  const start = bars[0].minute >= 600 && opensLate(date) ? 600 : 540;
  bars = bars.filter(b => b.minute >= start && b.minute <= 930 + start - 540);
  if (!bars.length) return null;
  const slots = new Map(), volumes = new Map();
  for (const { minute, v, n } of bars) {
    const m = Math.floor(minute / 5) * 5, [o, h, l, c] = v.map(Math.round), s = slots.get(m);
    if (!s) slots.set(m, [m, o, h, l, c, n]); else { s[2] = Math.max(s[2], h); s[3] = Math.min(s[3], l); s[4] = c; s[5] += n; }
  }
  const candles = [...slots.values()].sort((a, b) => a[0] - b[0]);
  const high = list => Math.max(...list.map(k => k[2])), low = list => Math.min(...list.map(k => k[3]));
  const step = niceStep(high(candles) - low(candles), 24);
  for (const [, , h, l, , n] of candles) {
    const a = Math.floor(l / step), b = Math.floor(h / step);
    for (let i = a; i <= b; i++) volumes.set(i * step, (volumes.get(i * step) || 0) + n / (b - a + 1));
  }
  const opening = candles.filter(k => k[0] < start + OPENING), today = kst(now), m = r.meta || {};
  const weekday = ![0, 6].includes(new Date((now + KST) * 1000).getUTCDay()), sameDay = date === today.date;
  const at = m.regularMarketTime || Math.floor(now);
  return {
    code, date, start, end: Math.max(930, candles.at(-1)[0]), candles, step,
    opening: opening.length ? { high: high(opening), low: low(opening) } : null,
    openingDone: !sameDay || today.minute >= start + OPENING + 20,
    volumes: [...volumes].sort((a, b) => a[0] - b[0]).map(([p, n]) => [p, Math.round(n)]),
    prev: Math.round(m.chartPreviousClose || m.previousClose || 0) || null,
    // 늦게 오는 시세라 마감 뒤에도 잠시 더 갱신한다.
    live: weekday && today.minute >= 535 && today.minute <= (sameDay ? start + 420 : 630),
    at, delay: sameDay && today.minute <= start + 390 ? Math.round((now - at) / 60) : null };
}

function convertDaily(data, code, now = Date.now() / 1000) { // 형식은 search.py의 daily()와 같다.
  const r = data?.chart?.result?.[0], q = r?.indicators?.quote?.[0], days = new Map();
  if (!r?.timestamp || !q) return null;
  r.timestamp.forEach((t, i) => { const v = [q.open[i], q.high[i], q.low[i], q.close[i]]; if (v[3] > 0) days.set(kst(t).date, [...v.map(p => Math.round(p || v[3])), q.volume[i] || 0]); });
  if (!days.size) return null;
  const m = r.meta || {}, at = m.regularMarketTime || Math.floor(now), minute = kst(now).minute, open = kst(at).date === kst(now).date;
  return { code, candles: [...days].sort((a, b) => a[0] < b[0] ? -1 : 1).slice(-160).map(([d, v]) => [d, ...v]), live: open && minute >= 535 && minute <= 960, at, delay: open && minute <= 930 ? Math.round((now - at) / 60) : null };
}

module.exports = async (req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*');
  const code = String(req.query.code || '').toUpperCase(), market = String(req.query.market || '');
  if (req.method !== 'GET' || !/^[0-9A-Z]{6}$/.test(code)) return res.status(400).json({ error: '종목코드는 6자리입니다. 예: 005930' });
  const daily = req.query.type === 'day', bars = daily ? '일봉' : '5분봉', date = String(req.query.date || ''); let failed = false, tooOld = false;
  const from = date && Date.parse(`${date.slice(0, 4)}-${date.slice(4, 6)}-${date.slice(6)}T00:00:00+09:00`) / 1000;
  if (date && (!/^\d{8}$/.test(date) || !(from > 0))) return res.status(400).json({ error: '날짜가 올바르지 않습니다.' });
  const range = daily ? 'interval=1d&range=1y' : date ? `interval=5m&period1=${from}&period2=${from + 86400}` : 'interval=5m&range=1d';
  for (const suffix of market === '코스닥' ? ['KQ', 'KS'] : ['KS', 'KQ']) {
    try {
      const r = await fetch(`https://query1.finance.yahoo.com/v8/finance/chart/${code}.${suffix}?${range}`, { headers: { 'User-Agent': 'Mozilla/5.0' }, signal: AbortSignal.timeout(4000) });
      if (r.status === 404) continue;
      if (r.status === 422 && date) { tooOld = true; continue; } // 5분봉은 최근 60일만 준다.
      if (!r.ok) { failed = true; continue; }
      let chart = daily ? convertDaily(await r.json(), code) : convert(await r.json(), code, undefined, date);
      if (chart && date) { // 지난 날의 응답에는 오늘 값이 섞여 오므로 전일 종가는 일봉에서 찾는다.
        const p = await fetch(`https://query1.finance.yahoo.com/v8/finance/chart/${code}.${suffix}?interval=1d&range=6mo`, { headers: { 'User-Agent': 'Mozilla/5.0' }, signal: AbortSignal.timeout(4000) }).then(x => x.json()).catch(() => null);
        chart = { ...chart, prev: convertDaily(p, code)?.candles.findLast(k => k[0] < date)?.[4] || null, live: false, openingDone: true, delay: null };
      }
      if (chart) { res.setHeader('Cache-Control', 's-maxage=30'); return res.status(200).json(chart); }
    } catch { failed = true; }
  }
  res.setHeader('Cache-Control', 'no-store');
  if (tooOld) return res.status(404).json({ error: '예비 시세의 5분봉은 최근 60일까지만 있습니다. 더 지난 날은 PC 프로그램이 켜져 있어야 볼 수 있습니다.' });
  if (date && !failed) return res.status(404).json({ error: '이날은 거래가 없습니다. 휴장일이거나 거래정지일일 수 있습니다.' });
  return failed ? res.status(502).json({ error: '예비 시세 서버도 응답하지 않습니다.' }) : res.status(404).json({ error: `예비 시세에 이 종목의 ${bars}이 없습니다.` });
};
module.exports.convert = convert;
