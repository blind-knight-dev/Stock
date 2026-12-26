#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
주식 매매 타이밍 대시보드 — 정적 데이터 생성기 (GitHub Actions / 로컬 공용)

실행:
    python3 scripts/update_data.py                 # 전체 갱신 (대시보드 + 전 종목)
    python3 scripts/update_data.py --only GOOGL,005930.KS   # 특정 종목만 다시 계산
    python3 scripts/update_data.py --skip-symbols  # 매크로·심리·실적 요약만 갱신

출력:
    data/dashboard.json          — 요약(거시·심리·실적·공포탐욕·종목 목록)
    data/symbols/<FILE>.json     — 종목별 1d/1wk/1mo 분석 + 차트 봉 데이터
    data/history.json            — 확대 모달용 장기 시계열(그래프 클릭 시 지연 로드)

외부 데이터 소스(전부 공개 API, 키·계정 불필요):
    - Naver Finance 일봉/해외지수/해외종목 (api.finance.naver.com, api.stock.naver.com)
    - Naver 환율 (USD/KRW)
    - US Treasury 일별 국채 수익률 CSV (미 10년물 — 1990년부터 연도별)
    - Cboe VIX 공식 이력 CSV (1990년~) / Naver .VIX 폴백
    - CoinGecko 비트코인 일별 시세 (USD, 최근 365일)
    - blockchain.info market-price (비트코인 올타임 일별, 2010년~)
    - alternative.me Crypto Fear & Greed (limit=0 전체)
    - CNN Business Fear & Greed (production.dataviz.cnn.io)
    - KOSPI Monitor 요약 JSON (VKOSPI 보강, 실패 시 KRX 확인값 폴백)
    - Yahoo Finance (Naver에서 못 찾는 해외 심볼 폴백 — 429 잦음)

모든 소스는 실패 시 ① 만료된 캐시(stale) → ② 내장 폴백 상수 순서로 안전하게 내려간다.
캐시는 .cache/stock/ 에 저장되며 저장소에는 커밋하지 않는다(.gitignore).
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

KST = timezone(timedelta(hours=9))

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SYMBOLS_DIR = DATA_DIR / "symbols"
CACHE_DIR = Path(os.environ.get("STOCK_CACHE_DIR", str(ROOT / ".cache" / "stock")))
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# 차트에 담는 최대 봉 수 (앞선 지표 계산은 전체 봉으로 수행 후 마지막 N봉만 출력)
# 1wk·1mo는 올타임(API 제공 시작~현재) 전부를 담고, 일봉만 최근 500봉(약 2년)으로 제한한다.
BAR_CAP = {"1d": 500, "1wk": 2400, "1mo": 900}
FG_MARKETS = ["nasdaq", "kospi", "kosdaq", "dji", "crypto"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://stock.naver.com/",
}


def now_kst() -> datetime:
    return datetime.now(KST)


def today_str() -> str:
    return now_kst().strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# 기본 종목 목록 / 표시 이름
# ---------------------------------------------------------------------------

DEFAULT_CHIPS = [
    {"symbol": "GOOGL", "name": "알파벳 Class A", "market": "US"},
    {"symbol": "005930.KS", "name": "삼성전자", "market": "KR"},
    {"symbol": "000660.KS", "name": "SK하이닉스", "market": "KR"},
    {"symbol": "229200.KS", "name": "KODEX 코스닥150", "market": "KR"},
    {"symbol": "042700.KS", "name": "한미반도체", "market": "KR"},
    {"symbol": "001820.KS", "name": "삼화콘덴서", "market": "KR"},
    {"symbol": "NVDA", "name": "엔비디아", "market": "US"},
]

# 갱신 대상 종목(전체 목록). 게시판(chips)과 검색 디렉터리도 이 목록을 쓴다.
SYMBOLS: List[Dict[str, str]] = [
    {"symbol": "GOOGL", "name": "알파벳 Class A", "market": "US"},
    {"symbol": "005930.KS", "name": "삼성전자", "market": "KR"},
    {"symbol": "000660.KS", "name": "SK하이닉스", "market": "KR"},
    {"symbol": "229200.KS", "name": "KODEX 코스닥150", "market": "KR"},
    {"symbol": "042700.KS", "name": "한미반도체", "market": "KR"},
    {"symbol": "001820.KS", "name": "삼화콘덴서", "market": "KR"},
    {"symbol": "NVDA", "name": "엔비디아", "market": "US"},
    {"symbol": "MSFT", "name": "마이크로소프트", "market": "US"},
    {"symbol": "META", "name": "메타", "market": "US"},
    {"symbol": "AMZN", "name": "아마존", "market": "US"},
    {"symbol": "AAPL", "name": "애플", "market": "US"},
    {"symbol": "TSLA", "name": "테슬라", "market": "US"},
    {"symbol": "AVGO", "name": "브로드컴", "market": "US"},
    {"symbol": "ORCL", "name": "오라클", "market": "US"},
    {"symbol": "QQQ", "name": "Invesco QQQ (나스닥100)", "market": "US"},
    {"symbol": "^KS11", "name": "코스피 지수", "market": "KR"},
    {"symbol": "^KQ11", "name": "코스닥 지수", "market": "KR"},
    {"symbol": "^IXIC", "name": "나스닥 종합지수", "market": "US"},
    {"symbol": "^GSPC", "name": "S&P 500 지수", "market": "US"},
]

SYMBOL_DISPLAY_NAMES = {
    "GOOGL": ("알파벳 Class A", "나스닥 증권거래소", "US"),
    "005930.KS": ("삼성전자", "KRX 코스피", "KR"),
    "000660.KS": ("SK하이닉스", "KRX 코스피", "KR"),
    "229200.KS": ("KODEX 코스닥150", "KRX 코스피(ETF)", "KR"),
    "042700.KS": ("한미반도체", "KRX 코스피", "KR"),
    "001820.KS": ("삼화콘덴서", "KRX 코스피", "KR"),
    "NVDA": ("엔비디아", "나스닥 증권거래소", "US"),
    "AAPL": ("애플", "나스닥 증권거래소", "US"),
    "MSFT": ("마이크로소프트", "나스닥 증권거래소", "US"),
    "TSLA": ("테슬라", "나스닥 증권거래소", "US"),
    "AMZN": ("아마존", "나스닥 증권거래소", "US"),
    "META": ("메타 플랫폼스", "나스닥 증권거래소", "US"),
    "AVGO": ("브로드컴", "나스닥 증권거래소", "US"),
    "ORCL": ("오라클", "뉴욕 증권거래소", "US"),
    "QQQ": ("Invesco QQQ (나스닥100)", "나스닥", "US"),
    "^KS11": ("코스피 지수", "KRX 코스피", "KR"),
    "^KQ11": ("코스닥 지수", "KRX 코스닥", "KR"),
    "^IXIC": ("나스닥 종합지수", "나스닥", "US"),
    "^GSPC": ("S&P 500", "뉴욕 증권거래소", "US"),
    "BTC-USD": ("비트코인", "CoinGecko", "US"),
}

EXCHANGE_MAP = {
    "NMS": "나스닥 증권거래소",
    "NGM": "나스닥 글로벌",
    "NYQ": "뉴욕 증권거래소",
    "PCX": "NYSE Arca",
    "KSC": "KRX 코스피",
    "KOE": "KRX 코스닥",
    "INDEX": "지수",
}

US_NAVER_CODES = {
    "GOOGL": "GOOGL.O",
    "GOOG": "GOOG.O",
    "NVDA": "NVDA.O",
    "AAPL": "AAPL.O",
    "MSFT": "MSFT.O",
    "TSLA": "TSLA.O",
    "AMZN": "AMZN.O",
    "META": "META.O",
    "QQQ": "QQQ.O",
    "NFLX": "NFLX.O",
    "AMD": "AMD.O",
    "AVGO": "AVGO.O",
    "PLTR": "PLTR.O",
    "ORCL": "ORCL.N",
}


def symbol_file(symbol: str) -> str:
    """종목 심볼 → data/symbols/ 아래 파일 이름 (예: 005930.KS → 005930_KS.json)."""
    return re.sub(r"[^A-Za-z0-9]+", "_", symbol.upper()).strip("_") + ".json"


# ---------------------------------------------------------------------------
# 파일 캐시 (요청 간 공유 · 동시 쓰기 안전)
# ---------------------------------------------------------------------------

def _cache_path(key: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", key)
    return CACHE_DIR / f"{safe}.json"


def _cache_load(key: str) -> Optional[Dict[str, Any]]:
    path = _cache_path(key)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "ts" in raw:
            return raw
    except Exception:
        return None
    return None


def _cache_read(key: str, ttl: int) -> Optional[Any]:
    raw = _cache_load(key)
    if raw is not None and time.time() - raw.get("ts", 0) <= ttl:
        return raw.get("data")
    return None


def _cache_read_stale(key: str) -> Optional[Any]:
    raw = _cache_load(key)
    return raw.get("data") if raw is not None else None


def _cache_write(key: str, data: Any) -> None:
    path = _cache_path(key)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(
            json.dumps({"ts": time.time(), "data": data}, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        tmp.replace(path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def _filter_days(bars: List[Dict[str, Any]], days: int) -> List[Dict[str, Any]]:
    """ascending 일봉 목록에서 최근 `days`(달력일)만 잘라 낸다."""
    if not bars:
        return bars
    cutoff = (now_kst().date() - timedelta(days=days)).strftime("%Y-%m-%d")
    out = [b for b in bars if b["d"] >= cutoff]
    return out or bars[-1:]


# ---------------------------------------------------------------------------
# 시세 수집 — Naver 국내 일봉
# ---------------------------------------------------------------------------

def fetch_naver_kr_daily(code: str, days: int = 800, ttl: int = 240) -> List[Dict[str, Any]]:
    """Naver siseJson 일봉. 캐시는 한 종목당 최장 구간(span) 하나만 유지하고 요청 일수만큼 잘라 쓴다."""
    cache_key = f"nkr2_{code}"
    raw = _cache_load(cache_key)
    data = raw.get("data") if raw else None
    fresh = raw is not None and time.time() - raw.get("ts", 0) <= ttl
    if data and fresh and int(data.get("span", 0)) >= days:
        return _filter_days(data["bars"], days)

    span = max(days, int(data.get("span", 0)) if data else 0)
    end_dt = now_kst().date() + timedelta(days=1)
    start_dt = end_dt - timedelta(days=span)
    url = (
        "https://api.finance.naver.com/siseJson.naver"
        f"?symbol={requests.utils.quote(code)}&requestType=1"
        f"&startTime={start_dt.strftime('%Y%m%d')}&endTime={end_dt.strftime('%Y%m%d')}&timeframe=day"
    )
    try:
        r = requests.get(url, headers=HEADERS, timeout=6)
        r.raise_for_status()
        rows = ast.literal_eval(r.text.strip())
        bars: List[Dict[str, Any]] = []
        for row in rows[1:]:
            if len(row) < 6:
                continue
            ds = str(row[0]).strip()
            if len(ds) != 8 or not ds.isdigit():
                continue
            o, h, l, c, v = row[1], row[2], row[3], row[4], row[5]
            if None in (o, h, l, c):
                continue
            try:
                o, h, l, c = float(o), float(h), float(l), float(c)
            except Exception:
                continue
            if min(o, h, l, c) <= 0:
                continue  # 소스의 휴일·오류 행(0값) 제외
            bars.append({
                "d": f"{ds[:4]}-{ds[4:6]}-{ds[6:8]}",
                "o": o, "h": h, "l": l, "c": c, "v": int(v or 0),
            })
        if bars:
            _cache_write(cache_key, {"span": span, "bars": bars})
            return _filter_days(bars, days)
    except Exception:
        pass
    if data and data.get("bars"):
        return _filter_days(data["bars"], days)  # 만료 캐시(stale)로 폴백
    raise RuntimeError(f"Naver 국내 일봉 조회 실패: {code}")


# ---------------------------------------------------------------------------
# 시세 수집 — Naver 해외 종목/지수 일봉
# ---------------------------------------------------------------------------

def fetch_naver_foreign_daily(reuters_code: str, is_index: bool = False, days: int = 800, ttl: int = 240) -> List[Dict[str, Any]]:
    cache_key = f"nfg2_{'i' if is_index else 's'}_{reuters_code}"
    raw = _cache_load(cache_key)
    data = raw.get("data") if raw else None
    fresh = raw is not None and time.time() - raw.get("ts", 0) <= ttl
    if data and fresh and int(data.get("span", 0)) >= days:
        return _filter_days(data["bars"], days)

    span = max(days, int(data.get("span", 0)) if data else 0)
    end_dt = now_kst().date() + timedelta(days=1)
    start_dt = end_dt - timedelta(days=span)
    kind = "index" if is_index else "item"
    url = (
        f"https://api.stock.naver.com/chart/foreign/{kind}/{requests.utils.quote(reuters_code)}/day"
        f"?startDateTime={start_dt.strftime('%Y%m%d')}0000&endDateTime={end_dt.strftime('%Y%m%d')}0000"
    )
    try:
        r = requests.get(url, headers=HEADERS, timeout=6)
        r.raise_for_status()
        arr = r.json()
        bars: List[Dict[str, Any]] = []
        if isinstance(arr, list):
            for it in arr:
                ds = str(it.get("localDate", "")).strip()
                if len(ds) != 8:
                    continue
                c = it.get("closePrice")
                if c is None:
                    continue
                o = it.get("openPrice", c)
                h = it.get("highPrice", c)
                l = it.get("lowPrice", c)
                v = it.get("accumulatedTradingVolume", 0)
                try:
                    o, h, l, c = float(o if o is not None else c), float(h if h is not None else c), float(l if l is not None else c), float(c)
                except Exception:
                    continue
                if min(o, h, l, c) <= 0:
                    continue  # 소스의 휴일·오류 행(0값) 제외
                bars.append({
                    "d": f"{ds[:4]}-{ds[4:6]}-{ds[6:8]}",
                    "o": o, "h": h, "l": l, "c": c, "v": int(v or 0),
                })
        if bars:
            _cache_write(cache_key, {"span": span, "bars": bars})
            return _filter_days(bars, days)
    except Exception:
        pass
    if data and data.get("bars"):
        return _filter_days(data["bars"], days)
    raise RuntimeError(f"Naver 해외 일봉 조회 실패: {reuters_code}")


# ---------------------------------------------------------------------------
# 시세 수집 — 비트코인(CoinGecko) / USD-KRW(Naver 환율) / 미 국채 10년물
# ---------------------------------------------------------------------------

def fetch_btc_usd_daily(days: int = 365, ttl: int = 600) -> List[Dict[str, Any]]:
    """CoinGecko 무료 API 비트코인 USD 일별 종가 (최대 365일). Yahoo 429 대체 소스."""
    cache_key = "cg_btc_usd_v1"
    raw = _cache_load(cache_key)
    data = raw.get("data") if raw else None
    fresh = raw is not None and time.time() - raw.get("ts", 0) <= ttl
    if data and fresh and int(data.get("span", 0)) >= min(days, 365):
        return _filter_days(data["bars"], days)

    span = min(max(days, 30), 365)
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/coins/bitcoin/market_chart",
            params={"vs_currency": "usd", "days": span, "interval": "daily"},
            headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"},
            timeout=8,
        )
        r.raise_for_status()
        prices = r.json().get("prices") or []
        bars: List[Dict[str, Any]] = []
        for ts_ms, val in prices:
            try:
                d = datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=KST).strftime("%Y-%m-%d")
                p = round(float(val), 2)
            except Exception:
                continue
            if bars and bars[-1]["d"] == d:
                bars[-1]["c"] = p
                bars[-1]["h"] = max(bars[-1]["h"], p)
                bars[-1]["l"] = min(bars[-1]["l"], p)
                continue
            bars.append({"d": d, "o": p, "h": p, "l": p, "c": p, "v": 0})
        if bars:
            _cache_write(cache_key, {"span": span, "bars": bars})
            return _filter_days(bars, days)
    except Exception:
        pass
    if data and data.get("bars"):
        return _filter_days(data["bars"], days)
    raise RuntimeError("CoinGecko 비트코인 시세 조회 실패")


def fetch_usdkrw(ttl: int = 600) -> Dict[str, Any]:
    """Naver 환율 API USD/KRW 최근 고시 (Yahoo KRW=X 429 대체 소스)."""
    cache_key = "naver_fx_usdkrw_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    try:
        r = requests.get(
            "https://m.stock.naver.com/front-api/marketIndex/prices",
            params={"category": "exchange", "reutersCode": "FX_USDKRW"},
            headers=HEADERS,
            timeout=6,
        )
        r.raise_for_status()
        res = r.json().get("result") or []
        if not res:
            raise RuntimeError("빈 응답")

        def num(s: Any) -> float:
            return float(str(s).replace(",", ""))

        cur = res[0]
        price = num(cur["closePrice"])
        prev_p = num(res[1]["closePrice"]) if len(res) > 1 else price
        chg = price - prev_p
        pct = (chg / prev_p * 100.0) if prev_p else 0.0
        data = {
            "price": round(price, 2), "prev": round(prev_p, 2),
            "chg": round(chg, 2), "pct": round(pct, 2),
            "date": str(cur.get("localTradedAt") or ""),
        }
        _cache_write(cache_key, data)
        return data
    except Exception:
        stale = _cache_read_stale(cache_key)
        if stale:
            out = dict(stale)
            out["stale"] = True
            return out
        return {"price": 0.0, "prev": 0.0, "chg": 0.0, "pct": 0.0, "date": "", "error": True}


def fetch_treasury_10y(ttl: int = 1800) -> List[Dict[str, Any]]:
    """미 재무부(US Treasury) 일별 국채 수익률 곡선 CSV의 10년물 금리."""
    cache_key = "ust_10y_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    year = now_kst().year
    url = (
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
        f"&field_tdr_date_value={year}&page&_format=csv"
    )
    try:
        r = requests.get(url, headers={**HEADERS, "Referer": "https://home.treasury.gov/"}, timeout=7)
        r.raise_for_status()
        lines = [ln.strip() for ln in r.text.splitlines() if ln.strip()]
        header = [h.strip().strip('"') for h in lines[0].split(",")]
        idx = header.index("10 Yr")
        bars: List[Dict[str, Any]] = []
        for ln in lines[1:]:
            parts = [p.strip().strip('"') for p in ln.split(",")]
            if len(parts) <= idx:
                continue
            try:
                dt = datetime.strptime(parts[0], "%m/%d/%Y")
                val = float(parts[idx])
            except Exception:
                continue
            bars.append({"d": dt.strftime("%Y-%m-%d"), "o": val, "h": val, "l": val, "c": val, "v": 0})
        bars.sort(key=lambda x: x["d"])
        if bars:
            _cache_write(cache_key, bars)
            return bars
    except Exception:
        pass
    stale = _cache_read_stale(cache_key)
    return stale or []


def fetch_treasury_10y_year(year: int, ttl: Optional[int] = None) -> List[List[Any]]:
    """미 재무부 일별 국채 수익률 곡선 CSV — 특정 연도 전체의 10년물 금리 [[YYYY-MM-DD, val], ...].

    지나간 연도는 값이 바뀌지 않으므로 30일 캐시, 올해만 하루 캐시 → 매일 갱신은 올해분 1회 요청만 한다.
    """
    if ttl is None:
        ttl = 86400 if year >= now_kst().year else 30 * 86400
    cache_key = f"ust_10y_y_{year}_v2"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    url = (
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
        f"&field_tdr_date_value={year}&page&_format=csv"
    )
    try:
        r = requests.get(url, headers={**HEADERS, "Referer": "https://home.treasury.gov/"}, timeout=8)
        r.raise_for_status()
        lines = [ln.strip() for ln in r.text.splitlines() if ln.strip()]
        header = [h.strip().strip('"') for h in lines[0].split(",")]
        idx = header.index("10 Yr")
        out: List[List[Any]] = []
        for ln in lines[1:]:
            parts = [p.strip().strip('"') for p in ln.split(",")]
            if len(parts) <= idx:
                continue
            try:
                dt = datetime.strptime(parts[0], "%m/%d/%Y")
                val = float(parts[idx])
            except Exception:
                continue
            out.append([dt.strftime("%Y-%m-%d"), val])
        out.sort(key=lambda x: x[0])
        if out:
            _cache_write(cache_key, out)
            return out
    except Exception:
        pass
    return _cache_read_stale(cache_key) or []


def fetch_treasury_10y_range(start_year: int, end_year: int) -> List[List[Any]]:
    """여러 해의 미 재무부 10년물 일별 금리를 병렬 수집해 날짜 오름차순으로 합친다."""
    years = list(range(start_year, end_year + 1))
    merged: Dict[str, float] = {}
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(years)))) as ex:
        futs = {ex.submit(fetch_treasury_10y_year, y): y for y in years}
        for fut in as_completed(futs):
            try:
                for d, v in fut.result():
                    merged[str(d)] = float(v)
            except Exception:
                continue
    return [[d, merged[d]] for d in sorted(merged)]


