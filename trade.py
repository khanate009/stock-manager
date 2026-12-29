"""키움 주문 화면. 이 PC에서만 열리는 웹페이지로 국내 주식을 사고판다.

python trade.py                  모의투자 (기본)
python trade.py --real           실전. 실제 돈으로 주문한다
  --remote                       내 다른 기기에서도 접속 (Tailscale 필요)
  --setpin                       다른 기기용 접속 비밀번호 바꾸기
  --max-order 1000000            매수 1회 한도(원)
  --max-day 3000000              하루 매수 합계 한도(원)

모의투자 키는 .env.mock, 실전 키는 .env에 저장한다. 두 키는 서로 다르다.
"""
import argparse
import getpass
import hashlib
import json
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import kiwoom
from kiwoom import KiwoomError, Rejected, field, number

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
ACCOUNT, INFO, ORDER = "/api/dostk/acnt", "/api/dostk/stkinfo", "/api/dostk/ordr"
PREVIEW_SECONDS = 60
PIN_FILE = HERE / ".env.pin"
SESSION_SECONDS = 12 * 3600
UNKNOWN = ("주문 결과를 확인하지 못했습니다. 주문이 들어갔을 수 있으니 다시 누르지 말고, "
           "새로고침해서 미체결과 잔고를 보거나 영웅문에서 먼저 확인하세요.")


