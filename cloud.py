"""Supabase에 올라온 내 요청을 PC가 가져와 처리한다. 밖에서 PC로 들어오는 통로는 열지 않는다."""
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kiwoom import KiwoomError

HERE = Path(__file__).resolve().parent
SESSION, PIN_FILE, CONFIG = HERE / ".env.cloud", HERE / ".env.pin", HERE / "config.js"
PIN_ROUNDS = 600_000  # trade.html의 PIN_ROUNDS와 같아야 한다.
TABLE = "/rest/v1/trade_requests"

PIN_TRIES, PIN_LOCK_SECONDS = 10, 60  # 이만큼 틀리면 잠깐 잠근다.


class LoginNeeded(KiwoomError):
    pass


class Supabase:
    def __init__(self):
        text = CONFIG.read_text(encoding="utf-8") if CONFIG.exists() else ""
        self.url, self.key = (
            (re.search(rf"\b{name}:\s*['\"]([^'\"]+)['\"]", text) or [None, ""])[1] for name in ("url", "key"))
        self.url = self.url.rstrip("/")
        if not self.url or not self.key:
            raise KiwoomError("config.js에 Supabase 연결 정보가 없습니다. 최신 config.js를 내려받으세요.")
        self.access, self.expires, self.email = "", 0, ""

    def send(self, method, path, body=None, auth=True):
        headers = {"apikey": self.key, "Content-Type": "application/json", "Prefer": "return=representation"}
        if auth:
            if time.time() > self.expires - 60:
                self.refresh()
            headers["Authorization"] = f"Bearer {self.access}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data, headers, method=method)
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read() or b"null")

    def keep(self, data):
        self.access, self.expires = data["access_token"], time.time() + data["expires_in"]
        self.email = (data.get("user") or {}).get("email") or self.email
        # 갱신 토큰은 쓸 때마다 바뀌므로, 저장하다 꺼져도 파일이 깨지지 않게 바꿔 끼운다.
        temp = SESSION.with_name(".env.cloud.tmp")
        temp.write_text(data["refresh_token"], encoding="utf-8")
        os.replace(temp, SESSION)

    def token(self, grant, body):
        try:
            self.keep(self.send("POST", f"/auth/v1/token?grant_type={grant}", body, auth=False))
        except urllib.error.HTTPError as error:
            if error.code in (400, 401, 403):
                raise LoginNeeded("웹사이트 계정 로그인에 실패했습니다.") from None
            raise

    def refresh(self):
        self.token("refresh_token", {"refresh_token": SESSION.read_text(encoding="utf-8").strip()})

    def login(self):
        if SESSION.exists():
            try:
                return self.refresh()
            except LoginNeeded:
                print("저장된 로그인이 끝났습니다.")
        print("웹사이트(Supabase)에 만든 계정으로 로그인합니다. 비밀번호는 화면에 보이지 않습니다.")
        self.token("password", {"email": input("이메일: ").strip(), "password": getpass.getpass("비밀번호: ")})


def pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), PIN_ROUNDS).hex()


def set_pin():
    print("웹사이트에서 주문할 때 쓸 '주문 비밀번호'를 정합니다. 로그인 비밀번호와 다르게 하세요. 화면에는 보이지 않습니다.")
    while True:
        pin = getpass.getpass("주문 비밀번호 (8자 이상): ")
        if len(pin) < 8:
            print("  8자보다 짧습니다. 다시 입력하세요.")
        elif getpass.getpass("한 번 더: ") != pin:
            print("  두 비밀번호가 다릅니다. 처음부터 다시 입력하세요.")
        else:
            break
    salt = secrets.token_hex(16)
    PIN_FILE.write_text(f"{salt}:{pin_hash(pin, salt)}", encoding="utf-8")
    print("새 주문 비밀번호를 저장했습니다. 웹사이트를 새로고침한 뒤 쓰세요.")


def order_text(order):
    """서명할 내용. trade.html의 orderText와 같아야 한다."""
    text = "|".join(str(order.get(k, "")) for k in ("id", "side", "kind", "code", "qty", "price", "original"))
    return text + (f"|{order['account']}" if order.get("account") else "")  # 어느 계좌의 주문인지도 서명한다.


