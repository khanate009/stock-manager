// 투자지표 상자. 값은 api/metrics.js가 계산해서 보내고, 여기서는 설명과 함께 보여준다.
const METRICS_URL = (window.CHART_FALLBACK_URL || '').replace(/chart$/, 'metrics');
async function getMetrics(stock) {
  if (!METRICS_URL) throw new Error('투자지표 주소가 설정되지 않았습니다.');
  let r, data;
  try { r = await fetch(`${METRICS_URL}?${new URLSearchParams({ code: stock.code, market: stock.market || '' })}`, { signal: AbortSignal.timeout(15000) }); data = await r.json(); }
  catch { throw new Error('재무자료를 받지 못했습니다. 인터넷 연결을 확인하고 다시 시도하세요.'); }
  if (!r.ok) throw new Error(data.error || '재무자료를 받지 못했습니다.');
  return data;
}
const NONE = '자료 없음';
function growthText([before, after]) {
  if (before == null || after == null) return [NONE, 0];
  if (before <= 0) return after > 0 ? ['흑자전환', 1] : before === 0 && after === 0 ? ['변동 없음', 0] : ['적자지속', -1];
  if (after < 0) return ['적자전환', -1];
  const v = (after / before - 1) * 100; return [`${v > 0 ? '+' : ''}${v.toLocaleString('ko-KR', { maximumFractionDigits: 1 })}%`, v];
}
// PC가 키움에서 받아 둔 종목 목록(chart-source.js의 saveList)에 있는 상장주식수
function listedShares(code) {
  try { return JSON.parse(localStorage.getItem('stock-list'))?.items?.find(s => s.code === code)?.shares || 0; } catch { return 0; }
}
function bigWon(v) { // 2조 6,583억원
  const total = Math.round(v / 1e8), jo = Math.floor(total / 1e4), eok = total % 1e4;
  return (jo ? `${jo.toLocaleString('ko-KR')}조${eok ? ' ' : ''}` : '') + (eok || !jo ? `${eok.toLocaleString('ko-KR')}억` : '') + '원';
}
// 신호등 기준(배). 기준보다 낮으면 파란불, 같으면 노란불, 높으면 빨간불. 화면에 보이는 소수 둘째 자리까지로 비교한다.
const LIMITS = { per: 15, pfr: 20, pbr: 1.5, psr: 1.5 };
function signal(key, v) {
  const limit = LIMITS[key]; if (v == null) return { on: '', text: `불 꺼짐: 판정할 수 없음 (기준 ${limit}배)` };
  const x = Math.round(v * 100) / 100;
  return x < limit ? { on: 'blue', text: `파란불: ${limit}배보다 낮음` } : x > limit ? { on: 'red', text: `빨간불: ${limit}배보다 높음` } : { on: 'yellow', text: `노란불: ${limit}배와 같음` };
}
function drawMetrics(box, m) {
  const shares = listedShares(m.code), cap = shares ? shares * m.price : m.capEstimate;
  const n = (v, d = 0) => v.toLocaleString('ko-KR', { minimumFractionDigits: d, maximumFractionDigits: d }), month = d => `${d.slice(0, 4)}년 ${+d.slice(5, 7)}월`;
  const times = v => v == null ? NONE : n(v, 2) + '배', pct = v => v == null ? NONE : n(v, 1) + '%', money = v => v == null ? NONE : n(Math.round(v)) + '원';
  const term = t => t ? t.kind === 'quarters' ? `${month(t.date)}까지 1년` : `${month(t.date)} 결산` : '';
  const rate = v => [`${v > 0 ? '+' : ''}${n(v, 1)}%`, v];
  const growth = key => [['year', '연간(전년 대비)'], ['yoy', '분기(1년 전 대비, YoY)'], ['qoq', '분기(직전 분기 대비, QoQ)']].map(([k, label]) => {
    const g = m.growth[k]; return g ? [label, growthText(g[key]), `${month(g.from)} → ${month(g.to)}`] : [label, [NONE, 0], ''];
  });
  const groups = [
    ['1. 가치평가', [
      ['시가총액', cap ? (shares ? '' : '약 ') + bigWon(cap) : NONE, '주가 × 상장주식수', shares ? `${shares.toLocaleString('ko-KR')}주(키움)` : cap ? '추정치' : '',
        '시장이 평가하는 회사 전체의 가격입니다.' + (shares ? '' : ' 정확한 상장주식수는 PC 프로그램을 켜고 종목 검색을 한 번 열면 받아 옵니다.' + (cap ? ' 그 전까지는 재무제표의 주식 수로 계산해 실제와 다를 수 있습니다.' : ''))],
      ['PER (주가수익비율)', m.loss ? '적자(계산 불가)' : times(m.per), '주가 ÷ EPS', term(m.netTo), '낮을수록 저평가 가능성. 성장 산업은 기대감으로 높게 형성됩니다.', signal('per', m.per)],
      ['PFR (주가잉여현금흐름비율)', m.cashOut ? '현금 유출(계산 불가)' : times(m.pfr), '시가총액 ÷ 잉여현금흐름', term(m.fcfTo), '영업으로 번 현금에서 설비투자를 뺀, 실제로 남은 현금과 비교합니다. 낮을수록 저평가 가능성. 은행·보험에는 잘 맞지 않습니다.', signal('pfr', m.pfr)],
      ['PBR (주가순자산비율)', m.impaired ? '자본잠식(계산 불가)' : times(m.pbr), '주가 ÷ BPS', m.equityAt && `${month(m.equityAt)} 말`, `1배 미만이면 청산가치보다 저평가. 제조·금융·부동산에 유용합니다.${m.bps == null ? '' : ` BPS ${money(m.bps)}`}`, signal('pbr', m.pbr)],
      ['PSR (주가매출비율)', times(m.psr), '시가총액 ÷ 매출액', term(m.revenueTo), '아직 이익이 나지 않는 초기 성장 기업을 평가할 때 씁니다.', signal('psr', m.psr)]]],
    ['2. 수익성', [
      ['ROE (자기자본이익률)', m.impaired ? '자본잠식(계산 불가)' : pct(m.roe), '당기순이익 ÷ 자기자본', term(m.netTo), '자본으로 얼마나 효율적으로 이익을 냈는지 보여줍니다.'],
      ['영업이익률', pct(m.margin), '영업이익 ÷ 매출액', term(m.opTo), '본업의 마진율. 가격 결정력과 원가 경쟁력을 봅니다.'],
      ['ROI (투자수익률)', m.roi ? rate(m.roi.rate) : NONE, '투자 수익 ÷ 투자 원금', m.roi && `${m.roi.date.replaceAll('-', '.')} ${money(m.roi.from)} → 지금 ${money(m.price)}`, '이 주식을 약 1년 전에 샀다면 얻었을 수익률입니다(배당·세금 제외). 상장한 지 1년이 안 됐으면 첫 거래일부터입니다.']]],
    ['3. 성장성', [
      ['매출 증가율', growth('revenue'), '(당기 - 전기) ÷ 전기', '', '기업 외형이 얼마나 빠르게 커지는지 봅니다.'],
      ['영업이익 증가율', growth('op'), '(당기 - 전기) ÷ 전기', '', '실질 이익이 얼마나 빠르게 커지는지 봅니다.'],
      ['EPS (주당순이익)', [['최근', [money(m.eps), 0], term(m.netTo)], ...m.epsYears.map(([d, v]) => [`${d.slice(0, 4)}년`, [money(v), 0], '']).reverse()], '당기순이익 ÷ 발행주식수', '', '꾸준히 올라야 주가 상승의 동력이 됩니다. 비교하기 쉽게 모든 해를 현재 주식 수로 나눴습니다.']]],
    ['4. 안정성', [
      ['부채비율', pct(m.debtRatio), '부채총계 ÷ 자기자본', m.debtAt && `${month(m.debtAt)} 말`, '보통 100% 이하를 안정적으로 봅니다. 업종 평균과 비교하세요. 은행·보험은 원래 매우 높습니다.'],
      ['유동비율', pct(m.currentRatio), '유동자산 ÷ 유동부채', m.currentAt && `${month(m.currentAt)} 말`, '1년 안에 갚을 빚을 현금화할 수 있는 자산으로 감당할 수 있는지 봅니다.']]]];
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const tone = v => v > 0 ? 'up' : v < 0 ? 'down' : '';
  box.replaceChildren(...groups.map(([title, items]) => {
    const g = el('div', 'metricGroup'); g.append(el('h3', '', title));
    for (const [name, value, formula, when, why, light] of items) {
      const row = el('div', 'metric'), head = el('div', 'metricHead'), left = el('b', '', name); head.append(left); row.append(head);
      if (Array.isArray(value) && Array.isArray(value[0])) {
        const list = el('ul'); for (const [label, [text, v], span] of value) { const li = el('li'), l = el('span', '', label); if (span) l.append(el('small', '', span)); li.append(l, el('strong', text === NONE ? 'none' : tone(v), text)); list.append(li); } row.append(list);
      } else { const [text, v] = Array.isArray(value) ? value : [value, 0]; head.append(el('strong', text === NONE ? 'none' : tone(v), text)); }
      if (light) {
        const line = el('div', 'light'), lamps = el('span', 'lamps'); lamps.setAttribute('aria-hidden', 'true');
        for (const c of ['blue', 'yellow', 'red']) lamps.append(el('i', c === light.on ? c + ' on' : c));
        line.append(lamps, el('span', '', light.text)); row.append(line);
      }
      row.append(el('p', '', `${formula}${when ? ' · ' + when : ''}`), el('p', 'why', why)); g.append(row);
    }
    return g;
  }));
}