class Trader:
    def __init__(self, real, max_order, max_day, keys):
        self.real, self.max_order, self.max_day, self.keys = real, max_order, max_day, keys
        self.gap = 0.3 if real else 1.1  # 키움의 초당 호출 제한을 넘지 않게 띄운다.
        self.log = HERE / f"orders-{'real' if real else 'mock'}.jsonl"
        self.lock = threading.RLock()
        self.token, self.token_at, self.last = None, 0, 0
        self.previews = {}

    # ---- 키움 호출 ----
    def ready(self, fresh=False):
        if fresh or not self.token or time.time() - self.token_at > 6 * 3600:
            self.wait()
            self.token, self.token_at = kiwoom.get_token(self.keys), time.time()
        self.wait()
        return self.token

    def wait(self):
        time.sleep(max(0, self.last + self.gap - time.time()))
        self.last = time.time()

    def read(self, work):
        """조회만 토큰을 새로 받아 한 번 더 시도한다. 주문은 절대 자동으로 다시 보내지 않는다."""
        with self.lock:
            try:
                return work(self.ready())
            except Rejected:
                return work(self.ready(fresh=True))

    def quote(self, code):
        data, _ = self.read(lambda t: kiwoom.call(t, "ka10001", INFO, {"stk_cd": code}))
        return {"code": code, "name": field(data, "stk_nm"), "price": abs(number(data, "cur_prc")),
                "change": number(data, "pred_pre"), "rate": number(data, "flu_rt", float),
                "upper": abs(number(data, "upl_pric")), "lower": abs(number(data, "lst_pric"))}

    def balance(self):
        total, items = self.read(kiwoom.get_balance)
        return {
            "bought": number(total, "tot_pur_amt"), "value": number(total, "tot_evlt_amt"),
            "gain": number(total, "tot_evlt_pl"),
            "items": [{"code": str(field(i, "stk_cd"))[-6:], "name": field(i, "stk_nm"),
                       "qty": number(i, "rmnd_qty"), "sellable": number(i, "trde_able_qty"),
                       "avg": number(i, "pur_pric"), "price": abs(number(i, "cur_prc")),
                       "gain": number(i, "evltv_prft"), "rate": number(i, "prft_rt", float)} for i in items]}

    def cash(self):
        data, _ = self.read(lambda t: kiwoom.call(t, "kt00001", ACCOUNT, {"qry_tp": "3"}))
        return number(data, "ord_alow_amt")

    def open_orders(self):
        body = {"all_stk_tp": "0", "trde_tp": "0", "stk_cd": "", "stex_tp": "0"}
        _, items = self.read(lambda t: kiwoom.read_pages(t, "ka10075", ACCOUNT, body, "oso"))
        return [{"no": str(field(i, "ord_no")), "code": str(field(i, "stk_cd"))[-6:], "name": field(i, "stk_nm"),
                 "side": str(field(i, "io_tp_nm")).strip("+- "), "qty": number(i, "ord_qty"),
                 "left": number(i, "oso_qty"), "price": abs(number(i, "ord_pric"))}
                for i in items if number(i, "oso_qty") > 0]

    # ---- 주문: 미리보기로 만든 주문만, 한 번만 보낸다 ----
    def bought_today(self):
        """오늘 보낸 매수 합계. 거절이 확인된 주문만 뺀다."""
        orders, today = {}, datetime.now(KST).strftime("%Y-%m-%d")
        if self.log.exists():
            for line in self.log.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if row["at"].startswith(today):
                    orders.setdefault(row["id"], {}).update(row)
        return sum(o["amount"] for o in orders.values() if o["side"] == "buy" and o["status"] != "rejected")

    def write_log(self, order, status, **extra):
        row = {"at": datetime.now(KST).isoformat(timespec="seconds"), "status": status, **order, **extra}
        with self.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def preview(self, ask):
        side, kind, code = ask.get("side"), ask.get("kind"), str(ask.get("code", "")).upper()
        if side not in ("buy", "sell") or kind not in ("limit", "market"):
            raise KiwoomError("주문 종류가 올바르지 않습니다.")
        check_code(code)
        qty = whole(ask.get("qty"), "수량")
        q = self.quote(code)
        warnings = []
        if kind == "limit":
            price = whole(ask.get("price"), "가격")
            if not q["lower"] <= price <= q["upper"]:
                raise KiwoomError(f"가격은 하한가 {q['lower']:,}원과 상한가 {q['upper']:,}원 사이여야 합니다.")
            if abs(price - q["price"]) > q["price"] * 0.05:
                warnings.append(f"입력한 가격이 현재가 {q['price']:,}원과 5% 넘게 차이 납니다.")
            amount = qty * price
        else:
            price = 0
            # 시장가 매수는 가장 비싸게 체결되는 상한가를 기준으로 한도를 따진다.
            amount = qty * (q["upper"] if side == "buy" else q["price"])
            warnings.append("시장가는 표시된 현재가와 다른 가격에 체결될 수 있습니다.")
        if side == "buy":
            self.check_limits(amount)
        else:
            sellable = sum(i["sellable"] for i in self.balance()["items"] if i["code"] == code)
            if qty > sellable:
                raise KiwoomError(f"팔 수 있는 수량은 {sellable:,}주입니다.")
        return self.hold({"side": side, "kind": kind, "code": code, "name": q["name"],
                          "qty": qty, "price": price, "amount": amount}, warnings)

    def preview_cancel(self, no):
        found = next((o for o in self.open_orders() if o["no"] == str(no)), None)
        if not found:
            raise KiwoomError("미체결 주문을 찾지 못했습니다. 이미 체결되었거나 취소되었을 수 있습니다.")
        return self.hold({"side": "cancel", "kind": "cancel", "code": found["code"], "name": found["name"],
                          "qty": found["left"], "price": found["price"], "amount": 0, "original": found["no"]}, [])

    def check_limits(self, amount):
        if amount > self.max_order:
            raise KiwoomError(f"예상 금액 {amount:,}원이 1회 매수 한도 {self.max_order:,}원을 넘습니다.")
        used = self.bought_today()
        if used + amount > self.max_day:
            raise KiwoomError(f"오늘 매수 {used:,}원에 {amount:,}원을 더하면 하루 한도 {self.max_day:,}원을 넘습니다.")

    def hold(self, order, warnings):
        order["id"] = secrets.token_hex(8)
        with self.lock:
            self.previews = {order["id"]: (time.time(), order)}  # 마지막으로 확인한 주문만 유효하다.
        return {**order, "warnings": warnings}

    def confirm(self, order_id):
        with self.lock:
            made, order = self.previews.pop(order_id, (0, None))
            if not order or time.time() - made > PREVIEW_SECONDS:
                raise KiwoomError("확인 시간이 지났거나 이미 처리한 주문입니다. 주문을 다시 확인하세요.")
            body = {"dmst_stex_tp": "KRX", "stk_cd": order["code"]}
            if order["side"] == "cancel":
                api, extra = "kt10003", {"orig_ord_no": order["original"], "cncl_qty": "0"}  # 0: 남은 수량 전부
            else:
                if order["side"] == "buy":
                    self.check_limits(order["amount"])
                api = "kt10000" if order["side"] == "buy" else "kt10001"
                extra = {"ord_qty": str(order["qty"]), "cond_uv": "",
                         "ord_uv": str(order["price"]) if order["kind"] == "limit" else "",
                         "trde_tp": "0" if order["kind"] == "limit" else "3"}
            token = self.ready()
            self.write_log(order, "sent")  # 보내기 전에 남겨야 중간에 꺼져도 기록과 한도가 남는다.
            try:
                data, _ = kiwoom.call(token, api, ORDER, {**body, **extra})
            except Rejected as error:
                self.token = None  # 토큰 문제였을 수 있으니 다음에는 새로 받는다.
                self.write_log(order, "rejected", message=str(error))
                raise
            except Exception as error:
                self.write_log(order, "unknown", message=str(error))
                raise KiwoomError(UNKNOWN) from None
            no = str(data.get("ord_no") or "")
            self.write_log(order, "accepted", no=no)
            return {"no": no}


