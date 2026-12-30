// 비슷한 종목 찾기: 이름 일부, 입력 중인 글자, 초성, 오타를 모두 살핀다.
const CHO = [...'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'], JUNG = 'ㅏ ㅐ ㅑ ㅒ ㅓ ㅔ ㅕ ㅖ ㅗ ㅗㅏ ㅗㅐ ㅗㅣ ㅛ ㅜ ㅜㅓ ㅜㅔ ㅜㅣ ㅠ ㅡ ㅡㅣ ㅣ'.split(' ');
const JONG = ['', ...'ㄱ ㄲ ㄱㅅ ㄴ ㄴㅈ ㄴㅎ ㄷ ㄹ ㄹㄱ ㄹㅁ ㄹㅂ ㄹㅅ ㄹㅌ ㄹㅍ ㄹㅎ ㅁ ㅂ ㅂㅅ ㅅ ㅆ ㅇ ㅈ ㅊ ㅋ ㅌ ㅍ ㅎ'.split(' ')];
const SPOKEN = [['네이버', 'NAVER'], ['포스코', 'POSCO'], ['에스케이', 'SK'], ['엘지', 'LG'], ['케이티', 'KT'], ['케이비', 'KB'], ['제이와이피', 'JYP'], ['에이치엘비', 'HLB'], ['씨제이', 'CJ'], ['지에스', 'GS'], ['엘에스', 'LS'], ['디비', 'DB']];
const plain = text => SPOKEN.reduce((s, [a, b]) => s.replaceAll(a, b), text.replace(/\s/g, '').toUpperCase());
const syllable = ch => { const n = ch.charCodeAt(0) - 0xAC00; return n >= 0 && n < 11172 ? [CHO[Math.floor(n / 588)], JUNG[Math.floor(n / 28) % 21] + JONG[n % 28]] : [ch, '']; };
function letters(text) { // 자모로 풀고, 글자가 시작하는 자리와 초성을 함께 돌려준다.
  let all = '', first = ''; const starts = new Set();
  for (const ch of text) { const [a, b] = syllable(ch); starts.add(all.length); all += a + b; first += a; }
  return { all, first, starts };
}
// 이름의 어느 구간이든 검색어와 가장 가까운 곳의 글자 차이
function distance(word, name) {
  let row = new Array(name.length + 1).fill(0);
  for (let i = 1; i <= word.length; i++) {
    const next = [i];
    for (let j = 1; j <= name.length; j++) next[j] = Math.min(row[j - 1] + (word[i - 1] !== name[j - 1]), row[j] + 1, next[j - 1] + 1);
    row = next;
  }
  return Math.min(...row);
}
const memo = new Map();
const parts = name => { let p = memo.get(name); if (!p) { const text = plain(name); memo.set(name, p = { text, ...letters(text) }); } return p; };

// 가까운 순서로 { ...종목, close } 목록을 돌려준다. close가 참이면 이름이 똑같이 들어 있지는 않은 "비슷한" 종목이다.
function similarStocks(stocks, word, limit, major = new Map()) {
  const text = plain(word); if (!text) return [];
  const w = letters(text), initials = /^[ㄱ-ㅎ]+$/.test(text), found = [];
  // 짧은 검색어는 한 글자만 달라도 다른 종목이 쏟아지므로 오타를 허용하지 않고, 두 글자면 이름 앞부분만 본다.
  const allow = text.length < 2 || initials || /^\d+$/.test(text) ? 0 : text.length === 2 ? +/^[가-힣]+$/.test(text) : Math.floor(w.all.length * .3);
  for (const s of stocks) {
    const n = parts(s.name); let score, close = false;
    if (n.text === text || s.code === text) score = 0;
    else if (n.text.startsWith(text)) score = 1;
    else if (s.code.startsWith(text)) score = 2;
    else if (n.text.includes(text)) score = 3;
    else if (initials && n.first.includes(text)) score = n.first === text ? 3.5 : n.first.startsWith(text) ? 4 : 5;
    else {
      let at = initials ? -1 : n.all.indexOf(w.all); while (at > 0 && !n.starts.has(at)) at = n.all.indexOf(w.all, at + 1);
      close = true;
      if (at >= 0) score = at ? 7 : 6;
      else { const d = allow ? distance(w.all, text.length === 2 ? n.all.slice(0, w.all.length + 1) : n.all) : 9; if (d > allow) continue; score = 10 + d; }
    }
    // 첫 글자가 같은 이름을 먼저, 그다음 대형주와 길이가 비슷한 이름을 먼저 보여준다.
    found.push({ s, close, key: [score, n.first[0] === w.first[0] ? 0 : 1, major.get(s.code) ?? 999, Math.abs(n.text.length - text.length)] });
  }
  found.sort((a, b) => a.key[0] - b.key[0] || a.key[1] - b.key[1] || a.key[2] - b.key[2] || a.key[3] - b.key[3] || a.s.name.localeCompare(b.s.name));
  return found.slice(0, limit).map(({ s, close }) => ({ ...s, close }));
}
