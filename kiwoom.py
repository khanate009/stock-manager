"""키움증권 REST API 조회 도구 (실전 서버, 조회 전용. 주문 기능 없음)

python kiwoom.py              연결 확인
python kiwoom.py price 005930 시세 조회
python kiwoom.py balance      잔고 조회
python kiwoom.py setkey       키 다시 입력

키는 이 파일과 같은 폴더의 .env에만 저장한다. .env는 공유하거나 올리지 않는다.
"""
import getpass
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://api.kiwoom.com"
ENV = Path(__file__).resolve().parent / ".env"
NAMES = ("KIWOOM_APP_KEY", "KIWOOM_SECRET_KEY")
MAX_PAGES = 50


class KiwoomError(Exception):
    pass


class Rejected(KiwoomError):
    """키움이 요청을 받아서 거절했다고 분명히 답한 경우"""


def load_keys():
    values = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep:
                values[name.strip()] = value.strip().strip("'\"")
    return [values.get(name, "") for name in NAMES]


def ask_keys():
    print("키를 입력합니다. 붙여넣어도 화면에는 보이지 않는 것이 정상입니다.")
    keys = []
    for label in ("앱키(App Key)", "시크릿키(Secret Key)"):
        value = getpass.getpass(f"{label} 붙여넣고 Enter: ").strip()
        if not value or not value.isascii() or not value.isprintable() or " " in value:
            raise KiwoomError(f"{label}가 비어 있거나 잘못 붙여넣어졌습니다. 저장하지 않았습니다.")
        print(f"  {len(value)}글자 입력됨")
        keys.append(value)
    if keys[0] == keys[1]:
        raise KiwoomError("두 키가 같습니다. 같은 키를 두 번 붙여넣은 것 같습니다. 저장하지 않았습니다.")
    ENV.write_text("".join(f"{n}={v}\n" for n, v in zip(NAMES, keys)), encoding="utf-8")
    print("이 PC의 .env에 저장했습니다.\n")
    return keys


def post(path, body, headers=None):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json;charset=UTF-8", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            status, raw, head = response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        status, raw, head = error.code, error.read(), error.headers
    except OSError as error:
        reason = getattr(error, "reason", error)
        raise KiwoomError(f"키움 서버에 접속하지 못했습니다: {reason}") from None
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise KiwoomError(f"키움 서버가 알 수 없는 응답을 보냈습니다. (HTTP {status})")
    if status != 200 or str(data.get("return_code")) != "0":
        message = data.get("return_msg") or data.get("message") or "메시지 없음"
        refused = status < 500 and str(data.get("return_code", "0")) != "0"
        raise (Rejected if refused else KiwoomError)(
            f"키움 오류: {message} (HTTP {status}, 코드 {data.get('return_code')})")
    return data, head


def get_token(keys):
    data, _ = post("/oauth2/token", {
        "grant_type": "client_credentials", "appkey": keys[0], "secretkey": keys[1],
    })
    return field(data, "token")


def call(token, api_id, path, body, next_key=""):
    headers = {"authorization": f"Bearer {token}", "api-id": api_id}
    if next_key:
        headers.update({"cont-yn": "Y", "next-key": next_key})
    return post(path, body, headers)


def field(data, name):
    if data.get(name) in (None, ""):
        raise KiwoomError(f"응답에 '{name}' 항목이 없습니다. 이 메시지를 Claude에게 알려주세요.")
    return data[name]


def number(data, name, kind=int):
    text = str(field(data, name)).replace(",", "").strip()
    try:
        return kind(text)
    except ValueError:
        raise KiwoomError(f"응답의 '{name}' 항목이 숫자가 아닙니다.") from None


def show_price(token, code):
    data, _ = call(token, "ka10001", "/api/dostk/stkinfo", {"stk_cd": code})
    # 현재가 앞의 +/-는 전일 대비 방향 표시라서 떼어낸다.
    print(f"{field(data, 'stk_nm')} ({code})")
    print(f"  현재가 {abs(number(data, 'cur_prc')):,}원"
          f"  전일 대비 {number(data, 'pred_pre'):+,}원 ({number(data, 'flu_rt', float):+.2f}%)")


def read_pages(token, api_id, path, body, list_name):
    """여러 페이지로 나뉜 목록을 끝까지 읽어 (첫 응답, 전체 목록)을 돌려준다."""
    items, first, next_key = [], None, ""
    for _ in range(MAX_PAGES):
        data, head = call(token, api_id, path, body, next_key)
        first = first or data
        page = data.get(list_name)
        if not isinstance(page, list):
            raise KiwoomError(f"응답에 '{list_name}' 목록이 없습니다. 이 메시지를 Claude에게 알려주세요.")
        items += page
        if head.get("cont-yn") != "Y":
            return first, items
        next_key = head.get("next-key") or ""
        if not next_key:
            raise KiwoomError("다음 페이지 정보가 없어 목록을 끝까지 읽지 못했습니다.")
        time.sleep(1)
    raise KiwoomError("목록이 너무 길어 끝까지 읽지 못했습니다.")


def get_balance(token):
    # qry_tp 1: 같은 종목을 합산해서 조회
    return read_pages(token, "kt00018", "/api/dostk/acnt",
                      {"qry_tp": "1", "dmst_stex_tp": "KRX"}, "acnt_evlt_remn_indv_tot")


def show_balance(token):
    total, items = get_balance(token)
    print(f"총 매입 {number(total, 'tot_pur_amt'):,}원"
          f"  총 평가 {number(total, 'tot_evlt_amt'):,}원"
          f"  손익 {number(total, 'tot_evlt_pl'):+,}원")
    if not items:
        print("보유 종목이 없습니다.")
    for item in items:
        print(f"- {field(item, 'stk_nm')} ({str(field(item, 'stk_cd')).removeprefix('A')})"
              f"  {number(item, 'rmnd_qty'):,}주"
              f"  평균 {number(item, 'pur_pric'):,}원"
              f"  현재 {abs(number(item, 'cur_prc')):,}원"
              f"  손익 {number(item, 'evltv_prft'):+,}원")


def main(args):
    command = args[0] if args else "check"
    valid = (command in ("check", "balance", "setkey") and len(args) <= 1) or (
        command == "price" and len(args) == 2 and len(args[1]) == 6
        and args[1].isascii() and args[1].isalnum())
    if not valid:
        print(__doc__)
        return 2
    try:
        keys = load_keys()
        if command == "setkey" or not all(keys):
            keys = ask_keys()
        token = get_token(keys)
        print("연결 성공: 키움 실전 서버에서 토큰을 받았습니다.")
        if command == "price":
            show_price(token, args[1])
        elif command == "balance":
            show_balance(token)
    except KiwoomError as error:
        print(error)
        return 1
    except KeyboardInterrupt:
        print("\n취소했습니다.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
