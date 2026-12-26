# 📈 주식 매매 타이밍 대시보드 (Stock Timing Dashboard)

호성 님 가족 공유용 **주식 매매 타이밍 대시보드**입니다.
GitHub Public 저장소 + **GitHub Pages 정적 사이트**로 운영되며, GitHub Actions가 하루 3번 공개 시세 API로 데이터를 다시 모아 `data/`를 자동 갱신합니다.

| 항목 | 값 |
| --- | --- |
| 라이브 URL | https://blind-knight-dev.github.io/stock-timing-dashboard/ |
| 저장소 | https://github.com/blind-knight-dev/stock-timing-dashboard (Public) |
| 화면 잠금 | 클라이언트 사이드 비밀번호 게이트 (아래 "화면 잠금" 참고) |
| 기존 Pickle 미니앱 | `db93ea59-495e-4e9d-b95a-9dcb8f45187b` — **레거시**. 새 기능·수정은 이 저장소가 기준 |

> **운영 메모 (2026-12-26)**: 실제 사이트는 현재 **`gh-pages` 브랜치**에서 서빙됩니다(Pages: Deploy from a branch, `gh-pages` / `/`). `main`과 내용을 항상 같게 유지하고 **두 브랜치에 함께 푸시**하세요.
> `.github/workflows/*.yml` 자동 갱신 워크플로는 현재 Pickle GitHub 연결의 `workflows` 권한 제약으로 저장소에 반영되지 않았습니다(§7의 워크플로 파일은 방식 확정 후 추가). 그때까지 데이터 갱신은 로컬/예약 실행으로 `scripts/update_data.py` → `data/` 커밋→ `main`·`gh-pages` 푸시로 합니다.

> 이 저장소는 **오이(Pickle) · 클로드 듀엣 · 뮤즈** 등 여러 AI 도구가 함께 읽고 수정·PR할 수 있도록 작성된 실무 문서입니다.
> 코드를 바꾸기 전에 이 README의 "공통 주의사항"과 "데이터 스키마"를 먼저 확인하세요.

---

## 1. 아키텍처 (Flask 서버 없음)

```
[공개 데이터 소스]                 [GitHub Actions]                       [GitHub Pages]
 Naver Finance 일봉/지수/환율  ─┐   .github/workflows/update-data.yml      index.html (정적 1파일)
 US Treasury 국채 수익률 CSV     ├─→ scripts/update_data.py ──커밋·푸시─→  ├─ fetch data/dashboard.json
 CoinGecko 비트코인(USD)       │     · 지표 계산(RSI/볼밴/CCI/ATR…)       └─ fetch data/symbols/<FILE>.json
 alternative.me Crypto F&G     │     · data/*.json 생성
 CNN Fear & Greed              │            │
 KOSPI Monitor(VKOSPI 보강)    │            └─ data/ 변경 없으면 커밋 생략
 Yahoo Finance(폴백)       ────┘
```

- 페이지는 `index.html` **한 파일**(CSS·JS 인라인)과 `data/` 정적 JSON만 사용합니다. 백엔드·프록시·`/api/...` 호출은 **없습니다**.
- 배포는 **GitHub Actions Pages 워크플로**(`configure-pages` → `upload-pages-artifact` → `deploy-pages`)로 합니다.
  - `update-data.yml`: 데이터 갱신 후 `data/`를 커밋·푸시하고 이어서 Pages로 배포(2번째 job `deploy`).
  - `deploy-pages.yml`: `index.html`·`data/**` 등이 `main`에 푸시되면 Pages로 배포(사람/AI가 직접 커밋할 때).
  - 최초 실행 시 `configure-pages@v5 (enablement: true)` 가 Pages를 자동 활성화합니다(Source: GitHub Actions).
