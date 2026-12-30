// 주문 화면과 종목 검색 화면이 함께 쓰는 코드. KEY는 각 페이지에서 먼저 정한다.
const $ = id => document.getElementById(id);
const won = n => n.toLocaleString('ko-KR') + '원', sign = n => (n > 0 ? '+' : '') + n.toLocaleString('ko-KR');
const say = t => { $('msg').textContent = t; };
// PC 프로그램이 연 화면이면 직접 연결하고, 웹사이트에서 연 화면이면 Supabase를 거친다.
const CLOUD = KEY.startsWith('__');
let sb;
const api = (action, body = {}) => CLOUD ? cloudApi(action, body) : localApi(action, body);
async function localApi(action, body) {
  let r;
  try { r = await fetch('/api/' + action, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Page-Key': KEY }, body: JSON.stringify(body) }); }
  catch { throw new Error('프로그램에 연결하지 못했습니다. 검은 창이 켜져 있는지 확인하세요. 주문 직후였다면 영웅문에서 주문 여부를 먼저 확인하세요.'); }
  const d = await r.json(); if (!r.ok) throw new Error(d.error); return d;
}
const pause = ms => new Promise(done => setTimeout(done, ms));
async function cloudApi(action, body) {
  const box = () => sb.from('trade_requests'), sending = action === 'confirm';
  const id = crypto.randomUUID();
  const made = await box().insert({ id, action, body });
  // 응답만 끊겼을 수도 있으니, 주문이면 아래에서 요청이 남아 있는지 확인한다.
  if (made.error && !sending) throw new Error('인터넷 연결이나 로그인을 확인하고 새로고침하세요.');
  const picked = Date.now() + (['chart', 'daily', 'find', 'stocks', 'gaps'].includes(action) ? 8000 : 15000), end = Date.now() + 90000;
  while (Date.now() < end) {
    await pause(700);
    const { data, error } = await box().select('status,result').eq('id', id).maybeSingle();
    if (error) continue;
    if (data?.status === 'done' || data?.status === 'error') {
      await box().delete().eq('id', id);
      if (data.status === 'error') throw new Error(data.result.error);
      return data.result;
    }
    if (!data && made.error) throw new Error('요청을 보내지 못했습니다. 주문은 들어가지 않았습니다.');
    if (Date.now() > picked && data?.status === 'pending') {
      // PC가 아직 가져가지 않은 요청을 지우면 나중에 실행되지 않는다.
      const gone = await box().delete().eq('id', id).eq('status', 'pending').select('id');
      if (gone.data?.length) throw Object.assign(new Error('PC의 주문 프로그램이 응답하지 않습니다. PC에서 start-remote.bat을 실행하고 "실전"을 입력했는지 확인하세요.' + (sending ? ' 이 주문은 보내지 않았습니다.' : '')), { offline: true });
    }
  }
  throw new Error(sending ? '주문 결과를 확인하지 못했습니다. 주문이 들어갔을 수 있으니 다시 누르지 말고 영웅문에서 먼저 확인하세요.' : 'PC의 응답이 너무 늦습니다. 잠시 뒤 새로고침하세요.');
}
const script = src => new Promise((done, fail) => { const s = document.createElement('script'); s.src = src; s.onload = done; s.onerror = fail; document.head.append(s); });
const mode = text => { if ($('mode')) $('mode').textContent = text; };
let connecting;
// 여러 곳에서 불러도 연결은 한 번만 만든다. 실패하면 다음에 다시 시도한다.
const connect = () => connecting ||= openCloud().catch(e => { connecting = null; throw e; });
async function openCloud() {
  if (!CLOUD) return;
  $('home').hidden = false;
  try { await script('config.js'); await script('vendor/supabase-2.121.0.js'); }
  catch { throw new Error('페이지를 다 불러오지 못했습니다. 새로고침하세요.'); }
  const cfg = window.SUPABASE_CONFIG || {};
  if (!cfg.url || !cfg.key) { mode('연결 안 됨'); throw new Error('아직 Supabase가 연결되지 않았습니다.'); }
  const client = window.supabase.createClient(cfg.url, cfg.key);
  const { data } = await client.auth.getSession();
  if (!data.session) { mode('로그인 필요'); throw new Error('"내 주식 관리"에서 먼저 로그인하세요.'); }
  sb = client;
}
function table(box, heads, rows, empty) {
  box.replaceChildren();
  if (!rows.length) { box.textContent = empty; return; }
  const t = document.createElement('table'), h = t.createTHead().insertRow(), b = t.createTBody();
  for (const x of heads) { const c = document.createElement('th'); c.textContent = x; h.append(c); }
  for (const row of rows) { const tr = b.insertRow(); for (const x of row) { const c = tr.insertCell(); if (x instanceof Node) c.append(x); else if (Array.isArray(x)) { c.textContent = x[0]; c.className = x[1] > 0 ? 'up' : x[1] < 0 ? 'down' : ''; } else c.textContent = x; } }
  box.append(t);
}
function button(text, act) { const b = document.createElement('button'); b.textContent = text; b.onclick = () => run(b, act); return b; }
async function run(b, act) { b.disabled = true; try { await act(); } catch (e) { say(e.message); } finally { b.disabled = false; } }
function named(o) { const s = document.createElement('span'), m = document.createElement('small'); s.textContent = o.name; m.textContent = o.code; s.append(m); return s; }