def check_code(code):
    if len(code) != 6 or not code.isascii() or not code.isalnum():
        raise KiwoomError("종목코드는 6자리입니다. 예: 005930")


def whole(value, label):
    if type(value) is not int or not 0 < value <= 10**9:
        raise KiwoomError(f"{label}은 1 이상의 정수로 입력하세요.")
    return value


def tailscale():
    found = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    if not Path(found).exists():
        raise KiwoomError("Tailscale이 설치되어 있지 않습니다. https://tailscale.com/download 에서 설치하고 로그인하세요.")
    return found


def open_remote(port):
    """같은 Tailscale 계정의 기기에만 이 화면을 연결하고, 접속 주소를 돌려준다."""
    exe = tailscale()
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, timeout=20).stdout
        me = json.loads(out)
        name = me["Self"]["DNSName"].rstrip(".").lower()
        if me.get("BackendState") != "Running" or not name:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        raise KiwoomError("Tailscale에 로그인되어 있지 않습니다. Tailscale을 열어 로그인한 뒤 다시 실행하세요.") from None
    print("다른 기기 연결을 준비합니다. 링크가 나오면 브라우저에서 열어 허용(Enable)하세요.")
    if subprocess.run([exe, "serve", "--bg", str(port)]).returncode != 0:
        raise KiwoomError("Tailscale 연결을 켜지 못했습니다. 위에 링크가 있으면 열어서 허용한 뒤, "
                          "start-remote.bat을 관리자 권한으로 다시 실행하세요. 계속 안 되면 화면을 Claude에게 보여주세요.")
    return name


def pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 600_000).hex()


def set_pin():
    print("다른 기기에서 접속할 때 쓸 비밀번호를 정합니다. 입력해도 화면에는 보이지 않습니다.")
    pin = getpass.getpass("비밀번호 (8자 이상): ")
    if len(pin) < 8:
        raise KiwoomError("비밀번호가 8자보다 짧습니다. 저장하지 않았습니다.")
    if getpass.getpass("한 번 더: ") != pin:
        raise KiwoomError("두 비밀번호가 다릅니다. 저장하지 않았습니다.")
    salt = secrets.token_hex(16)
    PIN_FILE.write_text(f"{salt}:{pin_hash(pin, salt)}", encoding="utf-8")