# ---------------------------------------------------------------------------
# 시세 수집 — Yahoo 폴백
# ---------------------------------------------------------------------------

def fetch_yahoo_daily(symbol: str, rng: str = "2y", ttl: int = 300) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cache_key = f"yfd_{symbol}_{rng}"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached["bars"], cached["meta"]
    last_err: Optional[Exception] = None
    for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
        try:
            url = f"https://{host}/v8/finance/chart/{requests.utils.quote(symbol)}?interval=1d&range={rng}"
            r = requests.get(url, headers=HEADERS, timeout=6)
            if r.status_code == 429:
                last_err = RuntimeError("yahoo 429")
                continue
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            meta = res.get("meta", {})
            ts_list = res.get("timestamp") or []
            q = (res.get("indicators", {}).get("quote") or [{}])[0]
            opens = q.get("open") or []
            highs = q.get("high") or []
            lows = q.get("low") or []
            closes = q.get("close") or []
            vols = q.get("volume") or []
            bars: List[Dict[str, Any]] = []
            for i, ts in enumerate(ts_list):
                c = closes[i] if i < len(closes) else None
                o = opens[i] if i < len(opens) else None
                h = highs[i] if i < len(highs) else None
                l = lows[i] if i < len(lows) else None
                v = vols[i] if i < len(vols) else 0
                if None in (o, h, l, c):
                    continue
                bars.append({
                    "d": time.strftime("%Y-%m-%d", time.gmtime(ts + 32400)),
                    "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": int(v or 0),
                })
            if bars:
                out_meta = {
                    "regularMarketPrice": meta.get("regularMarketPrice"),
                    "chartPreviousClose": meta.get("chartPreviousClose"),
                    "shortName": meta.get("shortName"),
                    "exchangeName": meta.get("exchangeName"),
                    "currency": meta.get("currency"),
                }
                _cache_write(cache_key, {"bars": bars, "meta": out_meta})
                return bars, out_meta
        except Exception as e:
            last_err = e
    stale = _cache_read_stale(cache_key)
    if stale:
        return stale["bars"], stale["meta"]
    raise last_err or RuntimeError(f"failed to fetch {symbol}")


# ---------------------------------------------------------------------------
# 심볼 → 일봉 라우팅
# ---------------------------------------------------------------------------

def fetch_daily_bars(symbol: str, days: int = 800) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
    """Fetch daily OHLCV bars preferring Naver Finance (fast, reliable) with Yahoo fallback."""
    sym_u = symbol.upper().strip()

    if sym_u == "BTC-USD":
        return fetch_btc_usd_daily(min(days, 365)), {"currency": "USD", "shortName": "비트코인", "exchangeName": "CRYPTO"}, "CoinGecko 비트코인 일봉"

    # Korean indices
    if sym_u == "^KS11":
        return fetch_naver_kr_daily("KOSPI", days), {"currency": "KRW", "shortName": "코스피", "exchangeName": "KSC"}, "네이버 금융(코스피 일봉)"
    if sym_u == "^KQ11":
        return fetch_naver_kr_daily("KOSDAQ", days), {"currency": "KRW", "shortName": "코스닥", "exchangeName": "KOE"}, "네이버 금융(코스닥 일봉)"

    # Global indices via Naver foreign index
    idx_map = {
        "^IXIC": (".IXIC", "나스닥 종합", "USD"),
        "^GSPC": (".INX", "S&P 500", "USD"),
        "^DJI": (".DJI", "다우존스", "USD"),
        "^VIX": (".VIX", "CBOE VIX", "USD"),
    }
    if sym_u in idx_map:
        nc, nm, cur = idx_map[sym_u]
        bars = fetch_naver_foreign_daily(nc, is_index=True, days=days)
        if bars:
            return bars, {"currency": cur, "shortName": nm, "exchangeName": "INDEX"}, "네이버 금융(해외지수 일봉)"

    # Korean stock/ETF (e.g., 005930.KS, 005930.KQ, 005930)
    m_kr = re.match(r"^(\d{6})(?:\.(KS|KQ))?$", sym_u)
    if m_kr:
        code = m_kr.group(1)
        bars = fetch_naver_kr_daily(code, days)
        if bars:
            ex = "KOE" if m_kr.group(2) == "KQ" else "KSC"
            return bars, {"currency": "KRW", "exchangeName": ex}, "네이버 금융(국내종목 일봉)"

    # US / foreign stock via Naver foreign item
    if not sym_u.startswith("^") and "=" not in sym_u and "-" not in sym_u:
        candidates = []
        if sym_u in US_NAVER_CODES:
            candidates.append(US_NAVER_CODES[sym_u])
        candidates.extend([f"{sym_u}.O", f"{sym_u}.N", f"{sym_u}.K"])
        seen = set()
        for rc in candidates:
            if rc in seen:
                continue
            seen.add(rc)
            try:
                bars = fetch_naver_foreign_daily(rc, is_index=False, days=days)
                if len(bars) >= 30:
                    return bars, {"currency": "USD", "exchangeName": "NMS"}, "네이버 금융(해외종목 일봉)"
            except Exception:
                continue

    # Yahoo fallback (DXY, TNX, KRW=X, etc.)
    rng = "2y" if days <= 800 else "5y"
    bars, meta = fetch_yahoo_daily(sym_u, rng=rng, ttl=300)
    return bars, meta, "Yahoo Finance 일봉"


# ---------------------------------------------------------------------------
# 기술적 지표
# ---------------------------------------------------------------------------

def resample_bars(bars: List[Dict[str, Any]], interval: str) -> List[Dict[str, Any]]:
    if interval == "1d" or not bars:
        return bars
    buckets: List[Dict[str, Any]] = []
    cur_key = None
    cur: Optional[Dict[str, Any]] = None
    for b in bars:
        dt = datetime.strptime(b["d"], "%Y-%m-%d")
        if interval == "1wk":
            iso = dt.isocalendar()
            key = f"{iso[0]}-W{iso[1]:02d}"
        else:
            key = f"{dt.year}-{dt.month:02d}"
        if key != cur_key:
            if cur is not None:
                buckets.append(cur)
            cur_key = key
            cur = {"d": b["d"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]}
        else:
            assert cur is not None
            cur["d"] = b["d"]
            cur["h"] = max(cur["h"], b["h"])
            cur["l"] = min(cur["l"], b["l"])
            cur["c"] = b["c"]
            cur["v"] += b["v"]
    if cur is not None:
        buckets.append(cur)
    return buckets


