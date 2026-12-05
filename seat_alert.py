#!/usr/bin/env python3
"""대한항공 좌석 알리미 (Korean Air seat watcher).

GitHub Actions에서 5분마다 실행되며, config.json에 지정한 항공편의
잔여 좌석을 대한항공 홈페이지에서 확인하고 텔레그램으로 알려 줍니다.

사용법
  python seat_alert.py --gate   # 텔레그램 명령 처리 + 이번에 조회할 차례인지 판단
  python seat_alert.py          # 실제 조회 + 알림
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import secrets
import sys
import traceback
from zoneinfo import ZoneInfo

import requests

KST = ZoneInfo("Asia/Seoul")
ROOT = pathlib.Path(__file__).resolve().parent
CONFIG_FILE = ROOT / "config.json"
STATE_FILE = pathlib.Path(os.environ.get("STATE_FILE", ROOT / "state" / "status.json"))
DEBUG_SHOT = pathlib.Path(os.environ.get("DEBUG_SHOT", "/tmp/seat_alert_debug.png"))

KE_HOME = "https://www.koreanair.com/kr/ko"
KE_RESULT = "https://www.koreanair.com/booking/select-flight/departure"
OFFERS_API = "/api/rp/dx/search/air-offers"

# 공항 정보: (홈페이지 표기 이름, 국가코드, 지역코드)
AIRPORTS = {
    "ICN": ("서울/인천, 대한민국", "KR", "KOR"),
    "GMP": ("서울/김포, 대한민국", "KR", "KOR"),
    "PUS": ("부산, 대한민국", "KR", "KOR"),
    "CJU": ("제주, 대한민국", "KR", "KOR"),
    "TAE": ("대구, 대한민국", "KR", "KOR"),
    "CJJ": ("청주, 대한민국", "KR", "KOR"),
    "NRT": ("도쿄/나리타, 일본", "JP", "EAA"),
    "HND": ("도쿄/하네다, 일본", "JP", "EAA"),
    "KIX": ("오사카/간사이, 일본", "JP", "EAA"),
    "FUK": ("후쿠오카, 일본", "JP", "EAA"),
    "NGO": ("나고야, 일본", "JP", "EAA"),
    "CTS": ("삿포로, 일본", "JP", "EAA"),
    "OKA": ("오키나와, 일본", "JP", "EAA"),
}

FARE_NAMES = {"SS": "세이버", "ST": "스탠다드", "SF": "플렉스"}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


# ----------------------------------------------------------------------------
# 공통
# ----------------------------------------------------------------------------
def now() -> dt.datetime:
    return dt.datetime.now(KST)


def iso(t: dt.datetime) -> str:
    return t.isoformat(timespec="seconds")


def parse_iso(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s)
    except ValueError:
        return None


def won(n) -> str:
    return f"{int(n):,}원" if n is not None else "-"


def load_json(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def load_config() -> dict:
    cfg = load_json(CONFIG_FILE, {})
    cfg.setdefault("enabled", True)
    cfg.setdefault("trip_type", "RT")
    cfg.setdefault("adults", 2)
    cfg.setdefault("interval_min", 10)
    cfg.setdefault("alert_when", "all")
    cfg.setdefault("repeat_alert_min", 30)
    cfg.setdefault("daily_report_hour", 9)
    cfg.setdefault("out_flight", "")
    cfg.setdefault("ret_flight", "")
    for k in ("origin", "destination", "out_flight", "ret_flight"):
        cfg[k] = (cfg.get(k) or "").strip().upper()
    return cfg


def watch_label(cfg: dict) -> str:
    parts = [f"{cfg['origin']}→{cfg['destination']} {cfg['depart_date']}"
             + (f" {cfg['out_flight']}" if cfg["out_flight"] else "")]
    if cfg["trip_type"] == "RT":
        parts.append(f"{cfg['destination']}→{cfg['origin']} {cfg['return_date']}"
                     + (f" {cfg['ret_flight']}" if cfg["ret_flight"] else ""))
    return " / ".join(parts) + f" (성인 {cfg['adults']}명)"


# ----------------------------------------------------------------------------
# 텔레그램
# ----------------------------------------------------------------------------
class Telegram:
    def __init__(self, state: dict):
        self.token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        self.state = state
        env_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if env_chat:
            state["chat_id"] = env_chat

    @property
    def chat_id(self):
        return self.state.get("chat_id")

    def _call(self, method: str, **kw):
        if not self.token:
            return None
        try:
            r = requests.post(f"https://api.telegram.org/bot{self.token}/{method}", timeout=20, **kw)
            return r.json()
        except Exception as e:  # 알림 실패는 조회를 막지 않음
            print(f"[telegram] {method} 실패: {e}")
            return None

    def send(self, text: str) -> None:
        if not self.chat_id:
            print("[telegram] chat_id 없음 – 봇에게 /start 를 보내 주세요.\n" + text)
            return
        self._call("sendMessage", json={"chat_id": self.chat_id, "text": text,
                                        "disable_web_page_preview": True})

    def send_photo(self, path: pathlib.Path, caption: str) -> None:
        if not self.chat_id or not path.exists():
            return
        with path.open("rb") as f:
            self._call("sendPhoto", data={"chat_id": self.chat_id, "caption": caption[:1000]},
                       files={"photo": f})

    def updates(self) -> list[dict]:
        res = self._call("getUpdates", json={"offset": self.state.get("tg_offset", 0), "timeout": 0})
        if not res or not res.get("ok"):
            return []
        items = res.get("result", [])
        if items:
            self.state["tg_offset"] = items[-1]["update_id"] + 1
        return items


def handle_commands(tg: Telegram, state: dict, cfg: dict) -> None:
    for u in tg.updates():
        msg = u.get("message") or u.get("edited_message") or {}
        text = (msg.get("text") or "").strip()
        chat = (msg.get("chat") or {}).get("id")
        if not chat:
            continue
        if not tg.chat_id:  # 처음 말을 건 사람을 알림 대상으로 등록
            state["chat_id"] = str(chat)
            tg.send("✅ 좌석 알리미가 연결되었습니다.\n감시 대상: " + watch_label(cfg)
                    + "\n\n명령어: /상태  /중지  /재개")
            continue
        if str(chat) != str(tg.chat_id):
            continue
        cmd = text.split()[0].lower() if text else ""
        if cmd in ("/status", "/상태", "상태"):
            tg.send(status_text(state, cfg))
        elif cmd in ("/pause", "/중지", "중지"):
            state["paused"] = True
            tg.send("⏸ 감시를 일시 중지했습니다. 다시 시작하려면 /재개")
        elif cmd in ("/resume", "/재개", "재개"):
            state["paused"] = False
            tg.send("▶️ 감시를 다시 시작합니다.")
        elif cmd in ("/start", "/help", "/도움말"):
            tg.send("명령어\n/상태 – 마지막 조회 결과\n/중지 – 감시 일시 중지\n/재개 – 감시 다시 시작\n\n감시 대상: "
                    + watch_label(cfg))


def status_text(state: dict, cfg: dict) -> str:
    r = state.get("last_result") or {}
    lines = [f"📋 감시 대상: {watch_label(cfg)}",
             f"조회 간격: {cfg['interval_min']}분 / 상태: {'일시중지' if state.get('paused') or not cfg['enabled'] else '감시 중'}"]
    if not r:
        lines.append("아직 조회 기록이 없습니다.")
        return "\n".join(lines)
    lines.append(f"마지막 조회: {r.get('checked_at', '-')}")
    if not r.get("ok"):
        lines.append(f"⚠️ 조회 실패: {r.get('error', '')}")
        return "\n".join(lines)
    for key, title in (("out", "가는 편"), ("ret", "오는 편")):
        b = r.get(key)
        if b:
            lines.append(f"{title} {b['flight'] or '(전체)'}: "
                         + (f"✅ 예약 가능 · {b['fare']} {won(b['bound_total'])}" if b["available"] else "❌ 매진"))
    if r.get("combo_total"):
        lines.append(f"왕복 합계(성인 {cfg['adults']}명): {won(r['combo_total'])}")
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# 대한항공 조회
# ----------------------------------------------------------------------------
def build_criteria(cfg: dict) -> dict:
    def ap(code):
        if code not in AIRPORTS:
            raise ValueError(f"지원하지 않는 공항 코드입니다: {code} (seat_alert.py의 AIRPORTS에 추가 필요)")
        return AIRPORTS[code]

    fam = ["INTEY2", "INTEY1", "INTPY2"]

    def bound(o, d, date):
        on, oc, oa = ap(o)
        dn, dc, da = ap(d)
        return {
            "originLocationCode": o, "originLocationCountryCode": oc, "originLocationAreaCode": oa,
            "originLocationName": on, "originLocationOperate": True,
            "destinationLocationCode": d, "destinationLocationCountryCode": dc,
            "destinationLocationAreaCode": da, "destinationLocationName": dn,
            "destinationLocationOperate": True,
            "departureDateTime": f"{date}T00:00:00.000",
            "departureCommercialFareFamilies": fam, "commercialFareFamilies": fam,
            "originLocationAirportType": "APO", "destinationLocationAirportType": "APO",
        }

    bounds = [bound(cfg["origin"], cfg["destination"], cfg["depart_date"])]
    if cfg["trip_type"] == "RT":
        bounds.append(bound(cfg["destination"], cfg["origin"], cfg["return_date"]))
    return {
        "bounds": bounds, "id": secrets.token_hex(16), "isAppStart": False, "isBestPrices": False,
        "isBonusStandby": False, "isNewCabin": False, "isUpgradeNewCabin": False,
        "cabin": "Y", "departureCabin": "Y", "arrivalCabin": "Y",
        "tripType": cfg["trip_type"], "isInternational": True, "flowType": "RE",
        "commercialFareFamilies": fam, "isUNN": False, "travelers": [f"{int(cfg['adults'])}ADT"],
        "upgradeSeat": False, "isUpgradeSeatChange": False, "currencyCode": "KRW",
        "fromSearchPage": False, "isDeepLink": False, "transitDom": "",
    }


def start_virtual_display() -> bool:
    """GitHub 서버(화면 없음)에서 '화면 있는' 크롬을 띄우기 위한 가상 화면(Xvfb)."""
    import shutil
    import subprocess
    import time
    if os.environ.get("DISPLAY"):
        return True
    if not shutil.which("Xvfb"):
        return False
    subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.environ["DISPLAY"] = ":99"
    time.sleep(1.5)
    return True


# 접속 차단을 피하기 위해 순서대로 시도하는 브라우저 실행 방식
LAUNCH_MODES = [
    {"name": "chrome-headed", "channel": "chrome", "headless": False, "args": []},
    {"name": "chrome-headed-h1", "channel": "chrome", "headless": False, "args": ["--disable-http2"]},
    {"name": "chrome-headless-h1", "channel": "chrome", "headless": True, "args": ["--disable-http2"]},
    {"name": "chromium-headless-h1", "channel": None, "headless": True, "args": ["--disable-http2"]},
]


def fetch_offers(cfg: dict) -> dict:
    """여러 실행 방식을 차례로 시도해 항공편 목록 API 응답(JSON)을 받아온다."""
    has_display = start_virtual_display()
    errors = []
    preferred = os.environ.get("LAUNCH_MODE")
    modes = [m for m in LAUNCH_MODES if not preferred or m["name"] == preferred] or LAUNCH_MODES
    for mode in modes:
        if not mode["headless"] and not has_display:
            continue
        try:
            data = _fetch_offers_once(cfg, mode)
            data["_launch_mode"] = mode["name"]
            return data
        except Exception as e:
            msg = f"{mode['name']}: {type(e).__name__}: {str(e).splitlines()[0][:160]}"
            print("[시도 실패]", msg)
            errors.append(msg)
    raise RuntimeError(" | ".join(errors) or "브라우저를 실행하지 못했습니다.")


def _fetch_offers_once(cfg: dict, mode: dict) -> dict:
    """대한항공 홈페이지를 열어 검색 조건을 넣고, 항공편 목록 API 응답(JSON)을 받아온다."""
    from playwright.sync_api import sync_playwright

    criteria = build_criteria(cfg)
    with sync_playwright() as p:
        launch = {"headless": mode["headless"],
                  "args": ["--disable-blink-features=AutomationControlled", "--lang=ko-KR"] + mode["args"]}
        if mode["channel"]:
            launch["channel"] = mode["channel"]
        browser = p.chromium.launch(**launch)
        ctx_opts = {"locale": "ko-KR", "timezone_id": "Asia/Seoul",
                    "viewport": {"width": 1400, "height": 900},
                    "extra_http_headers": {"Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"}}
        if mode["headless"]:
            ctx_opts["user_agent"] = UA  # 화면 있는 크롬은 원래 UA를 그대로 사용
        ctx = browser.new_context(**ctx_opts)
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        page = ctx.new_page()
        try:
            import random
            page.goto(KE_HOME, wait_until="domcontentloaded", timeout=60_000)
            # 사람처럼 잠시 둘러보기 (자동 접속 감지 완화)
            page.wait_for_timeout(4_000)
            for _ in range(6):
                page.mouse.move(random.randint(100, 1300), random.randint(100, 800), steps=random.randint(8, 20))
                page.wait_for_timeout(random.randint(300, 900))
            page.mouse.wheel(0, random.randint(300, 700))
            page.wait_for_timeout(1_500)
            page.mouse.wheel(0, -800)
            page.wait_for_timeout(1_500)
            page.evaluate("""c => { const s = JSON.stringify(c);
                sessionStorage.setItem('keAirSearchCriteria', s);
                sessionStorage.setItem('PrAirSearchCriteriaPrefill', s); }""", criteria)
            got: list[dict] = []

            def on_resp(r):
                if OFFERS_API in r.url and r.request.method == "POST":
                    try:
                        body = r.request.post_data or ""
                        got.append({"status": r.status, "json": r.json(), "req": body[:3000]})
                    except Exception as e:
                        got.append({"status": r.status, "json": None, "err": str(e)[:200]})

            page.on("response", on_resp)
            # 홈 화면 검색창에 조건이 채워지면 '항공편 검색' 버튼을 실제로 눌러 검색 (사람과 같은 경로)
            clicked = False
            try:
                page.reload(wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(5_000)
                btn = page.locator("kds-button[data-click-name='Book Flights_Search']").first
                txt = page.locator("#panel_0").inner_text(timeout=5_000)
                dep_md = f"{int(cfg['depart_date'][5:7])}월 {int(cfg['depart_date'][8:10])}일"
                if dep_md in txt and cfg["destination"] in page.content():
                    box = btn.bounding_box(timeout=5_000)
                    if box:
                        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=15)
                        page.wait_for_timeout(400)
                    btn.click(timeout=5_000)
                    clicked = True
            except Exception as e:
                print("[검색 버튼] 사용 못 함:", str(e).splitlines()[0][:120])
            if not clicked:
                page.goto(KE_RESULT, wait_until="domcontentloaded", timeout=60_000)
            for _ in range(90):              # 최대 90초 동안 결과 응답 대기
                if got:
                    break
                page.wait_for_timeout(1000)
            if not got:
                raise RuntimeError("항공편 목록 응답을 받지 못했습니다.")
            page.wait_for_timeout(8000)      # 추가 응답(페이지 나눔 등)까지 대기
            try:
                page_text = page.inner_text("body")[:6000]
            except Exception:
                page_text = ""
            merged: list = []
            debug = []
            for g in got:
                j = g.get("json") or {}
                offs = ((j.get("data") or {}).get("airOffers")) or []
                merged.extend(offs if isinstance(offs, list) else [])
                raw = json.dumps(j, ensure_ascii=False)
                debug.append({
                    "http": g["status"], "offers": len(offs) if isinstance(offs, list) else -1,
                    "top": list(j.keys())[:10], "data_keys": list((j.get("data") or {}).keys())[:15],
                    "segs": sorted(set(re.findall(r"SEG-[A-Z0-9]+-[A-Z]{6}-\d{4}-\d{2}-\d{2}-\d{4}", raw)))[:40],
                    "statuses": sorted(set(re.findall(r'"status":\s*\{\s*"value":\s*"(\w+)"', raw))),
                    "errors": (str(j.get("errors") or j.get("warnings") or "")[:400]),
                    "head": raw[:600], "req": g.get("req", "")[:1500], "err": g.get("err"),
                })
            if all(g["status"] != 200 for g in got):
                raise RuntimeError(f"항공편 조회 응답 오류 (HTTP {got[0]['status']})")
            # 가짜 응답 감지: 요청한 날짜의 항공편이 하나도 없으면 자동 접속으로 감지된 것
            all_segs = {s for d in debug for s in d["segs"]}
            if all_segs and not any(f"-{cfg['depart_date']}-" in s for s in all_segs):
                raise RuntimeError("대한항공이 자동 접속을 감지해 가짜 결과를 보냈습니다 "
                                   f"(요청 {cfg['depart_date']}, 응답 {sorted(all_segs)[0][-15:-5]})")
            return {"data": {"airOffers": merged}, "_debug": debug, "_clicked": clicked,
                    "_page": re.sub(r"\s+", " ", page_text)[:3000]}
        except Exception:
            try:
                page.screenshot(path=str(DEBUG_SHOT), full_page=False)
            except Exception:
                pass
            raise
        finally:
            browser.close()


SEG_RE = re.compile(r"SEG-([A-Z0-9]{2}\d{1,4})-([A-Z]{3})([A-Z]{3})-(\d{4}-\d{2}-\d{2})-(\d{4})")


def seg(fid: str):
    m = SEG_RE.match(fid or "")
    if not m:
        return None
    no, o, d, date, hm = m.groups()
    return {"no": no, "from": o, "to": d, "date": date, "time": f"{hm[:2]}:{hm[2:]}"}


def fare_name(code: str | None) -> str:
    if not code:
        return ""
    for k, v in FARE_NAMES.items():
        if k in code[-3:]:
            return v
    return code


def first_total(prices: dict | None):
    try:
        return prices["totalPrices"][0]["total"]
    except Exception:
        return None


def parse_offers(data: dict, cfg: dict) -> dict:
    """API 응답에서 지정 항공편(가는 편/오는 편)의 예약 가능 여부와 최저 운임을 뽑는다.

    대한항공 API는 왕복 '조합(offer)' 단위로 결과를 주며, 각 offer에 status(soldOut 여부)와
    구간(bound)별 운임이 들어 있다. 성인 N명으로 검색했으므로 soldOut이 아닌 offer는
    N명 모두 예약 가능한 조합이다.
    """
    offers = ((data or {}).get("data") or {}).get("airOffers") or []
    if not isinstance(offers, list):
        raise RuntimeError("항공편 목록 형식이 예상과 다릅니다.")

    want = [cfg["out_flight"], cfg["ret_flight"] if cfg["trip_type"] == "RT" else None]
    best = [None, None]          # 구간별 최저 운임(예약 가능)
    seen = [set(), set()]        # 구간별 응답에 나타난 편명
    combo_total = None
    cheapest_any = None

    for off in offers:
        status = ((off.get("status") or {}).get("value") or "").lower()
        available = status not in ("soldout", "sold_out", "unavailable")
        for item in off.get("offerItems") or []:
            bounds = ((item.get("air") or {}).get("bounds")) or []
            nums = []
            for i, b in enumerate(bounds[:2]):
                segs = [seg(f.get("id")) for f in b.get("flights") or []]
                segs = [s for s in segs if s]
                no = "+".join(s["no"] for s in segs)
                nums.append(no)
                seen[i].add(no)
                if not available:
                    continue
                if want[i] and no != want[i]:
                    continue
                total = first_total(b.get("prices"))
                quota = min([f.get("quota") for f in b.get("flights") or [] if isinstance(f.get("quota"), int)] or [None]) \
                    if any(isinstance(f.get("quota"), int) for f in b.get("flights") or []) else None
                cand = {"flight": no, "time": segs[0]["time"] if segs else "", "bound_total": total,
                        "fare": fare_name(b.get("fareFamilyCode")), "quota": quota}
                if total is not None and (best[i] is None or total < best[i]["bound_total"]):
                    best[i] = cand
            if not available:
                continue
            tot = first_total(item.get("prices"))
            ok_out = not want[0] or (len(nums) > 0 and nums[0] == want[0])
            ok_ret = not want[1] or (len(nums) > 1 and nums[1] == want[1])
            if tot is not None and ok_out and ok_ret and (combo_total is None or tot < combo_total):
                combo_total = tot
            if tot is not None and (cheapest_any is None or tot < cheapest_any):
                cheapest_any = tot

    result = {"ok": True, "offers": len(offers), "combo_total": combo_total, "cheapest_any": cheapest_any}
    for i, key in enumerate(("out", "ret")):
        if i == 1 and cfg["trip_type"] != "RT":
            continue
        b = best[i]
        result[key] = {
            "flight": want[i] or "",
            "available": b is not None,
            "bound_total": b["bound_total"] if b else None,
            "fare": b["fare"] if b else "",
            "time": b["time"] if b else "",
            "quota": b["quota"] if b else None,
            "listed": (want[i] in seen[i]) if want[i] else True,
        }
    return result


def is_target_met(res: dict, cfg: dict) -> bool:
    keys = [k for k, f in (("out", cfg["out_flight"]), ("ret", cfg["ret_flight"]))
            if f and k in res]
    if not keys:  # 편명을 지정하지 않으면 '아무 조합이나 예약 가능'
        return res.get("cheapest_any") is not None
    flags = [res[k]["available"] for k in keys]
    return all(flags) if cfg["alert_when"] == "all" else any(flags)


# ----------------------------------------------------------------------------
# 실행 흐름
# ----------------------------------------------------------------------------
def gate(state: dict, cfg: dict, force: bool) -> bool:
    """이번 실행에서 실제 조회를 할지 판단 (간격·일시중지·기간 종료)."""
    if not cfg["enabled"] or state.get("paused"):
        print("감시 꺼짐/일시중지 – 조회 생략")
        return False
    last_date = cfg.get("return_date") if cfg["trip_type"] == "RT" else cfg.get("depart_date")
    try:
        if last_date and dt.date.fromisoformat(cfg["depart_date"]) < now().date():
            print("출발일이 지났습니다 – 조회 생략")
            return False
    except ValueError:
        pass
    if force:
        return True
    last = parse_iso(state.get("last_check"))
    if last and (now() - last).total_seconds() < cfg["interval_min"] * 60 - 90:
        print(f"아직 조회 간격({cfg['interval_min']}분)이 지나지 않음 – 생략")
        return False
    return True


def alert_message(res: dict, cfg: dict) -> str:
    lines = ["🔔 좌석이 생겼습니다!", watch_label(cfg), ""]
    for key, title in (("out", "가는 편"), ("ret", "오는 편")):
        b = res.get(key)
        if not b:
            continue
        if b["available"]:
            extra = f" (잔여 {b['quota']}석)" if b.get("quota") not in (None, 0) and b["quota"] < 9 else ""
            lines.append(f"✅ {title} {b['flight'] or ''} {b['time']} – {b['fare']} {won(b['bound_total'])}{extra}")
        else:
            lines.append(f"❌ {title} {b['flight'] or ''} – 매진")
    if res.get("combo_total"):
        lines.append(f"\n💰 왕복 합계(성인 {cfg['adults']}명): {won(res['combo_total'])}")
    lines.append("\n👉 대한항공 앱/홈페이지에서 바로 예약하세요. 좌석은 금방 사라질 수 있습니다.")
    return "\n".join(lines)


def run_check(state: dict, cfg: dict, tg: Telegram) -> None:
    t = now()
    state["last_check"] = iso(t)
    try:
        data = fetch_offers(cfg)
        res = parse_offers(data, cfg)
        res["checked_at"] = iso(t)
        res["launch_mode"] = data.get("_launch_mode")
        res["search_clicked"] = data.get("_clicked")
        state["debug"] = {"responses": data.get("_debug"), "page": data.get("_page"), "at": iso(t)}
        met = is_target_met(res, cfg)
        res["target_met"] = met
        state["last_result"] = res
        state["fail_count"] = 0
        prev_met = state.get("target_met", False)
        last_alert = parse_iso(state.get("last_alert"))
        if met:
            repeat = cfg["repeat_alert_min"]
            if (not prev_met) or (repeat and (not last_alert or (t - last_alert).total_seconds() >= repeat * 60)):
                tg.send(alert_message(res, cfg))
                state["last_alert"] = iso(t)
        elif prev_met:
            tg.send("😢 다시 매진되었습니다.\n" + watch_label(cfg))
        state["target_met"] = met
        print(json.dumps(res, ensure_ascii=False))
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        traceback.print_exc()
        state["fail_count"] = state.get("fail_count", 0) + 1
        state["last_result"] = {"ok": False, "error": err[:300], "checked_at": iso(t)}
        n = state["fail_count"]
        if n == 3 or (n > 3 and n % 12 == 0):
            tg.send(f"⚠️ 조회가 {n}회 연속 실패했습니다.\n{err[:300]}\n\n대한항공 홈페이지 접속이 막혔거나 화면 구조가 바뀌었을 수 있습니다.")
            tg.send_photo(DEBUG_SHOT, "실패 당시 화면")

    hist = state.setdefault("history", [])
    r = state["last_result"]
    hist.append({"t": r.get("checked_at"), "ok": r.get("ok"), "met": r.get("target_met"),
                 "ret": (r.get("ret") or {}).get("available"), "out": (r.get("out") or {}).get("available"),
                 "total": r.get("combo_total")})
    del hist[:-60]

    # 하루 1회 요약 (설정한 시각)
    h = cfg.get("daily_report_hour")
    if h is not None and t.hour == int(h) and state.get("last_daily") != t.date().isoformat():
        state["last_daily"] = t.date().isoformat()
        tg.send("☀️ 일일 요약\n" + status_text(state, cfg))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate", action="store_true", help="명령 처리 후 조회 여부만 판단")
    ap.add_argument("--force", action="store_true", help="간격과 관계없이 조회")
    args = ap.parse_args()

    cfg = load_config()
    state = load_json(STATE_FILE, {})
    state["config_snapshot"] = cfg
    tg = Telegram(state)

    if args.gate:
        # 텔레그램 연결 진단 (상태 파일에 기록되어 설정 화면/점검에 사용)
        diag = {"token_set": bool(tg.token), "chat_id_set": bool(tg.chat_id)}
        if tg.token:
            me = tg._call("getMe") or {}
            diag["token_ok"] = bool(me.get("ok"))
            diag["bot"] = (me.get("result") or {}).get("username")
            if not me.get("ok"):
                diag["error"] = str(me.get("description") or "응답 없음")[:120]
        state["telegram"] = diag
        print("[telegram]", diag)
        handle_commands(tg, state, cfg)
        due = gate(state, cfg, args.force or os.environ.get("FORCE") == "true")
        save_state(state)
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a") as f:
                f.write(f"run={'true' if due else 'false'}\n")
        print("run =", due)
        return 0

    run_check(state, cfg, tg)
    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