class Gate:
    """다른 기기의 로그인. 5번 틀리면 10분 동안 잠근다."""

    def __init__(self):
        self.salt, self.hash = PIN_FILE.read_text(encoding="utf-8").strip().split(":")
        self.lock, self.fails, self.locked_until, self.sessions = threading.Lock(), 0, 0, {}

    def login(self, pin):
        with self.lock:
            if time.time() < self.locked_until:
                raise KiwoomError("여러 번 틀려서 잠겼습니다. 10분 뒤 다시 시도하세요.")
            if not secrets.compare_digest(pin_hash(pin, self.salt), self.hash):
                self.fails += 1
                if self.fails >= 5:
                    self.fails, self.locked_until = 0, time.time() + 600
                raise KiwoomError("비밀번호가 맞지 않습니다.")
            self.fails = 0
            session = secrets.token_urlsafe(32)
            self.sessions[session] = time.time() + SESSION_SECONDS
            return session

    def allows(self, cookies):
        for part in (cookies or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "trade" and self.sessions.get(value, 0) > time.time():
                return True
        return False


LOGIN_PAGE = """<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>키움 주문 로그인</title>
<style>:root{color-scheme:light dark}body{font:17px/1.5 system-ui,sans-serif;max-width:340px;margin:18vh auto;padding:0 20px}
input,button{font:inherit;width:100%;padding:12px;margin-top:12px;box-sizing:border-box}p{min-height:26px}</style></head>
<body><h1 style="font-size:22px">키움 주문</h1><form><label>접속 비밀번호
<input type="password" autocomplete="current-password" required autofocus></label><button>로그인</button><p role="alert"></p></form>
<script>document.querySelector('form').onsubmit=async e=>{e.preventDefault();const p=document.querySelector('p'),b=document.querySelector('button');
b.disabled=true;p.textContent='확인 중…';try{const r=await fetch('/login',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({pin:document.querySelector('input').value})});if(r.ok){location.reload();return}p.textContent=(await r.json()).error}
catch{p.textContent='PC에 연결하지 못했습니다.'}b.disabled=false}</script></body></html>"""


def make_handler(trader, port, remote=None, gate=None):
    page_key = secrets.token_urlsafe(24)
    page = (HERE / "trade.html").read_text(encoding="utf-8").replace("__PAGE_KEY__", page_key)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def info(_):
        return {"real": trader.real, "maxOrder": trader.max_order, "maxDay": trader.max_day,
                "today": trader.bought_today()}

    def quote(ask):
        code = str(ask.get("code", "")).upper()
        check_code(code)
        return trader.quote(code)

    routes = {
        "/api/info": info, "/api/quote": quote,
        "/api/balance": lambda _: trader.balance(), "/api/cash": lambda _: {"cash": trader.cash()},
        "/api/orders": lambda _: {"items": trader.open_orders()},
        "/api/preview": trader.preview, "/api/preview-cancel": lambda a: trader.preview_cancel(a.get("no")),
        "/api/confirm": lambda a: trader.confirm(str(a.get("id"))),
    }

    class Handler(BaseHTTPRequestHandler):
        def send(self, status, body, kind, cookie=None):
            self.send_response(status)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            for name, value in {
                "Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body)),
                "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            }.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def reply(self, status, data):
            self.send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")

        def access(self):
            """ok: 사용 가능, login: 비밀번호 필요, no: 거부"""
            host = (self.headers.get("Host") or "").lower()
            if host in hosts:
                return "ok"
            # Funnel은 인터넷 전체에 공개하는 기능이라, 실수로 켜져 있어도 받지 않는다.
            if not remote or host != remote or self.headers.get("Tailscale-Funnel-Request"):
                return "no"
            return "ok" if gate.allows(self.headers.get("Cookie")) else "login"

        def do_GET(self):
            access = self.access()
            if access == "no":
                return self.reply(403, {"error": "허용되지 않은 접속입니다."})
            if access == "login":
                return self.send(200, LOGIN_PAGE.encode(), "text/html")
            if self.path != "/":
                return self.reply(404, {"error": "없는 주소입니다."})
            self.send(200, page.encode(), "text/html")

        def read_json(self):
            size = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(size)) if 0 < size <= 10000 else {}
            if not isinstance(data, dict):
                raise ValueError
            return data

        def do_POST(self):
            access = self.access()
            if access == "no":
                return self.reply(403, {"error": "허용되지 않은 접속입니다."})
            try:
                ask = self.read_json()
            except ValueError:
                return self.reply(400, {"error": "잘못된 요청입니다."})
            if access == "login":
                if self.path != "/login":
                    return self.reply(403, {"error": "로그인이 끝났습니다. 페이지를 새로고침하세요."})
                try:
                    session = gate.login(str(ask.get("pin", "")))
                except KiwoomError as error:
                    return self.reply(400, {"error": str(error)})
                return self.send(200, b"{}", "application/json",
                                 f"trade={session}; Path=/; Max-Age={SESSION_SECONDS}; HttpOnly; Secure; SameSite=Strict")
            # 다른 웹사이트가 몰래 주문을 보내지 못하게 페이지 열쇠도 확인한다.
            key = self.headers.get("X-Page-Key", "")
            if not secrets.compare_digest(key.encode(), page_key.encode()):
                return self.reply(403, {"error": "페이지가 오래되었습니다. 새로고침하세요."})
            route = routes.get(self.path)
            if not route:
                return self.reply(404, {"error": "없는 주소입니다."})
            try:
                self.reply(200, route(ask))
            except KiwoomError as error:
                self.reply(400, {"error": str(error)})
            except Exception as error:
                print("오류:", type(error).__name__, error)
                self.reply(500, {"error": "프로그램 오류가 났습니다. 검은 창의 내용을 Claude에게 알려주세요."})

        def log_message(self, *args):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--max-order", type=int, default=1_000_000)
    parser.add_argument("--max-day", type=int, default=3_000_000)
    parser.add_argument("--setkey", action="store_true", help="키 다시 입력")
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--setpin", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not args.real:
        kiwoom.BASE = "https://mockapi.kiwoom.com"
        kiwoom.ENV = HERE / ".env.mock"
    try:
        print("== 실전투자 (실제 돈) ==" if args.real else "== 모의투자 (가상 돈) ==")
        if args.real and input("실제 돈으로 주문합니다. 계속하려면 '실전'이라고 입력하세요: ").strip() != "실전":
            print("시작하지 않았습니다.")
            return 1
        keys = kiwoom.load_keys()
        if args.setkey or not all(keys):
            if not args.real:
                print("키움 '모의투자'용으로 따로 발급받은 키를 넣으세요. 실전 키로는 접속되지 않습니다.")
            keys = kiwoom.ask_keys()
        trader = Trader(args.real, args.max_order, args.max_day, keys)
        trader.ready()
        remote = gate = None
        if args.remote:
            if args.setpin or not PIN_FILE.exists():
                set_pin()
            gate = Gate()
            remote = open_remote(args.port)
        # 윈도우에서는 이 값이 켜져 있으면 같은 포트로 두 번 실행된다.
        ThreadingHTTPServer.allow_reuse_address = sys.platform != "win32"
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(trader, args.port, remote, gate))
    except KiwoomError as error:
        print(error)
        return 1
    except OSError:
        print("이미 실행 중인 것 같습니다. 다른 검은 창을 닫고 다시 실행하세요.")
        return 1
    except (KeyboardInterrupt, EOFError):
        return 1
    url = f"http://127.0.0.1:{args.port}/"
    print(f"연결 성공. 브라우저에서 {url} 이 열립니다.\n이 창을 닫으면 주문 화면도 꺼집니다.")
    if remote:
        print(f"\n다른 기기에서는 Tailscale을 켜고 이 주소를 여세요: https://{remote}/\n")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("종료했습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
