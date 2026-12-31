// Vercel 함수: GET /api/metrics?code=005930&market=코스피
// 투자지표. Yahoo Finance의 비공식 주소에서 재무제표와 주가를 받아 직접 계산한다. 키나 로그인 정보는 쓰지 않는다.
const FIELDS = { revenue: 'OperatingRevenue', op: 'OperatingIncome', net: 'NetIncome', fcf: 'FreeCashFlow', equity: 'StockholdersEquity', allEquity: 'TotalEquityGrossMinorityInterest', debt: 'TotalLiabilitiesNetMinorityInterest', assetsNow: 'CurrentAssets', debtNow: 'CurrentLiabilities', shares: 'OrdinarySharesNumber', issued: 'ShareIssued', preferred: 'PreferredSharesNumber' };
const DAY = 86400000, days = (a, b) => (Date.parse(b) - Date.parse(a)) / DAY;

// { quarterly: [{ date, revenue, op, … }], annual: […] } 오래된 순서
function readStatements(data) {
  const out = { quarterly: {}, annual: {} };
  for (const r of data?.timeseries?.result || []) {
    const type = r.meta?.type?.[0] || '', kind = type.startsWith('annual') ? 'annual' : 'quarterly', key = Object.keys(FIELDS).find(k => type === kind + FIELDS[k]);
    for (const v of (key && r[type]) || []) if (v && v.currencyCode === 'KRW' && Number.isFinite(v.reportedValue?.raw)) (out[kind][v.asOfDate] ||= { date: v.asOfDate })[key] = v.reportedValue.raw;
  }
  return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, Object.values(v).sort((a, b) => a.date < b.date ? -1 : 1)]));
}
// 우선주가 어떤 분기에는 들어 있고 어떤 분기에는 빠져 있어, 최근 네 분기를 함께 보고 포함된 값을 고른다.
function countShares(quarters, splits) {
  const list = quarters.filter(q => q.shares > 0).slice(-4), last = list.at(-1); if (!last) return null;
  const preferred = quarters.findLast(q => q.preferred != null)?.preferred || 0, most = Math.max(...list.map(q => q.shares));
  let n = preferred && most > last.shares * 1.02 && most <= last.shares + preferred * 1.05 ? most : last.shares;
  for (const s of splits) if (s.date * 1000 > Date.parse(last.date) + DAY) n *= s.numerator / s.denominator; // 재무제표 뒤에 액면분할·병합이 있었으면 맞춘다.
  return n;
}
// 키움의 상장주식수를 모를 때만 쓰는 추정치. 증권사 앱처럼 보통주만 센다. 우선주 종목은 추정할 수 없다.
function estimateCap(list, price, code, splits) {
  const issued = list.filter(q => q.issued > 0).slice(-5), last = issued.at(-1); if (!last || !code.endsWith('0')) return null;
  const preferred = list.findLast(q => q.preferred != null)?.preferred || 0, least = Math.min(...issued.map(q => q.issued));
  let n = preferred && last.issued - least >= preferred * .7 ? last.issued - preferred : last.issued;
  for (const s of splits) if (s.date * 1000 > Date.parse(last.date) + DAY) n *= s.numerator / s.denominator;
  return Math.round(n * price);
}
function calculate(statements, priceData, code) {
  const { quarterly: q, annual: y } = statements, r = priceData?.chart?.result?.[0], price = r?.meta?.regularMarketPrice;
  if (!(price > 0) || !(q.length || y.length)) return null;
  const ratio = (a, b) => a == null || !(b > 0) ? null : a / b, percent = (a, b) => { const v = ratio(a, b); return v == null ? null : v * 100; };
  // 최근 1년: 이어진 네 분기의 합. 분기 자료가 모자라면 마지막 사업연도를 쓴다.
  const year = key => {
    const four = q.filter(s => s[key] != null).slice(-4);
    if (four.length === 4 && days(four[0].date, four[3].date) <= 290) return { value: four.reduce((n, s) => n + s[key], 0), date: four[3].date, kind: 'quarters' };
    const last = y.findLast(s => s[key] != null); return last ? { value: last[key], date: last.date, kind: 'year' } : null;
  };
  const same = (a, b) => a && b && a.date === b.date && a.kind === b.kind; // 기간이 다른 값끼리는 나누지 않는다.
  const revenue = year('revenue'), op = year('op'), net = year('net'), fcf = year('fcf');
  const all = [...y, ...q].sort((a, b) => a.date < b.date ? -1 : 1), latest = (...keys) => all.findLast(s => keys.every(k => s[k] != null));
  const own = latest('equity'), debt = latest('debt', 'allEquity'), now = latest('assetsNow', 'debtNow');
  const shares = countShares(q.some(s => s.shares > 0) ? q : y, Object.values(r.events?.splits || {}));
  const perShare = v => v == null || !shares ? null : v / shares;
  const pair = (a, b) => a && b ? { from: b.date, to: a.date, revenue: [b.revenue ?? null, a.revenue ?? null], op: [b.op ?? null, a.op ?? null] } : null;
  const near = (list, date, gap) => list.find(s => Math.abs(days(s.date, date) - gap) <= 20);
  const sales = q.filter(s => s.revenue != null), salesYears = y.filter(s => s.revenue != null), q0 = sales.at(-1), y0 = salesYears.at(-1);
  const close = r.indicators?.quote?.[0]?.close || [], first = close.findIndex(p => p > 0);
  return {
    code, price: Math.round(price), at: r.meta.regularMarketTime || null,
    revenueTo: revenue && { date: revenue.date, kind: revenue.kind }, netTo: net && { date: net.date, kind: net.kind }, opTo: op && { date: op.date, kind: op.kind },
    capEstimate: estimateCap(q.some(s => s.issued > 0) ? q : y, price, code, Object.values(r.events?.splits || {})),
    eps: perShare(net?.value), bps: perShare(own?.equity),
    per: net?.value > 0 ? ratio(price, perShare(net.value)) : null, loss: net ? net.value <= 0 : null,
    pfr: fcf?.value > 0 ? ratio(price, perShare(fcf.value)) : null, cashOut: fcf ? fcf.value <= 0 : null, fcfTo: fcf && { date: fcf.date, kind: fcf.kind },
    pbr: ratio(price, perShare(own?.equity)), psr: ratio(price, perShare(revenue?.value)),
    roe: percent(net?.value, own?.equity), equityAt: own?.date || null, impaired: own ? own.equity <= 0 : null,
    margin: same(op, revenue) ? percent(op.value, revenue.value) : null,
    roi: first >= 0 ? { from: Math.round(close[first]), date: new Date((r.timestamp[first] + 32400) * 1000).toISOString().slice(0, 10), rate: (price / close[first] - 1) * 100 } : null,
    growth: { year: y0 && pair(y0, near(salesYears, y0.date, 365)), yoy: q0 && pair(q0, near(sales, q0.date, 365)), qoq: q0 && pair(q0, near(sales, q0.date, 91)) },
    epsYears: shares ? y.filter(s => s.net != null).slice(-4).map(s => [s.date, s.net / shares]) : [],
    debtRatio: debt ? percent(debt.debt, debt.allEquity) : null, debtAt: debt?.date || null,
    currentRatio: now ? percent(now.assetsNow, now.debtNow) : null, currentAt: now?.date || null };
}

