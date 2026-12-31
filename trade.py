"""키움 주문 화면. 이 PC에서만 열리는 웹페이지로 국내 주식을 사고판다.

python trade.py                  모의투자 (기본)
python trade.py --real           실전. 실제 돈으로 주문한다
  --cloud                        Vercel 웹사이트에서도 주문 (Supabase 사용)
  --accounts                     계좌 추가·이름 바꾸기·삭제
  --setpin                       웹사이트용 주문 비밀번호 바꾸기
  --max-order 1000000            매수 1회 한도(원)
  --max-day 3000000              하루 매수 합계 한도(원)

모의투자 키는 .env.mock, 실전 키는 .env.accounts에 저장한다. 두 키는 서로 다르다.
"""
import argparse
import json
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import accounts
import cloud
import kiwoom
import search
from kiwoom import Busy, KiwoomError, Rejected, field, number

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
ACCOUNT, INFO, ORDER = "/api/dostk/acnt", "/api/dostk/stkinfo", "/api/dostk/ordr"
PREVIEW_SECONDS = 60
UNKNOWN = ("주문 결과를 확인하지 못했습니다. 주문이 들어갔을 수 있으니 다시 누르지 말고, "
           "새로고침해서 미체결과 잔고를 보거나 영웅문에서 먼저 확인하세요.")


ORDER_LOCK = threading.RLock()  # 두 계좌로 동시에 주문해도 하루 한도를 함께 지킨다.


class Trader:
    def __init__(self, real, max_order, max_day, keys, id="", name="", tail=""):
        self.id, self.name, self.tail = id, name, tail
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

    def read(self, work, wait=True):
        """조회만 한 번 더 시도한다. 주문은 절대 자동으로 다시 보내지 않는다."""
        with self.lock:
            try:
                return work(self.ready())
            except Busy:
                if not wait:
                    raise
                time.sleep(1.2)
                return work(self.ready())
            except Rejected:
                if time.time() - self.token_at < 60:
                    raise  # 방금 받은 토큰이면 토큰 문제가 아니다.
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
        """오늘 모든 계좌에서 보낸 매수 합계. 거절이 확인된 주문만 뺀다."""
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
        if self.id:
            order.update(account=self.id, accountName=self.name, accountTail=self.tail)
        with self.lock:
            self.previews = {order["id"]: (time.time(), order)}  # 마지막으로 확인한 주문만 유효하다.
        return {**order, "warnings": warnings}

    def order(self, order_id):
        return self.previews.get(order_id, (0, None))[1]

    def confirm(self, order_id):
        with ORDER_LOCK, self.lock:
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


def make_routes(source):
    book = source if isinstance(source, accounts.Accounts) else accounts.Accounts([source])
    trader = book.first  # 시세와 차트는 어느 계좌로 물어도 같다.
    finder = search.Search(trader)

    def info(_):
        return {"real": trader.real, "maxOrder": trader.max_order, "maxDay": trader.max_day,
                "today": trader.bought_today(), **book.info()}

    def quote(ask):
        code = str(ask.get("code", "")).upper()
        check_code(code)
        return trader.quote(code)

    return {
        "info": info, "quote": quote,
        "balance": lambda ask: book.pick(ask).balance(), "cash": lambda ask: {"cash": book.pick(ask).cash()},
        "orders": lambda ask: {"items": book.pick(ask).open_orders()},
        "preview": book.preview, "preview-cancel": book.preview_cancel,
        "confirm": lambda ask: book.confirm(str(ask.get("id"))),
        "find": finder.find, "gaps": finder.gaps, "chart": finder.chart, "daily": finder.daily, "stocks": finder.all_stocks,
    }


