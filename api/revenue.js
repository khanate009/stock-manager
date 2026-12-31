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
async function documentOf(id) {
  const files = unzip(await dart('document.xml', { rcept_no: id }, 25000));
  return (files.find(f => f.name === id + '.xml') || files[0]).read();
}

module.exports = async (req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*'); res.setHeader('Cache-Control', 'no-store');
  const code = String(req.query.code || '').toUpperCase();
  if (req.method !== 'GET' || !/^[0-9A-Z]{6}$/.test(code)) return res.status(400).json({ error: '종목코드는 6자리입니다. 예: 005930' });
  if (!process.env.DART_API_KEY) return res.status(503).json({ error: 'DART 인증키가 등록되지 않았습니다.' });
  try {
    const t0 = Date.now(), corp = await corpOf(code), t1 = Date.now(); if (!corp) return res.status(404).json({ error: '전자공시에 없는 종목입니다.' });
    const reports = await reportsOf(corp), t2 = Date.now(), pick = reports[+req.query.n || 0]; if (!pick) return res.status(404).json({ error: '최근 정기보고서가 없습니다.', reports });
    const doc = await documentOf(pick.id), titles = [...doc.matchAll(/<TITLE[^>]*>([\s\S]*?)<\/TITLE>/g)].map(m => [m.index, m[1].replace(/<[^>]+>/g, '').trim()]);
    const i = titles.findIndex(t => /주요\s*제품|영업의\s*현황|영업\s*현황/.test(t[1])), from = i < 0 ? doc.search(/사업의\s*내용<\/TITLE>/) : titles[i][0];
    res.setHeader('Cache-Control', 's-maxage=3600');
    return res.status(200).json({ ms: [t1 - t0, t2 - t1, Date.now() - t2], corps: corps.size, reports, size: doc.length, titles: titles.slice(0, 25).map(t => t[1]), section: doc.slice(from, i < 0 ? from + 60000 : Math.min(titles[i + 1]?.[0] ?? doc.length, from + 150000)) });
  } catch (e) { return res.status(502).json({ error: /[가-힣]/.test(e.message) ? e.message : '전자공시 보고서를 읽지 못했습니다.', detail: String(e.stack).replaceAll(process.env.DART_API_KEY.trim(), '***').slice(0, 400) }); }
};
