// Supabase 연결 정보. 두 값이 비어 있으면 로그인 없이 이 브라우저에만 저장한다.
// 여기에는 공개해도 되는 publishable(anon) 키만 넣는다.
// secret(service_role) 키, DB 비밀번호, 키움 키는 절대 넣지 않는다.
window.SUPABASE_CONFIG = {
  url: 'https://jzprjulezxawkdhqpvio.supabase.co',
  key: 'sb_publishable_aIuJr3cO39CaMXQqvuPpYw_GZvSdmSC'
};
// PC에 연결되지 않을 때 5분봉을 대신 받는 주소. 빈 문자열이면 쓰지 않는다. (응답 형식은 api/chart.js 참고)
window.CHART_FALLBACK_URL = location.hostname.endsWith('.vercel.app') ? '/api/chart' : 'https://stock-manager-roan-nine.vercel.app/api/chart';
