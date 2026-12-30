"""종목 찾기: 이름·코드 검색, 하루 차트, 이틀 연속 5% 이상 하락한 종목 조회"""
import threading
import time
from datetime import datetime, timedelta, timezone

import kiwoom
from kiwoom import KiwoomError, field, number

KST = timezone(timedelta(hours=9))
DROP = 5  # 하루 하락률 기준(%)
FRESH_SECONDS = 300
DAILY_BARS = 160  # 120일을 보여주고 앞쪽 이동평균을 계산할 만큼
CHART_SECONDS = 3  # 여러 기기에서 같은 차트를 봐도 키움에는 이 간격으로만 묻는다.
OPENING = 30  # 장 시작 후 최고·최저를 재는 시간(분)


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


def nice_step(span, parts):
    """가격대를 parts개 안팎으로 나누는 1·2·5 단위의 간격"""
    size = 1
    while True:
        for unit in (1, 2, 5):
            if span / (unit * size) <= parts:
                return unit * size
        size *= 10


def opens_late(date):
    """10시에 여는 날인지: 새해 첫 거래일, 그리고 수능일이 될 수 있는 11월 중순 목요일"""
    day = datetime.strptime(date, "%Y%m%d")
    first = datetime(day.year, 1, 2)
    while first.weekday() > 4:
        first += timedelta(days=1)
    return day == first or (day.month == 11 and day.weekday() == 3 and 12 <= day.day <= 20)