def make_handler(routes, port):
    page_key = secrets.token_urlsafe(24)
    pages = {}
    for path, name, kind in (("/", "trade.html", "text/html"), ("/trade.html", "trade.html", "text/html"),
                             ("/search.html", "search.html", "text/html"), ("/trade.css", "trade.css", "text/css"),
                             ("/trade-api.js", "trade-api.js", "text/javascript"),
                             ("/day-chart.js", "day-chart.js", "text/javascript"),
                             ("/chart-source.js", "chart-source.js", "text/javascript"),
                             ("/similar.js", "similar.js", "text/javascript"), ("/metrics.js", "metrics.js", "text/javascript"), ("/metrics.html", "metrics.html", "text/html"),
                             ("/daily-chart.js", "daily-chart.js", "text/javascript"),
                             ("/config.js", "config.js", "text/javascript")):
        text = (HERE / name).read_text(encoding="utf-8").replace("__PAGE_KEY__", page_key)
        pages[path] = (text.encode(), kind)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def send(self, status, body, kind):
            self.send_response(status)
            for name, value in {
                "Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body)),
                "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            }.items():
                self.send_header(name, value)
            try:
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                pass  # 응답을 기다리던 페이지가 닫혔다.

        def reply(self, status, data):
            self.send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")

        def do_GET(self):
            if self.headers.get("Host") not in hosts:
                return self.reply(403, {"error": "허용되지 않은 접속입니다."})
            found = pages.get(urllib.parse.urlsplit(self.path).path)
            if not found:
                return self.reply(404, {"error": "없는 주소입니다."})
            self.send(200, *found)

        def do_POST(self):
            # 다른 웹사이트가 몰래 주문을 보내지 못하게 주소와 페이지 열쇠를 함께 확인한다.
            key = self.headers.get("X-Page-Key", "")
            if self.headers.get("Host") not in hosts or not secrets.compare_digest(key.encode(), page_key.encode()):
                return self.reply(403, {"error": "페이지가 오래되었습니다. 새로고침하세요."})
            route = routes.get(self.path.removeprefix("/api/"))
            if not route:
                return self.reply(404, {"error": "없는 주소입니다."})
            try:
                size = int(self.headers.get("Content-Length") or 0)
                ask = json.loads(self.rfile.read(size)) if 0 < size <= 10000 else {}
                if not isinstance(ask, dict):
                    raise ValueError
            except ValueError:
                return self.reply(400, {"error": "잘못된 요청입니다."})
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


def keep_running():
    """윈도우 검은 창은 안쪽을 클릭하면 프로그램이 멈춘다. 그 기능(빠른 편집)을 끈다."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle, mode = kernel.GetStdHandle(wintypes.DWORD(-10)), wintypes.DWORD()
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel.SetConsoleMode(handle, (mode.value & ~0x40) | 0x80)
    except (OSError, AttributeError):
        pass  # 끄지 못해도 프로그램은 쓸 수 있다.


def open_accounts(args):
    """등록한 실전 계좌를 모두 연결한다. 연결하지 못한 계좌는 빼고 알린다."""
    items = accounts.load()
    if args.setkey or not items:
        accounts.add(items)
        items = accounts.load()
    traders, failed, message = [], [], ""
    for item in items:
        trader = Trader(True, args.max_order, args.max_day, [item["app"], item["secret"]], item["id"], item["name"])
        try:
            trader.tail = accounts.account_tail(trader.keys, trader.ready())
        except KiwoomError as error:
            failed.append(item["name"])
            message = f"'{item['name']}' 계좌를 연결하지 못했습니다. {error}"
            print(message)
            continue
        traders.append(trader)
        print(f"계좌 연결: {trader.name}" + (f" (끝자리 {trader.tail})" if trader.tail else " (계좌번호 확인 안 됨)"))
    if not traders:
        raise KiwoomError("연결된 계좌가 없습니다.")
    tails = [t.tail for t in traders if t.tail]
    if len(set(tails)) < len(tails):
        print("주의: 계좌번호 끝자리가 같은 계좌가 있습니다. 같은 계좌의 키를 두 번 등록했는지 확인하세요.")
    return accounts.Accounts(traders, failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--max-order", type=int, default=1_000_000)
    parser.add_argument("--max-day", type=int, default=3_000_000)
    parser.add_argument("--setkey", action="store_true", help="계좌(키) 추가")
    parser.add_argument("--accounts", action="store_true", help="계좌 관리")
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--setpin", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not args.real:
        kiwoom.BASE = "https://mockapi.kiwoom.com"
        kiwoom.ENV = HERE / ".env.mock"
    if args.accounts:
        try:
            accounts.manage()
        except KiwoomError as error:
            print(error)
            return 1
        except (KeyboardInterrupt, EOFError):
            return 1
        return 0
    try:
        print("== 실전투자 (실제 돈) ==" if args.real else "== 모의투자 (가상 돈) ==")
        if args.real and input("실제 돈으로 주문합니다. 계속하려면 '실전'이라고 입력하세요: ").strip() != "실전":
            print("시작하지 않았습니다.")
            return 1
        if args.real:
            trader = open_accounts(args)
        else:
            keys = kiwoom.load_keys()
            if args.setkey or not all(keys):
                print("키움 '모의투자'용으로 따로 발급받은 키를 넣으세요. 실전 키로는 접속되지 않습니다.")
                keys = kiwoom.ask_keys()
            trader = Trader(False, args.max_order, args.max_day, keys)
            trader.ready()
        routes, worker = make_routes(trader), None
        if args.cloud:
            supabase = cloud.Supabase()
            supabase.login()
            if args.setpin or not cloud.PIN_FILE.exists():
                cloud.set_pin()
            worker = cloud.Worker(trader, routes, supabase)
        # 윈도우에서는 이 값이 켜져 있으면 같은 포트로 두 번 실행된다.
        ThreadingHTTPServer.allow_reuse_address = sys.platform != "win32"
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(routes, args.port))
    except KiwoomError as error:
        print(error)
        return 1
    except urllib.error.URLError as error:
        print(f"웹사이트(Supabase)에 연결하지 못했습니다. ({error})")
        return 1
    except OSError:
        print("이미 실행 중인 것 같습니다. 다른 검은 창을 닫고 다시 실행하세요.")
        return 1
    except (KeyboardInterrupt, EOFError):
        return 1
    url = f"http://127.0.0.1:{args.port}/"
    print(f"연결 성공. 브라우저에서 {url} 이 열립니다.\n이 창을 닫으면 주문 화면도 꺼집니다.")
    keep_running()
    if worker:
        threading.Thread(target=worker.run, daemon=True).start()
        print("웹사이트에서도 주문할 수 있습니다: https://stock-manager-roan-nine.vercel.app/trade.html")
        print(f"연결된 계정: {supabase.email} (웹사이트에도 이 계정으로 로그인해야 합니다)")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("종료했습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
