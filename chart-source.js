// 종목 찾기와 5분봉 조회. PC를 먼저 쓰고, 안 되면 저장된 종목 목록과 예비 시세(CHART_FALLBACK_URL)를 쓴다.
const KNOWN = { '삼성전자': '005930', '삼성전자우': '005935', 'SK하이닉스': '000660', 'LG에너지솔루션': '373220', '삼성바이오로직스': '207940', '현대차': '005380', '기아': '000270', '셀트리온': '068270', 'NAVER': '035420', '네이버': '035420', '카카오': '035720', 'KB금융': '105560', '신한지주': '055550', '하나금융지주': '086790', 'POSCO홀딩스': '005490', '포스코홀딩스': '005490', '삼성물산': '028260', '현대모비스': '012330', 'LG화학': '051910', '삼성SDI': '006400', 'LG전자': '066570', 'SK텔레콤': '017670', 'KT': '030200', '한국전력': '015760', '삼성생명': '032830', '삼성전기': '009150', '두산에너빌리티': '034020', '한화에어로스페이스': '012450' };
const KOSDAQ = { '에코프로비엠': '247540', '에코프로': '086520', '알테오젠': '196170', 'HLB': '028300', '레인보우로보틱스': '277810', '리가켐바이오': '141080', '클래시스': '214150', 'JYP Ent.': '035900', '펄어비스': '263750', '카카오게임즈': '293490', '셀트리온제약': '068760' };
const LIST = 'stock-list', squash = s => s.replace(/\s/g, '').toUpperCase();
let pcDownUntil = 0, pcMisses = 0, pcError = '';
const resetPc = () => { pcDownUntil = 0; pcMisses = 9; }; // 사용자가 다시 시도하면 PC부터 묻고, 안 되면 바로 예비 시세를 쓴다.
const today = () => new Date().toLocaleDateString('sv');

async function askPc(action, body) {
  if (Date.now() < pcDownUntil) throw new Error(pcError);
  try { await connect(); return await api(action, body); }
  catch (e) { if (e.offline || (CLOUD && !sb)) { pcDownUntil = Date.now() + 60000; pcError = e.message; } throw e; }
}
function savedList() { try { return JSON.parse(localStorage.getItem(LIST)) || {}; } catch { return {}; } }
async function saveList() {
  if (savedList().day === today()) return;
  try { const { items } = await askPc('stocks', {}); localStorage.setItem(LIST, JSON.stringify({ day: today(), items })); } catch { /* 다음 검색 때 다시 받는다. */ }
}
async function findStocks(word, market = '') {
  const fits = s => !market || !s.market || s.market === market;
  try {
    const r = await askPc('find', { word, market }); saveList();
    const items = r.items.filter(fits); // 시장 선택을 모르는 예전 PC 프로그램이면 여기서 거른다.
    return { items, count: items.length === r.items.length ? r.count : items.length, note: '' };
  }
  catch (e) {
    const w = squash(word), saved = savedList().items;
    const all = saved || Object.entries(KNOWN).map(([name, code]) => ({ name, code, market: '코스피' })).concat(Object.entries(KOSDAQ).map(([name, code]) => ({ name, code, market: '코스닥' })));
    const rank = s => { const n = squash(s.name); return [n === w || s.code === w ? 0 : 1, n.startsWith(w) ? 0 : 1, n.length]; };
    const hits = all.filter(s => fits(s) && (squash(s.name).includes(w) || s.code.startsWith(w))).map(s => [rank(s), s])
      .sort(([a], [b]) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]).map(([, s]) => s);
    if (!hits.length && !all.some(s => s.code === w) && /^[0-9A-Z]{6}$/.test(w) && /\d/.test(w)) hits.push({ name: '종목', code: w, market: '' });
    return { items: hits.slice(0, 30), count: hits.length, note: `${e.message} ${saved ? '저장해 둔 종목 목록에서 찾았습니다.' : '주요 종목과 6자리 코드만 찾을 수 있습니다.'}` };
  }
}
// 돌려주는 값: { chart, source: 'pc' | 'backup', reason }
async function getChart(stock, hadPc) {
  try { const chart = await askPc('chart', { code: stock.code }); pcMisses = 0; return { chart, source: 'pc', reason: '' }; }
  catch (e) {
    // 잠깐 끊긴 것이면 실시간 차트를 늦은 시세로 바꾸지 않는다.
    if (hadPc && ++pcMisses < 2) { pcDownUntil = 0; throw e; }
    if (!window.CHART_FALLBACK_URL) throw e;
    let r, chart;
    try {
      r = await fetch(`${window.CHART_FALLBACK_URL}?${new URLSearchParams({ code: stock.code, market: stock.market || '' })}`, { signal: AbortSignal.timeout(12000) });
      chart = await r.json();
    } catch { throw new Error(`${e.message}\n예비 시세도 받지 못했습니다.`); }
    if (!r.ok || !chart.candles?.length) throw new Error(`${e.message}\n${chart.error || '예비 시세도 받지 못했습니다.'}`);
    return { chart, source: 'backup', reason: e.message };
  }
}
