// 종목 찾기와 5분봉 조회. PC를 먼저 쓰고, 안 되면 저장된 종목 목록과 예비 시세(CHART_FALLBACK_URL)를 쓴다.
const KNOWN = { '삼성전자': '005930', '삼성전자우': '005935', 'SK하이닉스': '000660', 'LG에너지솔루션': '373220', '삼성바이오로직스': '207940', '현대차': '005380', '기아': '000270', '셀트리온': '068270', 'NAVER': '035420', '카카오': '035720', 'KB금융': '105560', '신한지주': '055550', '하나금융지주': '086790', 'POSCO홀딩스': '005490', '삼성물산': '028260', '현대모비스': '012330', 'LG화학': '051910', '삼성SDI': '006400', 'LG전자': '066570', 'SK텔레콤': '017670', 'KT': '030200', '한국전력': '015760', '삼성생명': '032830', '삼성전기': '009150', '두산에너빌리티': '034020', '한화에어로스페이스': '012450' };
const KOSDAQ = { '에코프로비엠': '247540', '에코프로': '086520', '알테오젠': '196170', 'HLB': '028300', '레인보우로보틱스': '277810', '리가켐바이오': '141080', '클래시스': '214150', 'JYP Ent.': '035900', '펄어비스': '263750', '카카오게임즈': '293490', '셀트리온제약': '068760' };
const LIST = 'stock-list';
let pcDownUntil = 0, pcMisses = { chart: 0, daily: 0 }, pcError = '', saving = null, listRetried = false;
const resetPc = () => { pcDownUntil = 0; pcMisses = { chart: 9, daily: 9 }; }; // 사용자가 다시 시도하면 PC부터 묻고, 안 되면 바로 예비 시세를 쓴다.
const today = () => new Date().toLocaleDateString('sv');

async function askPc(action, body) {
  if (saving && action !== 'stocks') await saving; // PC는 요청을 하나씩 처리하므로 목록을 다 받을 때까지 기다린다.
  if (Date.now() < pcDownUntil) throw new Error(pcError);
  try { await connect(); return await api(action, body); }
  catch (e) { if (e.offline || (CLOUD && !sb)) { pcDownUntil = Date.now() + 60000; pcError = e.message; } throw e; }
}
function savedList() { try { return JSON.parse(localStorage.getItem(LIST)) || {}; } catch { return {}; } }
const basic = [[KNOWN, '코스피'], [KOSDAQ, '코스닥']].flatMap(([list, market]) => Object.entries(list).map(([name, code]) => ({ name, code, market })));
const major = new Map(basic.map((s, i) => [s.code, i]));
let stockPool = savedList().items || basic;
const hasAllStocks = () => stockPool !== basic;
// PC가 켜져 있을 때 전체 종목을 하루 한 번 받아 둔다. 비슷한 종목은 이 목록에서 찾는다.
const saveList = () => saving ||= (async () => {
  const { day, items: old } = savedList();
  // 상장주식수가 없는 예전 목록이면 PC를 업데이트했을 수 있으니 화면을 열 때 한 번 더 받는다.
  if (day === today() && (old?.[0]?.shares != null || listRetried)) return;
  listRetried = true;
  try {
    const { items } = await askPc('stocks', {}); if (!items.length) return;
    stockPool = items; localStorage.setItem(LIST, JSON.stringify({ day: today(), items }));
  } catch { /* 다음 검색 때 다시 받는다. */ }
})().finally(() => { saving = null; });
const suggest = (word, market, limit) => similarStocks(stockPool.filter(s => !market || s.market === market), word, limit, major);

async function findStocks(word, market = '') {
  const near = () => suggest(word, market, 30), code = word.trim().toUpperCase();
  let items, count, note = '';
  if (savedList().day === today()) { // 오늘 받은 전체 목록이 있으면 PC에 묻지 않고 바로 찾는다.
    const all = suggest(word, market, 9999), hits = all.filter(s => !s.close);
    items = [...hits.slice(0, 30), ...all.filter(s => s.close).slice(0, Math.max(0, 10 - hits.length))];
    if (hits.length > 30) note = `${hits.length}개 중 30개를 보여줍니다. 더 자세히 입력해 보세요.`;
    if (!hits.length && items.length) note = '똑같은 이름이 없어 비슷한 종목을 보여줍니다.';
    return { items, note };
  }
  try {
    const r = await askPc('find', { word, market });
    items = r.items.filter(s => !market || s.market === market); // 시장 선택을 모르는 예전 PC 프로그램이면 여기서 거른다.
    count = items.length === r.items.length ? r.count : items.length;
    if (count > items.length) note = `${count}개 중 ${items.length}개를 보여줍니다. 더 자세히 입력해 보세요.`;
    await Promise.race([saveList(), pause(5000)]);
  } catch (e) {
    items = near().filter(s => !s.close);
    if (!items.length && !stockPool.some(s => s.code === code) && /^(?=.*\d)[0-9A-Z]{6}$/.test(code)) items.push({ name: '종목', code, market: '' });
    note = `${e.message} ${hasAllStocks() ? '저장해 둔 종목 목록에서 찾았습니다.' : '지금은 주요 종목과 6자리 코드만 찾을 수 있습니다.'}`;
  }
  // 정확히 맞는 종목이 적으면 비슷한 종목을 이어서 보여준다.
  const have = new Set(items.map(s => s.code)), exact = items.length;
  if (exact < 10) items = [...items, ...near().filter(s => !have.has(s.code)).slice(0, 10 - exact)];
  if (!exact && items.length) note = `똑같은 이름이 없어 비슷한 종목을 보여줍니다. ${note}`;
  return { items, note };
}
// 돌려주는 값: { chart, source: 'pc' | 'backup', reason }
// kind: 'chart'는 5분봉, 'daily'는 일봉. date('20261201')를 주면 그날의 5분봉
async function getChart(stock, hadPc, kind = 'chart', date = '') {
  try {
    const chart = await askPc(kind, { code: stock.code, ...(date && { date }) });
    if (date && chart.date !== date) throw new Error('PC에 있는 프로그램이 예전 버전이라 날짜별 조회를 못 합니다. PC 프로그램을 업데이트하세요.');
    pcMisses[kind] = 0; return { chart, source: 'pc', reason: '' };
  }
  catch (e) {
    if (/이날은 거래가 없습니다/.test(e.message)) throw e;
    // 잠깐 끊긴 것이면 실시간 차트를 늦은 시세로 바꾸지 않는다.
    if (hadPc && ++pcMisses[kind] < 2) { pcDownUntil = 0; throw e; }
    if (!window.CHART_FALLBACK_URL) throw e;
    let r, chart;
    try {
      r = await fetch(`${window.CHART_FALLBACK_URL}?${new URLSearchParams({ code: stock.code, market: stock.market || '', ...(kind === 'daily' && { type: 'day' }), ...(date && { date }) })}`, { signal: AbortSignal.timeout(12000) });
      chart = await r.json();
    } catch { throw new Error(`${e.message}\n예비 시세도 받지 못했습니다.`); }
    if (!r.ok || !chart.candles?.length) throw new Error(`${e.message}\n${chart.error || '예비 시세도 받지 못했습니다.'}`);
    return { chart, source: 'backup', reason: e.message };
  }
}
