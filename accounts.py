"""키움 계좌 여러 개를 등록하고, 요청마다 어느 계좌를 쓸지 정한다.

키는 이 폴더의 .env.accounts에만 저장한다. 공유하거나 올리지 않는다.
"""
import json
import os
import re
import secrets
from pathlib import Path

import kiwoom
from kiwoom import KiwoomError

FILE = Path(__file__).resolve().parent / ".env.accounts"
CHOOSE = "주문할 계좌를 먼저 선택하세요. 계좌 선택이 보이지 않으면 새로고침하세요. 주문은 보내지 않았습니다."


def load():
    """등록한 계좌 목록. 예전 방식(.env)으로 등록한 계좌가 있으면 첫 계좌로 옮겨 온다."""
    if FILE.exists():
        try:
            saved = json.loads(FILE.read_text(encoding="utf-8"))
            if all(isinstance(a[k], str) and a[k] for a in saved for k in ("id", "name", "app", "secret")):
                return saved
        except (ValueError, KeyError, TypeError):
            pass
        raise KiwoomError("계좌 파일(.env.accounts)이 깨졌습니다. 파일을 지우지 말고 이 메시지를 Claude에게 알려주세요.")
    keys = kiwoom.load_keys()
    if not all(keys):
        return []
    saved = [{"id": secrets.token_hex(4), "name": "계좌 1", "app": keys[0], "secret": keys[1]}]
    save(saved)
    return saved


def save(items):
    temp = FILE.with_name(".env.accounts.tmp")
    temp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, FILE)


def account_tail(keys, token=None):
    """계좌번호 끝 네 자리. 확인하지 못하면 빈 글자를 돌려주고 이름만 쓴다."""
    try:
        data, _ = kiwoom.call(token or kiwoom.get_token(keys), "ka00001", "/api/dostk/acnt", {})
    except KiwoomError:
        return ""
    number = str(data.get("acctNo") or "").replace("-", "").strip()
    # 뒤에 붙는 상품번호 두 자리를 빼면 영웅문에 보이는 여덟 자리 계좌번호다.
    return number[:8][-4:] if re.fullmatch(r"\d{8}|\d{10}", number) else ""


def ask_name(label, items):
    while True:
        name = " ".join(input(label).split())
        if not name or len(name) > 20:
            print("  이름은 1~20글자로 입력하세요.")
        elif any(a["name"] == name for a in items):
            print("  이미 쓰고 있는 이름입니다. 다른 이름을 입력하세요.")
        else:
            return name


def add(items):
    if len(items) == 1 and items[0]["name"] == "계좌 1":
        tail = account_tail([items[0]["app"], items[0]["secret"]])
        print(f"지금 등록된 계좌{f'(끝자리 {tail})' if tail else ''}를 구분할 이름을 정합니다.")
        items[0]["name"] = ask_name("지금 등록된 계좌의 이름 (예: 새 계좌): ", [])
        save(items)
    print("추가할 계좌를 등록합니다.")
    name = ask_name("추가할 계좌의 이름 (예: 예전 계좌): ", items)
    keys = kiwoom.read_keys()
    if any(a["app"] == keys[0] for a in items):
        raise KiwoomError("이미 등록한 키입니다. 저장하지 않았습니다.")
    token = kiwoom.get_token(keys)  # 틀린 키는 저장하지 않는다.
    tail = account_tail(keys, token)
    save(items + [{"id": secrets.token_hex(4), "name": name, "app": keys[0], "secret": keys[1]}])
    print(f"'{name}' 계좌를 등록했습니다." + (f" (계좌번호 끝자리 {tail})" if tail else ""))


def manage():
    """accounts.bat으로 여는 계좌 관리 메뉴"""
    while True:
        items = load()
        print("\n== 등록된 계좌 ==")
        for n, a in enumerate(items, 1):
            tail = account_tail([a["app"], a["secret"]])
            print(f"  {n}. {a['name']}" + (f" (끝자리 {tail})" if tail else " (계좌번호 확인 안 됨)"))
        if not items:
            print("  없음")
        choice = input("\n1: 계좌 추가   2: 이름 바꾸기   3: 계좌 삭제   그냥 Enter: 끝내기\n번호: ").strip()
        if not choice:
            print("끝냈습니다. 바뀐 내용은 start-remote.bat을 다시 실행해야 적용됩니다.")
            return
        try:
            if choice == "1":
                add(items)
            elif choice in ("2", "3") and items:
                which = input("몇 번 계좌인가요? ").strip()
                if not which.isascii() or not which.isdigit() or not 1 <= int(which) <= len(items):
                    print("그 번호의 계좌가 없습니다.")
                    continue
                one = items[int(which) - 1]
                if choice == "2":
                    one["name"] = ask_name(f"'{one['name']}'의 새 이름: ", [a for a in items if a is not one])
                    save(items)
                elif input(f"'{one['name']}'을 이 프로그램에서 지우려면 '삭제'라고 입력하세요: ").strip() == "삭제":
                    items.remove(one)
                    save(items)
                    print("지웠습니다. 키움 계좌 자체에는 영향이 없습니다.")
                else:
                    print("지우지 않았습니다.")
        except KiwoomError as error:
            print(error)


class Accounts:
    """연결된 계좌들. 계좌가 둘 이상이면 요청에 계좌가 꼭 있어야 한다. 짐작해서 고르지 않는다."""

    def __init__(self, traders, failed=()):
        self.traders, self.failed = list(traders), list(failed)

    @property
    def first(self):
        return self.traders[0]

    def pick(self, ask):
        chosen = str(ask.get("account") or "")
        if not chosen and len(self.traders) == 1:
            return self.first
        for trader in self.traders:
            if chosen and trader.id == chosen:
                return trader
        raise KiwoomError(CHOOSE)

    def keep_only(self, trader, made):
        """마지막으로 확인한 주문 하나만 유효하게 다른 계좌의 미리보기를 지운다."""
        for other in self.traders:
            if other is not trader:
                other.previews = {}
        return made

    def preview(self, ask):
        trader = self.pick(ask)
        return self.keep_only(trader, trader.preview(ask))

    def preview_cancel(self, ask):
        trader = self.pick(ask)
        return self.keep_only(trader, trader.preview_cancel(ask.get("no")))

    def order(self, order_id):
        return next((t.previews[order_id][1] for t in self.traders if order_id in t.previews), None)

    def confirm(self, order_id):
        """미리보기를 만든 바로 그 계좌로만 보낸다."""
        return next((t for t in self.traders if order_id in t.previews), self.first).confirm(order_id)

    def info(self):
        return {"accounts": [{"id": t.id, "name": t.name, "tail": t.tail} for t in self.traders if t.id], "failed": self.failed}
