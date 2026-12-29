"""종목 찾기: 이름·코드 검색과 이틀 연속 5% 이상 하락한 종목 조회"""
import threading
import time
from datetime import datetime, timedelta, timezone

import kiwoom
from kiwoom import KiwoomError, field, number

KST = timezone(timedelta(hours=9))
DROP = 5  # 하루 하락률 기준(%)
FRESH_SECONDS = 300


def short_code(text):
    code = str(text).split("_")[0]
    return code[1:] if len(code) == 7 and code[0] == "A" else code


def two_drops(bars):
    """최근 두 거래일이 모두 기준 이상 내렸으면 두 날의 등락률을, 아니면 None을 돌려준다."""
    days = sorted(((str(field(b, "dt")), abs(number(b, "cur_prc"))) for b in bars), reverse=True)[:3]
    if len(days) < 3 or not all(price for _, price in days):
        return None
    pairs = list(zip(days, days[1:]))
    # 반올림 때문에 4.99%가 5%로 보이지 않게 가격으로 직접 비교한다.
    if any(now * 100 > before * (100 - DROP) for (_, now), (_, before) in pairs):
        return None
    return {"price": days[0][1], "total": round((days[0][1] / days[2][1] - 1) * 100, 2),
            "days": [{"date": date, "rate": round((now / before - 1) * 100, 2)} for (date, now), (_, before) in pairs]}


class Search:
    def __init__(self, trader):
        self.trader, self.lock = trader, threading.Lock()
        self.stocks, self.stocks_day = [], ""
        self.state = {"running": False, "done": 0, "total": 0, "skipped": 0, "items": [], "at": 0, "error": ""}

    def today(self):
        return datetime.now(KST).strftime("%Y%m%d")

    # ---- 이름·코드 검색 ----
    def find(self, ask):
        word = "".join(str(ask.get("word", "")).split()).upper()
        if not word:
            raise KiwoomError("종목 이름이나 코드를 입력하세요.")
        if self.stocks_day != self.today():
            found = {}
            for market, name in (("0", "코스피"), ("10", "코스닥")):
                _, rows = self.trader.read(lambda t: kiwoom.read_pages(
                    t, "ka10099", "/api/dostk/stkinfo", {"mrkt_tp": market}, "list"))
                for row in rows:
                    found[short_code(field(row, "code"))] = (str(field(row, "name")), name)
            self.stocks = [{"code": c, "name": n, "market": m} for c, (n, m) in found.items()]
            self.stocks_day = self.today()
        ranked = []
        for stock in self.stocks:
            name = "".join(stock["name"].split()).upper()
            if word in name or stock["code"].startswith(word):
                exact = word in (name, stock["code"])
                ranked.append((not exact, not name.startswith(word), len(name), stock["name"], stock["code"], stock))
        return {"items": [r[-1] for r in sorted(ranked, key=lambda r: r[:-1])[:30]], "count": len(ranked)}

    # ---- 이틀 연속 하락 ----
    def falls(self, ask):
        with self.lock:
            old = time.time() - self.state["at"] > FRESH_SECONDS
            if not self.state["running"] and (ask.get("refresh") or (ask.get("open") and old)):
                self.state = {**self.state, "running": True, "done": 0, "total": 0, "skipped": 0, "error": ""}
                threading.Thread(target=self.scan, daemon=True).start()
            return {**self.state, "drop": DROP}

    def scan(self):
        try:
            result = {"items": self.collect(), "at": int(time.time())}
        except KiwoomError as error:
            result = {"error": str(error)}
        except Exception as error:
            print("종목 검색 오류:", type(error).__name__, error)
            result = {"error": "종목을 찾는 중 프로그램 오류가 났습니다."}
        with self.lock:
            self.state = {**self.state, **result, "running": False}

    def candidates(self):
        """오늘(장 시작 전이면 마지막 거래일) 많이 내린 종목. 하락률이 큰 순서로 온다."""
        body = {"mrkt_tp": "000", "sort_tp": "3", "trde_qty_cnd": "0000", "stk_cnd": "16", "crd_cnd": "0",
                "updown_incls": "1", "pric_cnd": "0", "trde_prica_cnd": "0", "stex_tp": "1"}
        rate = lambda row: number(row, "flu_rt", float)
        near = -DROP + 0.1  # 순위의 등락률은 반올림된 값이라 조금 넉넉하게 받는다.
        _, rows = self.trader.read(lambda t: kiwoom.read_pages(
            t, "ka10027", "/api/dostk/rkinfo", body, "pred_pre_flu_rt_upper",
            until=lambda page: not page or rate(page[-1]) > near))
        if rows and rate(rows[0]) > 0:
            raise KiwoomError("하락률 순위가 예상과 다르게 왔습니다. 이 메시지를 Claude에게 알려주세요.")
        return {short_code(field(r, "stk_cd")): str(field(r, "stk_nm")) for r in rows if rate(r) <= near}

    def collect(self):
        stocks, items, failed, last = self.candidates(), [], 0, None
        with self.lock:
            self.state["total"] = len(stocks)
        for done, (code, name) in enumerate(stocks.items(), 1):
            time.sleep(self.trader.gap)  # 잠금 밖에서 쉬어야 그 사이에 주문이 먼저 처리된다.
            body = {"stk_cd": code, "base_dt": self.today(), "upd_stkpc_tp": "1"}  # 1: 액면분할 등을 반영한 가격
            for attempt in (1, 2):
                try:
                    data, _ = self.trader.read(lambda t: kiwoom.call(t, "ka10081", "/api/dostk/chart", body))
                    drops = two_drops(field(data, "stk_dt_pole_chart_qry"))
                    if drops:
                        items.append({"code": code, "name": name, **drops})
                    break
                except KiwoomError as error:
                    last = error
                    if attempt == 1:
                        time.sleep(1.5)
                    else:
                        failed += 1
            if failed == done == 3:  # 처음부터 계속 실패하면 끝까지 시도하지 않는다.
                raise last
            with self.lock:
                self.state.update(done=done, skipped=failed)
        if stocks and failed == len(stocks):
            raise last
        return sorted(items, key=lambda i: i["total"])