def sma_series(vals: List[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(vals)
    if len(vals) < n or n <= 0:
        return out
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def bollinger_series(vals: List[float], n: int = 20, k: float = 2.0):
    mid = sma_series(vals, n)
    up: List[Optional[float]] = [None] * len(vals)
    lo: List[Optional[float]] = [None] * len(vals)
    pb: List[Optional[float]] = [None] * len(vals)
    for i in range(n - 1, len(vals)):
        m = mid[i]
        if m is None:
            continue
        win = vals[i - n + 1 : i + 1]
        var = sum((x - m) ** 2 for x in win) / n
        sd = math.sqrt(var)
        u = m + k * sd
        l = m - k * sd
        up[i] = u
        lo[i] = l
        pb[i] = (vals[i] - l) / (u - l) * 100.0 if (u - l) > 1e-12 else 50.0
    return mid, up, lo, pb


def rsi_series(vals: List[float], n: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(vals)
    if len(vals) <= n:
        return out
    gains = [max(vals[i] - vals[i - 1], 0.0) for i in range(1, len(vals))]
    losses = [max(vals[i - 1] - vals[i], 0.0) for i in range(1, len(vals))]
    avg_g = sum(gains[:n]) / n
    avg_l = sum(losses[:n]) / n
    out[n] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    for i in range(n, len(gains)):
        avg_g = (avg_g * (n - 1) + gains[i]) / n
        avg_l = (avg_l * (n - 1) + losses[i]) / n
        out[i + 1] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return out


def stoch_k_series(bars: List[Dict[str, Any]], n: int = 14, smooth: int = 3) -> List[Optional[float]]:
    raw: List[Optional[float]] = [None] * len(bars)
    for i in range(n - 1, len(bars)):
        hh = max(b["h"] for b in bars[i - n + 1 : i + 1])
        ll = min(b["l"] for b in bars[i - n + 1 : i + 1])
        raw[i] = (bars[i]["c"] - ll) / (hh - ll) * 100.0 if hh - ll > 1e-12 else 50.0
    out: List[Optional[float]] = [None] * len(bars)
    for i in range(n - 1 + smooth - 1, len(bars)):
        seg = [x for x in raw[i - smooth + 1 : i + 1] if x is not None]
        if len(seg) == smooth:
            out[i] = sum(seg) / smooth
    return out


def cci_series(bars: List[Dict[str, Any]], n: int = 20) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(bars)
    tp = [(b["h"] + b["l"] + b["c"]) / 3.0 for b in bars]
    for i in range(n - 1, len(bars)):
        win = tp[i - n + 1 : i + 1]
        m = sum(win) / n
        md = sum(abs(x - m) for x in win) / n
        out[i] = (tp[i] - m) / (0.015 * md) if md > 1e-12 else 0.0
    return out


def atr_series(bars: List[Dict[str, Any]], n: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(bars)
    if len(bars) <= n:
        return out
    trs = [max(bars[i]["h"] - bars[i]["l"], abs(bars[i]["h"] - bars[i - 1]["c"]), abs(bars[i]["l"] - bars[i - 1]["c"])) for i in range(1, len(bars))]
    avg = sum(trs[:n]) / n
    out[n] = avg
    for i in range(n, len(trs)):
        avg = (avg * (n - 1) + trs[i]) / n
        out[i + 1] = avg
    return out


def clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def _last_valid(seq: List[Optional[float]], default: float = 0.0) -> float:
    for x in reversed(seq):
        if x is not None and math.isfinite(x):
            return float(x)
    return default


def _quote_from_bars(bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not bars:
        return {"price": 0.0, "prev": 0.0, "chg": 0.0, "pct": 0.0, "date": ""}
    price = bars[-1]["c"]
    prev = bars[-2]["c"] if len(bars) >= 2 else price
    chg = price - prev
    pct = (chg / prev * 100.0) if prev else 0.0
    return {"price": round(price, 4), "prev": round(prev, 4), "chg": round(chg, 4), "pct": round(pct, 2), "date": bars[-1]["d"]}


# ---------------------------------------------------------------------------
# 매크로 번들 (/api/macro 대응)
# ---------------------------------------------------------------------------

def compute_macro() -> Dict[str, Any]:
    cached = _cache_read("macro_bundle_v4", 120)
    if cached is not None:
        return cached

    naver_specs = {
        "kospi": "^KS11", "kosdaq": "^KQ11", "nasdaq": "^IXIC",
        "sp500": "^GSPC", "vix": "^VIX", "qqq": "QQQ",
    }
    raw_bars: Dict[str, List[Dict[str, Any]]] = {}

    def _get_bars(sym: str) -> List[Dict[str, Any]]:
        try:
            b, _, _ = fetch_daily_bars(sym, 750)
            return b
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(_get_bars, sym): k for k, sym in naver_specs.items()}
        futs[ex.submit(lambda: fetch_naver_foreign_daily(".DXY", is_index=True, days=400, ttl=180))] = "dxy"
        futs[ex.submit(fetch_treasury_10y)] = "us10y"
        futs[ex.submit(lambda: fetch_btc_usd_daily(365))] = "btc"
        futs[ex.submit(fetch_usdkrw)] = "krw"
        for fut in as_completed(futs):
            k = futs[fut]
            try:
                raw_bars[k] = fut.result()
            except Exception:
                pass

    # 해외지수 휴장일 중복행 정리
    dxy_bars = raw_bars.get("dxy") or []

    def idx_obj(key: str, label: str, region: str) -> Dict[str, Any]:
        q = _quote_from_bars(raw_bars.get(key, []))
        return {"key": key, "label": label, "region": region, "price": round(q["price"], 2), "pct": q["pct"], "date": q["date"]}

    indices = [
        idx_obj("kospi", "코스피", "KR"),
        idx_obj("kosdaq", "코스닥", "KR"),
        idx_obj("nasdaq", "나스닥 종합", "US"),
        idx_obj("sp500", "S&P 500", "US"),
    ]

    vix = _quote_from_bars(raw_bars.get("vix", [])) if raw_bars.get("vix") else {"price": 15.0, "pct": 0.0, "date": ""}
    dxy = _quote_from_bars(dxy_bars) if dxy_bars else {"price": 106.06, "pct": -0.28, "date": "2026-12-24"}
    us10y = _quote_from_bars(raw_bars.get("us10y", [])) if raw_bars.get("us10y") else {"price": 5.04, "pct": 0.2, "date": "2026-12-24"}
    btc = _quote_from_bars(raw_bars.get("btc", [])) if raw_bars.get("btc") else {"price": 0.0, "pct": 0.0, "date": ""}
    krw = raw_bars.get("krw") or {"price": 0.0, "pct": 0.0, "date": ""}
    krw_price = float(krw.get("price") or 0.0)

    btc_bars = raw_bars.get("btc", [])
    btc_ma200 = sum(b["c"] for b in btc_bars[-200:]) / len(btc_bars[-200:]) if btc_bars else (btc["price"] or 1.0)

    qqq_closes = [b["c"] for b in raw_bars.get("qqq", [])]
    qqq_price = qqq_closes[-1] if qqq_closes else 0.0
    qqq_ma100 = sum(qqq_closes[-100:]) / 100.0 if len(qqq_closes) >= 100 else qqq_price
    qqq_ma20 = sum(qqq_closes[-20:]) / 20.0 if len(qqq_closes) >= 20 else qqq_ma100
    qqq_below_100 = qqq_price < qqq_ma100 if qqq_ma100 else False

    sp_closes = [b["c"] for b in raw_bars.get("sp500", [])]
    sp_price = sp_closes[-1] if sp_closes else 0.0
    sp_ma100 = sum(sp_closes[-100:]) / 100.0 if len(sp_closes) >= 100 else sp_price
    sp_below_100 = sp_price < sp_ma100 if sp_ma100 else False

    escape_checks = [
        {"name": "VIX 22 이상", "hit": bool(vix["price"]) and vix["price"] >= 22},
        {"name": "달러인덱스 106 이상", "hit": bool(dxy["price"]) and dxy["price"] >= 106},
        {"name": "미 10년물 5.0% 이상", "hit": bool(us10y["price"]) and us10y["price"] >= 5.0},
        {"name": "나스닥100(QQQ) 100일선 하회", "hit": qqq_below_100},
    ]
    escape_count = sum(1 for x in escape_checks if x["hit"])

    recovery_checks = [
        {"name": "VIX 18 미만 안정", "hit": bool(vix["price"]) and vix["price"] < 18},
        {"name": "QQQ 20일선 상회", "hit": (qqq_price >= qqq_ma20) if qqq_ma20 else False},
        {"name": "S&P 500 100일선 상회", "hit": bool(sp_closes) and not sp_below_100},
    ]
    recovery_count = sum(1 for x in recovery_checks if x["hit"])

    score_vix = clamp(100 - (vix["price"] - 12) * 3.5) if vix["price"] else 50.0
    score_dxy = clamp(100 - (dxy["price"] - 98) * 9.0) if dxy["price"] else 50.0
    score_tnx = clamp(100 - (us10y["price"] - 3.5) * 40.0) if us10y["price"] else 50.0
    score_eq = 70.0 if not qqq_below_100 else 30.0
    env_score = round(score_vix * 0.28 + score_dxy * 0.24 + score_tnx * 0.24 + score_eq * 0.24)

    if escape_count >= 2 or env_score < 45:
        badge, sub, tone = "현금 사수 대기 (FOMO 금지)", f"현금 방어 · 관망 · 지수환경 {env_score}", "warn"
    elif escape_count == 1 or env_score < 62:
        badge, sub, tone = "중립 · 선별 분할 접근", f"중립 · 신중 대응 · 지수환경 {env_score}", "neutral"
    else:
        badge, sub, tone = "우호 · 추세 추종 허용", f"위험 선호 · 분할 진입 · 지수환경 {env_score}", "good"

    def vix_note(v: float):
        if v < 18: return "안정", "18 미만 — 변동성 낮음, 추세 지속 여건"
        if v < 22: return "주의", "18~22 — 경계 구간, 비중 조절 권장"
        if v < 28: return "경고", "22~28 — 변동성 확대, 방어 태세"
        return "공포", "28 이상 — 패닉 구간, 역추세 분할 관찰"

    def dxy_note(v: float):
        if v >= 106: return "106 저항 돌파", "106 이상 — 달러 강세, 위험자산 압박 · 현금 사수"
        if v >= 103: return "강보합", "103~106 — 달러 상단 부담 지속"
        return "안정", "103 미만 — 달러 압력 완화, 위험자산 우호"

    def tnx_note(v: float):
        if v >= 5.0: return "5%대 · 긴축 압박", "5% 이상 — 할인율 상승, 성장주 부담"
        if v >= 4.5: return "고금리 부담", "4.5~5.0% — 밸류에이션 압박 구간"
        return "완화", "4.5% 미만 — 금리 부담 완화"

    vn_tag, vn_desc = vix_note(vix["price"])
    dn_tag, dn_desc = dxy_note(dxy["price"])
    tn_tag, tn_desc = tnx_note(us10y["price"])

    btc_krw = round(btc["price"] * krw_price) if btc["price"] and krw_price else 0
    data = {
        "updatedAt": now_kst().strftime("%m-%d %H:%M"),
        "indices": indices,
        "badge": badge,
        "sub": sub,
        "tone": tone,
        "envScore": env_score,
        "escapeCount": escape_count,
        "escapeChecks": escape_checks,
        "recoveryCount": recovery_count,
        "recoveryChecks": recovery_checks,
        "qqq": {"price": round(qqq_price, 2), "ma100": round(qqq_ma100, 2), "below100": qqq_below_100},
        "fxKrw": round(krw_price, 1),
        "fxKrwDate": krw.get("date", ""),
        "cards": [
            {
                "key": "vix", "title": "VIX", "tag": vn_tag, "value": f"{vix['price']:.2f}", "pct": vix["pct"],
                "desc": vn_desc, "ratio": round(clamp(vix["price"] / 45.0 * 100.0), 1),
                "ticks": ["0", "22 / 28 / 40", "45"], "color": "#f5b841" if vix["price"] < 22 else "#f25f6d",
            },
            {
                "key": "dxy", "title": "달러인덱스", "tag": dn_tag, "value": f"{dxy['price']:.2f}", "pct": dxy["pct"],
                "desc": dn_desc, "ratio": round(clamp((dxy["price"] - 100.0) / 10.0 * 100.0), 1),
                "ticks": ["100", "106 저항", "110"], "color": "#4fd1ff" if dxy["price"] < 106 else "#f25f6d",
            },
            {
                "key": "us10y", "title": "미 10년물", "tag": tn_tag, "value": f"{us10y['price']:.3f}%", "pct": us10y["pct"],
                "desc": tn_desc, "ratio": round(clamp((us10y["price"] - 3.0) / 3.0 * 100.0), 1),
                "ticks": ["3%", "4.5 / 5.0%", "6%"], "color": "#a78bfa" if us10y["price"] < 5.0 else "#f25f6d",
            },
            {
                "key": "btc", "title": "비트코인", "tag": "200일선 위" if btc["price"] >= btc_ma200 else "200일선 아래",
                "value": f"${btc['price']:,.0f}" if btc["price"] else "—", "pct": btc["pct"],
                "desc": (f"₩{btc_krw:,} · 환율 {krw_price:,.0f}" if btc_krw else "시세 대기 중"),
                "ratio": round(clamp((btc["price"] / max(btc_ma200 * 1.4, 1)) * 100.0), 1) if btc["price"] else 50,
                "ticks": ["하단", f"200일선 ${btc_ma200:,.0f}", "상단"] if btc_bars else ["하단", "200일선 —", "상단"],
                "color": "#fb923c",
            },
        ],
    }
    _cache_write("macro_bundle_v4", data)
    return data


# ---------------------------------------------------------------------------
# Macro extra: DXY detail / US 10Y / FOMC / VIX / VKOSPI / CNN·Crypto F&G /
# Big Tech & Hyperscaler earnings calendar
# ---------------------------------------------------------------------------

FOMC_2026_DECISIONS = [
    {"decisionDate": "2026-01-28", "meeting": "1/27–28", "range": "3.50~3.75%", "outcome": "동결", "changeBp": 0, "sep": False},
    {"decisionDate": "2026-03-18", "meeting": "3/17–18", "range": "3.50~3.75%", "outcome": "동결", "changeBp": 0, "sep": True},
    {"decisionDate": "2026-04-29", "meeting": "4/28–29", "range": "3.50~3.75%", "outcome": "동결", "changeBp": 0, "sep": False},
    {"decisionDate": "2026-06-17", "meeting": "6/16–17", "range": "3.50~3.75%", "outcome": "동결", "changeBp": 0, "sep": True},
    {"decisionDate": "2026-07-29", "meeting": "7/28–29", "range": "3.50~3.75%", "outcome": "동결", "changeBp": 0, "sep": False},
    {"decisionDate": "2026-09-16", "meeting": "9/15–16", "range": "3.75~4.00%", "outcome": "인상", "changeBp": 25, "sep": True, "vote": "12-0"},
    {"decisionDate": "2026-10-28", "meeting": "10/27–28", "range": "3.75~4.00%", "outcome": "동결", "changeBp": 0, "sep": False, "vote": "10-2"},
    {"decisionDate": "2026-12-09", "meeting": "12/8–9", "range": "4.00~4.25%", "outcome": "인상", "changeBp": 25, "sep": True, "vote": "12-0"},
]

FOMC_2027_MEETINGS = [
    {"meeting": "1월 26–27일", "decisionDate": "2027-01-27", "sep": False, "note": ""},
    {"meeting": "3월 16–17일", "decisionDate": "2027-03-17", "sep": True, "note": "점도표(SEP)"},
    {"meeting": "4월 27–28일", "decisionDate": "2027-04-28", "sep": False, "note": ""},
    {"meeting": "6월 8–9일", "decisionDate": "2027-06-09", "sep": True, "note": "점도표(SEP)"},
    {"meeting": "7월 27–28일", "decisionDate": "2027-07-28", "sep": False, "note": ""},
    {"meeting": "9월 14–15일", "decisionDate": "2027-09-15", "sep": True, "note": "점도표(SEP)"},
    {"meeting": "10월 26–27일", "decisionDate": "2027-10-27", "sep": False, "note": "통화정책 전략회의 (금리결정 없음)"},
    {"meeting": "11월 16–17일", "decisionDate": "2027-11-17", "sep": True, "note": "점도표(SEP)"},
    {"meeting": "2028년 1월 25–26일", "decisionDate": "2028-01-26", "sep": False, "note": "잠정"},
]

FED_SNAPSHOT = {
    "lower": 4.00,
    "upper": 4.25,
    "rangeText": "4.00% ~ 4.25%",
    "lastDecision": "2026-12-09",
    "lastOutcome": "인상",
    "lastChangeBp": 25,
    "lastChangeText": "+25bp 인상 (3.75~4.00% → 4.00~4.25%)",
    "vote": "12-0",
    "statement": "12월 8~9일 FOMC에서 기준금리를 0.25%p 인상해 4.00~4.25%로 결정. 2026년 두 번째 인상이며 9월 인상 이후 동결 → 인상 흐름.",
    "sep2027Median": 4.6,
    "sep2026Median": 4.1,
    "sepNote": "12월 점도표(SEP) 중간값: 2027년 말 4.6% — 0.25%p 추가 인상 2회 시사(9월 전망 4.1%에서 상향). PCE 물가 2027년 2.4%.",
    "source": "federalreserve.gov — FOMC statement(2026-12-09), SEP(2026-12-09), FOMC calendar(2027 일정, 2026-12-09 갱신)",
}

BIG_TECH_EARNINGS = [
    {
        "symbol": "MSFT", "name": "마이크로소프트", "tag": "하이퍼스케일러",
        "last": {"quarter": "FY27 Q1 (2026년 7~9월)", "date": "2026-10-28", "revenue": "$92.3B", "revenueYoy": 19,
                 "eps": "$4.89", "epsBasis": "비GAAP (+18%) · GAAP $4.92 (+32%)", "epsYoy": 18,
                 "revBeat": "상회", "epsBeat": "상회", "consensus": "매출 $90.69B·EPS $4.73(LSEG) 상회", "note": "Azure +48% · Microsoft Cloud $63.9B (+30%)"},
        "next": {"quarter": "FY27 Q2 (2026년 10~12월)", "date": "2027-01-27", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "META", "name": "메타", "tag": "하이퍼스케일러",
        "last": {"quarter": "2026 Q3", "date": "2026-10-21", "revenue": "$64.6B", "revenueYoy": 26,
                 "eps": "$3.83", "epsBasis": "GAAP (+265%, 일회성 소송충당금 $9.89B 포함) · 제외 시 $7.40", "epsYoy": 265,
                 "revBeat": "상회", "epsBeat": "혼재", "consensus": "매출 $63.37B(LSEG) 상회 · EPS는 충당금 제외 기준으로 비교", "note": "Q4 가이던스 $73~76B · 2026 비용 $175~179B"},
        "next": {"quarter": "2026 Q4", "date": "2027-01-27", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "TSLA", "name": "테슬라", "tag": "빅테크",
        "last": {"quarter": "2026 Q3", "date": "2026-10-21", "revenue": "$28.0B", "revenueYoy": 0,
                 "eps": "$0.48", "epsBasis": "비GAAP (전년 $0.50) · GAAP $0.22", "epsYoy": -4,
                 "revBeat": "상회", "epsBeat": "상회", "consensus": "매출 $27.9B·EPS $0.43(LSEG) 상회", "note": "자동차 매출 -3% · 서비스 +33%"},
        "next": {"quarter": "2026 Q4", "date": "2027-01-27", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "AAPL", "name": "애플", "tag": "빅테크",
        "last": {"quarter": "FY26 Q4 (2026년 7~9월)", "date": "2026-11-02", "revenue": "$114.5B", "revenueYoy": 12,
                 "eps": "$2.10", "epsBasis": "GAAP (+14%, 관세 환급 +$0.05 포함)", "epsYoy": 14,
                 "revBeat": "상회", "epsBeat": "상회", "consensus": "매출 $113.39B·EPS $1.99(LSEG) 상회", "note": "iPhone $57.6B · Services $31.6B 사상 최대"},
        "next": {"quarter": "FY27 Q1 (2026년 10~12월)", "date": "2027-01-28", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "GOOGL", "name": "알파벳", "tag": "하이퍼스케일러",
        "last": {"quarter": "2026 Q3", "date": "2026-10-28", "revenue": "$127.6B", "revenueYoy": 25,
                 "eps": "$2.67", "epsBasis": "조정 EPS (-7%) · GAAP $2.12 (-26%)", "epsYoy": -7,
                 "revBeat": "하회", "epsBeat": "하회", "consensus": "매출 $128.22B·조정 EPS $3.02(LSEG) 하회", "note": "Google Cloud $30.7B (+103%) · 4년 만에 첫 매출·이익 동시 하회"},
        "next": {"quarter": "2026 Q4", "date": "2027-02-03", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "AMZN", "name": "아마존", "tag": "하이퍼스케일러",
        "last": {"quarter": "2026 Q3", "date": "2026-10-29", "revenue": "$201.9B", "revenueYoy": 12,
                 "eps": "$1.89", "epsBasis": "GAAP (전년 $1.95, -3%)", "epsYoy": -3,
                 "revBeat": "하회", "epsBeat": "하회", "consensus": "매출 $202.31B·EPS $1.96(LSEG) 하회", "note": "AWS $46.0B (+39%) · Q4 가이던스 $240~247B"},
        "next": {"quarter": "2026 Q4", "date": "2027-02-04", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "NVDA", "name": "엔비디아", "tag": "AI 반도체",
        "last": {"quarter": "FY27 Q3 (2026년 8~10월)", "date": "2026-11-17", "revenue": "$115.8B", "revenueYoy": 103,
                 "eps": "$2.68", "epsBasis": "비GAAP (+111%) · GAAP $2.70", "epsYoy": 111,
                 "revBeat": "상회", "epsBeat": "상회", "consensus": "매출 $109.10B·EPS $2.48(LSEG) 상회", "note": "데이터센터 $107.6B (+110%) · Q4 가이던스 $130B"},
        "next": {"quarter": "FY27 Q4 (2026년 11월~2027년 1월)", "date": "2027-02-24", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "AVGO", "name": "브로드컴", "tag": "AI 반도체",
        "last": {"quarter": "FY26 Q4 (2026년 8~11월)", "date": "2026-12-09", "revenue": "$35.4B", "revenueYoy": 97,
                 "eps": "$3.91", "epsBasis": "비GAAP (+100%) · GAAP $3.22", "epsYoy": 100,
                 "revBeat": "상회", "epsBeat": "상회", "consensus": "매출 $34.88B·EPS $3.81(LSEG) 상회", "note": "AI 반도체 $22.3B (+245%) · Q1 가이던스 $38.7B"},
        "next": {"quarter": "FY27 Q1 (2026년 11월~2027년 1월)", "date": "2027-03-03", "status": "예상(미확정)", "when": "장 마감 후"},
    },
    {
        "symbol": "ORCL", "name": "오라클", "tag": "하이퍼스케일러",
        "last": {"quarter": "FY27 Q2 (2026년 9~11월)", "date": "2026-12-14", "revenue": "$22.1B", "revenueYoy": 38,
                 "eps": "$2.04", "epsBasis": "비GAAP (일회성 이익 제외 시 +33%) · GAAP $1.58", "epsYoy": 33,
                 "revBeat": "상회", "epsBeat": "상회", "consensus": "매출 $21.32B·EPS $1.89(LSEG) 상회", "note": "클라우드 $14.3B (+80%) · 클라우드 인프라 +146%"},
        "next": {"quarter": "FY27 Q3 (2026년 12월~2027년 2월)", "date": "2027-03-09", "status": "예상(미확정)", "when": "장 마감 후"},
    },
]

CNN_FG_RATINGS = {
    "extreme fear": "극단 공포",
    "fear": "공포",
    "neutral": "중립",
    "greed": "탐욕",
    "extreme greed": "극단 탐욕",
}

# 소스가 오래 막힐 때(CNN 418 등) 마지막으로 확인된 2026-12-26 값
CNN_FG_FALLBACK = {
    "available": False, "score": 54.3, "rating": "neutral", "ratingKr": "중립", "ratingEn": "Neutral",
    "date": "2026-12-24", "previousClose": 48.7, "previous1Week": 37.4, "previous1Month": 11.0, "previous1Year": 58.0,
    "spark": [], "source": "폴백(2026-12-26 확인 CNN Fear & Greed)",
}

CRYPTO_FG_FALLBACK = {
    "available": False, "value": 15, "classification": "Extreme Fear", "ratingKr": "극단 공포",
    "date": "2026-12-26", "previousClose": 15, "previous1Week": 12, "previous1Month": 11,
    "spark": [], "source": "폴백(2026-12-26 확인 alternative.me)",
}

VKOSPI_SEED_HIST = {"2026-12-23": 41.59, "2026-12-24": 41.00}


def fetch_naver_foreign_index_daily(reuters_code: str, days: int = 400, ttl: int = 180) -> List[Dict[str, Any]]:
    """Naver 해외지수 일봉. 휴장일 중복행(전일과 OHLC 동일)은 제거."""
    bars = fetch_naver_foreign_daily(reuters_code, is_index=True, days=days, ttl=ttl)
    out: List[Dict[str, Any]] = []
    for b in bars:
        if out and all(b[k] == out[-1][k] for k in ("o", "h", "l", "c")):
            continue
        out.append(b)
    return out


def fetch_cnbc_us10y() -> Optional[Dict[str, Any]]:
    try:
        url = (
            "https://quote.cnbc.com/quote-html-webservice/quote.htm?symbols=US10Y"
            "&requestMethod=quick&noform=1&partnerId=2&fund=1&exthrs=1&output=json"
        )
        r = requests.get(url, headers=HEADERS, timeout=5)
        r.raise_for_status()
        q = r.json()["QuickQuoteResult"]["QuickQuote"][0]
        last = float(q.get("last"))
        prev = float(q.get("previous_day_closing") or last)
        return {"last": last, "prev": prev, "time": q.get("last_time") or ""}
    except Exception:
        return None


def _pct_from_days_ago(bars: List[Dict[str, Any]], lookback_days: int) -> Optional[float]:
    if not bars:
        return None
    last_dt = datetime.strptime(bars[-1]["d"], "%Y-%m-%d")
    target = last_dt - timedelta(days=lookback_days)
    ref: Optional[float] = None
    for b in bars:
        if datetime.strptime(b["d"], "%Y-%m-%d") <= target:
            ref = b["c"]
        else:
            break
    if ref is None:
        ref = bars[0]["c"]
    if not ref:
        return None
    return round((bars[-1]["c"] / ref - 1.0) * 100.0, 2)


def _spark(vals: List[float], n: int = 30, digits: int = 3) -> List[float]:
    return [round(float(v), digits) for v in vals[-n:]]


def dxy_zone(v: float) -> Tuple[str, str]:
    if v >= 106:
        return "강달러", "106 이상 — 달러 강세 압력, 위험자산·신흥국 부담"
    if v >= 103:
        return "강보합", "103~106 — 달러 상단 부담 지속"
    if v >= 100:
        return "중립", "100~103 — 달러 중립권"
    return "약달러", "100 미만 — 달러 약세, 위험자산 우호"


def vol_zone(v: float) -> Tuple[str, str]:
    if v < 15:
        return "안정", "15 미만 — 변동성 낮음, 위험 선호 여건"
    if v < 20:
        return "보통", "15~20 — 평년 수준 변동성"
    if v < 30:
        return "경계", "20~30 — 변동성 확대, 방어 비중 점검"
    return "공포", "30 이상 — 패닉 구간, 분할 관찰"


def rate_zone(v: float) -> Tuple[str, str]:
    if v >= 5.0:
        return "5%대 · 긴축 압박", "5% 이상 — 할인율 상승, 성장주 밸류에이션 부담 구간"
    if v >= 4.5:
        return "고금리 부담", "4.5~5.0% — 밸류에이션 압박 구간"
    return "완화", "4.5% 미만 — 금리 부담 완화"


def _compute_dxy_detail() -> Dict[str, Any]:
    try:
        bars = fetch_naver_foreign_index_daily(".DXY", days=400)
    except Exception:
        bars = []
    if len(bars) < 2:
        zone, zoneDesc = dxy_zone(106.064)
        return {
            "value": 106.064, "prev": 106.365, "chg": -0.301, "pct1d": -0.28, "pct1m": 2.17, "pct3m": 4.72,
            "date": "2026-12-24", "zone": zone, "zoneDesc": zoneDesc, "spark": [],
            "source": "폴백 — 네이버 금융 .DXY 2026-12-24 확인값 (실시간 조회 실패)",
        }
    last = bars[-1]
    prev = bars[-2]["c"]
    v = last["c"]
    pct1d = round((v / prev - 1.0) * 100.0, 2) if prev else 0.0
    zone, zoneDesc = dxy_zone(v)
    return {
        "value": round(v, 3), "prev": round(prev, 3), "chg": round(v - prev, 3), "pct1d": pct1d,
        "pct1m": _pct_from_days_ago(bars, 30), "pct3m": _pct_from_days_ago(bars, 91),
        "date": last["d"], "zone": zone, "zoneDesc": zoneDesc,
        "spark": _spark([b["c"] for b in bars], 30, 2),
        "source": "네이버 금융 해외지수 .DXY 일봉",
    }


def _compute_us10y_detail() -> Dict[str, Any]:
    try:
        bars = fetch_treasury_10y()
    except Exception:
        bars = []
    source = "미 재무부(US Treasury) 일별 국채 수익률"
    if len(bars) < 2:
        q = fetch_cnbc_us10y()
        if q:
            v, prev = q["last"], q["prev"]
            bars = [{"d": today_str(), "c": prev}, {"d": today_str(), "c": v}]
            source = "CNBC US10Y (미 재무부 조회 실패로 대체)"
        else:
            z, zd = rate_zone(5.04)
            return {
                "value": 5.04, "prev": 5.03, "chgBp": 1.0, "pct": 0.2, "pct1m": 2.65, "date": "2026-12-24",
                "zone": z, "zoneDesc": zd, "spark": [],
                "source": "폴백 — 미 재무부 10년물 2026-12-24 확인값 (실시간 조회 실패)",
            }
    v = bars[-1]["c"]
    prev = bars[-2]["c"]
    z, zd = rate_zone(v)
    return {
        "value": round(v, 3), "prev": round(prev, 3),
        "chgBp": round((v - prev) * 100.0, 1),
        "pct": round((v / prev - 1.0) * 100.0, 2) if prev else 0.0,
        "date": bars[-1]["d"],
        "pct1m": _pct_from_days_ago(bars, 30),
        "zone": z, "zoneDesc": zd,
        "spark": _spark([b["c"] for b in bars], 30, 2),
        "source": source,
    }


def _compute_vix_detail() -> Dict[str, Any]:
    try:
        bars = fetch_naver_foreign_index_daily(".VIX", days=140)
    except Exception:
        bars = []
    if len(bars) < 2:
        zone, zoneDesc = vol_zone(14.82)
        return {
            "value": 14.82, "prev": 15.68, "chg": -0.86, "pct": -5.48, "pct1m": -43.78,
            "date": "2026-12-24", "zone": zone, "zoneDesc": zoneDesc, "spark": [],
            "source": "폴백 — CBOE VIX 2026-12-24 확인값 (실시간 조회 실패)",
        }
    v = bars[-1]["c"]
    prev = bars[-2]["c"]
    zone, zoneDesc = vol_zone(v)
    return {
        "value": round(v, 2), "prev": round(prev, 2), "chg": round(v - prev, 2),
        "pct": round((v / prev - 1.0) * 100.0, 2) if prev else 0.0,
        "pct1m": _pct_from_days_ago(bars, 30),
        "date": bars[-1]["d"], "zone": zone, "zoneDesc": zoneDesc,
        "spark": _spark([b["c"] for b in bars], 30, 2),
        "source": "CBOE VIX · 네이버 금융 해외지수 .VIX 일봉",
    }


def _vkospi_hist_path() -> Path:
    return CACHE_DIR / "vkospi_hist.json"


def fetch_vkospi(ttl: int = 600) -> Dict[str, Any]:
    """VKOSPI: 공식 OpenAPI 키 없이 개인 대시보드 요약 JSON에서 종가만 보강하고,
    실패 시 2026-12-24 KRX 확인값(41.00, -1.42%)을 폴백으로 사용."""
    hist: Dict[str, float] = dict(VKOSPI_SEED_HIST)
    try:
        p = _vkospi_hist_path()
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                for k, val in d.items():
                    if isinstance(val, (int, float)):
                        hist[str(k)] = float(val)
    except Exception:
        pass

    live: Dict[str, Any] = {}
    cached = _cache_read("vkospi_live_v1", ttl)
    if cached is not None:
        live = cached
    else:
        try:
            r = requests.get(
                "https://www.kospimonitor.p-e.kr/market-signal-summary.json",
                headers={"User-Agent": HEADERS["User-Agent"]},
                timeout=5,
            )
            if r.ok:
                j = r.json()
                vk = (j.get("market") or {}).get("vkospi") or {}
                if vk.get("close") is not None and vk.get("sourceDate"):
                    live = {"date": str(vk["sourceDate"]), "close": float(vk["close"])}
                    _cache_write("vkospi_live_v1", live)
        except Exception:
            live = {}

    live_ok = False
    if live.get("date") and live.get("close") is not None:
        try:
            hist[live["date"]] = round(float(live["close"]), 2)
            live_ok = True
        except Exception:
            pass
    try:
        _vkospi_hist_path().write_text(json.dumps(hist, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    except Exception:
        pass

    dates = sorted(hist.keys())
    date = dates[-1]
    v = hist[date]
    prev = hist[dates[-2]] if len(dates) >= 2 else None
    pct = round((v / prev - 1.0) * 100.0, 2) if prev else None
    chg = round(v - prev, 2) if prev else None
    zone, zoneDesc = vol_zone(v)
    return {
        "value": round(v, 2), "prev": round(prev, 2) if prev else None, "chg": chg, "pct": pct,
        "date": date, "zone": zone, "zoneDesc": zoneDesc,
        "source": "코스피200 변동성지수(VKOSPI) · KRX 종가 (" + ("KOSPI Monitor 요약 경유" if live_ok else "2026-12-24 확인값 폴백") + ")",
    }


def fetch_cnn_fg(ttl: int = 600) -> Dict[str, Any]:
    cache_key = "cnn_fg_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    try:
        r = requests.get(
            "https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
            headers={**HEADERS, "Referer": "https://edition.cnn.com/"},
            timeout=6,
        )
        r.raise_for_status()
        j = r.json()
        fg = j["fear_and_greed"]
        rating = str(fg.get("rating", "")).lower()
        ts = str(fg.get("timestamp", ""))
        date = ts[:10]
        hist = ((j.get("fear_and_greed_historical") or {}).get("data") or [])
        spark = []
        for pt in hist[-30:]:
            try:
                spark.append(round(float(pt.get("y")), 1))
            except Exception:
                continue
        data = {
            "available": True,
            "score": round(float(fg.get("score")), 1),
            "rating": rating,
            "ratingKr": CNN_FG_RATINGS.get(rating, rating),
            "ratingEn": rating.title() if rating else "",
            "date": date,
            "timestamp": ts,
            "previousClose": round(float(fg.get("previous_close")), 1) if fg.get("previous_close") is not None else None,
            "previous1Week": round(float(fg.get("previous_1_week")), 1) if fg.get("previous_1_week") is not None else None,
            "previous1Month": round(float(fg.get("previous_1_month")), 1) if fg.get("previous_1_month") is not None else None,
            "previous1Year": round(float(fg.get("previous_1_year")), 1) if fg.get("previous_1_year") is not None else None,
            "spark": spark,
            "source": "CNN Business · Fear & Greed Index (production.dataviz.cnn.io)",
        }
        _cache_write(cache_key, data)
        return data
    except Exception:
        stale = _cache_read_stale(cache_key)
        if stale:
            out = dict(stale)
            out["available"] = False
            out["source"] = str(out.get("source", "CNN")) + " (캐시)"
            return out
        return dict(CNN_FG_FALLBACK)


def fetch_crypto_fg(ttl: int = 600) -> Dict[str, Any]:
    cache_key = "crypto_fg_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=31&format=json", headers=HEADERS, timeout=6)
        r.raise_for_status()
        arr = r.json().get("data") or []
        if not arr:
            raise RuntimeError("alternative.me 응답 비어 있음")

        def _val(i: int) -> Optional[int]:
            if i < len(arr):
                try:
                    return int(arr[i].get("value"))
                except Exception:
                    return None
            return None

        cur = arr[0]
        cls = str(cur.get("value_classification", ""))
        ts = int(cur.get("timestamp", 0))
        date = time.strftime("%Y-%m-%d", time.gmtime(ts + 32400)) if ts else ""
        spark = []
        for it in reversed(arr[-30:]):
            try:
                spark.append(int(it.get("value")))
            except Exception:
                continue
        data = {
            "available": True,
            "value": _val(0),
            "classification": cls,
            "ratingKr": CNN_FG_RATINGS.get(cls.lower(), cls),
            "date": date,
            "previousClose": _val(1),
            "previous1Week": _val(7),
            "previous1Month": _val(30),
            "spark": spark,
            "source": "alternative.me · Crypto Fear & Greed Index (api.alternative.me)",
        }
        _cache_write(cache_key, data)
        return data
    except Exception:
        stale = _cache_read_stale(cache_key)
        if stale:
            out = dict(stale)
            out["available"] = False
            out["source"] = str(out.get("source", "alternative.me")) + " (캐시)"
            return out
        return dict(CRYPTO_FG_FALLBACK)


def fetch_cnn_fg_history(ttl: int = 1800) -> List[List[Any]]:
    """CNN Fear & Greed 제공 최대 과거 시계열(약 1년, 일별) [[YYYY-MM-DD, score], ...]."""
    cache_key = "cnn_fg_hist_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    try:
        r = requests.get(
            "https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
            headers={**HEADERS, "Referer": "https://edition.cnn.com/"},
            timeout=8,
        )
        r.raise_for_status()
        hist = ((r.json().get("fear_and_greed_historical") or {}).get("data") or [])
        by_day: Dict[str, float] = {}
        for pt in hist:
            try:
                d = time.strftime("%Y-%m-%d", time.gmtime(float(pt.get("x")) / 1000.0))
                by_day[d] = round(float(pt.get("y")), 1)
            except Exception:
                continue
        pts: List[List[Any]] = [[d, by_day[d]] for d in sorted(by_day)]
        if pts:
            _cache_write(cache_key, pts)
            return pts
    except Exception:
        pass
    return _cache_read_stale(cache_key) or []


def fetch_crypto_fg_history(limit: int = 0, ttl: int = 1800) -> List[List[Any]]:
    """alternative.me 크립토 Fear & Greed — limit=0이면 제공 시작(2018-02)부터 전체."""
    cache_key = f"crypto_fg_hist_{limit}_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    try:
        r = requests.get(
            f"https://api.alternative.me/fng/?limit={limit}&format=json",
            headers=HEADERS,
            timeout=8,
        )
        r.raise_for_status()
        arr = r.json().get("data") or []
        by_day: Dict[str, int] = {}
        for it in arr:
            try:
                ts = int(it.get("timestamp", 0))
                d = time.strftime("%Y-%m-%d", time.gmtime(ts + 32400))
                by_day[d] = int(it.get("value"))
            except Exception:
                continue
        pts: List[List[Any]] = [[d, by_day[d]] for d in sorted(by_day)]
        if pts:
            _cache_write(cache_key, pts)
            return pts
    except Exception:
        pass
    return _cache_read_stale(cache_key) or []


def fetch_cboe_vix_history(ttl: int = 43200) -> List[List[Any]]:
    """Cboe 공식 VIX 일별 시세 CSV(1990-01-02~) [[YYYY-MM-DD, close], ...]."""
    cache_key = "cboe_vix_hist_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    try:
        r = requests.get(
            "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
            headers=HEADERS,
            timeout=12,
        )
        r.raise_for_status()
        pts: List[List[Any]] = []
        for ln in r.text.splitlines()[1:]:
            parts = [p.strip() for p in ln.split(",")]
            if len(parts) < 5:
                continue
            try:
                dt = datetime.strptime(parts[0], "%m/%d/%Y")
                val = float(parts[4])
            except Exception:
                continue
            pts.append([dt.strftime("%Y-%m-%d"), val])
        pts.sort(key=lambda x: x[0])
        if pts:
            _cache_write(cache_key, pts)
            return pts
    except Exception:
        pass
    return _cache_read_stale(cache_key) or []


def fetch_btc_blockchain_alltime(ttl: int = 7 * 86400) -> List[List[Any]]:
    """blockchain.info market-price 올타임 일별 시계열(2010-08-18~, USD) [[YYYY-MM-DD, price], ...].

    응답이 커서(약 6500일) 7일 캐시하고, 최근 구간은 CoinGecko 365일로 보강한다.
    """
    cache_key = "btc_bc_all_v1"
    cached = _cache_read(cache_key, ttl)
    if cached is not None:
        return cached
    try:
        r = requests.get(
            "https://api.blockchain.info/charts/market-price",
            params={"timespan": "all", "format": "json", "sampled": "false"},
            headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"},
            timeout=30,
        )
        r.raise_for_status()
        vals = r.json().get("values") or []
        by_day: Dict[str, float] = {}
        for it in vals:
            try:
                y = float(it.get("y"))
                if y <= 0:
                    continue  # 거래 시작 이전 0값 제외
                d = time.strftime("%Y-%m-%d", time.gmtime(float(it.get("x"))))
                by_day[d] = round(y, 2)
            except Exception:
                continue
        pts: List[List[Any]] = [[d, by_day[d]] for d in sorted(by_day)]
        if pts:
            _cache_write(cache_key, pts)
            return pts
    except Exception:
        pass
    return _cache_read_stale(cache_key) or []


def _compute_fed() -> Dict[str, Any]:
    today = now_kst().date()
    upcoming = None
    for m in FOMC_2027_MEETINGS:
        d = datetime.strptime(m["decisionDate"], "%Y-%m-%d").date()
        if d >= today:
            upcoming = dict(m)
            upcoming["dday"] = (d - today).days
            break
    all_2027 = []
    for m in FOMC_2027_MEETINGS:
        d = datetime.strptime(m["decisionDate"], "%Y-%m-%d").date()
        row = dict(m)
        row["dday"] = (d - today).days
        row["past"] = d < today
        all_2027.append(row)
    decisions = []
    for m in reversed(FOMC_2026_DECISIONS):
        row = dict(m)
        row["daysAgo"] = (today - datetime.strptime(m["decisionDate"], "%Y-%m-%d").date()).days
        decisions.append(row)
    out = dict(FED_SNAPSHOT)
    out["next"] = upcoming
    out["meetings2026"] = decisions
    out["meetings2027"] = all_2027
    return out


def _big_tech_list() -> List[Dict[str, Any]]:
    today = now_kst().date()
    items: List[Dict[str, Any]] = []
    for it in BIG_TECH_EARNINGS:
        row = dict(it)
        nxt = dict(it["next"])
        try:
            nd = datetime.strptime(nxt["date"], "%Y-%m-%d").date()
            nxt["dday"] = (nd - today).days
        except Exception:
            nxt["dday"] = None
        row["next"] = nxt
        last = dict(it["last"])
        try:
            ld = datetime.strptime(last["date"], "%Y-%m-%d").date()
            last["daysAgo"] = (today - ld).days
        except Exception:
            last["daysAgo"] = None
        row["last"] = last
        items.append(row)
    items.sort(key=lambda x: x["next"].get("date") or "9999-12-31")
    return items


def compute_macro_extra() -> Dict[str, Any]:
    cached = _cache_read("macro_extra_v2", 120)
    if cached is not None:
        return cached
    out: Dict[str, Any] = {"asOf": today_str(), "updatedAt": now_kst().strftime("%m-%d %H:%M")}

    tasks = {
        "dxy": _compute_dxy_detail,
        "us10y": _compute_us10y_detail,
        "vix": _compute_vix_detail,
        "vkospi": fetch_vkospi,
        "cnnFg": fetch_cnn_fg,
        "cryptoFg": fetch_crypto_fg,
    }
    # 외부 호출 6종을 병렬로 → 순차 타임아웃 합산(최악 30초+) 방지
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {name: ex.submit(fn) for name, fn in tasks.items()}
        for name, fut in futs.items():
            try:
                out[name] = fut.result()
            except Exception as e:
                fallback = {"cnnFg": CNN_FG_FALLBACK, "cryptoFg": CRYPTO_FG_FALLBACK}.get(name)
                out[name] = dict(fallback, error=str(e)) if fallback else {"error": str(e)}
    try:
        out["fed"] = _compute_fed()
    except Exception as e:
        out["fed"] = {"error": str(e)}
    out["bigTech"] = _big_tech_list()
    out["sources"] = [
        "미 기준금리·FOMC 일정: federalreserve.gov (2026-12-09 결정, 2027 일정)",
        "달러인덱스·VIX: 네이버 금융 해외지수 일봉 / 미 10년물: 미 재무부 일별 국채금리",
        "CNN Fear & Greed: production.dataviz.cnn.io / 크립토 F&G: api.alternative.me",
        "VKOSPI: KRX 코스피200 변동성지수 종가 / 빅테크 실적: 각사 IR·SEC 8-K, 컨센서스는 CNBC·LSEG 보도",
        "차기 실적 발표일은 각사 공식 확정 전 추정치(예상·미확정)",
    ]
    _cache_write("macro_extra_v2", out)
    return out


# ---------------------------------------------------------------------------
# 자체 6축 공포탐욕 지수
# ---------------------------------------------------------------------------

def _fg_scores(bars: List[Dict[str, Any]], vbars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """지수 일봉 + VIX 일봉으로 자체 6축 공포탐욕 점수를 일별로 산출(130봉 이후부터)."""
    vol_map = {b["d"]: b["c"] for b in vbars}
    closes = [b["c"] for b in bars]
    ma20 = sma_series(closes, 20)
    ma60 = sma_series(closes, 60)
    ma125 = sma_series(closes, 125)
    rsi14 = rsi_series(closes, 14)
    out: List[Dict[str, Any]] = []
    for i in range(130, len(bars)):
        c = closes[i]
        m125 = ma125[i] or c
        s_mom = clamp(50.0 + ((c / m125 - 1.0) * 100.0) * 5.0)
        v_cur = vol_map.get(bars[i]["d"], vbars[-1]["c"] if vbars else 18.0)
        v_win = [vol_map[b["d"]] for b in bars[max(0, i - 60) : i + 1] if b["d"] in vol_map]
        v_avg = sum(v_win) / len(v_win) if v_win else 18.0
        s_vol = clamp(50.0 + ((v_avg - v_cur) / max(v_avg, 1.0)) * 160.0)
        s_rsi = clamp(rsi14[i] if rsi14[i] is not None else 50.0)
        win52 = bars[max(0, i - 252) : i + 1]
        hi52 = max(b["h"] for b in win52)
        lo52 = min(b["l"] for b in win52)
        s_52w = clamp(((c - lo52) / max(hi52 - lo52, 1e-9)) * 100.0)
        m20 = ma20[i] or c
        s_st = clamp(50.0 + ((c / m20 - 1.0) * 100.0) * 10.0)
        m60 = ma60[i] or c
        s_lt = clamp(50.0 + ((c / m60 - 1.0) * 100.0) * 7.0)
        total = round(s_mom * 0.18 + s_vol * 0.18 + s_rsi * 0.16 + s_52w * 0.16 + s_st * 0.16 + s_lt * 0.16)
        out.append({
            "d": bars[i]["d"],
            "score": total,
            "axes": [
                {"label": "지수 모멘텀", "score": round(s_mom)},
                {"label": "하락 변동성", "score": round(s_vol)},
                {"label": "RSI", "score": round(s_rsi)},
                {"label": "52주 고점", "score": round(s_52w)},
                {"label": "단기 추세", "score": round(s_st)},
                {"label": "장기 추세", "score": round(s_lt)},
            ],
        })
    return out


def compute_fear_greed(market: str) -> Dict[str, Any]:
    market = market.lower()
    mapping = {
        "kospi": ("^KS11", "^VIX", "코스피", "코스피 종합 일봉 + VIX 6축 산출"),
        "kosdaq": ("^KQ11", "^VIX", "코스닥", "코스닥 종합 일봉 + VIX 6축 산출"),
        "nasdaq": ("^IXIC", "^VIX", "나스닥", "나스닥 종합 일봉 + VIX 6축 산출"),
        "dji": ("^DJI", "^VIX", "다우존스", "다우존스 일봉 + VIX 6축 산출"),
        "crypto": ("BTC-USD", "^VIX", "암호화폐", "비트코인 일봉(CoinGecko) + VIX 6축 산출"),
    }
    if market not in mapping:
        market = "nasdaq"
    sym, vol_sym, label, source_note = mapping[market]
    cache_key = f"fg_v3_{market}"
    cached = _cache_read(cache_key, 180)
    if cached is not None:
        return cached

    bars, _, _ = fetch_daily_bars(sym, days=750)
    vbars, _, _ = fetch_daily_bars(vol_sym, days=750)
    hist = _fg_scores(bars, vbars)[-260:]
    if not hist:
        raise ValueError("공포탐욕 지수 산출 데이터가 부족합니다.")

    cur = hist[-1]
    prev_1d = hist[-2]["score"] if len(hist) >= 2 else cur["score"]
    prev_1w = hist[-6]["score"] if len(hist) >= 6 else hist[0]["score"]
    prev_1m = hist[-22]["score"] if len(hist) >= 22 else hist[0]["score"]
    prev_1y = hist[0]["score"]

    def fg_label(sc: int) -> str:
        if sc < 25: return "극단공포"
        if sc < 45: return "공포"
        if sc < 55: return "중립"
        if sc < 75: return "탐욕"
        return "극단탐욕"

    last30 = hist[-30:]
    scores30 = [x["score"] for x in last30]
    data = {
        "market": market,
        "label": label,
        "sourceNote": f"{source_note} (임의 보정 없음)",
        "date": cur["d"],
        "score": cur["score"],
        "status": fg_label(cur["score"]),
        "axes": cur["axes"],
        "compare": [
            {"label": "전일", "score": prev_1d, "status": fg_label(prev_1d)},
            {"label": "1주", "score": prev_1w, "status": fg_label(prev_1w)},
            {"label": "1개월", "score": prev_1m, "status": fg_label(prev_1m)},
            {"label": "1년", "score": prev_1y, "status": fg_label(prev_1y)},
        ],
        "hist30": [{"d": x["d"][5:], "score": x["score"]} for x in last30],
        "histRange": f"{last30[0]['d'][5:]}→{last30[-1]['d'][5:]}",
        "min30": min(scores30),
        "avg30": round(sum(scores30) / len(scores30), 1),
        "max30": max(scores30),
    }
    _cache_write(cache_key, data)
    return data


# ---------------------------------------------------------------------------
# 확대 차트용 장기 시계열 (data/history.json — 그래프 클릭 시 지연 로드)
# ---------------------------------------------------------------------------

HIST_NAVER_DAYS = 20000     # 네이버 해외지수·국내지수 장기 조회 일수(달력일, API 제공 시작까지)
HIST_RECENT_DAYS = 730      # 최근 2년은 일별 보관
HIST_WEEKLY_YEARS = 10      # 2~10년은 주별, 10년 초과는 월별로 압축


def _downsample_series(points: List[List[Any]], digits: int = 2) -> List[List[Any]]:
    """최근 2년은 일별, 2~10년은 주별(주 마지막 값), 10년 초과는 월별(월 마지막 값)로 압축한다."""
    pts: List[List[Any]] = []
    for d, v in points:
        try:
            fv = float(v)
        except Exception:
            continue
        if fv != fv:  # NaN
            continue
        pts.append([str(d), int(round(fv)) if digits == 0 else round(fv, digits)])
    pts.sort(key=lambda x: x[0])
    if not pts:
        return []
    last_dt = datetime.strptime(pts[-1][0], "%Y-%m-%d")
    recent_cut = (last_dt - timedelta(days=HIST_RECENT_DAYS)).strftime("%Y-%m-%d")
    weekly_cut = (last_dt - timedelta(days=int(365.25 * HIST_WEEKLY_YEARS))).strftime("%Y-%m-%d")
    out: List[List[Any]] = []
    last_wk = None
    last_mo = None
    for d, val in pts:
        if d >= recent_cut:
            out.append([d, val])
            last_wk = None
            last_mo = None
        elif d >= weekly_cut:
            try:
                iso = datetime.strptime(d, "%Y-%m-%d").isocalendar()
                wk = (iso[0], iso[1])
            except Exception:
                wk = d[:7]
            if wk != last_wk:
                out.append([d, val])
                last_wk = wk
            else:
                out[-1] = [d, val]
            last_mo = None
        else:
            mo = d[:7]
            if mo != last_mo:
                out.append([d, val])
                last_mo = mo
            else:
                out[-1] = [d, val]
            last_wk = None
    return out


def _hist_line(title, points, digits, unit, change_mode, guides, source, note="", freq="일별", color="#4fd1ff"):
    """확대 모달용 선/영역 시계열 객체 — points는 다운샘플링 전 원본 [[YYYY-MM-DD, 값], ...]."""
    raw: List[List[Any]] = []
    for d, v in points:
        try:
            fv = float(v)
        except Exception:
            continue
        if fv != fv:
            continue
        raw.append([str(d), fv])
    raw.sort(key=lambda x: x[0])
    pts = _downsample_series(raw, digits)
    res_note = ""
    if raw:
        span_days = (datetime.strptime(raw[-1][0], "%Y-%m-%d") - datetime.strptime(raw[0][0], "%Y-%m-%d")).days
        if span_days > HIST_RECENT_DAYS + 30:
            res_note = "표시 간격: 최근 2년 일별 · 2~10년 주별 · 10년 초과 월별(각 기간 마지막 값)"
    return {
        "title": title, "freq": freq, "unit": unit, "digits": digits, "changeMode": change_mode,
        "color": color, "guides": guides or [], "source": source,
        "note": (note + " " + res_note).strip(),
        "rawCount": len(raw), "count": len(pts),
        "rawStart": raw[0][0] if raw else None, "rawEnd": raw[-1][0] if raw else None,
        "start": pts[0][0] if pts else None, "end": pts[-1][0] if pts else None,
        "points": pts,
    }


def _hist_bars_pairs(bars: List[Dict[str, Any]]) -> List[List[Any]]:
    return [[b["d"], b["c"]] for b in bars]


def build_history() -> Dict[str, Any]:
    """확대 모달용 장기 시계열(올타임)을 모아 data/history.json 페이로드를 만든다."""
    fetchers = {
        "dxy": lambda: fetch_naver_foreign_index_daily(".DXY", days=HIST_NAVER_DAYS, ttl=1800),
        "vix_cboe": fetch_cboe_vix_history,
        "vix_naver": lambda: fetch_naver_foreign_index_daily(".VIX", days=HIST_NAVER_DAYS, ttl=1800),
        "us10y": lambda: fetch_treasury_10y_range(1990, now_kst().year),
        "cnnFg": fetch_cnn_fg_history,
        "cryptoFg": fetch_crypto_fg_history,
        "btc_bc": fetch_btc_blockchain_alltime,
        "btc_cg": lambda: fetch_btc_usd_daily(365),
        "ixic": lambda: fetch_naver_foreign_index_daily(".IXIC", days=HIST_NAVER_DAYS, ttl=1800),
        "dji": lambda: fetch_naver_foreign_index_daily(".DJI", days=HIST_NAVER_DAYS, ttl=1800),
        "ks11": lambda: fetch_naver_kr_daily("KOSPI", HIST_NAVER_DAYS),
        "kq11": lambda: fetch_naver_kr_daily("KOSDAQ", HIST_NAVER_DAYS),
    }
    raw: Dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fn): name for name, fn in fetchers.items()}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                raw[name] = fut.result()
            except Exception:
                raw[name] = []

    series: Dict[str, Any] = {}
    series["dxy"] = _hist_line(
        "달러인덱스 (DXY)", _hist_bars_pairs(raw.get("dxy", [])), 3, "pt", "pct",
        [
            {"v": 100.0, "label": "100 중립", "color": "#94a3b8"},
            {"v": 103.0, "label": "103", "color": "#94a3b8"},
            {"v": 106.0, "label": "106 저항", "color": "#f96875"},
        ],
        "네이버 금융 해외지수 .DXY 일봉",
        "DXY 지수 자체의 공개 API 제공 시작(2011-01-03)부터입니다. 106 이상 강달러 · 100 미만 약달러 구간",
        color="#4fd1ff",
    )
    series["us10y"] = _hist_line(
        "미 10년물 국채금리", raw.get("us10y", []), 3, "%", "bp",
        [
            {"v": 4.5, "label": "4.5% 부담", "color": "#f5b841"},
            {"v": 5.0, "label": "5.0% 압박", "color": "#f96875"},
        ],
        "미 재무부(US Treasury) 일별 국채 수익률 곡선 CSV",
        "미 재무부 일별 수익률 곡선 제공 시작(1990-01-02)부터 올타임. 4.5% 이상 밸류에이션 부담 · 5.0% 이상 긴축 압박 구간",
        color="#a78bfa",
    )
    vix_raw = raw.get("vix_cboe") or raw.get("vix_naver") or []
    series["vix"] = _hist_line(
        "미국 VIX (CBOE)", vix_raw, 2, "pt", "pct",
        [
            {"v": 15.0, "label": "15 안정 상한", "color": "#32d583"},
            {"v": 20.0, "label": "20 경계", "color": "#f5b841"},
            {"v": 30.0, "label": "30 공포", "color": "#f96875"},
        ],
        "CBOE VIX 공식 이력 CSV(VIX_History.csv, 1990-01-02~)",
        "1990-01-02부터 올타임. 15 미만 안정 · 20 이상 경계 · 30 이상 공포 구간",
        color="#f5b841",
    )

    vk_pairs: List[List[Any]] = []
    try:
        p = _vkospi_hist_path()
        if p.exists():
            hd = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(hd, dict):
                for k in sorted(hd.keys()):
                    val = hd[k]
                    if isinstance(val, (int, float)):
                        vk_pairs.append([str(k), float(val)])
    except Exception:
        pass
    if not vk_pairs:
        vk_pairs = [[k, v] for k, v in sorted(VKOSPI_SEED_HIST.items())]
    series["vkospi"] = _hist_line(
        "코스피200 변동성지수 (VKOSPI)", vk_pairs, 2, "pt", "pt",
        [
            {"v": 15.0, "label": "15 안정", "color": "#32d583"},
            {"v": 20.0, "label": "20 경계", "color": "#f5b841"},
            {"v": 30.0, "label": "30 공포", "color": "#f96875"},
        ],
        "KRX 코스피200 변동성지수 종가 (KOSPI Monitor 요약 JSON 경유)",
        "무료 공개 API에 VKOSPI 장기 시계열이 없어(KRX Open API는 인증키·이용신청 필요, KRX 정보데이터시스템은 로그인 필요) 현재값과 최근 누적치만 표시합니다. 매 갱신마다 하루씩 누적되며, 누적이 짧을 때는 '전체'만 활성화됩니다.",
        color="#38bdf8",
    )

    series["cnnFg"] = _hist_line(
        "CNN Fear & Greed", raw.get("cnnFg", []), 1, "/100", "pt",
        [
            {"v": 25.0, "label": "25 극단 공포", "color": "#60a5fa"},
            {"v": 75.0, "label": "75 극단 탐욕", "color": "#f96875"},
        ],
        "CNN Business · Fear & Greed Index (production.dataviz.cnn.io)",
        "CNN이 제공하는 최대 과거 시계열(약 1년)입니다. 그 이전 구간은 공개 API에서 제공하지 않습니다.", color="#f5b841",
    )
    series["cryptoFg"] = _hist_line(
        "크립토 Fear & Greed", raw.get("cryptoFg", []), 0, "/100", "pt",
        [
            {"v": 25.0, "label": "25 극단 공포", "color": "#60a5fa"},
            {"v": 75.0, "label": "75 극단 탐욕", "color": "#f96875"},
        ],
        "alternative.me · Crypto Fear & Greed Index (limit=0 전체)",
        "alternative.me가 제공하는 시작(2018-02-01)부터 올타임 전체입니다.", color="#fb923c",
    )

    btc_merged: Dict[str, float] = {}
    for d, v in (raw.get("btc_bc") or []):
        try:
            btc_merged[str(d)] = float(v)
        except Exception:
            continue
    for b in (raw.get("btc_cg") or []):
        try:
            btc_merged[str(b["d"])] = float(b["c"])
        except Exception:
            continue
    btc_pairs = [[d, btc_merged[d]] for d in sorted(btc_merged)]
    series["btc"] = _hist_line(
        "비트코인 (BTC/USD)", btc_pairs, 2, "$", "pct", [],
        "blockchain.info market-price(2010-08-18~) + CoinGecko 최근 365일",
        "blockchain.info 올타임 시계열(첫 거래 2010-08-18)과 CoinGecko 최근 1년을 합쳤습니다.", color="#fb923c",
    )
    series["dji"] = _hist_line(
        "다우존스 산업평균 (^DJI)", _hist_bars_pairs(raw.get("dji", [])), 2, "pt", "pct", [],
        "네이버 금융 해외지수 .DJI 일봉",
        "네이버 금융 해외지수 제공 시작(2010-07-09)부터 올타임.", color="#94a3b8",
    )

    # 자체 6축 공포탐욕 — 일봉 장기 시계열 + VIX로 올타임 점수를 다시 계산해 압축 보관
    vix_pairs = raw.get("vix_cboe") or raw.get("vix_naver") or []
    vix_bars = [{"d": d, "o": float(v), "h": float(v), "l": float(v), "c": float(v), "v": 0} for d, v in vix_pairs]
    btc_bars = [{"d": d, "o": v, "h": v, "l": v, "c": v, "v": 0} for d, v in btc_pairs]
    fg_specs = [
        ("fg_nasdaq", "나스닥 자체 공포탐욕 (6축)", raw.get("ixic") or [], "나스닥 종합 일봉 + VIX 6축 산출"),
        ("fg_kospi", "코스피 자체 공포탐욕 (6축)", raw.get("ks11") or [], "코스피 종합 일봉 + VIX 6축 산출"),
        ("fg_kosdaq", "코스닥 자체 공포탐욕 (6축)", raw.get("kq11") or [], "코스닥 종합 일봉 + VIX 6축 산출"),
        ("fg_dji", "다우존스 자체 공포탐욕 (6축)", raw.get("dji") or [], "다우존스 일봉 + VIX 6축 산출"),
        ("fg_crypto", "암호화폐 자체 공포탐욕 (6축)", btc_bars, "비트코인 일봉(2010-08-18~) + VIX 6축 산출"),
    ]
    fg_guides = [
        {"v": 25.0, "label": "25 극단 공포", "color": "#60a5fa"},
        {"v": 75.0, "label": "75 극단 탐욕", "color": "#f96875"},
    ]
    for sid, title, idx_bars, src_note in fg_specs:
        if len(idx_bars) < 140 or len(vix_bars) < 2:
            continue
        scores = _fg_scores(idx_bars, vix_bars)
        if not scores:
            continue
        pts = [[s["d"], s["score"]] for s in scores]
        series[sid] = _hist_line(
            title, pts, 0, "/100", "pt", fg_guides, src_note,
            "이 대시보드가 자체 6축으로 산출한 올타임 점수 이력입니다(임의 보정 없음).", color="#f5b841",
        )

    now = now_kst()
    return {
        "schema": 2,
        "generatedAt": now.isoformat(timespec="seconds"),
        "updatedAtKst": now.strftime("%m-%d %H:%M"),
        "note": "그래프 클릭 시 지연 로드하는 올타임 장기 시계열 · 최근 2년 일별, 2~10년 주별, 10년 초과 월별로 압축 · 제공되지 않는 구간은 표시하지 않습니다.",
        "series": series,
    }

# ---------------------------------------------------------------------------
# 종목 분석 (기존 Flask /api/stock 로직 이관)
# ---------------------------------------------------------------------------

def analyze_stock(symbol: str, interval: str = "1d", strategy: str = "contrarian") -> Dict[str, Any]:
    interval = interval if interval in ("1d", "1wk", "1mo") else "1d"
    # 1wk·1mo는 API가 제공하는 올타임(최장 20000달력일≈55년) 일봉을 받아 리샘플하고, 1d는 최근 900일만 받는다.
    days = 20000 if interval in ("1mo", "1wk") else 900
    daily_bars, meta, src_note = fetch_daily_bars(symbol, days=days)
    if len(daily_bars) < 30:
        raise ValueError("차트 데이터가 충분하지 않습니다.")

    bars = resample_bars(daily_bars, interval)
    if len(bars) < 25:
        bars = daily_bars
        interval = "1d"

    # Weekly 20-week MA from the same daily bars (no extra API call)
    w_bars = resample_bars(daily_bars, "1wk")
    w_closes = [b["c"] for b in w_bars]
    w_sma = sma_series(w_closes, 20)
    w_ma20 = _last_valid(w_sma, daily_bars[-1]["c"])
    w_slope_pct = ((w_sma[-1] / w_sma[-5] - 1.0) * 100.0) if (len(w_sma) >= 5 and w_sma[-1] and w_sma[-5]) else 0.0

    closes = [b["c"] for b in bars]
    ma5 = sma_series(closes, 5)
    ma20 = sma_series(closes, 20)
    ma60 = sma_series(closes, 60)
    ma100 = sma_series(closes, 100)
    _, bb_up, bb_lo, bb_pb = bollinger_series(closes, 20, 2.0)
    rsi14 = rsi_series(closes, 14)
    stoch_k = stoch_k_series(bars, 14, 3)
    cci20 = cci_series(bars, 20)
    atr14 = atr_series(bars, 14)

    last_idx = len(bars) - 1
    last = bars[last_idx]
    price = float(last["c"])
    prev_close = bars[last_idx - 1]["c"] if last_idx >= 1 else price
    chg = price - prev_close
    pct = (chg / prev_close * 100.0) if prev_close else 0.0

    cur_ma5 = _last_valid(ma5, price)
    cur_ma20 = _last_valid(ma20, price)
    cur_ma60 = _last_valid(ma60, price)
    cur_ma100 = _last_valid(ma100, price)
    cur_bb_up = _last_valid(bb_up, price * 1.08)
    cur_bb_lo = _last_valid(bb_lo, price * 0.92)
    cur_pb = _last_valid(bb_pb, 50.0)
    cur_rsi = _last_valid(rsi14, 50.0)
    cur_stoch = _last_valid(stoch_k, 50.0)
    cur_cci = _last_valid(cci20, 0.0)
    cur_atr = _last_valid(atr14, price * 0.025)
    atr_pct = (cur_atr / price * 100.0) if price else 2.5

    above_100 = price >= cur_ma100
    above_20w = price >= w_ma20
    dist_100_pct = (price / cur_ma100 - 1.0) * 100.0 if cur_ma100 else 0.0
    dist_20w_pct = (price / w_ma20 - 1.0) * 100.0 if w_ma20 else 0.0

    win20 = bars[max(0, last_idx - 19) : last_idx + 1]
    hi20 = max(b["h"] for b in win20)
    lo20 = min(b["l"] for b in win20)

    signals: List[Dict[str, Any]] = []
    last_buy_i = -999
    last_sell_i = -999
    for i in range(25, len(bars)):
        pb_i, sk_i, cc_i, rs_i = bb_pb[i], stoch_k[i], cci20[i], rsi14[i]
        if None in (pb_i, sk_i, cc_i, rs_i):
            continue
        is_dt = (ma100[i] is not None and bars[i]["c"] < ma100[i])
        if is_dt:
            buy_hits = sum([pb_i <= 2, sk_i <= 15, cc_i <= -130, rs_i <= 28])
        else:
            buy_hits = sum([pb_i <= 12, sk_i <= 22, cc_i <= -100, rs_i <= 36])
        sell_hits = sum([pb_i >= 96, sk_i >= 88, cc_i >= 140, rs_i >= 75])
        if buy_hits >= 3 and (i - last_buy_i) >= 15:
            signals.append({"i": i, "d": bars[i]["d"], "type": "buy", "label": "매수(패닉)" if is_dt else "매수(눌림)", "p": bars[i]["l"], "hits": buy_hits})
            last_buy_i = i
        elif sell_hits >= 3 and (i - last_sell_i) >= 12:
            signals.append({"i": i, "d": bars[i]["d"], "type": "sell", "label": "매도(과열)", "p": bars[i]["h"], "hits": sell_hits})
            last_sell_i = i

    entry1 = min(cur_bb_lo, price * 0.96) if not above_100 else max(cur_ma20, cur_bb_lo)
    if entry1 >= price:
        entry1 = price * 0.95
    entry2 = entry1 * 0.90
    target1 = max(hi20 * 0.98, cur_ma20 * 1.05, price * 1.02)
    target2 = max(hi20, cur_bb_up, target1 * 1.02)
    stop = max(entry2 - 0.5 * cur_atr, 0.01)

    avg_entry = (entry1 + entry2) / 2.0
    rr_ratio = round((target1 - entry1) / max(entry1 - stop, 1e-6), 1)
    rr_now = round((target1 - price) / max(price - stop, 1e-6), 1) if price > stop else 0.0
    rec_weight = 15 if (not above_100 or atr_pct >= 3.0) else (25 if atr_pct >= 2.0 else 35)

    if above_100:
        buy_cond = [
            {"label": "볼린저 %B ≤ 12", "val": round(cur_pb, 1), "hit": cur_pb <= 12},
            {"label": "스토캐스틱 %K ≤ 22", "val": round(cur_stoch, 1), "hit": cur_stoch <= 22},
            {"label": "CCI ≤ -100", "val": round(cur_cci, 0), "hit": cur_cci <= -100},
            {"label": "RSI ≤ 36", "val": round(cur_rsi, 1), "hit": cur_rsi <= 36},
        ]
        buy_rule_label = "눌림 4/4"
    else:
        buy_cond = [
            {"label": "볼린저 %B ≤ 2", "val": round(cur_pb, 1), "hit": cur_pb <= 2},
            {"label": "스토캐스틱 %K ≤ 15", "val": round(cur_stoch, 1), "hit": cur_stoch <= 15},
            {"label": "CCI ≤ -130", "val": round(cur_cci, 0), "hit": cur_cci <= -130},
            {"label": "RSI ≤ 28", "val": round(cur_rsi, 1), "hit": cur_rsi <= 28},
        ]
        buy_rule_label = "패닉 4/4"
    buy_hits_now = sum(1 for x in buy_cond if x["hit"])

    sell_cond = [
        {"label": "볼린저 %B ≥ 96", "val": round(cur_pb, 1), "hit": cur_pb >= 96},
        {"label": "스토캐스틱 %K ≥ 88", "val": round(cur_stoch, 1), "hit": cur_stoch >= 88},
        {"label": "CCI ≥ +140", "val": round(cur_cci, 0), "hit": cur_cci >= 140},
        {"label": "RSI ≥ 75", "val": round(cur_rsi, 1), "hit": cur_rsi >= 75},
    ]
    sell_hits_now = sum(1 for x in sell_cond if x["hit"])

    try:
        macro = compute_macro()
        macro_score = macro["envScore"]
        escape_count = macro["escapeCount"]
        recovery_count = macro["recoveryCount"]
    except Exception:
        macro_score = 45
        escape_count = 1
        recovery_count = 1

    s_trend = clamp(50 + (14 if price > cur_ma20 else -12) + (16 if above_100 else -18) + (10 if cur_ma20 > cur_ma60 else -8) + (8 if above_20w else -10))
    s_reversion = clamp(50 + (50 - cur_rsi) * 0.9 + (12 if buy_hits_now >= 2 else 0) - (16 if sell_hits_now >= 2 else 0))
    avg_vol20 = sum(b["v"] for b in win20) / max(len(win20), 1)
    vol_ratio = (last["v"] / avg_vol20) if avg_vol20 > 0 else 1.0
    s_flow = clamp(50 + (vol_ratio - 1.0) * 18 + (10 if price >= last["o"] else -6))
    s_macro = clamp(macro_score)

    def view_tag(sc: float) -> str:
        if sc >= 65: return "매수"
        if sc <= 36: return "회피"
        return "대기"

    views = [
        {"name": "추세 추종", "score": round(s_trend), "tag": view_tag(s_trend)},
        {"name": "평균 회귀·역발상", "score": round(s_reversion), "tag": view_tag(s_reversion)},
        {"name": "수급·가격행동", "score": round(s_flow), "tag": view_tag(s_flow)},
        {"name": "매크로·리스크", "score": round(s_macro), "tag": view_tag(s_macro)},
    ]

    tags = [v["tag"] for v in views]
    majority_tag = max(("대기", "매수", "회피"), key=lambda t: tags.count(t))
    agree_cnt = tags.count(majority_tag)
    agree_pct = round(agree_cnt / 4.0 * 100.0)
    if majority_tag == "대기" and agree_cnt == 3:
        agree_pct = 71

    overall_score = round(s_trend * 0.30 + s_reversion * 0.25 + s_flow * 0.20 + s_macro * 0.25)
    if overall_score >= 66 and above_100 and escape_count < 2:
        verdict = "분할 매수 우위"
        verdict_sub = "정배열 지지 · 손익비 양호"
        action_banner = "100일선 위 상승 추세 구간입니다. 20일선 지지 확인 시 분할 진입을 고려하세요."
    elif overall_score <= 35 or escape_count >= 3:
        verdict = "관망 · 현금 사수"
        verdict_sub = f"탈출 {escape_count}단계 — 물타기 금지"
        action_banner = f"위험 구간입니다. 평단 아래 추가 매수를 멈추고 극단 패닉(4/4) 신호만 대기합니다 — 현재 {buy_hits_now}/4"
    else:
        verdict = "관망 · 현금 사수" if not above_100 else "중립 · 눌림 대기"
        verdict_sub = f"탈출 {escape_count}단계 — 물타기 금지" if not above_100 else "추세 확인 · 1차 지지 대기"
        action_banner = (
            f"100일선 아래 하락 추세 구간입니다. 눌림 매수는 쓰지 않고, 극단 4/4(패닉)만 봅니다 — 현재 {buy_hits_now}/4"
            if not above_100
            else "추세 중립 구간입니다. 1차 진입가 부근 지지 확인 후 분할 접근하세요."
        )

    upper_wick = last["h"] - max(last["o"], last["c"])
    body = max(abs(last["c"] - last["o"]), 1e-6)
    fake_breakout = upper_wick > body * 2.2 and last["c"] < hi20
    rebound_pct = (price / lo20 - 1.0) * 100.0 if lo20 else 0.0
    second_drop = price < cur_ma20 and last["c"] < bars[last_idx - 1]["c"]
    above_avg60 = price >= cur_ma60

    checks = [
        {
            "ok": not fake_breakout,
            "title": "Fake 돌파 없음" if not fake_breakout else "윗꼬리 저항 주의",
            "desc": "최근 윗꼬리로 저항을 찍고 밀린 자리가 없습니다" if not fake_breakout else "직전 봉에서 윗꼬리 매도 압력이 포착됐습니다",
        },
        {
            "ok": not second_drop,
            "title": "2차 하락 신호 없음" if not second_drop else "단기 하락 압력",
            "desc": f"저점 대비 {rebound_pct:.1f}% 반등 — 20일선 재이탈 점검" if not second_drop else "20일선 아래에서 전일 저점을 위협하고 있습니다",
        },
        {
            "ok": above_avg60,
            "title": "평균 단가 위" if above_avg60 else "평균 단가 아래",
            "desc": f"60봉 평균 단가 대비 {'위 — 본전 정리 압력 낮음' if above_avg60 else '아래 — 상단 매물대 소화 필요'}",
        },
    ]

    disp_name, disp_exch, market_region = SYMBOL_DISPLAY_NAMES.get(
        symbol.upper(),
        (meta.get("shortName") or symbol, EXCHANGE_MAP.get(meta.get("exchangeName", ""), meta.get("exchangeName", "")), "KR" if symbol.upper().endswith((".KS", ".KQ")) else "US"),
    )
    currency = meta.get("currency", "KRW" if market_region == "KR" else "USD")
    unit = "₩" if currency == "KRW" else "$"
    fmt = (lambda v: f"{unit}{round(v):,}") if currency == "KRW" else (lambda v: f"{unit}{v:,.2f}")
    rp = (lambda v: round(float(v), 2)) if currency != "KRW" else (lambda v: int(round(float(v))))

    keep = min(len(bars), BAR_CAP.get(interval, 320))
    offset = len(bars) - keep
    trimmed_bars = [
        [
            b["d"], rp(b["o"]), rp(b["h"]), rp(b["l"]), rp(b["c"]), int(b["v"]),
            rp(ma5[i]) if ma5[i] is not None else None,
            rp(ma20[i]) if ma20[i] is not None else None,
            rp(ma60[i]) if ma60[i] is not None else None,
            rp(ma100[i]) if ma100[i] is not None else None,
            rp(bb_up[i]) if bb_up[i] is not None else None,
            rp(bb_lo[i]) if bb_lo[i] is not None else None,
            round(rsi14[i], 1) if rsi14[i] is not None else None,
        ]
        for i, b in ((i, bars[i]) for i in range(offset, len(bars)))
    ]

    trimmed_signals = [
        {"idx": s["i"] - offset, "d": s["d"], "type": s["type"], "label": s["label"], "p": rp(s["p"]), "hits": s["hits"]}
        for s in signals if s["i"] >= offset
    ][-12:]

    return {
        "symbol": symbol.upper(),
        "name": disp_name,
        "exchange": disp_exch,
        "market": market_region,
        "currency": currency,
        "interval": interval,
        "strategy": strategy,
        "dataDate": last["d"],
        "totalBars": len(bars),
        "shownBars": len(trimmed_bars),
        "updatedAt": now_kst().strftime("%H:%M:%S"),
        "quote": {
            "price": rp(price), "prev": rp(prev_close),
            "open": rp(last["o"]), "high": rp(last["h"]), "low": rp(last["l"]),
            "volume": int(last["v"]), "chg": rp(chg), "pct": round(pct, 2),
        },
        "indicators": {
            "ma5": rp(cur_ma5), "ma20": rp(cur_ma20), "ma60": rp(cur_ma60), "ma100": rp(cur_ma100),
            "wMa20": rp(w_ma20), "wSlopePct": round(w_slope_pct, 1),
            "dist100Pct": round(dist_100_pct, 1), "dist20wPct": round(dist_20w_pct, 1),
            "above100": above_100, "above20w": above_20w,
            "bbPctB": round(cur_pb, 1), "rsi14": round(cur_rsi, 1), "stochK": round(cur_stoch, 1),
            "cci20": round(cur_cci, 0), "atr": rp(cur_atr), "atrPct": round(atr_pct, 1),
        },
        "plan": {
            "entry1": rp(entry1), "entry2": rp(entry2),
            "target1": rp(target1), "target2": rp(target2), "stop": rp(stop),
            "entry1Pct": round((entry1 / price - 1.0) * 100.0, 1),
            "entry2Pct": round((entry2 / price - 1.0) * 100.0, 1),
            "target1Pct": round((target1 / price - 1.0) * 100.0, 1),
            "target2Pct": round((target2 / price - 1.0) * 100.0, 1),
            "stopPct": round((stop / price - 1.0) * 100.0, 1),
            "target1FromAvgPct": round((target1 / avg_entry - 1.0) * 100.0, 1),
            "target2FromAvgPct": round((target2 / avg_entry - 1.0) * 100.0, 1),
            "rrRatio": rr_ratio, "rrNow": rr_now, "recWeight": rec_weight,
        },
        "verdict": {
            "title": verdict, "sub": verdict_sub, "score": overall_score,
            "scoreNote": "매수 우위" if overall_score >= 65 else ("매도·위험 우위" if overall_score <= 35 else "매수·매도 팽팽"),
            "escapeCount": escape_count, "recoveryCount": recovery_count,
            "banner": action_banner, "buyHits": buy_hits_now, "sellHits": sell_hits_now, "buyRuleLabel": buy_rule_label,
        },
        "buyCond": buy_cond,
        "sellCond": sell_cond,
        "scorecard": {
            "majority": majority_tag, "agreeCnt": agree_cnt, "agreePct": agree_pct,
            "views": views, "checks": checks,
            "profiles": [
                {
                    "id": "trend", "name": "추세추종형", "fit": round(clamp(s_trend * 0.8 + s_macro * 0.2)),
                    "cond": "100일선·주봉 20주선 상회 및 거래량 동반 돌파 시",
                    "entry": "20일선 지지 확인 후 1차 50% 분할 진입",
                    "stop": "종가 기준 20일선 하향 이탈 시 축소",
                    "target": "직전 고점 및 볼린저 상단 분할 익절",
                    "note": "역배열·하락 추세에서는 신규 추격 금지",
                },
                {
                    "id": "contrarian", "name": "역발상 분할형", "fit": round(clamp(s_reversion * 0.8 + 15)),
                    "cond": "과매도 4대 지표(볼밴·스토캐스틱·CCI·RSI) 동시 충족 시",
                    "entry": f"1차 지지({fmt(entry1)}) 30% · 2차 바닥({fmt(entry2)}) 30%",
                    "stop": f"종가 기준 {fmt(stop)} 이탈 시 무효",
                    "target": f"1차 목표 {fmt(target1)} 부근 분할 청산",
                    "note": "반등이 약하면 본전 부근에서 비중 축소",
                },
                {
                    "id": "defensive", "name": "보수적 방어형", "fit": round(clamp(100 - s_macro * 0.3 + escape_count * 12)),
                    "cond": "VIX 22 이상 · DXY 106 이상 · 지수 20주선 이탈 중 하나라도 걸릴 때",
                    "entry": f"현금 50~60% 유지, {fmt(entry1)} 이하에서만 30% 이하 소액",
                    "stop": f"진입 시 {fmt(stop)}",
                    "target": f"{fmt(target1)} 부근 분할 청산",
                    "note": "물타기·추격 금지. 본전 부근 정리 후 하위 지지 재진입",
                },
            ],
        },
        "bars": trimmed_bars,
        "signals": trimmed_signals,
        "sourceNote": f"{src_note} · 참고용(투자 권유 아님)",
    }


# ---------------------------------------------------------------------------
# 빌드 오케스트레이션
# ---------------------------------------------------------------------------

def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def build_symbol(entry: Dict[str, str]) -> Tuple[str, Optional[Dict[str, Any]], Optional[str]]:
    sym = entry["symbol"]
    out_path = SYMBOLS_DIR / symbol_file(sym)
    try:
        intervals: Dict[str, Any] = {}
        # 1mo(최장 2600일)를 먼저 조회 → 캐시 1회로 1wk·1d까지 커버
        for interval in ("1mo", "1wk", "1d"):
            st = analyze_stock(sym, interval)
            intervals[st["interval"]] = st
        payload = {
            "symbol": sym,
            "name": entry.get("name") or sym,
            "market": entry.get("market") or "US",
            "updatedAt": now_kst().strftime("%Y-%m-%d %H:%M:%S KST"),
            "intervals": {k: intervals[k] for k in ("1d", "1wk", "1mo") if k in intervals},
        }
        _write_json(out_path, payload)
        return sym, payload, None
    except Exception as e:
        # 실패 시 기존 파일을 지우지 않고 그대로 둔다(마지막 성공 데이터 유지)
        return sym, None, f"{sym}: {e}"


def main() -> int:
    global DATA_DIR, SYMBOLS_DIR
    ap = argparse.ArgumentParser(description="주식 매매 타이밍 대시보드 정적 데이터 생성")
    ap.add_argument("--only", default="", help="쉼표 구분 심볼만 갱신 (예: GOOGL,005930.KS). 비우면 전체")
    ap.add_argument("--skip-symbols", action="store_true", help="종목 파일은 건드리지 않고 요약 데이터만 갱신")
    ap.add_argument("--workers", type=int, default=4, help="종목 병렬 처리 수 (기본 4)")
    ap.add_argument("--out-dir", default=str(DATA_DIR), help="출력 디렉터리 (기본 data/)")
    args = ap.parse_args()

    DATA_DIR = Path(args.out_dir)
    SYMBOLS_DIR = DATA_DIR / "symbols"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SYMBOLS_DIR.mkdir(parents=True, exist_ok=True)

    started = time.time()
    warnings: List[str] = []

    print(f"[{now_kst().strftime('%Y-%m-%d %H:%M:%S KST')}] 데이터 갱신 시작 (cache: {CACHE_DIR})")

    # 1) 요약 데이터 — 매크로 / 매크로 상세 / 자체 공포탐욕(5개 시장) 병렬
    print("· 매크로 · 심리 · 공포탐욕 계산 중...")
    macro: Dict[str, Any]
    extra: Dict[str, Any]
    fear_greed: Dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=7) as ex:
        f_macro = ex.submit(compute_macro)
        f_extra = ex.submit(compute_macro_extra)
        f_fg = {m: ex.submit(compute_fear_greed, m) for m in FG_MARKETS}
        try:
            macro = f_macro.result()
        except Exception as e:
            print(f"!! 매크로 계산 실패: {e}")
            return 1
        try:
            extra = f_extra.result()
        except Exception as e:
            warnings.append(f"macroExtra: {e}")
            extra = {"error": str(e)}
        for m, fut in f_fg.items():
            try:
                fear_greed[m] = fut.result()
            except Exception as e:
                warnings.append(f"fearGreed[{m}]: {e}")

    # 1-b) 확대 모달용 장기 시계열 (그래프 클릭 시 지연 로드) — data/history.json
    print("· 확대 차트용 장기 시계열(history.json) 수집 중...")
    try:
        history = build_history()
        _write_json(DATA_DIR / "history.json", history)
        parts = []
        for sid, s in (history.get("series") or {}).items():
            parts.append(f"{sid} {s.get('count', 0)}개({s.get('start')}~{s.get('end')})")
        print(f"  ✓ history.json: {len(history.get('series') or {})}개 시리즈 · {len(json.dumps(history, ensure_ascii=False, separators=(',', ':'))):,}B")
        print("    " + " · ".join(parts))
    except Exception as e:
        warnings.append(f"history: {e}")
        print(f"  ! history.json 생성 실패: {e}")

    # 2) 종목별 분석
    only_set = {s.strip().upper() for s in args.only.split(",") if s.strip()}
    if args.skip_symbols:
        targets: List[Dict[str, str]] = []
    elif only_set:
        targets = [s for s in SYMBOLS if s["symbol"].upper() in only_set]
    else:
        targets = list(SYMBOLS)

    if targets:
        print(f"· 종목 분석 {len(targets)}개 (병렬 {args.workers})...")
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
            futs = {ex.submit(build_symbol, entry): entry["symbol"] for entry in targets}
            for fut in as_completed(futs):
                sym, payload, err = fut.result()
                if err:
                    warnings.append(err)
                    print(f"  ✗ {err}")
                else:
                    n1d = payload["intervals"]["1d"]["shownBars"]
                    print(f"  ✓ {sym}: 1d {n1d}봉, 1d {payload['intervals']['1d']['dataDate']}")

    # 3) 종목 디렉터리 (실제 파일이 있는 것만)
    symbol_index: List[Dict[str, Any]] = []
    for entry in SYMBOLS:
        fn = symbol_file(entry["symbol"])
        if (SYMBOLS_DIR / fn).exists():
            disp = SYMBOL_DISPLAY_NAMES.get(entry["symbol"].upper())
            symbol_index.append({
                "symbol": entry["symbol"],
                "name": disp[0] if disp else entry["name"],
                "market": entry["market"],
                "file": fn,
            })
        elif entry["symbol"].upper() in only_set:
            warnings.append(f"{entry['symbol']}: 파일 없음")

    # 칩(빠른 선택) 목록도 디렉터리에 있는 것만
    chips = [c for c in DEFAULT_CHIPS if any(s["symbol"].upper() == c["symbol"].upper() for s in symbol_index)]

    now = now_kst()
    dashboard = {
        "meta": {
            "schema": 1,
            "generatedAt": now.isoformat(timespec="seconds"),
            "generatedAtKst": now.strftime("%m-%d %H:%M"),
            "asOf": now.strftime("%Y-%m-%d"),
            "warnings": warnings,
            "note": "공개 데이터(네이버 금융·미 재무부·CoinGecko·CNN·alternative.me) 기반 자동 갱신 · 참고용, 투자 권유 아님",
        },
        "defaultSymbol": "GOOGL",
        "defaultInterval": "1d",
        "chips": chips,
        "symbols": symbol_index,
        "macro": macro,
        "macroExtra": extra,
        "fearGreed": fear_greed,
    }
    _write_json(DATA_DIR / "dashboard.json", dashboard)

    total_bytes = (DATA_DIR / "dashboard.json").stat().st_size
    sym_bytes = sum(p.stat().st_size for p in SYMBOLS_DIR.glob("*.json"))
    hist_path = DATA_DIR / "history.json"
    hist_bytes = hist_path.stat().st_size if hist_path.exists() else 0
    print(f"완료: dashboard.json {total_bytes:,}B · symbols {len(symbol_index)}개 {sym_bytes:,}B · history.json {hist_bytes:,}B · {time.time() - started:.1f}s")
    if warnings:
        print("경고:")
        for w in warnings:
            print("  -", w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
