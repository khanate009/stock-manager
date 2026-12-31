"""종목 찾기: 이름·코드 검색, 하루·일봉 차트, 25일선 이격율이 낮은 종목 조회"""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import kiwoom
from kiwoom import Busy, KiwoomError, field, number

KST = timezone(timedelta(hours=9))
AVERAGE, GAP = 25, -20  # 25일선 이격율이 -20% 이하인 종목을 찾는다.
# 어제까지 이격율이 -13%보다 높고 오늘 5% 넘게 내리지도 않은 종목은 -20%에 닿을 수 없어 장중에 다시 보지 않는다.
WATCH, DROP = -13, 5
GAP_FILE = Path(__file__).resolve().parent / "gaps-cache.json"
FRESH_SECONDS = 300
DAILY_BARS = 160  # 120일을 보여주고 앞쪽 이동평균을 계산할 만큼
PAST_SECONDS = 10
CHART_SECONDS = 3  # 여러 기기에서 같은 차트를 봐도 키움에는 이 간격으로만 묻는다.
OPENING = 30  # 장 시작 후 최고·최저를 재는 시간(분)


def short_code(text):
    code = str(text).split("_")[0]
    return code[1:] if len(code) == 7 and code[0] == "A" else code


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


def gap_at(candles):
    """마지막 종가가 25일 평균보다 몇 % 위(+)나 아래(-)인지. 날짜가 모자라면 None."""
    closes = [c[4] for c in candles[-AVERAGE:]]
    return (closes[-1] * AVERAGE / sum(closes) - 1) * 100 if len(closes) == AVERAGE else None