def day_chart(rows):
    """1분봉으로 가장 최근 거래일의 5분봉, 시초 고가·저가, 가격대별 거래량을 만든다."""
    minutes = {}
    for row in rows:
        stamp = str(field(row, "cntr_tm"))
        if len(stamp) != 14 or not stamp.isdigit():
            raise KiwoomError("차트 시간 형식이 예상과 다릅니다. 이 메시지를 Claude에게 알려주세요.")
        prices = [abs(number(row, k)) for k in ("open_pric", "high_pric", "low_pric", "cur_prc")]
        if all(prices):
            minutes[stamp] = (*prices, abs(number(row, "trde_qty")))
    if not minutes:
        raise KiwoomError("이 종목의 분봉이 없습니다. 거래가 없었거나 거래정지일 수 있습니다.")
    date = max(minutes)[:8]
    earlier = [s for s in minutes if s[:8] < date and s[8:12] <= "1630"]
    bars = [(int(s[8:10]) * 60 + int(s[10:12]), bar) for s, bar in sorted(minutes.items()) if s[:8] == date]
    # 평소에도 첫 거래가 10시 이후인 종목이 있어서 날짜까지 함께 본다. 수능일은 마감도 한 시간 늦다.
    start = 600 if bars[0][0] >= 600 and opens_late(date) else 540
    bars = [(m, bar) for m, bar in bars if start <= m <= 930 + start - 540]
    candles, volumes = {}, {}
    for minute, (first, high, low, last, volume) in bars:
        slot = candles.setdefault(minute // 5 * 5, [first, high, low, last, 0])
        slot[1], slot[2], slot[3], slot[4] = max(slot[1], high), min(slot[2], low), last, slot[4] + volume
    top, bottom = max(b[1] for _, b in bars), min(b[2] for _, b in bars)
    step = nice_step(top - bottom, 24)
    for _, (_, high, low, _, volume) in bars:
        # 1분 안의 거래는 그 1분의 저가~고가에 고르게 퍼졌다고 본다.
        levels = range(low // step, high // step + 1)
        for level in levels:
            volumes[level * step] = volumes.get(level * step, 0) + volume / len(levels)
    opening = [b for m, b in bars if m < start + OPENING]
    return {
        "prev": minutes[max(earlier)][3] if earlier else None,  # 전 거래일 종가
        "date": date, "start": start, "end": max(930, bars[-1][0] // 5 * 5),
        "candles": [[m, *c] for m, c in sorted(candles.items())],
        "opening": {"high": max(b[1] for b in opening), "low": min(b[2] for b in opening)} if opening else None,
        "step": step, "volumes": [[price, round(v)] for price, v in sorted(volumes.items())]}


def daily_candles(rows):
    """일봉을 오래된 날부터 [날짜, 시가, 고가, 저가, 종가, 거래량]으로 정리한다."""
    days = {}
    for row in rows:
        close = abs(number(row, "cur_prc"))
        if close:
            # 거래정지일에는 시가·고가·저가가 0으로 온다.
            first, high, low = (abs(number(row, k)) or close for k in ("open_pric", "high_pric", "low_pric"))
            days[str(field(row, "dt"))] = [first, high, low, close, abs(number(row, "trde_qty"))]
    if not days:
        raise KiwoomError("이 종목의 일봉이 없습니다.")
    return [[date, *days[date]] for date in sorted(days)[-DAILY_BARS:]]


class Search:
    def __init__(self, trader):
        self.charts, self.dailies = {}, {}
        self.trader, self.lock = trader, threading.Lock()
        self.stocks, self.stocks_day = [], ""
        self.state = {"running": False, "done": 0, "total": 0, "skipped": 0, "items": [], "at": 0, "error": ""}

    def today(self):
        return datetime.now(KST).strftime("%Y%m%d")

    # ---- 이름·코드 검색 ----
    def load_stocks(self):
        if self.stocks_day != self.today():
            found = {}
            for market, name in (("0", "코스피"), ("10", "코스닥")):
                _, rows = self.trader.read(lambda t: kiwoom.read_pages(
                    t, "ka10099", "/api/dostk/stkinfo", {"mrkt_tp": market}, "list"))
                for row in rows:
                    found[short_code(field(row, "code"))] = (str(field(row, "name")), name)
            self.stocks = [{"code": c, "name": n, "market": m} for c, (n, m) in found.items()]
            self.stocks_day = self.today()
        return self.stocks

    def all_stocks(self, ask):
        """웹사이트가 저장해 두고 PC가 꺼졌을 때 쓰는 전체 종목 목록"""
        return {"items": self.load_stocks()}

    def find(self, ask):
        word = "".join(str(ask.get("word", "")).split()).upper()
        if not word:
            raise KiwoomError("종목 이름이나 코드를 입력하세요.")
        market = str(ask.get("market", ""))
        ranked = []
        for stock in self.load_stocks():
            if market and stock["market"] != market:
                continue
            name = "".join(stock["name"].split()).upper()
            if word in name or stock["code"].startswith(word):
                exact = word in (name, stock["code"])
                ranked.append((not exact, not name.startswith(word), len(name), stock["name"], stock["code"], stock))
        return {"items": [r[-1] for r in sorted(ranked, key=lambda r: r[:-1])[:30]], "count": len(ranked)}

    # ---- 하루 차트 ----
    def chart(self, ask):
        code = str(ask.get("code", "")).upper()
        if not kiwoom.is_code(code):
            raise KiwoomError("종목코드는 6자리입니다. 예: 005930")
        saved = self.charts.get(code)
        if not saved or time.time() - saved[0] > CHART_SECONDS:
            body = {"stk_cd": code, "tic_scope": "1", "upd_stkpc_tp": "1"}
            data, _ = self.trader.read(lambda t: kiwoom.call(t, "ka10080", "/api/dostk/chart", body))
            saved = (time.time(), day_chart(field(data, "stk_min_pole_chart_qry")))
            self.charts = {code: saved}
        now = datetime.now(KST)
        minute, chart = now.hour * 60 + now.minute, saved[1]
        today = chart["date"] == self.today()
        # 오늘 거래가 아직 없으면 10시 개장일 수도 있으니 10시 10분까지는 기다린다.
        live = now.weekday() < 5 and 535 <= minute <= (chart["start"] + 395 if today else 610)
        return {**chart, "code": code, "live": live, "at": int(saved[0]),
                "openingDone": not today or minute >= chart["start"] + OPENING}

    # ---- 일봉 ----
    def daily(self, ask):
        code = str(ask.get("code", "")).upper()
        if not kiwoom.is_code(code):
            raise KiwoomError("종목코드는 6자리입니다. 예: 005930")
        saved = self.dailies.get(code)
        if not saved or time.time() - saved[0] > CHART_SECONDS:
            body = {"stk_cd": code, "base_dt": self.today(), "upd_stkpc_tp": "1"}
            data, _ = self.trader.read(lambda t: kiwoom.call(t, "ka10081", "/api/dostk/chart", body))
            saved = (time.time(), daily_candles(field(data, "stk_dt_pole_chart_qry")))
            self.dailies = {code: saved}
        now = datetime.now(KST)
        live = now.weekday() < 5 and 535 <= now.hour * 60 + now.minute <= 940
        return {"code": code, "candles": saved[1], "live": live, "at": int(saved[0])}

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