module.exports = async (req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*');
  const code = String(req.query.code || '').toUpperCase();
  if (req.method !== 'GET' || !/^[0-9A-Z]{6}$/.test(code)) return res.status(400).json({ error: '종목코드는 6자리입니다. 예: 005930' });
  const types = ['annual', 'quarterly'].flatMap(k => Object.values(FIELDS).map(f => k + f)).join(), until = Math.floor(Date.now() / 1000); let failed = false;
  const get = async url => { const r = await fetch('https://query1.finance.yahoo.com' + url, { headers: { 'User-Agent': 'Mozilla/5.0' }, signal: AbortSignal.timeout(4500) }); if (r.status === 404) return null; if (!r.ok) throw new Error(r.status); return r.json(); };
  for (const suffix of req.query.market === '코스닥' ? ['KQ', 'KS'] : ['KS', 'KQ']) {
    try {
      const s = `${code}.${suffix}`;
      const [money, price] = await Promise.all([get(`/ws/fundamentals-timeseries/v1/finance/timeseries/${s}?symbol=${s}&type=${types}&period1=${until - 6 * 366 * 86400}&period2=${until}`), get(`/v8/finance/chart/${s}?interval=1d&range=1y&events=split`)]);
      const result = calculate(readStatements(money), price, code);
      if (result) { res.setHeader('Cache-Control', 's-maxage=300'); return res.status(200).json(result); }
    } catch { failed = true; }
  }
  res.setHeader('Cache-Control', 'no-store');
  return failed ? res.status(502).json({ error: '재무자료 서버가 응답하지 않습니다. 잠시 뒤 다시 시도하세요.' }) : res.status(404).json({ error: '이 종목의 재무자료가 없습니다. ETF·ETN이나 새로 상장한 종목일 수 있습니다.' });
};
Object.assign(module.exports, { calculate, readStatements });