- 과거 Pickle 미니앱 백엔드(Flask, 64KB 응답 한도·10초 타임아웃·프록시)에서 발생하던 네트워크 오류를 없앤 구성입니다. (원인은 [§9](#9-기존-pickle-미니앱-네트워크-오류-원인-참고) 참고)

## 2. 저장소 구조

```
.
├── index.html                      # 정적 대시보드 (CSS/JS 인라인, 화면 잠금 게이트 포함)
├── data/
│   ├── dashboard.json              # 요약: 거시·심리·실적·공포탐욕(5개 시장)·종목 디렉터리(~22KB)
│   ├── history.json                # 확대 차트 모달용 올타임 시계열 13종 (그래프 클릭 시 지연 로드, ~260KB)
│   └── symbols/<FILE>.json         # 종목별 1d(최근 500봉≈2년)/1wk·1mo(올타임) 분석 + 차트 봉 데이터 (~120–250KB/종목)
├── scripts/
│   ├── update_data.py              # 데이터 수집·지표 계산·JSON 생성 (핵심 스크립트)
│   └── set_password.py             # 화면 잠금 비밀번호(SHA-256) 설정 도우미
├── .github/workflows/
│   ├── update-data.yml             # 자동 갱신(스케줄 3회 + 수동 실행) → 커밋·푸시 → Pages 배포
│   └── deploy-pages.yml            # main 푸시 시 Pages 배포
├── .gitignore                      # __pycache__, .cache/ 등 제외
└── README.md
```

`data/symbols/` 파일명 규칙: 심볼의 영문·숫자 외 문자를 `_`로 바꾼 뒤 `.json`
예) `GOOGL` → `GOOGL.json`, `005930.KS` → `005930_KS.json`, `^KS11` → `KS11.json`, `^GSPC` → `GSPC.json`

## 3. 로컬 실행·확인 방법

### 확대 차트 모달 · 기간 프리셋 (UI 기능)

- 모든 차트 카드(4대 지수 카드, 달러인덱스·미 10년물 카드, VIX·VKOSPI·CNN F&G·크립토 F&G 카드, 거시 방어 프레임 카드 4종, 자체 공포탐욕 30일 막대)와 메인 캔들스틱+RSI 차트를 **클릭하면 확대 모달**이 열린다(모달 배경 클릭 · `ESC` · `×`로 닫힘).
- 모달: 기간 버튼 **`1개월·3개월·6개월·1년·3년·5년·10년·전체`** (보유 데이터보다 긴 기간은 비활성화 + 실제 시작일 안내), Canvas(Retina 대응) 선/영역 또는 캔들+RSI 차트, 최고/최저/시작→종료/평균 요약 칩, 마우스·터치 크로스헤어 툴팁, 기준선 점선 가이드.
- 메인 차트 상단에도 같은 기간 프리셋이 있으며, 현재 봉(`일봉`≈2년)으로 못 보는 기간은 더 긴 봉(`주봉`·`월봉`)으로 자동 전환해 보여 준다. `전체`는 확보한 올타임 전체다.
- 데이터는 `data/history.json`(지표)을 클릭 시 지연 로드하고, 지수·종목은 `data/symbols/<FILE>.json`의 `1d/1wk/1mo`를 재사용한다.

```bash
# 1) 의존성 (requests 하나면 충분)
pip install requests

# 2) 데이터 생성 (전체 종목, 보통 10~40초)
python3 scripts/update_data.py

# 특정 종목만 다시 계산 / 요약만 갱신
python3 scripts/update_data.py --only GOOGL,005930.KS
python3 scripts/update_data.py --skip-symbols

# 3) 정적 사이트 로컬 서빙 → 브라우저에서 http://localhost:8000/ 열기
python3 -m http.server 8000
```

> 로컬에서는 화면 잠금이 켜져 있으므로(§6) 테스트용으로는 `python3 scripts/set_password.py --clear` 로 잠시 끄거나, 브라우저에서 정해진 비밀번호를 입력하세요. **`--clear`로 바꾼 파일을 커밋하지 마세요.**

### 스모크 테스트 (커밋 전 필수)

```bash
# 문법
python3 -m py_compile scripts/update_data.py scripts/set_password.py

# JSON 구조·값 검증 (예시)
python3 - <<'PY'
import json, pathlib
d = json.loads(pathlib.Path("data/dashboard.json").read_text(encoding="utf-8"))
for k in ("meta","chips","symbols","macro","macroExtra","fearGreed"):
    assert k in d, k
assert set(d["fearGreed"]) == {"nasdaq","kospi","kosdaq","dji","crypto"}
assert len(d["symbols"]) >= 14
for s in d["symbols"]:
    f = pathlib.Path("data/symbols")/s["file"]
    assert f.exists(), f
    j = json.loads(f.read_text(encoding="utf-8"))
    for iv in ("1d","1wk","1mo"):
        assert iv in j["intervals"], (f, iv)
        st = j["intervals"][iv]
        assert len(st["bars"][-1]) == 13 and len(st["bars"]) > 25
print("OK:", len(d["symbols"]), "symbols,", len(d["fearGreed"]), "fear&greed markets")
h = json.loads(pathlib.Path("data/history.json").read_text(encoding="utf-8"))
assert "vix" in h["series"] and len(h["series"]["vix"]["points"]) > 100, "history.json 이상"
print("OK history.json:", len(h["series"]), "series")
PY

# JS 문법 (node가 있을 때)
python3 - <<'PY' > /tmp/dash.js
import re; print(re.search(r"<script>(.*)</script>", open("index.html",encoding="utf-8").read(), re.S).group(1))
PY
node --check /tmp/dash.js
```

## 4. `scripts/update_data.py` 상세

### 4-1. 옵션

| 옵션 | 설명 |
| --- | --- |
| `--only GOOGL,005930.KS` | 지정 심볼의 `data/symbols/*.json`만 다시 계산 (대시보드 요약은 항상 갱신) |
| `--skip-symbols` | 종목 파일은 건드리지 않고 `data/dashboard.json`만 갱신 |
| `--workers N` | 종목 병렬 분석 수 (기본 4 — 외부 API 예의상 4 이상 권장하지 않음) |
| `--out-dir DIR` | 출력 디렉터리 변경 (기본 `data/`) |
| 환경변수 `STOCK_CACHE_DIR` | 캐시 디렉터리 (기본 `.cache/stock`, gitignore됨) |

### 4-2. 출력 파일

| 파일 | 내용 |
| --- | --- |
| `data/dashboard.json` | `meta`(생성 시각·경고), `chips`(빠른 선택 7종), `symbols`(디렉터리), `macro`, `macroExtra`, `fearGreed`(5개 시장) |
| `data/symbols/<FILE>.json` | 종목 1개의 `intervals: { "1d", "1wk", "1mo" }` — 각각 `analyze_stock()` 결과 전체. `1d`는 최근 500봉(약 2년), `1wk`·`1mo`는 API 제공 시작(국내 1990년·미국 2010년 등)부터 올타임 |
| `data/history.json` | 확대 모달용 올타임 장기 시계열 `series` 13종 (`dxy`, `us10y`, `vix`, `vkospi`, `cnnFg`, `cryptoFg`, `btc`, `dji`, 자체 6축 F&G 5개 시장). 최근 2년 일별 · 2~10년 주별 · 10년 초과 월별로 압축 |

### 4-3. 종목 목록

- `scripts/update_data.py` 의 **`SYMBOLS`** 리스트가 유일한 기준입니다. 종목을 추가/제거하려면 이 리스트를 고치고 `scripts/update_data.py`를 실행해 해당 `data/symbols/*.json`을 생성·삭제하세요.
- 현재 19종: `GOOGL`, `005930.KS`(삼성전자), `000660.KS`(SK하이닉스), `229200.KS`(KODEX 코스닥150), `042700.KS`(한미반도체), `001820.KS`(삼화콘덴서), `NVDA`, `MSFT`, `META`, `AMZN`, `AAPL`, `TSLA`, `AVGO`, `ORCL`, `QQQ`, `^KS11`(코스피), `^KQ11`(코스닥), `^IXIC`(나스닥), `^GSPC`(S&P 500).
- `DEFAULT_CHIPS` = 페이지 상단 빠른 선택 칩(7종). `SYMBOL_DISPLAY_NAMES` = 표시 이름·거래소·시장(KR/US) 수동 매핑(없으면 Naver 메타데이터 사용).
- `SPY` 는 Naver 해외종목에 없고 Yahoo가 429를 반환해 제외했습니다. 다시 추가하려면 다른 소스(ETF 일봉)가 필요합니다.
- 검색은 브라우저에서 `data/dashboard.json > symbols` 디렉터리를 **로컬 필터**합니다(외부 검색 API 없음). 디렉터리에 없는 종목은 "저장된 종목 목록에 없음" 안내만 표시합니다.

### 4-4. 외부 데이터 소스 · 캐시 TTL · 폴백

모든 소스는 **① 신선한 캐시 → ② 외부 요청 → ③ 실패 시 만료 캐시(stale) → ④ 내장 폴백 상수** 순서로 내려갑니다. 스크립트가 예외로 죽지 않고 최소한 이전 값/폴백으로 JSON을 만듭니다.

| 대상 | 소스 | 캐시 키 / TTL(초) | 실패 시 폴백 |
| --- | --- | --- | --- |
| 국내 종목·지수 일봉 | Naver `api.finance.naver.com/siseJson.naver` | `nkr2_<code>` / 240 | 만료 캐시 → 없으면 해당 심볼 실패(기존 파일 유지) |
| 해외 종목·지수 일봉 | Naver `api.stock.naver.com/chart/foreign/{item\|index}/<code>/day` | `nfg2_{i\|s}_<code>` / 240 (DXY·VIX 180) | 만료 캐시 → Yahoo → 실패 |
| 비트코인 USD 일봉 | CoinGecko `coins/bitcoin/market_chart` (최대 365일) | `cg_btc_usd_v1` / 600 | 만료 캐시 |
| USD/KRW | Naver `m.stock.naver.com/front-api/marketIndex/prices` `FX_USDKRW` | `naver_fx_usdkrw_v1` / 600 | 만료 캐시 → 0값(카드 "시세 대기") |
| 미 10년물 | US Treasury `daily-treasury-rates.csv/<년>` (1990년~ 현재 연도별 병렬, `update_data.py`의 확대 시리즈용) | `ust_10y_v1` / 1800 · `ust_10y_y_<년>_v2` / 올해 1일·과거 30일 | 만료 캐시 → CNBC US10Y → 폴백 5.04%(2026-12-24) |
| VIX 올타임 | Cboe 공식 CSV `cdn.cboe.com/.../VIX_History.csv` (1990-01-02~) | `cboe_vix_hist_v1` / 43200 | 만료 캐시 → 네이버 `.VIX`(2011년~) |
| 비트코인 올타임 | blockchain.info `charts/market-price?timespan=all&sampled=false` (2010-08-18~) + CoinGecko 최근 365일 | `btc_bc_all_v1` / 7일 | 만료 캐시 |
| 크립토 F&G 올타임 | `api.alternative.me/fng/?limit=0` (2018-02-01~ 전체) | `crypto_fg_hist_0_v1` / 1800 | 만료 캐시 |
| 해외 심볼 최후 폴백 | Yahoo `query2/query1 .../v8/finance/chart` (자주 429) | `yfd_<sym>_<range>` / 300 | 만료 캐시 → 실패 |
| 거시 번들(지수 4·VIX·DXY·10Y·BTC·FX·탈출/회복 점수) | 위 소스 조합, 병렬 조회 | `macro_bundle_v4` / 120 | 부분 실패 시 해당 값 폴백, 나머지 정상 |
| 달러·금리·FOMC·실적 번들 | 위 소스 + 내장 상수(FOMC·실적 캘린더) | `macro_extra_v2` / 120 | 항목별 캐시→폴백 상수 |
| VKOSPI | KOSPI Monitor 요약 JSON `market.vkospi` + `vkospi_hist.json` + 시드값 | `vkospi_live_v1` / 600 | 시드값 2026-12-24 41.00 |
| CNN Fear & Greed | `production.dataviz.cnn.io/index/fearandgreed/graphdata` (Referer `edition.cnn.com`) | `cnn_fg_v1` / 600 | 만료 캐시 → `CNN_FG_FALLBACK`(54.3, 2026-12-24) |
| 크립토 Fear & Greed | `api.alternative.me/fng/?limit=31` | `crypto_fg_v1` / 600 | 만료 캐시 → `CRYPTO_FG_FALLBACK`(15, 2026-12-26) |
| 자체 6축 공포탐욕 | 위 일봉 + VIX로 계산 (시장별) | `fg_v3_<market>` / 180 | 계산 실패 시 해당 시장 미포함(경고 기록) |
| FOMC·연준 금리 | 내장 상수 (`FOMC_2026_DECISIONS`, `FOMC_2027_MEETINGS`, `FED_SNAPSHOT`) — federalreserve.gov 2026-12-09 확인값 | 없음 (코드 상수) | — |
| 빅테크 실적 9종 | 내장 상수 (`BIG_TECH_EARNINGS`) — 각사 IR·SEC 8-K, 컨센서스 CNBC/LSEG | 없음 | — |

**중요: 내장 상수(연준 금리·FOMC 일정·빅테크 실적)는 2026-12-26 시점 스냅샷입니다.** 다음 FOMC 결정이나 실적 발표 후에는 코드의 상수를 직접 갱신해야 합니다(§8 체크리스트).

#### 주의: 캐시 구조와 데이터 길이

- Naver 일봉 캐시는 **심볼당 최장 구간 하나**(`{"span": 일수, "bars": [...]}`)만 저장하고 요청 일수만큼 잘라 씁니다. 종목 분석은 `1mo`(2600일) → `1wk`(1400일) → `1d`(900일) 순으로 불러 한 번의 요청으로 세 구간을 모두 커버합니다.
- 차트 봉 데이터는 `BAR_CAP = {"1d": 500, "1wk": 320, "1mo": 160}` 으로 잘라 `bars`에 담지만, 지표 계산은 전체 봉으로 수행합니다.
- 캐시 파일 쓰기는 `임시파일 → 원자적 교체` 로 동시성 안전하게 처리됩니다.

### 4-5. 계산 로직 요약

- 지표: SMA(5/20/60/100), 볼린저(20, 2σ)와 %B, RSI(14), 스토캐스틱 %K(14, 3), CCI(20), ATR(14), 주봉 20주선(일봉 리샘플).
- 매매 플랜: 1차/2차 진입가, 1차/2차 목표가, 손절가, 손익비, 권장 비중.
- 판단: 4개 관점(추세추종·평균회귀·수급·매크로) 점수 → 종합 점수·판정 배너, 매수/매도 조건 4종 hit 수, 안전장치 4종, FAKE 돌파·2차 하락·60봉 평균 체크.
- 거시 방어 프레임: VIX·DXY·미 10년물·QQQ 100일선으로 **탈출 단계(/4)**, VIX 안정·QQQ 20일선·S&P 500 100일선으로 **회복 단계(/3)**, 지수환경 점수(0~100).
- 자체 6축 공포탐욕: 지수 모멘텀(125일선 대비)·하락 변동성(VIX)·RSI·52주 고점 위치·단기 추세(20일선)·장기 추세(60일선) 가중 평균. CNN·크립토 공식 지수와는 별개.
- 확대 차트용 장기 시계열(`build_history()`): 각 소스의 올타임 원본에서 **최근 2년 일별 · 2~10년 주별 · 10년 초과 월별(각 기간 마지막 값)**로 압축해 `data/history.json`에 담는다. 자체 6축 F&G는 장기 일봉 + VIX(Cboe)로 올타임 점수를 다시 계산해 같은 규칙으로 압축한다. VKOSPI는 무료 공개 장기 소스가 없어(KRX Open API 인증키 필요) 누적치만 담고 모달에 한계를 표시한다.

## 5. 데이터 스키마

### 5-1. `data/dashboard.json`

```jsonc
{
  "meta": {
    "schema": 1,
    "generatedAt": "2026-12-26T14:49:00+09:00",  // ISO, KST
    "generatedAtKst": "12-26 14:49",              // 화면 표시용
    "asOf": "2026-12-26",
    "warnings": [],                               // 실패한 심볼/시장 메시지
    "note": "공개 데이터 … 투자 권유 아님"
  },
  "defaultSymbol": "GOOGL",
  "defaultInterval": "1d",
  "chips": [{ "symbol": "GOOGL", "name": "알파벳 Class A", "market": "US" }],
  "symbols": [{ "symbol": "005930.KS", "name": "삼성전자", "market": "KR", "file": "005930_KS.json" }],
  "macro": {
    "updatedAt": "12-26 14:49",
    "indices": [{ "key": "kospi", "label": "코스피", "region": "KR", "price": 5246.43, "pct": 0.44, "date": "2026-12-24" }],
    "badge": "현금 사수 대기 (FOMO 금지)", "sub": "…", "tone": "warn|neutral|good",
    "envScore": 48, "escapeCount": 3, "escapeChecks": [{ "name": "…", "hit": true }],
    "recoveryCount": 2, "recoveryChecks": [{ "name": "…", "hit": true }],
    "qqq": { "price": 0, "ma100": 0, "below100": false },
    "fxKrw": 1340.2, "fxKrwDate": "2026-12-24",
    "cards": [{ "key": "vix|dxy|us10y|btc", "title": "…", "tag": "…", "value": "14.82",
                "pct": -5.48, "desc": "…", "ratio": 32.9, "ticks": ["0","22 / 28 / 40","45"], "color": "#f5b841" }]
  },
  "macroExtra": {
    "asOf": "2026-12-26", "updatedAt": "12-26 14:49",
    "dxy":   { "value": 106.064, "prev": 106.365, "chg": -0.301, "pct1d": -0.28, "pct1m": 2.17, "pct3m": 4.72,
               "date": "2026-12-24", "zone": "강달러", "zoneDesc": "…", "spark": [/*30개*/], "source": "…" },
    "us10y": { "value": 5.04, "prev": 5.03, "chgBp": 1.0, "pct": 0.2, "pct1m": 2.65, "date": "…",
               "zone": "5%대 · 긴축 압박", "zoneDesc": "…", "spark": [], "source": "…" },
    "vix":   { "value": 14.82, "prev": 15.68, "chg": -0.86, "pct": -5.48, "pct1m": -43.78, "date": "…",
               "zone": "안정|보통|경계|공포", "zoneDesc": "…", "spark": [], "source": "…" },
    "vkospi":{ "value": 41.0, "prev": 41.59, "chg": -0.59, "pct": -1.42, "date": "…", "zone": "공포", "zoneDesc": "…", "source": "…" },
    "cnnFg": { "available": true, "score": 54.3, "rating": "neutral", "ratingKr": "중립", "ratingEn": "Neutral",
               "date": "2026-12-24", "previousClose": 48.7, "previous1Week": 37.4, "previous1Month": 11.0, "previous1Year": 58.0,
               "spark": [], "source": "…" },
    "cryptoFg": { "available": true, "value": 15, "classification": "Extreme Fear", "ratingKr": "극단 공포",
                  "date": "2026-12-26", "previousClose": 15, "previous1Week": 12, "previous1Month": 11, "spark": [], "source": "…" },
    "fed": { "lower": 4.0, "upper": 4.25, "rangeText": "4.00% ~ 4.25%", "lastDecision": "2026-12-09",
             "lastChangeText": "…", "vote": "12-0", "statement": "…", "sepNote": "…",
             "next": { "meeting": "1월 26–27일", "decisionDate": "2027-01-27", "sep": false, "note": "", "dday": 32 },
             "meetings2026": [{ "decisionDate": "…", "meeting": "…", "range": "…", "outcome": "동결|인상", "changeBp": 0, "sep": false, "vote": "…", "daysAgo": 17 }],
             "meetings2027": [{ "meeting": "…", "decisionDate": "…", "sep": true, "note": "점도표(SEP)", "dday": 32, "past": false }] },
    "bigTech": [ { "symbol": "MSFT", "name": "마이크로소프트", "tag": "하이퍼스케일러",
                   "last": { "quarter": "…", "date": "…", "revenue": "$92.3B", "revenueYoy": 19, "eps": "…", "epsBasis": "…",
                             "epsYoy": 18, "revBeat": "상회|하회|혼재", "epsBeat": "…", "consensus": "…", "note": "…", "daysAgo": 59 },
                   "next": { "quarter": "…", "date": "2027-01-27", "status": "예상(미확정)", "when": "장 마감 후", "dday": 32 } } ],
    "sources": ["…"]
  },
  "fearGreed": {
    "nasdaq": { "market": "nasdaq", "label": "나스닥", "sourceNote": "…", "date": "2026-12-24",
                "score": 65, "status": "극단공포|공포|중립|탐욕|극단탐욕",
                "axes": [{ "label": "지수 모멘텀", "score": 39 } /*6개*/],
                "compare": [{ "label": "전일", "score": 61, "status": "탐욕" } /*전일·1주·1개월·1년*/],
                "hist30": [{ "d": "11-25", "score": 55 }], "histRange": "…→…",
                "min30": 40, "avg30": 55.1, "max30": 70 },
    "kospi": {}, "kosdaq": {}, "dji": {}, "crypto": {}
  }
}
```

- `macroExtra`의 각 하위 객체는 실패 시 `{"error": "…"}` 또는 폴백 값(+ `"source"`에 "폴백" 표기)을 가집니다. **UI는 `error` 필드 존재 여부를 처리해야 합니다.**
- `fed.next`는 2028-01-26 이후 `null`이 될 수 있습니다.

### 5-2. `data/symbols/<FILE>.json`

```jsonc
{
  "symbol": "GOOGL", "name": "알파벳 Class A", "market": "US",
  "updatedAt": "2026-12-26 14:49:05 KST",
  "intervals": {
    "1d": { /* analyze_stock() 결과 — 아래 */ },
    "1wk": { /* … */ },
    "1mo": { /* … */ }
  }
}
```

각 `intervals[iv]` 객체:

| 필드 | 설명 |
| --- | --- |
| `symbol`, `name`, `exchange`, `market`(KR/US), `currency`(KRW/USD), `interval`(1d/1wk/1mo), `strategy` | 기본 정보 |
| `dataDate` | 마지막 봉 날짜(`YYYY-MM-DD`) |
| `totalBars` / `shownBars` | 지표 계산에 쓴 전체 봉 수 / `bars`에 담긴 봉 수(≤ `BAR_CAP`) |
| `quote` | `price, prev, open, high, low, volume, chg, pct` |
| `indicators` | `ma5, ma20, ma60, ma100, wMa20, wSlopePct, dist100Pct, dist20wPct, above100, above20w, bbPctB, rsi14, stochK, cci20, atr, atrPct` |
| `plan` | `entry1, entry2, target1, target2, stop, entry1Pct, entry2Pct, target1Pct, target2Pct, stopPct, target1FromAvgPct, target2FromAvgPct, rrRatio, rrNow, recWeight` |
| `verdict` | `title, sub, score, scoreNote, escapeCount, recoveryCount, banner, buyHits, sellHits, buyRuleLabel` |
| `buyCond`, `sellCond` | 각 4개 `{label, val, hit}` |
| `scorecard` | `majority, agreeCnt, agreePct, views[4]{name,score,tag}, checks[3]{ok,title,desc}, profiles[3]{id,name,fit,cond,entry,stop,target,note}` |
| `signals` | 최근 12개 `{idx, d, type(buy/sell), label, p, hits}` — `idx`는 `bars` 배열 기준 인덱스 |
| `bars` | **배열-오브-어레이** (아래 인덱스 순서 고정) |
| `sourceNote` | 데이터 출처 + "참고용(투자 권유 아님)" |
| `updatedAt` | 생성 시각 `HH:MM:SS`(KST) |

#### `bars[i]` 인덱스 (순서 변경 금지 — `index.html`의 `drawCharts()`가 그대로 참조)

| idx | 값 |
| --- | --- |
| 0 | 날짜 `"YYYY-MM-DD"` |
| 1 | 시가 o |
| 2 | 고가 h |
| 3 | 저가 l |
| 4 | 종가 c |
| 5 | 거래량 v (int) |
| 6 | MA5 |
| 7 | MA20 |
| 8 | MA60 |
| 9 | MA100 |
| 10 | 볼린저 상단 |
| 11 | 볼린저 하단 |
| 12 | RSI14 |

- 지표가 없는 초입 구간은 `null`.
- KRW 종목은 가격류를 정수로, USD 종목은 소수 2자리로 반올림해 저장합니다(파일 크기 절감).
- `bars`는 마지막 `BAR_CAP`봉만 담으므로 `signals[].idx`도 그에 맞춰 조정되어 있습니다.

### 5-3. `data/history.json` (확대 차트 모달용 · 클릭 시 지연 로드)

```jsonc
{
  "schema": 2,
  "generatedAt": "2026-12-26T16:04:44+09:00",
  "updatedAtKst": "12-26 16:04",
  "note": "그래프 클릭 시 지연 로드하는 올타임 장기 시계열 …",
  "series": {
    "vix": {
      "title": "미국 VIX (CBOE)", "freq": "일별", "unit": "pt", "digits": 2, "changeMode": "pct",
      "color": "#f5b841", "guides": [{ "v": 20, "label": "20 경계", "color": "#f5b841" }],
      "source": "CBOE VIX 공식 이력 CSV(VIX_History.csv, 1990-01-02~)", "note": "…",
      "rawCount": 9345, "rawStart": "1990-01-02", "rawEnd": "2026-12-24",
      "count": 1259, "start": "1990-01-31", "end": "2026-12-24",
      "points": [["1990-01-31", 18.99], ["1990-02-28", 19.34] /* … 최근 2년은 일별 */]
    }
  }
}
```

- 시리즈 키: `dxy`, `us10y`, `vix`, `vkospi`, `cnnFg`, `cryptoFg`, `btc`, `dji`, `fg_nasdaq`, `fg_kospi`, `fg_kosdaq`, `fg_dji`, `fg_crypto`.
- `points`는 `[[YYYY-MM-DD, 값], ...]` 오름차순이며, 최근 2년 일별 · 2~10년 주별 · 10년 초과 월별로 압축돼 있다(`rawCount`=압축 전 원본 포인트 수).
- `unit`: `pt`(지수 포인트)·`%`·`$`·`/100`(F&G 0~100). `changeMode`: `pct`(등락률 %) · `bp`(금리 bp) · `pt`(포인트 차).
- `guides`는 모달 차트의 점선 기준선(VIX 15/20/30, 10Y 4.5/5.0, F&G 25/75, DXY 100/103/106 등).
- 수집 한계: `vkospi`는 누적 2일치만 존재(KRX Open API 인증키 필요), `cnnFg`는 CNN API 제공 최대 1년, `dxy`는 DXY 지수 자체 공개 API 제공 시작(2011-01-03)부터다.

## 6. 화면 잠금 (가족 공유용 · 클라이언트 사이드)

- `index.html`의 `const AUTH_SHA256 = "<64자리 hex>";` 가 비밀번호의 **SHA-256(UTF-8) 해시**입니다.
- 잠금 화면에서 입력한 비밀번호를 `crypto.subtle.digest("SHA-256", new TextEncoder().encode(input))` 으로 해시해 비교합니다(HTTPS GitHub Pages에서 동작).
  - 일치 → `localStorage["sd_lock_token"]` 에 해시 저장 → 새로고침·재방문 시 자동 통과.
  - 불일치 → "비밀번호가 맞지 않습니다." + 흔들림 효과.
  - 하단 바의 **🔒 버튼** → 토큰 삭제 후 새로고침(잠금).
- 비밀번호 **원문은 코드·커밋·README 어디에도 저장하지 않습니다.** 해시만 `index.html`에 들어갑니다.

### 교체/해제

```bash
python3 scripts/set_password.py          # 새 비밀번호(숨김 입력) → SHA-256 계산해 index.html 갱신
python3 scripts/set_password.py --clear  # 잠금 해제 (AUTH_SHA256 = "REPLACE_WITH_SHA256" → 게이트 비활성)
```

- `AUTH_SHA256`이 64자리 hex가 아니면(= `REPLACE_WITH_SHA256`) 잠금 게이트는 자동으로 꺼지고, 하단 🔒 버튼도 숨겨집니다.

### ⚠️ 한계 — 꼭 읽을 것

- **이 잠금은 "화면만" 가리는 장치입니다.** GitHub Pages는 정적 호스팅이므로 `data/dashboard.json`, `data/symbols/*.json`은 주소만 알면 누구나 내려받을 수 있습니다(저장소도 Public).
- 해시가 `index.html`(공개 소스)에 있으므로 짧거나 흔한 비밀번호는 오프라인 대입으로 추측될 수 있습니다. **8자 이상의 의미 있는 문구**를 권장합니다.
- 정말 민감한 데이터가 생기면 이 정적 사이트가 아니라 인증이 있는 서버/비공개 저장소로 옮겨야 합니다.

## 7. GitHub Actions 자동 갱신

파일: `.github/workflows/update-data.yml`

| 실행 시점 (KST) | cron(UTC) | 목적 |
| --- | --- | --- |
| 매일 07:30 | `30 22 * * *` | 미국장 마감(겨울 06:00경) 반영 · 한국장 개장 전 |
| 매일 16:00 | `0 7 * * *` | 한국장 마감(15:30) 반영 |
| 매일 22:30 | `30 13 * * *` | 한국 마감 확정 · 미국장 개장 전 정리 |

동작: **job `update`** — 체크아웃 → Python 3.12 + `requests` 설치 → `.cache` 복원(`actions/cache`) → `scripts/update_data.py` → `data/` 변경분만 커밋·푸시(변경 없으면 커밋 생략). **job `deploy`** — 최신 `main` 체크아웃 → `_site/`(=`index.html` + `data/`) 업로드 → GitHub Pages 배포.

> `GITHUB_TOKEN` 푸시는 다른 워크플로(`on: push`)를 트리거하지 않으므로, 데이터 갱신 후 배포는 `update-data.yml` 안의 `deploy` job이 직접 수행합니다. `deploy-pages.yml`은 사람/AI가 `main`에 직접 푸시할 때 동작합니다. 두 워크플로 모두 concurrency 그룹 `pages`를 공유합니다.

### 수동 실행

```bash
# 전체 갱신
gh workflow run update-data.yml -R blind-knight-dev/stock-timing-dashboard

# 특정 종목만
gh workflow run update-data.yml -R blind-knight-dev/stock-timing-dashboard -f only="GOOGL,005930.KS"

# 상태·로그 확인
gh run list -R blind-knight-dev/stock-timing-dashboard --workflow update-data.yml --limit 5
gh run watch <run-id> -R blind-knight-dev/stock-timing-dashboard
gh run view <run-id> -R blind-knight-dev/stock-timing-dashboard --log-failed
```

### 배포 확인

```bash
# Pages 빌드 상태 (Source: GitHub Actions → status/build_type 확인)
gh api repos/blind-knight-dev/stock-timing-dashboard/pages --jq '.status, .build_type, .html_url'
gh run list -R blind-knight-dev/stock-timing-dashboard --workflow deploy-pages.yml --limit 3
# 라이브 데이터 (CDN 캐시 최대 ~10분)
curl -s https://blind-knight-dev.github.io/stock-timing-dashboard/data/dashboard.json | head -c 300
```

## 8. 함께 관리하는 AI를 위한 체크리스트 (오이 · 클로드 듀엣 · 뮤즈 등)

### 바꿔도 되는 것 / 조심할 것

1. **Public 저장소입니다.** 개인정보(전화번호·주소·계좌·보유 종목 수량·거래 내역), 토큰·API 키·비밀번호 원문·`.env` 를 **절대 넣지 마세요.** 필요 시크릿은 GitHub Secrets만 사용합니다.
2. **`bars` 배열 인덱스(0~12)와 JSON 키 이름을 바꾸지 마세요.** `index.html`의 `drawCharts()`·각 `render*()`가 직접 참조합니다. 스키마 변경 시 `scripts/update_data.py`와 `index.html`을 **같은 커밋**에서 함께 고치고 README §5도 갱신하세요.
3. **외부 API 예의**: Naver·CoinGecko·Yahoo·CNN 등은 비공식/무료 공개 API입니다. `--workers`를 4 이상으로 올리거나 요청 루프를 늘리지 마세요. 새 소스는 TTL 캐시 + stale 폴백 + 폴백 상수를 반드시 붙입니다.
4. **내장 상수(연준 금리·FOMC 일정·빅테크 실적)는 자동 수집 대상이 아닙니다.** 아래 시점에 사람/에이전트가 직접 갱신합니다.
   - FOMC 결정 발표 직후 → `FOMC_2026_DECISIONS`(또는 다음 해 리스트) / `FOMC_2027_MEETINGS` / `FED_SNAPSHOT`
   - 빅테크 실적 발표 후 → `BIG_TECH_EARNINGS` 의 `last`/`next`
   - 갱신 시 출처(federalreserve.gov, 각사 IR·SEC 8-K, CNBC/LSEG)를 `source`/`consensus`/`note`에 남길 것.
5. **폴백 상수** (`CNN_FG_FALLBACK`, `CRYPTO_FG_FALLBACK`, DXY/VIX/10Y/VKOSPI 폴백)은 소스가 오래 막혔을 때만 보이는 값입니다. 값이 오래됐다고 판단되면 최신 확인값으로 갱신하세요.
6. **화면 잠금 해시**를 바꿀 때는 `scripts/set_password.py` 를 쓰고, 원문은 커밋 메시지·PR 본문·README에 남기지 마세요.
7. **PR 흐름**: 수정 → 로컬에서 §3 스모크 테스트 → `data/` 재생성 결과까지 커밋(또는 Actions가 생성) → PR 본문에 변경 요약·영향 범위·검증 결과 → 머지 후 Pages 배포 확인. Actions 봇 커밋과 충돌하지 않게 머지 전 `git pull --rebase` 하세요.
8. **기존 Pickle 미니앱(`db93ea59-…`)은 레거시**입니다. 이 저장소가 라이브 기준이며, 미니앱을 다시 손대려면 `mini-app` 스킬의 64KB/플라스크 제약을 별도로 지켜야 합니다.

### 자주 겪는 문제

| 증상 | 원인 / 대처 |
| --- | --- |
| `SPY: yahoo 429` 같은 경고 | Naver 미지원 심볼 + Yahoo 요청 제한. 해당 심볼 파일은 기존 유지, `meta.warnings`에 기록됨 |
| CNN F&G가 `available:false` / "폴백" | CNN이 자동 요청을 418 등으로 막을 때. 캐시→`CNN_FG_FALLBACK`으로 내려감 |
| Yahoo 429 다수 | 상시 발생 수준. 비트코인·환율은 이미 CoinGecko·Naver FX로 대체됨 |
| Actions 실패 | `gh run view <id> --log-failed` 확인. 대부분 일시적 네트워크 오류 → `gh run rerun <id>` |
| 사이트가 이전 데이터를 보임 | GitHub Pages CDN 캐시(최대 ~10분) 또는 브라우저 캐시. `새로고침` 버튼은 `?v=타임스탬프`로 우회 |
| 잠금 화면에서 계속 막힘 | 비밀번호 확인. 해제는 `python3 scripts/set_password.py --clear` 후 커밋·푸시 |
| `meta.warnings`에 종목 실패 | 해당일 일시 오류. 다음 실행에서 자동 재시도. `gh workflow run … -f only="심볼"`로 즉시 재시도 가능 |

## 9. 기존 Pickle 미니앱 네트워크 오류 원인 (참고)

정적 사이트로 옮기기 전 Flask 미니앱 백엔드(`mini-apps/stock-dashboard/app.py`, `index.html`)에서 사용자가 보던 **"네트워크 오류"** 의 실제 원인:

1. **응답 64KB 초과**: `/api/stock` 이 520봉 + 지표를 그대로 반환해 국내 종목(예: `005930.KS` 1d)이 **69,970 bytes**, 미국 종목(`GOOGL` 1d)이 63,211 bytes로 한도(65,536 bytes)에 근접·초과. Pickle 미니앱 백엔드 응답은 64KB를 넘으면 실패(`backend_failed`)하며, 페이지의 `fetch(...).json()` 이 깨져 `catch` → **"네트워크 오류"** 로 표시됐습니다. (직전 업데이트에서 `/api/load` 를 250봉으로 줄여 50.6KB로 만든 뒤 페이지가 열리자마자 전체 520봉을 다시 조회하게 한 로직이 ①로 이어졌습니다.)
2. **/api/load 콜드 지연**: 적재 직후 첫 `/api/load` 가 종목 분석 + 매크로 + 공포탐욕 + 매크로 상세를 **순차**로 계산해 콜드 5.2초(로컬 기준)였고, `/api/macro-extra` 는 외부 6종(DXY·Treasury·VIX·VKOSPI·CNN·크립토)을 순차 조회해 소스 지연 시 타임아웃(각 5~8초)이 합산되어 **10초 요청 한도**를 넘길 수 있었습니다.
3. 그 밖의 부수 버그: Yahoo 429로 비트코인·환율이 항상 폴백(0/1335)이 되던 문제, 크립토 자체 F&G 탭 계산 실패(Yahoo BTC-USD), FOMC 지난 일정 `D--n` 표기, 세션 기간 탭 미동기화 등 → 정적 사이트에서 CoinGecko·Naver FX 대체, 병렬 조회, 클라이언트 계산 제거로 모두 해소.