class Worker:
    def __init__(self, trader, routes, supabase):
        self.trader, self.db = trader, supabase
        self.salt, self.key = PIN_FILE.read_text(encoding="utf-8").strip().split(":")
        self.fails, self.locked_until = 0, 0
        self.routes = {**routes, "confirm": self.confirm,
                       "info": lambda ask: {**routes["info"](ask), "salt": self.salt}}

    def confirm(self, ask):
        """주문 비밀번호로 서명한 주문만 보낸다. 비밀번호 자체는 인터넷으로 오지 않는다."""
        if time.time() < self.locked_until:
            raise KiwoomError("주문 비밀번호를 여러 번 틀려서 잠겼습니다. 1분 뒤 다시 시도하세요. 주문은 보내지 않았습니다.")
        order = self.trader.order(str(ask.get("id")))
        if order:
            right = hmac.new(bytes.fromhex(self.key), order_text(order).encode(), "sha256").hexdigest()
            sign = str(ask.get("sign", "")).encode()
            if not hmac.compare_digest(right.encode(), sign):
                # 계좌를 모르는 예전 페이지의 서명이다. 비밀번호는 맞으니 횟수를 세지 않되, 계좌를 확인하지 않은 주문이라 보내지 않는다.
                plain = order_text({**order, "account": ""})
                if hmac.compare_digest(hmac.new(bytes.fromhex(self.key), plain.encode(), "sha256").hexdigest().encode(), sign):
                    raise KiwoomError("웹사이트 화면이 예전 것입니다. Ctrl+F5로 새로고침한 뒤 다시 주문하세요. 주문은 보내지 않았습니다.")
                self.fails += 1
                if self.fails >= PIN_TRIES:
                    self.fails, self.locked_until = 0, time.time() + PIN_LOCK_SECONDS
                raise KiwoomError("주문 비밀번호가 맞지 않습니다. 주문은 보내지 않았습니다.")
            self.fails = 0
        return self.trader.confirm(str(ask.get("id")))

    def handle(self, row):
        where = f"{TABLE}?id=eq.{urllib.parse.quote(row['id'])}"
        # 먼저 '처리 중'으로 바꾼 요청만 처리한다. 웹에서 이미 취소했으면 바뀌는 행이 없다.
        if not self.db.send("PATCH", where + "&status=eq.pending", {"status": "working"}):
            return
        try:
            route = self.routes.get(row["action"])
            if not route or not isinstance(row["body"], dict):
                raise KiwoomError("이 기능을 쓰려면 PC 프로그램을 최신 버전으로 바꿔야 합니다.")
            status, result = "done", route(row["body"])
        except KiwoomError as error:
            status, result = "error", {"error": str(error)}
        except Exception as error:
            print("오류:", type(error).__name__, error)
            status, result = "error", {"error": "PC 프로그램 오류가 났습니다. 주문 중이었다면 영웅문에서 먼저 확인하세요."}
        for wait in (1, 3, 5, 0):  # 결과 전달만 다시 시도한다. 주문은 다시 보내지 않는다.
            try:
                return self.db.send("PATCH", where, {"status": status, "result": result, "body": {}})
            except LoginNeeded:
                raise
            except Exception:
                time.sleep(wait)
        print("결과를 웹사이트에 전달하지 못했습니다.")

    def clean(self, seconds):
        before = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.db.send("DELETE", f"{TABLE}?created_at=lt.{before}")

    def run(self):
        active, cleaned, broken, first = 0, 0, False, True
        while True:
            try:
                if time.time() - cleaned > 3600:
                    self.clean(3600)
                    cleaned = time.time()
                rows = self.db.send(
                    "GET", f"{TABLE}?select=id,action,body&status=eq.pending&order=created_at&limit=20")
                if broken:
                    print("웹사이트 연결이 돌아왔습니다.")
                    broken = False
                for row in rows:
                    active = time.time()
                    if first:
                        print("웹사이트의 요청을 받고 있습니다. 정상입니다.")
                        first = False
                    self.handle(row)
            except LoginNeeded:
                print("웹사이트 로그인이 끝났습니다. 이 창을 닫고 프로그램을 다시 실행하세요. PC 화면 주문은 계속 됩니다.")
                return
            except Exception as error:  # 어떤 오류든 창만 남고 연결이 끝나 버리지 않게 다시 시도한다.
                if not broken:
                    print(f"웹사이트와 연결이 끊겼습니다. 다시 연결하는 중입니다. ({type(error).__name__}: {error})")
                broken = True
                if isinstance(error, urllib.error.HTTPError) and error.code == 401:
                    self.db.expires = 0
                time.sleep(5)
            time.sleep(1 if time.time() - active < 180 else 4)
