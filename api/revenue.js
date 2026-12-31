// Vercel 함수: GET /api/revenue?code=005930
// 주요 매출 구성. 전자공시(OpenDART)에서 가장 최근 정기보고서를 받아 "주요 제품 및 서비스" 표를 읽는다.
// 인증키는 Vercel 환경변수 DART_API_KEY에만 있고, 응답이나 오류 문구에 넣지 않는다.
const { inflateRawSync } = require('zlib');
const DART = 'https://opendart.fss.or.kr/api/';

async function dart(path, query, ms) {
  let r; try { r = await fetch(`${DART}${path}?${new URLSearchParams({ crtfc_key: process.env.DART_API_KEY.trim(), ...query })}`, { signal: AbortSignal.timeout(ms) }); }
  catch { throw new Error('전자공시(DART)가 응답하지 않습니다. 잠시 뒤 다시 시도하세요.'); }
  if (!r.ok) throw new Error('전자공시(DART)가 응답하지 않습니다. 잠시 뒤 다시 시도하세요.');
  return Buffer.from(await r.arrayBuffer());
}
function refuse(status) {
  throw new Error(status === '020' ? '오늘 전자공시(DART) 조회 한도를 넘었습니다. 내일 다시 시도하세요.' : ['010', '011', '012', '901'].includes(status) ? 'DART 인증키를 쓸 수 없습니다. Vercel에 등록한 DART_API_KEY를 확인하세요.' : `전자공시(DART) 오류입니다. (코드 ${status})`);
}
// zip 안의 파일들: [{ name, read() }]
function unzip(b) {
  if (b.readUInt32LE(0) !== 0x04034b50) refuse(b.toString('utf8', 0, 500).match(/<status>(\d+)/)?.[1] || '900');
  let end = b.length - 22; while (end >= 0 && b.readUInt32LE(end) !== 0x06054b50) end--;
  const files = []; let at = b.readUInt32LE(end + 16);
  for (let i = b.readUInt16LE(end + 10); i > 0; i--) {
    const method = b.readUInt16LE(at + 10), size = b.readUInt32LE(at + 20), n = b.readUInt16LE(at + 28), start = b.readUInt32LE(at + 42), name = b.toString('utf8', at + 46, at + 46 + n);
    files.push({ name, read() { const from = start + 30 + b.readUInt16LE(start + 26) + b.readUInt16LE(start + 28), raw = b.subarray(from, from + size), out = method ? inflateRawSync(raw) : raw; return new TextDecoder(/encoding="(euc-kr|ks_c)/i.test(out.toString('latin1', 0, 200)) ? 'euc-kr' : 'utf-8').decode(out); } });
    at += 46 + n + b.readUInt16LE(at + 30) + b.readUInt16LE(at + 32);
  }
  return files;
}
let corps = null; // 종목코드 → DART 고유번호. 서버가 살아 있는 동안 다시 받지 않는다.
async function corpOf(code) {
  if (!corps) {
    const xml = unzip(await dart('corpCode.xml', {}, 20000))[0].read(), map = new Map();
    for (const m of xml.matchAll(/<corp_code>(\d{8})<\/corp_code>(?:(?!<\/list>)[\s\S])*?<stock_code>\s*([0-9A-Z]{6})\s*<\/stock_code>/g)) map.set(m[2], m[1]);
    corps = map;
  }
  return corps.get(code) || corps.get(code.slice(0, 5) + '0'); // 우선주는 보통주 회사의 보고서를 쓴다.
}
async function reportsOf(corp) {
  const day = n => new Date(Date.now() + 32400000 - n * 86400000).toISOString().slice(0, 10).replaceAll('-', '');
  const d = JSON.parse((await dart('list.json', { corp_code: corp, bgn_de: day(500), end_de: day(0), pblntf_ty: 'A', last_reprt_at: 'Y', page_count: '100' }, 10000)).toString());
  if (d.status === '013') return []; if (d.status !== '000') refuse(d.status);
  return d.list.map(r => ({ id: r.rcept_no, name: r.report_nm.trim() }));
}
// 공식 매출액(누적). 연결과 별도
async function salesOf(corp, name) {
  const m = name.match(/\((\d{4})\.(\d\d)\)/); if (!m) return {};
  const kind = /사업보고서/.test(name) ? '11011' : /반기/.test(name) ? '11012' : +m[2] === 3 ? '11013' : '11014';
  try {
    const d = JSON.parse((await dart('fnlttSinglAcnt.json', { corp_code: corp, bsns_year: m[1], reprt_code: kind }, 8000)).toString()), out = {};
    for (const r of d.list || []) if (/^(수익\(매출액\)|매출액?|영업수익|매출\s*및.*)$/.test(r.account_nm.trim())) { const v = +(r.thstrm_add_amount || r.thstrm_amount || '').replaceAll(',', ''); if (v > 0) out[r.fs_div === 'CFS' ? 'all' : 'own'] ||= v; }
    return out;
  } catch { return {}; }
}
async function documentOf(id) {
  const files = unzip(await dart('document.xml', { rcept_no: id }, 25000));
  return (files.find(f => f.name === id + '.xml') || files[0]).read();
}

// ---- 표 읽기 ----
const clean = x => x.replace(/<\/?(?:P|SPAN|BR|A|IMG|IMAGE|IMG-CAPTION|PGBRK|TITLE|TABLE|TABLE-GROUP|COLGROUP|COL|THEAD|TBODY|TFOOT|TR|TH|TD|TU|TE|SECTION-\d|LIBRARY|COVER|WARNING|EXTRACTION)(?:\s[^>]*)?\/?>/gi, ' ')
  .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&nbsp;|&#160;/g, ' ').replace(/&quot;/g, '"').replace(/&apos;|&#39;/g, "'").replace(/&cr;/g, ' ').replace(/&amp;/g, '&').replace(/\s+/g, ' ').trim();
const tight = x => x.replace(/\s+/g, '');
const TOTAL = /^[<\[(【]?(?:단순|매출|총|연결|부문|사업부문)?(?:합계|총계|소계|계|total|총매출액|매출총계)(?:[\])>】(*※주].*)?$/i, isTotal = x => TOTAL.test(tight(x)) || /[가-힣)](?:합계|소계)(?:\(.*)?$/.test(tight(x)), SALES = /^[-·]?(?:순|총|연결)?(?:매출액?|영업수익)$/;
// '건 설' → '건설', 주석 표시 '(주1)' '(*)' 는 뺀다.
const label = x => x.replace(/^[-·ㆍ•○]\s*/, '').replace(/\s*[(\[]\s*\*?\s*(?:주\s*\d*|\*+\d*|\d)\s*[)\]]|\*+\d*|※/g, '').replace(/(?<![가-힣])[가-힣](?: [가-힣])+(?![가-힣])/g, m => m.replaceAll(' ', '')).trim();
const RATIO = /비중|비율|구성비|점유율|%/;
// 합친 칸은 같은 칸 객체를 여러 자리에 넣는다.
function gridOf(table) {
  const g = []; let r = 0;
  for (const [, tr] of table.matchAll(/<TR\b[^>]*>([\s\S]*?)<\/TR>/gi)) {
    let c = 0; g[r] ||= [];
    for (const [, , attr, body] of tr.matchAll(/<(T[DHUE])\b([^>]*)>([\s\S]*?)<\/\1>/gi)) {
      while (g[r][c]) c++;
      const span = k => Math.min(+(attr.match(new RegExp(k + '="(\\d+)"', 'i'))?.[1] || 1), 200), rows = span('ROWSPAN'), cols = span('COLSPAN'), cell = { text: clean(body) };
      for (let i = 0; i < rows; i++) for (let j = 0; j < cols; j++) (g[r + i] ||= [])[c + j] = cell;
      c += cols;
    }
    r++;
  }
  const rows = g.slice(0, r), width = Math.max(0, ...rows.map(x => x.length));
  return rows.map(x => Array.from({ length: width }, (_, i) => x[i] || { text: '' }));
}
// '1,234' '△1,234' '(1,234)' '1,234(56.7%)' → { value, percent }. 숫자가 아니면 null
function numberOf(text) {
  let t = tight(text).replace(/[−–―]/g, '-'), percent = null;
  if (/^-*$/.test(t)) return t ? { value: 0, percent, empty: true } : null;
  const both = t.match(/^(.*\d\)?)\(([-△▲]?[\d.,]+)%?\)$/); if (both) { t = both[1]; percent = numberOf(both[2])?.value ?? null; }
  const m = t.match(/^(\(|[-△▲]|\([-△▲])?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%)?(\))?$/); if (!m) return null;
  return { value: (m[1] ? -1 : 1) * +(m[2].replaceAll(',', '') + (m[3] || '')), percent, isPercent: !!m[4] };
}
function unitOf(...texts) {
  for (const t of texts) { const m = [...tight(t).matchAll(/(?:단위[:：]?|\()[^)]{0,14}?(조원|십억원|억원|백만원|천원|(?<![가-힣])원)(?![\/가-힣])/g)].at(-1); if (m) return { 조원: 1e12, 십억원: 1e9, 억원: 1e8, 백만원: 1e6, 천원: 1e3, 원: 1 }[m[1]]; }
  return null;
}
function readTable(table, before) {
  const g = gridOf(table), width = g[0]?.length || 0; if (g.length < 2 || width < 2) return null;
  const top = g.findIndex(row => row.slice(1).some(c => { const n = numberOf(c.text); return n && !n.empty; })); if (top < 1) return null;
  const head = i => [...new Set(g.slice(0, top).map(row => row[i]))].map(c => tight(c.text)).filter(x => !/^\(?단위/.test(x)).join('|'), heads = Array.from({ length: width }, (_, i) => head(i)), body = g.slice(top);
  const numeric = i => { const n = body.map(r => numberOf(r[i].text)).filter(Boolean); return n.length >= Math.max(1, body.filter(r => r[i].text).length * .6) && n.some(x => !x.empty); };
  const context = before + heads.join(' '), all = tight(context + body.map(r => r.slice(0, 3).map(c => c.text).join('')).join(''));
  // '매출'이라는 말이 없으면 제품별 금액·비율 표일 때만 읽는다. 은행·보험의 자금 조달·운용 표는 제외한다.
  if (/평균잔액|평잔|이자율|이율|조달|운용|보험료|예수금|수주잔고/.test(heads.join('') + (/매출|영업수익/.test(all) ? '' : all))) return null;
  if (!/매출|영업수익/.test(all) && !(heads.some(h => RATIO.test(h)) && /품목|제품|사업부문|서비스/.test(heads.join('')))) return null;
  // 가장 최근 기간의 금액 열을 고른다. 3개월과 누적이 함께 있으면 누적을 쓴다.
  let amounts = heads.map((h, i) => ({ h, i })).filter(({ h, i }) => i && numeric(i) && !body.some(r => numberOf(r[i].text)?.isPercent) && (/매출액|금액|영업수익|매출/.test(h) || !RATIO.test(h)) && !/수량|단가|가격|증감|증가율|전년/.test(h) && !(/비중|비율/.test(h) && !body.some(r => numberOf(r[i].text)?.percent != null) && !/\(비[율중]\)/.test(h)));
  if (amounts.some(a => /매출액|금액|영업수익/.test(a.h))) amounts = amounts.filter(a => /매출액|금액|영업수익/.test(a.h));
  const age = h => +(h.match(/20\d\d/)?.[0] || h.match(/제(\d+)기/)?.[1] || 0), newest = Math.max(...amounts.map(a => age(a.h)));
  amounts = amounts.filter(a => age(a.h) === newest); const column = (amounts.find(a => /누적|누계/.test(a.h)) || amounts[0])?.i; if (column == null) return null;
  const unit = unitOf(heads[column], g.slice(0, top).flat().map(c => c.text).join(' '), before); if (!unit) return null;
  const ratioAt = RATIO.test(heads[column + 1] || '') && numeric(column + 1) ? column + 1 : heads.findIndex((h, i) => i > column && /비중|비율|구성비/.test(h) && (!age(h) || age(h) === newest) && numeric(i) && newest === 0);
  const firstAmount = Math.min(...heads.map((h, i) => i && numeric(i) ? i : width)), labels = [...Array(Math.min(firstAmount, column)).keys()];
  if (!labels.length) return null;
  // 같은 금액 칸을 여러 품목이 함께 쓰면 한 줄로 합친다.
  let rows = [];
  for (const r of body) {
    const n = numberOf(r[column].text), names = labels.map(i => r[i].text), last = rows.at(-1);
    if (last && last.cell === r[column]) { names.forEach((x, i) => { if (x && !last.names[i].split(', ').includes(x)) last.names[i] += (last.names[i] ? ', ' : '') + x; }); continue; }
    if (n && names.some(Boolean)) rows.push({ cell: r[column], names, value: n.value, percent: n.percent ?? (ratioAt > 0 ? numberOf(r[ratioAt].text)?.value ?? null : null) });
  }
  // '매출액 / 영업이익 / 총자산'이 줄마다 있으면 매출액 줄만 쓴다.
  const kind = labels.find(i => rows.some(r => /^(매출액?|영업수익)$/.test(tight(r.names[i]))) && rows.some(r => /영업이익|영업손익|순이익|자산/.test(r.names[i])));
  if (kind != null) rows = rows.filter(r => /^(매출액?|영업수익)$/.test(tight(r.names[kind]))).map(r => ({ ...r, names: r.names.map((x, i) => i === kind ? '' : x) }));
  // 수출·내수로 나눈 줄은 더해서 하나로 만든다.
  const area = labels.find(i => rows.some(r => /^(수출|내수|국내|해외)$/.test(tight(r.names[i]))) && rows.every(r => isTotal(r.names[i]) || isTotal(r.names[0]) || /^(수출|내수|국내|해외|로컬|-|)$/.test(tight(r.names[i])) || r.names[i] === r.names[i - 1]));
  if (area > 0) {
    const sum = new Map();
    for (const r of rows) {
      if (!isTotal(r.names[0]) && isTotal(r.names[area]) && !r.names.slice(0, area).some(isTotal)) continue;
      const names = isTotal(r.names[0]) ? r.names : r.names.map((x, i) => i === area ? '' : x), key = names.join('\t'), old = sum.get(key);
      if (old && !isTotal(r.names[0])) { old.value += r.value; if (old.percent != null && r.percent != null) old.percent += r.percent; } else sum.set(isTotal(r.names[0]) ? key + sum.size : key, { ...r, names });
    }
    rows = [...sum.values()];
  }
  // 모든 줄의 첫 칸이 같으면(예: '철강제조업') 그 칸은 구분에 쓰지 않는다.
  while (labels.length > 1 && rows.length > 2 && rows.every(r => r.names[0] === rows[0].names[0])) { labels.shift(); rows.forEach(r => r.names.shift()); }
  // '영업수익 100%' 아래에 부문을 적은 표는 그 줄이 합계다.
  const isGrand = r => isTotal(r.names[0]) || rows.length > 1 && SALES.test(tight(r.names[0])) && (Math.abs((r.percent ?? 0) - 100) < .5 || rows.some(x => isTotal(x.names[0])));
  const grand = rows.filter(isGrand), rest = rows.filter(r => !isGrand(r));
  const close = (a, b) => Math.abs(a - b) <= Math.max(Math.abs(b) * .006, 3);
  // 세부 줄을 모두 더하거나 부문별 소계를 더해서, 표의 합계나 100%와 맞는 쪽만 믿는다.
  const depth = r => r.names.findIndex(isTotal), leaf = r => { const d = depth(r); return d < 0 || !rest.some(x => x !== r && depth(x) !== d && x.names.slice(0, d).join() === r.names.slice(0, d).join()); }; // 세부 줄이 없는 소계는 그 자체가 한 줄이다.
  const firstTotal = rows.findIndex(isGrand), ahead = firstTotal > 0 ? rows.slice(0, firstTotal) : [];
  const byGroup = list => { const out = [...new Set(list.map(r => r.names[0]))].map(n => { const own = list.filter(r => r.names[0] === n), sub = own.filter(r => r.names.some(isTotal)).at(-1); return sub ? { ...sub, names: [n] } : own.length === 1 ? own[0] : null; }); return out.every(Boolean) ? out : []; };
  for (let list of [rest.filter(leaf), ahead.filter(leaf), byGroup(rest), byGroup(ahead)]) {
    const add = l => l.reduce((n, r) => n + r.value, 0), sum = add(list), known = list.filter(r => r.percent != null), percents = known.reduce((n, r) => n + r.percent, 0); if (!list.length || !(sum > 0)) continue;
    const parted = grand.length > 2 ? add(grand.slice(0, -1).filter(t => t.value > 0)) : null; // 합계를 내수·수출로 나눠 적은 표
    const match = grand.find(t => close(sum, t.value)) || parted && close(sum, parted) && grand[0];
    // 다른 곳에 따로 적은 부문(예: 금융)이 빠져 비율 합이 100%가 안 되면, 줄마다 같은 전체 매출을 가리킬 때만 믿고 나머지를 한 줄로 보여준다.
    const whole = known.map(r => r.value / r.percent * 100), partial = !grand.length && list.length > 1 && known.length === list.length && percents >= 60 && percents < 98.5 && known.every(r => r.value > 0 && r.percent >= 1) && Math.max(...whole) / Math.min(...whole) < 1.02;
    if (!(grand.length ? match : partial || known.length === list.length && Math.abs(percents - 100) <= 1.5)) continue;
    // 비율이 내부거래를 뺀 최종 합계 기준이면, 그 차이를 '연결조정' 줄로 보탠다.
    const final = grand.at(-1); let base = partial ? sum / percents * 100 : sum;
    if (partial) list = [...list, { names: labels.map((_, i) => i ? '' : '그 밖의 부문(이 표에 없음)'), value: base - sum, percent: null }];
    if (final && final !== match && final.value > 0 && final.percent != null && Math.abs(final.percent - 100) < .5) { base = final.value; list = [...list, { names: labels.map((_, i) => i ? '' : '연결조정'), value: base - sum, percent: null }]; }
    if (known.some(r => Math.abs(r.value / base * 100 - r.percent) > 1.5)) continue;
    const gross = !partial && base === sum && final && final.value < sum * .994;
    const useful = labels.filter(i => !/매출유형|유형|용도|상표|브랜드|비고|회사|설명|특성|단위|승인|일자|날짜/.test(heads[i])), keep = useful.length ? useful : [0], first = keep[0];
    const parts = r => [...new Set(keep.map(i => r.names[i]).filter(x => x && !/^[-"〃]+$/.test(x) && !isTotal(x)))], many = n => new Set(list.filter(r => r.names[first] === n).map(r => parts(r).join())).size > 1;
    if (list.some(r => /^(총|순|내부)매출액?$|^내부거래전/.test(tight(r.names.find(Boolean)))) || list.length === 1 && SALES.test(tight(list[0].names.find(Boolean)))) continue;
    const items = [];
    for (const r of list.filter(r => r.value)) {
      const p = parts(r), name = p[0] || r.names.find(Boolean), more = p.slice(1).join(' · '), split = more && many(r.names[first]);
      const item = { name: label(split ? more : many(r.names[first]) ? name + ' (그 밖)' : name), note: label(split ? name : more), amount: r.value * unit, percent: r.value / base * 100 }, twin = items.find(x => x.name === item.name && x.note === item.note);
      if (twin) { twin.amount += item.amount; twin.percent += item.percent; } else items.push(item);
    }
    return { total: base * unit, gross: !!gross, period: heads[column].split('|')[0], items: items.sort((a, b) => b.amount - a.amount) };
  }
  return null;
}
// 보고서의 "주요 제품 및 서비스"를 먼저 보고, 없으면 "매출 및 수주상황"을 본다.
function sectionsOf(doc) {
  const titles = [...doc.matchAll(/<TITLE\b[^>]*>([\s\S]*?)<\/TITLE>/gi)].map(m => ({ at: m.index, name: clean(m[1]) }));
  return [/주요\s*제품/, /매출\s*및\s*수주|매출에\s*관한/].flatMap(re => titles.map((t, i) => re.test(t.name) ? doc.slice(t.at, titles[i + 1]?.at ?? doc.length) : '').filter(Boolean));
}
// 표를 모두 읽은 뒤 공식 매출액(연결·별도)과 맞는 표를 고른다. sales: { all: 연결, own: 별도 }
function parse(doc, sales = {}) {
  const found = [], same = (a, b) => b > 0 && Math.abs(a / b - 1) <= .03;
  for (const s of sectionsOf(doc)) {
    let before = '';
    for (const part of s.split(/(<TABLE\b[\s\S]*?<\/TABLE>)/i)) {
      const t = /^<TABLE/i.test(part) && readTable(part, before); if (t) found.push(t);
      before = (before + ' ' + clean(part)).slice(-300);
    }
  }
  const real = sales.all || sales.own;
  for (const t of found) {
    t.basis = !real ? 'unknown' : same(t.total, sales.all) ? 'all' : same(t.total, sales.own) || t.gross && t.total > sales.own && t.total < sales.own * 1.3 && !(t.total > sales.all) ? sales.all ? 'own' : 'all' : t.gross && t.total > real && t.total < real * 2.5 ? 'gross' : 'other';
    const plain = t.items.length < 2 || t.items.every(i => /^(제품|상품|용역|기타|수출|내수|국내|해외|서비스|재화)?(의)?\s*(매출|판매|제공)?(액)?$/.test(i.name));
    t.score = { all: 6, gross: 5, unknown: 4, own: 2, other: 0 }[t.basis] - (plain ? 1.5 : 0);
  }
  const best = found.filter(t => t.basis !== 'other').sort((a, b) => b.score - a.score)[0]; if (!best) return null; // 정렬은 순서를 지키므로 점수가 같으면 먼저 나온 표
  const { score, gross, ...out } = best; return { ...out, real: sales.all || null };
}

module.exports = async (req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*'); res.setHeader('Cache-Control', 'no-store');
  const code = String(req.query.code || '').toUpperCase();
  if (req.method !== 'GET' || !/^[0-9A-Z]{6}$/.test(code)) return res.status(400).json({ error: '종목코드는 6자리입니다. 예: 005930' });
  if (!process.env.DART_API_KEY) return res.status(503).json({ error: 'DART 인증키가 등록되지 않았습니다.' });
  try {
    const corp = await corpOf(code); if (!corp) return res.status(404).json({ error: '전자공시에 없는 종목입니다.' });
    const reports = await reportsOf(corp); if (!reports.length) return res.status(404).json({ error: '최근에 낸 정기보고서가 없습니다.' });
    // 가장 최근 보고서에서 읽지 못하면 최근 사업보고서를 한 번 더 본다.
    let used = reports[0], result = null;
    for (const report of new Set([reports[0], reports.find(r => /사업보고서/.test(r.name))].filter(Boolean))) {
      const [doc, sales] = await Promise.all([documentOf(report.id), salesOf(corp, report.name)]); result = parse(doc, sales); if (result) { used = report; break; }
    }
    res.setHeader('Cache-Control', 's-maxage=21600');
    return res.status(200).json({ code, report: used.name, url: `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${used.id}`, ...(result || { items: null }) });
  } catch (e) { return res.status(502).json({ error: /[가-힣]/.test(e.message) ? e.message : '전자공시 보고서를 읽지 못했습니다.' }); }
};
Object.assign(module.exports, { parse, sectionsOf });