class Search:
    def __init__(self, trader):
        self.charts, self.dailies = {}, {}
        self.past, self.past_lock = {}, threading.Lock()  # 지난 날을 찾으며 받은 5분봉
        self.trader, self.lock, self.list_lock = trader, threading.Lock(), threading.Lock()
        self.pace = 0  # 키움이 너무 잦다고 하면 늘어나는 전체 조회의 추가 간격(초)
        self.stocks, self.stocks_day = [], ""
        self.state = {"running": False, "done": 0, "total": 0, "skipped": 0, "items": [], "at": 0, "error": ""}
        self.base = {}  # 종목코드: [날짜, 그날 종가의 이격율]
        self.load_gaps()

    def today(self):
        return datetime.now(KST).strftime("%Y%m%d")

    # ---- 이름·코드 검색 ----
    def pages(self, api_id, path, body, name, until=None):
        """여러 페이지를 읽는다. 페이지 사이에는 잠금을 풀어 차트와 주문이 기다리지 않게 한다."""
        rows, key = [], ""
        for _ in range(kiwoom.MAX_PAGES):
            data, head = self.patient(lambda t: kiwoom.call(t, api_id, path, body, key))
            page = data.get(name) or []
            rows += page
            key = head.get("next-key")
            if head.get("cont-yn") != "Y" or not key or (until and until(page)):
                return rows
        raise KiwoomError("목록이 너무 길어 다 읽지 못했습니다.")

    def patient(self, work):
        """뒤에서 하는 조회. 키움이 너무 잦다고 하면 점점 오래 기다렸다가 다시 묻는다."""
        for pause in (2, 5, 10, 20, 0):
            time.sleep(self.trader.gap + self.pace)  # 잠금 밖에서 쉬어야 그 사이에 주문이 먼저 처리된다.
            try:
                return self.trader.read(work, wait=False)
            except Busy:
                if not pause:
                    raise
                self.pace = min(1.5, self.pace + 0.1)
                time.sleep(pause)

    def market_list(self, market):
        """종목코드: (이름, 상장주식수). 코드와 이름이 모두 있는 줄만 쓰고, 주식 수를 모르면 0이다."""
        rows = self.pages("ka10099", "/api/dostk/stkinfo", {"mrkt_tp": market}, "list")
        count = lambda row: int(text) if (text := str(row.get("listCount") or "").strip()).isdecimal() else 0
        return {short_code(row["code"]): (str(row["name"]).strip(), count(row)) for row in rows if row.get("code") and row.get("name")}

    def load_stocks(self):
        with self.list_lock:
            if self.stocks_day != self.today():
                stocks = [{"code": code, "name": name, "market": label, "shares": shares}
                          for market, label in (("0", "코스피"), ("10", "코스닥"))
                          for code, (name, shares) in self.market_list(market).items() if kiwoom.is_code(code)]
                if not stocks:
                    raise KiwoomError("키움이 종목 목록을 빈 채로 보냈습니다. 잠시 뒤 다시 시도하세요.")
                self.stocks = list({s["code"]: s for s in stocks}.values())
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
        date = str(ask.get("date") or "")
        if date and date != self.today():
            return self.past_chart(code, date)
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

    def past_chart(self, code, date):
        """지난 날의 5분봉. 키움은 날짜를 고를 수 없어 최근부터 거꾸로 읽어 가며 찾는다."""
        if len(date) != 8 or not date.isdigit() or date > self.today():
            raise KiwoomError("날짜가 올바르지 않습니다.")
        with self.past_lock:
            old = self.past
            if old.get("code") != code or old["day"] != self.today() or time.time() - old["at"] > 600:
                self.past = {"code": code, "day": self.today(), "rows": [], "key": "", "end": False}
            saved, limit = self.past, time.time() + PAST_SECONDS
            saved["at"] = time.time()
            # 전날 종가까지 있어야 하므로 그 전 거래일의 장중 봉이 나올 때까지 읽는다.
            while not saved["end"] and not any(
                    str(r.get("cntr_tm", ""))[:8] < date and str(r.get("cntr_tm", ""))[8:12] <= "1630" for r in saved["rows"][-900:]):
                if time.time() > limit:  # 오래 붙잡으면 그동안 주문이 기다린다.
                    raise KiwoomError("오래된 날이라 아직 찾는 중입니다. 다시 시도를 누르면 이어서 찾습니다.")
                body, key = {"stk_cd": code, "tic_scope": "5", "upd_stkpc_tp": "1"}, saved["key"]
                try:
                    data, head = self.patient(lambda t: kiwoom.call(t, "ka10080", "/api/dostk/chart", body, key))
                except KiwoomError:
                    self.past = {}  # 이어 읽던 자리가 끊겼을 수 있으니 다음에는 처음부터 읽는다.
                    raise
                page = data.get("stk_min_pole_chart_qry") or []
                saved["rows"] += page
                saved["key"] = head.get("next-key") or ""
                saved["end"] = not page or head.get("cont-yn") != "Y" or not saved["key"]
            rows = [r for r in saved["rows"] if str(r.get("cntr_tm", ""))[:8] <= date]
        if not any(str(r["cntr_tm"])[:8] == date for r in rows):
            if not rows:
                raise KiwoomError("키움에서 이날의 5분봉을 주지 않습니다. 너무 오래됐거나 상장 전일 수 있습니다.")
            raise KiwoomError("이날은 거래가 없습니다. 휴장일이거나 거래정지일일 수 있습니다.")
        return {**day_chart(rows), "code": code, "live": False, "at": int(time.time()), "openingDone": True}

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

    # ---- 25일선 이격율이 낮은 종목 ----
    def load_gaps(self):
        try:
            saved = json.loads(GAP_FILE.read_text(encoding="utf-8"))
            self.base = saved["base"]
            self.state.update(items=saved["items"], at=saved["at"])
        except (OSError, ValueError, KeyError, TypeError):
            pass  # 처음이거나 파일이 깨졌으면 새로 조회한다.

    def save_gaps(self):
        with self.lock:
            text = json.dumps({"base": self.base, "items": self.state["items"], "at": self.state["at"]}, ensure_ascii=False)
        new = GAP_FILE.with_suffix(".tmp")
        new.write_text(text, encoding="utf-8")
        new.replace(GAP_FILE)

    def gaps(self, ask):
        with self.lock:
            old = time.time() - self.state["at"] > FRESH_SECONDS
            if not self.state["running"] and (ask.get("refresh") or (ask.get("open") and old)):
                self.state = {**self.state, "running": True, "done": 0, "total": 0, "skipped": 0, "error": ""}
                threading.Thread(target=self.scan, daemon=True).start()
            return dict(self.state)

    def scan(self):
        try:
            self.collect()
            result = {"at": int(time.time())}
        except KiwoomError as error:
            print("이격율 조회를 멈췄습니다:", error)
            result = {"error": str(error)}
        except Exception as error:
            print("종목 검색 오류:", type(error).__name__, error)
            result = {"error": "종목을 찾는 중 프로그램 오류가 났습니다."}
        with self.lock:
            self.state = {**self.state, **result, "running": False}
        try:
            self.save_gaps()
        except OSError as error:
            print("이격율 결과를 저장하지 못했습니다:", error)

    def candidates(self):
        """오늘(장 시작 전이면 마지막 거래일) 많이 내린 종목. 하락률이 큰 순서로 온다."""
        body = {"mrkt_tp": "000", "sort_tp": "3", "trde_qty_cnd": "0000", "stk_cnd": "16", "crd_cnd": "0",
                "updown_incls": "1", "pric_cnd": "0", "trde_prica_cnd": "0", "stex_tp": "1"}
        rate = lambda row: number(row, "flu_rt", float)
        near = -DROP + 0.1  # 순위의 등락률은 반올림된 값이라 조금 넉넉하게 받는다.
        rows = self.pages("ka10027", "/api/dostk/rkinfo", body, "pred_pre_flu_rt_upper",
                          until=lambda page: not page or rate(page[-1]) > near)
        if rows and rate(rows[0]) > 0:
            raise KiwoomError("하락률 순위가 예상과 다르게 왔습니다. 이 메시지를 Claude에게 알려주세요.")
        return {short_code(field(r, "stk_cd")): str(field(r, "stk_nm")) for r in rows if rate(r) <= near}

    def funds(self):
        """코스피 목록에 섞여 있을 수 있는 ETF·ETN 코드"""
        codes = set()
        for market in ("8", "60"):
            try:
                codes |= set(self.market_list(market))
            except KiwoomError:
                pass  # 구분하지 못하면 빼지 않고 함께 조회한다.
        return codes

    def candles(self, code):
        body = {"stk_cd": code, "base_dt": self.today(), "upd_stkpc_tp": "1"}  # 1: 액면분할 등을 반영한 가격
        data, _ = self.patient(lambda t: kiwoom.call(t, "ka10081", "/api/dostk/chart", body))
        return daily_candles(field(data, "stk_dt_pole_chart_qry"))

    def collect(self):
        funds = self.funds()
        stocks = {s["code"]: s for s in self.load_stocks() if s["code"] not in funds}
        try:
            falling = self.candidates()
        except KiwoomError as error:
            print("오늘 크게 내린 종목을 확인하지 못했습니다:", error)
            falling = None
        # 기준일: 종가가 정해진 마지막 거래일. 장중이면 전 거래일이다.
        dates, now = [c[0] for c in self.candles("005930")], datetime.now(KST)
        live = dates[-1] == self.today() and now.hour * 60 + now.minute < (1000 if now.month == 11 else 940)
        final = dates[-2] if live else dates[-1]
        watch = WATCH if falling is not None else 15  # 급락 종목을 모르면 하한가까지 내려도 놓치지 않게 넓게 본다.
        falling = falling or {}
        with self.lock:
            found = {i["code"]: i for i in self.state["items"] if i["code"] in stocks}

        def needed(code):
            date, gap = self.base.get(code, ("", None))
            if date != final or code in found:
                return True
            return gap is not None and gap <= (watch if live else GAP) or (live and code in falling)

        # 목록에 있던 종목, 오늘 크게 내린 종목, 이격율이 낮던 종목부터 봐서 결과가 빨리 나오게 한다.
        order = sorted(filter(needed, stocks), key=lambda c: (
            c not in found, c not in falling, (self.base.get(c) or ("", None))[1] or 0))
        failed = streak = 0
        with self.lock:
            self.state["total"] = len(order)
        print(f"이격율 조회를 시작합니다. {len(order)}종목")
        for done, code in enumerate(order, 1):
            try:
                candles = self.candles(code)
                streak = 0
                # 기준일에 거래가 없던 종목은 거래정지로 보고 뺀다.
                trading = candles[-1][0] >= final
                gap = gap_at(candles) if trading else None
                self.base[code] = [final, gap_at([c for c in candles if c[0] <= final]) if trading else None]
                if gap is not None and gap <= GAP:
                    found[code] = {**stocks[code], "price": candles[-1][4], "gap": round(gap, 2),
                                   "rate": round((candles[-1][4] / candles[-2][4] - 1) * 100, 2)}
                else:
                    found.pop(code, None)
            except KiwoomError as error:
                failed, streak = failed + 1, streak + 1
                found.pop(code, None)
                if streak == 1:
                    print(f"  {stocks[code]['name']}({code}) 조회 실패: {error}")
                # 한두 종목의 자료가 이상한 것은 건너뛴다.
                if streak == (3 if isinstance(error, Busy) else 20):  # 계속 실패하면 멈춘다. 다시 찾으면 남은 종목부터 이어서 본다.
                    raise
            with self.lock:
                self.state.update(done=done, skipped=failed, items=sorted(found.values(), key=lambda i: i["gap"]))
            if done % 200 == 0:
                print(f"  이격율 {done}/{len(order)}")
                self.save_gaps()
        with self.lock:
            self.state["items"] = sorted(found.values(), key=lambda i: i["gap"])
        print(f"이격율 조회를 마쳤습니다. {GAP}% 이하 {len(found)}종목")
