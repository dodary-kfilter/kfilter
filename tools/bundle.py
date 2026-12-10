#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kfilter 번들 — 리포트 자료를 명령 한 번으로 받는다.

리포트 방은 이 명령 하나만 실행하고, 출력만 보고 판단한다.
  국장 1종목(깊게)    : curl -s https://raw.githubusercontent.com/dodary-kfilter/kfilter/main/tools/bundle.py | python3 - kr 440110
  국장 여러 종목(얕게): ... | python3 - kr 005930 000660 042700
  국장 자료 카드     : ... | python3 - kr 009150 --brief        (여러 종목도 된다)
  국장 후보 개요     : ... | python3 - kr 005930 000660 --overview  (종목마다 한 줄)
  미장 1종목         : ... | python3 - us MU

깊게 = 시세 · 수급파일(없으면 다음에서 직접 계산) · 공시 목록 · 주요공시 본문 · 최신 정기보고서 발췌 · 뉴스 · 시장
얕게 = 시세 · 수급파일 요약 · 공시 제목 10건 (본문·정기보고서·뉴스 생략)
표준 라이브러리만 쓴다. 조회 하나가 실패해도 멈추지 않고 #오류에 적는다.
"""
import sys
import re
import csv
import io
import json
import html
import time
import threading
import os
from concurrent.futures import TimeoutError as FutTimeout
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST)
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
DAUM = 'https://finance.daum.net'
DART = 'https://dart.fss.or.kr'
RAW = 'https://raw.githubusercontent.com/dodary-kfilter/kfilter/main'
ERR = []
T_START = time.time()
_ARGS = [a for i, a in enumerate(sys.argv) if not (i > 0 and sys.argv[i - 1] == '--ver')]      # --ver 값은 종목이 아니다
_N_CODES = max(1, sum(1 for a in _ARGS[2:] if not a.startswith('--')))
DEADLINE = T_START + float(os.environ.get('BUNDLE_DEADLINE', '15' if _N_CODES <= 1 else '40'))   # 수집 마감


def wait(fu, what, default=None):
    """마감까지만 기다린다. 늦은 조회는 버리고 #오류에 적는다"""
    try:
        return fu.result(timeout=max(0.1, DEADLINE - time.time()))
    except FutTimeout:
        ERR.append('%s — 수집 마감(%.0f초) 초과로 생략' % (what, DEADLINE - T_START))
        return default
EX = ThreadPoolExecutor(max_workers=16)      # 개별 조회
DART_GATE = threading.BoundedSemaphore(3)    # DART 동시 접속 상한 — 몰아치면 접속 제한에 걸린다


# ───────────────────────────── 조회 공통
def decode(b, ct=''):
    m = re.search(r'charset=([\w-]+)', ct or '', re.I)
    if not m:
        m = re.search(r'charset=["\']?([\w-]+)', b[:4000].decode('ascii', 'ignore'), re.I)
    enc = (m.group(1) if m else 'utf-8').lower()
    if enc in ('euc-kr', 'ks_c_5601-1987', 'x-windows-949', 'ms949'):
        enc = 'cp949'
    try:
        return b.decode(enc)
    except (UnicodeDecodeError, LookupError):
        return b.decode('cp949' if enc.startswith('utf') else 'utf-8', 'ignore')


def fetch(url, ref=None, form=None, timeout=25, tries=2, quiet404=False, extra=None, quiet_err=False):
    hd = {'User-Agent': UA}
    hd.update(extra or {})
    if ref:
        hd['Referer'] = ref
    data = urllib.parse.urlencode(form).encode() if form else None
    gate = DART_GATE if url.startswith(DART) else None
    if gate:
        tries = max(tries, 3)
    last = None
    for i in range(tries):
        try:
            if gate:
                gate.acquire()
            try:
                req = urllib.request.Request(url, data=data, headers=hd)
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return decode(r.read(), r.headers.get('Content-Type', ''))
            finally:
                if gate:
                    gate.release()
        except Exception as e:  # 네트워크·HTTP 오류는 기록만 하고 계속
            last = e
            if getattr(e, 'code', None) in (404, 500):
                if quiet404 or quiet_err:
                    return None
                break
            time.sleep((1.5 if gate else 0.8) * (i + 1))
    if not quiet_err:
        ERR.append('%s → %s' % (url.split('?')[0][-60:], str(last)[:80]))
    return None


def jget(url, ref=None, quiet404=False, quiet_err=False):
    s = fetch(url, ref, quiet404=quiet404, quiet_err=quiet_err)
    if s is None:
        return None
    try:
        return json.loads(s)
    except ValueError:
        ERR.append('JSON 해석 실패 ' + url.split('?')[0][-50:])
        return None


def daum(path, ref=DAUM + '/', quiet=False):
    return jget(DAUM + path, ref, quiet404=quiet, quiet_err=quiet)


def J(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'))


def n(x):
    if isinstance(x, float) and x.is_integer():
        return int(x)
    return x


def eok(x):
    """원 → 억원(정수)"""
    return None if x is None else round(x / 1e8)


def signed(v, change):
    if v is None:
        return None
    v = abs(n(v))
    return -v if change in ('FALL', 'LOWER_LIMIT') else v


def signed_rate(rate, change):
    """다음 changeRate(0~1, 부호 없이 오는 곳이 있음) → 부호 붙은 %"""
    if rate is None:
        return None
    v = round(abs(float(rate)) * 100, 2)
    return -v if change in ('FALL', 'LOWER_LIMIT') else v


def strip_tags(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()


def name_in(name, title):
    return bool(re.search(re.escape(name) + r'(?![가-힣])', title or ''))


def cap(t, k):
    t = (t or '').strip()
    if len(t) <= k:
        return t
    cut = t[:k]
    i = cut.rfind('\n')
    return (cut[:i] if i > k * 0.6 else cut) + ' …(생략)'


# ───────────────────────────── 시세·시장
STATUS = {'PRE_MARKET': '장전 — 시세는 전일 종가, 오늘 등락 아님',
          'REGULAR_HOURS': '장중 — 확정 종가 아님', 'TRADING': '장중 — 확정 종가 아님',
          'CLOSING': '장 마감 — 확정 종가', 'AFTER_HOURS': '장 마감 — 확정 종가',
          'CLOSED': '장 마감 — 확정 종가'}


def quote_block(q):
    ch = q.get('change')
    st = q.get('marketStatus')
    warn = {k: v for k, v in (q.get('stockState') or {}).items()
            if v not in (None, False, '', 'NONE', 'NORMAL', 0)}
    return {
        '장상태': '%s (%s)' % (st, STATUS.get(st, '장 상태 확인 불가')),
        '시세시각': ('%s %s' % (q.get('tradeDate') or '', q.get('tradeTime') or '')).strip(),
        '현재가': n(q.get('tradePrice')), '전일대비': signed(q.get('changePrice'), ch),
        '등락률%': signed_rate(q.get('changeRate'), ch),
        '시가': n(q.get('openingPrice')), '고가': n(q.get('highPrice')), '저가': n(q.get('lowPrice')),
        '거래량': n(q.get('accTradeVolume')), '거래대금억': eok(q.get('accTradePrice')),
        '52주고가': [n(q.get('high52wPrice')), (q.get('high52wDate') or '')[:10]],
        '52주저가': [n(q.get('low52wPrice')), (q.get('low52wDate') or '')[:10]],
        '시총억': eok(q.get('marketCap')), '시총순위': q.get('marketCapRank'),
        '상장주식수': n(q.get('listedShareCount')),
        'PER': q.get('per'), 'PBR': q.get('pbr'), 'EPS': n(q.get('eps')), 'BPS': n(q.get('bps')),
        'DPS': n(q.get('dps')), '밸류주의': 'PER·PBR·EPS·BPS는 갱신이 늦거나 전년 확정 기준일 수 있다',
        '업종': q.get('wicsSectorName'), '업종PER': q.get('sectorPer'),
        '외국인지분%': None if q.get('foreignRatio') is None else round(q['foreignRatio'] * 100, 2),
        '외국인보유주식': n(q.get('foreignOwnShares')),
        '최근분기억': {'매출': eok(q.get('sales')), '영업이익': eok(q.get('operatingProfit')),
                   '순이익': eok(q.get('netIncome'))},
        '부채비율%': None if q.get('debtRatio') is None else round(q['debtRatio'] * 100, 1),
        '시장경보': warn or '없음',
        '회사개요': (q.get('companySummary') or '')[:280],
    }


def market_block(mkt):
    d = daum('/api/market_index/days?page=1&perPage=61&market=%s&pagination=true' % mkt)
    rows = (d or {}).get('data') or []
    if not rows:
        return {}
    c = [r.get('tradePrice') for r in rows]

    def ch(k):
        return round((c[0] / c[k] - 1) * 100, 2) if len(c) > k and c[k] else None
    r0 = rows[0]
    return {mkt: {'날짜': (r0.get('date') or '')[:10], '지수': r0.get('tradePrice'),
                  '1일%': ch(1), '5일%': ch(5), '20일%': ch(20), '60일%': ch(60),
                  '당일순매수억_개인·외국인·기관': [eok(r0.get('individualStraightPurchasePrice')),
                                          eok(r0.get('foreignStraightPurchasePrice')),
                                          eok(r0.get('institutionStraightPurchasePrice'))]}}


GL_KEEP = re.compile(r'USD/KRW|다우|나스닥|S&P|필라델피아|반도체|원/달러|달러/원|미국 USD|WTI|국채|VIX|닛케이|니케이|상해|항셍|대만|가권')


def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def global_block():
    got = {}
    for path in ('/api/global/today', '/api/global/exchanges'):
        for it in walk(daum(path, DAUM + '/global')):
            nm = it.get('name') or it.get('symbolName')
            if nm and 'tradePrice' in it and GL_KEEP.search(nm) and nm not in got:
                got[nm] = [n(it.get('tradePrice')), signed_rate(it.get('changeRate'), it.get('change')),
                           (it.get('date') or '')[:10]]
    return got


def market_all():
    a, b, g = EX.submit(market_block, 'KOSPI'), EX.submit(market_block, 'KOSDAQ'), EX.submit(global_block)
    m = {}
    m.update(a.result())
    m.update(b.result())
    return m, g.result()


# ───────────────────────────── 수급파일이 없을 때 직접 계산
def weekly_block(rows, rnd):
    """주봉(2026-12-10 철칙: 차트를 볼 때 주봉도 꼭 본다) — 일봉(최신순)을 월~금 한 봉으로 묶어
    이번 주 등락·봉 모양·연속 주·10/20/40주선 이격·10주선 방향(4주 전 대비)·배열·주봉 RSI(14)·52주 고점 대비"""
    W = []
    for r in reversed(rows):
        c = r.get('tradePrice')
        if not c or not r.get('date'):
            continue
        try:
            k = date.fromisoformat(r['date'][:10]).isocalendar()[:2]
        except ValueError:
            continue
        o, h, l = r.get('openingPrice') or c, r.get('highPrice') or c, r.get('lowPrice') or c
        if not W or W[-1]['k'] != k:
            W.append({'k': k, 'o': o, 'h': h, 'l': l, 'c': c})
        else:
            w = W[-1]; w['h'] = max(w['h'], h); w['l'] = min(w['l'], l); w['c'] = c
    if len(W) < 12:
        return None
    C = [w['c'] for w in W]
    cur, last = C[-1], W[-1]
    ma = lambda n, end=0: sum(C[len(C) - n - end:len(C) - end]) / n
    out = {'이번주%': round((cur / C[-2] - 1) * 100, 1)}
    shape = '양봉' if last['c'] >= last['o'] else '음봉'
    rng = last['h'] - last['l']
    if rng > 0:
        if (last['h'] - max(last['o'], last['c'])) / rng >= 0.5:
            shape += '·긴 위꼬리'
        elif (min(last['o'], last['c']) - last['l']) / rng >= 0.5:
            shape += '·긴 아래꼬리'
    out['봉'] = shape + ('(진행 중)' if last['k'] == date.today().isocalendar()[:2] else '')
    st, i = 0, len(C) - 1
    sgn = 1 if C[-1] > C[-2] else (-1 if C[-1] < C[-2] else 0)
    while sgn and i > 0 and (C[i] - C[i - 1]) * sgn > 0:
        st += sgn; i -= 1
    out['연속'] = ('%d주 오름' % st) if st > 1 else (('%d주 내림' % -st) if st < -1 else '없음')
    for n in (10, 20, 40):
        if len(C) >= n:
            out['%d주선_이격%%' % n] = [rnd(ma(n)), round((cur / ma(n) - 1) * 100, 1)]
    if len(C) >= 14:
        a, b = ma(10), ma(10, 4)
        out['10주선방향'] = '오름' if a > b * 1.005 else ('내림' if a < b * 0.995 else '평평')
    if len(C) >= 40:
        m10, m20, m40 = ma(10), ma(20), ma(40)
        out['배열'] = '정배열' if m10 > m20 > m40 else ('역배열' if m10 < m20 < m40 else '엇갈림')
    if len(C) >= 15:
        ch = [C[j] - C[j - 1] for j in range(1, len(C))]
        g = sum(max(x, 0) for x in ch[:14]) / 14; L_ = sum(max(-x, 0) for x in ch[:14]) / 14
        for x in ch[14:]:
            g = (g * 13 + max(x, 0)) / 14; L_ = (L_ * 13 + max(-x, 0)) / 14
        out['주봉RSI14'] = round(100 - 100 / (1 + g / L_)) if L_ > 0 else 100
    out['52주고점대비%'] = round((cur / max(w['h'] for w in W[-52:]) - 1) * 100, 1)
    return out



# ── 장중·월봉·연봉(2026-12-10 철칙: 차트는 장중·일·주·월·연봉을 다 본다) — 일봉·주봉은 #가격에 있다
def _rsi14(C):
    if len(C) < 15:
        return None
    ch = [C[j] - C[j - 1] for j in range(1, len(C))]
    g = sum(max(x, 0) for x in ch[:14]) / 14; L_ = sum(max(-x, 0) for x in ch[:14]) / 14
    for x in ch[14:]:
        g = (g * 13 + max(x, 0)) / 14; L_ = (L_ * 13 + max(-x, 0)) / 14
    return round(100 - 100 / (1 + g / L_)) if L_ > 0 else 100


def _ybars(r):
    q = r['indicators']['quote'][0]; off = int((r.get('meta') or {}).get('gmtoffset') or 0)
    out = []
    for i, t in enumerate(r.get('timestamp') or []):
        c = (q.get('close') or [None])[i]
        if c:
            out.append({'d': datetime.fromtimestamp(t + off, timezone.utc).strftime('%Y-%m-%d %H:%M'), 'o': (q.get('open') or [None])[i] or c,
                        'h': (q.get('high') or [None])[i] or c, 'l': (q.get('low') or [None])[i] or c, 'c': c, 'v': (q.get('volume') or [None])[i]})
    return out


def _yget(sym, interval, rng):
    d = jget('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=%s' % (urllib.parse.quote(sym), rng, interval))
    try:
        return d['chart']['result'][0]
    except (TypeError, KeyError, IndexError):
        return None


def chart_more(sym):
    """장중(5분봉, 가장 최근 거래일)·월봉(전체)·연봉 — 야후 두 번"""
    out = {}
    m = _yget(sym, '1mo', 'max')
    if m:
        M = _ybars(m)
        C = [b['c'] for b in M]
        if len(C) >= 13:
            ma = lambda n, end=0: sum(C[len(C) - n - end:len(C) - end]) / n
            gap = lambda n: round((C[-1] / ma(n) - 1) * 100, 1) if len(C) >= n else None
            st, i = 0, len(C) - 1
            sgn = 1 if C[-1] > C[-2] else (-1 if C[-1] < C[-2] else 0)
            while sgn and i > 0 and (C[i] - C[i - 1]) * sgn > 0:
                st += sgn; i -= 1
            last = M[-1]; rng = last['h'] - last['l']
            shape = '양봉' if last['c'] >= last['o'] else '음봉'
            if rng > 0 and (last['h'] - max(last['o'], last['c'])) / rng >= 0.5:
                shape += '·긴 위꼬리'
            elif rng > 0 and (min(last['o'], last['c']) - last['l']) / rng >= 0.5:
                shape += '·긴 아래꼬리'
            mo = {'이번달%': round((C[-1] / C[-2] - 1) * 100, 1), '봉': shape + ('(진행 중)' if last['d'][:7] == NOW.strftime('%Y-%m') else ''),
                  '연속': ('%d달 오름' % st) if st > 1 else (('%d달 내림' % -st) if st < -1 else '없음'),
                  '12개월선_이격%': gap(12), '24개월선_이격%': gap(24), '60개월선_이격%': gap(60), '월봉RSI14': _rsi14(C)}
            if len(C) >= 15:
                a, b = ma(12), ma(12, 3)
                mo['12개월선방향'] = '오름' if a > b * 1.005 else ('내림' if a < b * 0.995 else '평평')
            if len(C) >= 60:
                x = [ma(n) for n in (12, 24, 60)]
                mo['배열'] = '정배열' if x[0] > x[1] > x[2] else ('역배열' if x[0] < x[1] < x[2] else '엇갈림')
            H = [b['h'] for b in M]
            mo['5년고점대비%'] = round((C[-1] / max(H[-60:]) - 1) * 100, 1)
            mo['역대고점대비%'] = [round((C[-1] / max(H) - 1) * 100, 1), '%s년부터' % M[0]['d'][:4]]
            out['월봉'] = mo
        Y = []
        for b in M:
            y = b['d'][:4]
            if not Y or Y[-1][0] != y:
                Y.append([y, b['c']])
            else:
                Y[-1][1] = b['c']
        if len(Y) >= 3:
            YC = [v for _, v in Y]
            out['연봉'] = {'올해%': [round((YC[-1] / YC[-2] - 1) * 100, 1), '진행 중' if Y[-1][0] == NOW.strftime('%Y') else '마감'],
                         '지난해들%': [[Y[i][0], round((YC[i] / YC[i - 1] - 1) * 100, 1)] for i in range(max(1, len(Y) - 6), len(Y) - 1)][-5:],
                         '5년%': round((YC[-1] / YC[-6] - 1) * 100, 1) if len(YC) >= 6 else None,
                         '10년%': round((YC[-1] / YC[-11] - 1) * 100, 1) if len(YC) >= 11 else None}
    r = _yget(sym, '5m', '1d')
    try:
        mt = r.get('meta') or {}
        B = _ybars(r)
        day = B[-1]['d'][:10]
        B = [b for b in B if b['d'][:10] == day]
        prev = mt.get('chartPreviousClose') or mt.get('previousClose')
        if B and prev:
            lastp = mt.get('regularMarketPrice') or B[-1]['c']
            o, hi, lo = B[0]['o'], max(max(b['h'] for b in B), lastp), min(min(b['l'] for b in B), lastp)
            reg = (mt.get('currentTradingPeriod') or {}).get('regular') or {}
            live = bool(reg.get('start') and reg.get('end') and reg['start'] <= time.time() < reg['end'] and (r.get('timestamp') or [0])[-1] >= reg['start'])
            pc = lambda v: round((v / prev - 1) * 100, 2)
            vv = [(b['c'], b['v']) for b in B if b.get('v')]
            iv = {'날짜': day, '상태': '진행 중' if live else '마감', '시가갭%': pc(o), ('지금%' if live else '종가%'): pc(lastp),
                  '고가%·저가%': [pc(hi), pc(lo)], '하루범위안위치%': round((lastp - lo) / (hi - lo) * 100) if hi > lo else 50,
                  '시가대비%': round((lastp / o - 1) * 100, 2), '마지막1시간%': round((lastp / B[-13]['c'] - 1) * 100, 2) if len(B) > 13 else None}
            if vv and sum(v for _, v in vv) > 0:
                iv['VWAP대비%'] = round((lastp / (sum(c * v for c, v in vv) / sum(v for _, v in vv)) - 1) * 100, 2)
            out['장중'] = iv
    except Exception:
        pass
    return out or None


def chart_lines(cm):
    """자료 카드용 — 장중·월봉·연봉 세 줄"""
    cm = cm or {}
    f = lambda v: '-' if v is None else '%+.1f%%' % v
    L = []
    i = cm.get('장중')
    if i:
        now = i.get('지금%') if '지금%' in i else i.get('종가%')
        L.append('장중: %s %s · 시가 갭 %s → %s %s · 고가 %s·저가 %s · 하루 범위의 %s%% 지점 · 시가 대비 %s · 마지막 1시간 %s%s' % (
            i['날짜'][5:], i['상태'], f(i['시가갭%']), '지금' if i['상태'] == '진행 중' else '종가', f(now), f(i['고가%·저가%'][0]),
            f(i['고가%·저가%'][1]), i['하루범위안위치%'], f(i['시가대비%']), f(i['마지막1시간%']),
            (' · VWAP 대비 %s' % f(i['VWAP대비%'])) if i.get('VWAP대비%') is not None else ''))
    else:
        L.append('장중: 확인 불가')
    m = cm.get('월봉')
    L.append('월봉: ' + ('이번 달 %s %s · 연속 %s · 12개월선 %s(%s) · 24개월선 %s · 60개월선 %s · %s · 월봉 RSI %s · 5년 고점 %s · 역대 고점 %s' % (
        f(m['이번달%']), m['봉'], m['연속'], f(m['12개월선_이격%']), m.get('12개월선방향', '-'), f(m['24개월선_이격%']), f(m['60개월선_이격%']),
        m.get('배열', '-'), m.get('월봉RSI14', '-'), f(m['5년고점대비%']), f(m['역대고점대비%'][0])) if m else '확인 불가'))
    y = cm.get('연봉')
    L.append('연봉: ' + ('올해 %s(%s) · 지난 해들 %s · 5년 %s · 10년 %s' % (
        f(y['올해%'][0]), y['올해%'][1], ' / '.join('%s %s' % (a, f(b)) for a, b in y['지난해들%']) or '-', f(y['5년%']), f(y['10년%'])) if y else '확인 불가'))
    return L



def wk_line(wk):
    """주봉 한 줄(자료 카드용)"""
    if not wk:
        return '확인 불가'
    g = lambda k: (wk.get(k) or [None, None])[1]
    f = lambda v: '-' if v is None else '%+.1f%%' % v
    return '이번 주 %s %s · 연속 %s · 10주선 %s(%s) · 20주선 %s · 40주선 %s · %s · 주봉 RSI %s · 52주 고점 %s' % (
        f(wk.get('이번주%')), wk.get('봉') or '-', wk.get('연속') or '-', f(g('10주선_이격%')), wk.get('10주선방향') or '-',
        f(g('20주선_이격%')), f(g('40주선_이격%')), wk.get('배열') or '-', wk.get('주봉RSI14', '-'), f(wk.get('52주고점대비%')))


def price_block(d, nd=0):
    rnd = (lambda v: round(v, nd)) if nd else round            # 미국 주가는 소수점이 있다
    rows = [r for r in ((d or {}).get('data') or []) if r.get('accTradeVolume')]  # 장전 더미행(거래량 0) 제거
    if len(rows) < 5:
        return None
    c = [r['tradePrice'] for r in rows]
    v = [r['accTradeVolume'] for r in rows]
    out = {'기준일': (rows[0].get('date') or '')[:10], '종가': n(c[0])}
    for k in (5, 20, 60, 120):
        if len(c) >= k:
            m = sum(c[:k]) / k
            out['이평%d_이격%%' % k] = [rnd(m), round((c[0] / m - 1) * 100, 1)]
    for k in (5, 20, 60, 120, 240):
        if len(c) > k:
            out['수익률%d일%%' % k] = round((c[0] / c[k] - 1) * 100, 1)
    hi, lo = max(c[:250]), min(c[:250])
    out['기간고저'] = [n(hi), n(lo), '%d거래일' % min(len(c), 250)]
    out['고점대비%'] = round((c[0] / hi - 1) * 100, 1)
    if len(v) >= 60:
        a60 = sum(v[:60]) / 60
        out['거래량배수_20대60·당일대60'] = [round(sum(v[:20]) / 20 / a60, 2), round(v[0] / a60, 2)]
    pts = [(r['tradePrice'], r['accTradeVolume']) for r in rows[:120]
           if 0.4 * c[0] <= r['tradePrice'] <= 2.5 * c[0]]
    if len(pts) >= 20:
        lo2, hi2 = min(p for p, _ in pts), max(p for p, _ in pts)
        if hi2 > lo2:
            w, vol = (hi2 - lo2) / 10, [0] * 10
            for p, q in pts:
                vol[min(int((p - lo2) / w), 9)] += q
            tot = sum(vol) or 1
            top = sorted(range(10), key=lambda i: -vol[i])[:4]
            out['매물대120일_하단·상단·비중%'] = [[rnd(lo2 + i * w), rnd(lo2 + (i + 1) * w),
                                           round(vol[i] * 100 / tot)] for i in sorted(top)]
    try:
        wk = weekly_block(rows, rnd)
        if wk:
            out['주봉'] = wk                                        # 철칙(2026-12-10): 차트는 주봉도 꼭 본다
    except Exception:
        pass
    return out


def pc(x):
    return None if x is None else round(x * 100, 2)


def supply_block(d):
    rows = (d or {}).get('data') or []
    if not rows:
        return None
    fv = [r.get('foreignStraightPurchaseVolume') or 0 for r in rows]
    iv = [r.get('institutionStraightPurchaseVolume') or 0 for r in rows]

    def cum(a, k):
        return int(sum(a[:k]))
    rate = [r.get('foreignOwnSharesRate') for r in rows]
    return {'기준일': (rows[0].get('date') or '')[:10],
            '외국인순매수주_5·20·60일': [cum(fv, 5), cum(fv, 20), cum(fv, len(fv))],
            '기관순매수주_5·20·60일': [cum(iv, 5), cum(iv, 20), cum(iv, len(iv))],
            '외국인지분율%_오늘·20일전·60일전': [pc(rate[0]), pc(rate[min(20, len(rate) - 1)]), pc(rate[-1])],
            '주의': '장내 순매수만 집계 — 지분율 변화와 크게 어긋나면 장외 이동, 개인·연기금 없음'}


def fin_block(d):
    data = (d or {}).get('data') or {}
    out = {'열': '기간,매출억,영업이익억,순이익억,EPS,ROE,부채비율'}
    for key, k in (('QUARTER', 6), ('YEAR', 4)):
        out[key] = [[(r.get('date') or '')[:7], eok(r.get('sales')), eok(r.get('operatingProfit')),
                     eok(r.get('netIncome')), n(r.get('eps')), r.get('roe'), r.get('debtRatio')]
                    for r in (data.get(key) or [])[:k]]
    return out


# ───────────────────────────── 수급파일 정리
def mark_consensus(fin):
    """네이버 재무의 컨센 열(isConsensus=Y) 이름 끝에 E를 붙인다 — 추정치를 확정치로 오독하지 않게."""
    try:
        cons = {t['key'] for t in fin['trTitleList'] if t.get('isConsensus') == 'Y'}
        rows = []
        for r in fin['rowList']:
            r = dict(r)
            for ck in ('columns', 'cols', 'values'):
                if isinstance(r.get(ck), dict):
                    r[ck] = {(k + 'E' if k in cons else k): v for k, v in r[ck].items()}
            rows.append(r)
        out = {k: v for k, v in fin.items() if k not in ('trTitleList', 'rowList', 'itemCode')}
        out['rowList'] = rows
        out['표기'] = '열 이름 끝 E = 컨센서스 추정치'
        return out
    except (KeyError, TypeError):
        return fin


FILE_MAP = '''#수급파일 키 지도 — 속독층이 요약한 값(컨센·과거 상승폭·직전 진척·거래량·잠정실적)은 뺐다. 원문 확인용만 남겼다
price_daily: ma 이평 · ma.vs 이격 · pocket 매물대 구간별 거래비중 | idxRel: 고점·지수 대비
supply_detail: cum_5d·cum_20d·cum_60d 주체별 누적(자료에 있는 주체만 — 2026-10-31부터 다음 금융이라 외국인·기관계 둘, 개인·연기금 세부 없음) · recent_daily {cols,rows} 최신순 20행, foreignRatio는 이미 %
supply_derived: cum_21_60d 21~60일 구간 · pattern 주체별 판정 · foreign_avg_price | supply_10d: 최근 10거래일 외국인·기관(키 이름 pension_*은 지금 기관을 뜻함 — 연기금 아님)
valuation_derived: PBR 판정 | financials_confirmed: 확정 실적(분기·연간) | consensus_est: 네이버 컨센 추정(E)
industry_peers: 동종 시총·현재가·등락률 | prev_report: 직전 리포트 앞부분 | splits: 권리락 이력(파일 안 주가는 이미 보정)'''

DROP_DEEP = ('disclosures', 'disclosures_author', 'code', 'name', 'valuation', 'researches', 'news', 'price_weekly',
             'price_monthly', 'volume_stats', 'consensus', 'target_context', 'prev_track', 'earnings_alert',
             'financials_annual', 'financials_quarter')
HEAVY_SHALLOW = ('prev_report', 'industry_peers', 'valuation_derived', 'consensus_est')


def consensus_est(fin):
    """네이버 연간 재무에서 컨센서스 추정 열(E)만 — 매출·영업이익·순이익·EPS"""
    try:
        cons = [t['key'] for t in fin['trTitleList'] if t.get('isConsensus') == 'Y']
        out = {}
        for r in fin['rowList']:
            title = r.get('title') or r.get('name') or ''
            if not re.search(r'매출액|영업이익|당기순이익|EPS', title) or re.search(r'률|증가', title):
                continue
            cols = r.get('columns') if isinstance(r.get('columns'), dict) else {}
            vals = {k + 'E': cols.get(k) for k in cons if cols.get(k) not in (None, '', '-')}
            if vals:
                out[title] = vals
        return out or None
    except (KeyError, TypeError):
        return None


def slim_file(f, name, deep):
    out = {k: v for k, v in f.items() if k not in DROP_DEEP}
    if not out.get('_errors'):
        out.pop('_errors', None)
    ce = consensus_est(f.get('financials_annual'))
    if ce:
        out['consensus_est'] = ce
    sd = out.get('supply_detail')
    if isinstance(sd, dict):
        sd = dict(sd)
        rd = sd.get('recent_daily')
        if deep and isinstance(rd, dict):
            sd['recent_daily'] = dict(rd, rows=(rd.get('rows') or [])[:20])
        elif not deep:
            sd.pop('recent_daily', None)
        out['supply_detail'] = sd
    pr = out.get('prev_report')
    if isinstance(pr, dict):                      # {header, body} — header는 속독의 직전 판단 줄과 같다
        pr = pr.get('body') if isinstance(pr.get('body'), str) else None
        if pr is None:
            out.pop('prev_report', None)
    if isinstance(pr, str):
        m = re.match(r'\s*---.*?\n---\s*\n', pr, re.S)           # 앞머리 기록 블록은 속독의 직전 판단 줄에 있다
        pr = pr[m.end():] if m else pr
        out['prev_report'] = pr[:1200] + (' …(이하 생략)' if len(pr) > 1200 else '')
    fc = out.get('financials_confirmed')
    if isinstance(fc, dict):
        def rows(key):
            return [[(r.get('date') or '')[:7], eok(r.get('sales')), eok(r.get('operatingProfit')), eok(r.get('netIncome')),
                     n(round(r['eps'])) if isinstance(r.get('eps'), (int, float)) else r.get('eps'), r.get('debtRatio')]
                    for r in (fc.get(key) or [])]
        out['financials_confirmed'] = {'열': '기간,매출억,영업이익억,순이익억,EPS,부채비율%', '분기': rows('quarter'), '연간': rows('annual')}
    if isinstance(out.get('valuation_derived'), dict):
        vd = out['valuation_derived']
        out['valuation_derived'] = {k: vd.get(k) for k in ('verdict', 'pbr', 'roe_used_pct', 'roe_capped') if k in vd}
        if isinstance(vd.get('base'), dict):
            out['valuation_derived']['theo_pbr·premium_pct'] = [vd['base'].get('theo_pbr'), vd['base'].get('premium_pct')]
    if not deep:
        for k in HEAVY_SHALLOW:
            out.pop(k, None)
    return out


# ───────────────────────────── 공시
def dart_list(code, name, days=180):
    form = {'currentPage': 1, 'maxResults': 100, 'maxLinks': 10, 'sort': 'date', 'series': 'desc',
            'textCrpNm': code, 'startDate': (NOW - timedelta(days=days)).strftime('%Y%m%d'),
            'endDate': NOW.strftime('%Y%m%d'), 'option': 'corp', 'finalReport': 'recent',
            'businessCode': 'all', 'corporationType': 'all', 'closingAccountsMonth': 'all'}
    s = fetch(DART + '/dsab007/detailSearch.ax', form=form) or ''
    rows, seen = [], set()                     # 종목코드로 찾으면 정식 회사명(현대차→현대자동차)으로 정확히 잡힌다
    for tr in re.findall(r'(?s)<tr.*?</tr>', s):
        m = re.search(r'rcpNo=(\d+)', tr)
        if not m:
            continue
        raw = re.findall(r'(?s)<td[^>]*>(.*?)</td>', tr)
        cells = [strip_tags(c) for c in raw]
        if len(cells) < 5:
            continue
        cc = re.search(r"openCorpInfoNew\(\s*'(\d+)'", raw[1])      # DART 고유번호 — 회사명 칸엔 IR 배지 글자가 섞인다
        corp = cc.group(1) if cc else re.sub(r'^[유코넥기]\s+', '', cells[1]).replace(' ', '')
        key = (cells[4], cells[2])
        if key in seen:
            continue
        seen.add(key)
        rows.append((corp, {'rcp': m.group(1), 'date': cells[4].replace('.', '-'),
                            'title': re.sub(r'\s+', ' ', cells[2]), 'by': cells[3],
                            'corp': re.sub(r'^[유코넥기]\s+|\s*IR$', '', cells[1])}))
    if rows:
        names = [c for c, _ in rows]
        main = max(set(names), key=names.count)
        keep = [it for c, it in rows if c == main]
        return keep, 'DART(%s)' % keep[0]['corp']
    items = []
    d = daum('/api/disclosures?symbolCode=A%s&perPage=40&page=1' % code, quiet=True)   # DART 검색 실패 시 거래소 공시만
    for it in (d or {}).get('data') or []:
        items.append({'rcp': None, 'date': (it.get('createdAt') or '')[:10],
                      'title': re.sub(r'^\(주\)\S+\s', '', it.get('title') or ''), 'by': 'KRX'})
    return items, '다음(거래소 공시만 — DART 검색 실패)'


SKIP = re.compile(r'기업설명회|추가상장|주식매수선택권|투자주의|투자경고|지정예고|지정해제|거래정지\s*예고|반기보고서|분기보고서|'
                  r'사업보고서|주주총회소집|결산실적공시\s*예고|기업지배구조|증권발행실적|투자설명서')
PRIO = [(0, re.compile(r'대량보유|최대주주|특수관계|전환사채|신주인수권|교환사채|유상증자|무상증자|감자|자기주식|주식소각|'
                       r'합병|분할|양수|양도|회생|부도|횡령|배임|상장폐지|관리종목|감사보고서|감사의견')),
        (1, re.compile(r'잠정|손익구조|파생상품|손실발생|소송|공급계약|판매ㆍ공급|수주|타법인|유형자산|시설투자|차입|'
                       r'채무보증|투자판단|배당|불성실|거래정지')),
        (2, re.compile(r'소유상황|소유주식|주요주주|임원'))]
PER_GROUP = [(re.compile(r'공급계약|수주'), 4), (re.compile(r'대량보유'), 3)]


def pick_docs(items, k=8, days=150):
    cutoff = (NOW - timedelta(days=days)).strftime('%Y-%m-%d')
    count, cand = {}, []
    for it in items:                                   # 최신순으로 들어온다
        t = it['title']
        if not it.get('rcp') or it['date'] < cutoff or SKIP.search(t):
            continue
        pr = next((p for p, rx in PRIO if rx.search(t)), None)
        if pr is None:
            continue
        fix = '정정' in t
        base = re.sub(r'\[[^\]]*\]|\([^)]*\)|\s', '', t) + ('#정정' if fix else '')
        lim = 2 if fix else next((c for rx, c in PER_GROUP if rx.search(t)), 1)
        if count.get(base, 0) >= lim:
            continue
        count[base] = count.get(base, 0) + 1
        cand.append((pr + (1 if fix else 0), -int(it['date'].replace('-', '')), it))
    cand.sort(key=lambda x: (x[0], x[1]))
    chosen = [c[2] for c in cand[:k]]
    return sorted(chosen, key=lambda it: it['date'], reverse=True)


BOILER = re.compile(r'^※|귀중$|허위기재|기재누락|정확하게 작성|^\(약식서식|^\(일반서식|^확인서$|^위와 같이|생년월일|전화번호|팩스번호|이메일|읍ㆍ면ㆍ동|업무상 연락처')


def html_text(h):
    h = re.sub(r'(?is)<(script|style|head).*?</\1>', ' ', h or '')
    h = re.sub(r'\s+', ' ', h)          # 원문 줄바꿈은 뜻이 없다 — 그대로 두면 표 칸이 줄마다 갈라진다
    h = re.sub(r'(?i)<br\s*/?>|</p>|</tr>|</h\d>|</div>|</table>|</li>|</title>', '\n', h)
    h = re.sub(r'(?i)</t[dh]>', ' | ', h)
    h = html.unescape(re.sub(r'<[^>]+>', ' ', h))
    out, prev = [], None
    for line in h.split('\n'):
        line = re.sub(r'[ \t\xa0\u3000]+', ' ', line)
        line = re.sub(r'(\s*\|\s*)+', ' | ', line).strip(' |')
        if not line or line == prev or BOILER.search(line):
            continue
        out.append(line)
        prev = line
    return '\n'.join(out)


def dart_nodes(rcp):
    h = fetch('%s/dsaf001/main.do?rcpNo=%s' % (DART, rcp))
    if not h:
        return []
    nodes, cur = [], None
    for _v, k, val in re.findall(r"(node\d+)\['(\w+)'\]\s*=\s*[\"'](.*?)[\"'];", h):
        if k == 'text':
            cur = {'text': html.unescape(val)}
            nodes.append(cur)
        elif cur is not None:
            cur[k] = val
    nodes = [x for x in nodes if x.get('dcmNo')]
    if nodes:
        return nodes
    m = re.search(r"viewDoc\(\s*['\"](\d+)['\"]\s*,\s*['\"](\d+)['\"]\s*,\s*([^,]*),\s*([^,]*),\s*([^,]*),"
                  r"\s*['\"]([^'\"]*)['\"]", h)
    if m:
        return [{'text': '', 'dcmNo': m.group(2), 'eleId': '0', 'offset': '0', 'length': '0', 'dtd': m.group(6)}]
    m = re.search(r'dcmNo\W{1,8}(\d{5,})', h)
    if m:
        d = re.search(r'([\w.-]+\.xsd)', h)
        return [{'text': '', 'dcmNo': m.group(1), 'eleId': '0', 'offset': '0', 'length': '0',
                 'dtd': d.group(1) if d else 'dart3.xsd'}]
    ERR.append('DART 목차 해석 실패 %s' % rcp)
    return []


def dart_view(rcp, nd):
    url = ('%s/report/viewer.do?rcpNo=%s&dcmNo=%s&eleId=%s&offset=%s&length=%s&dtd=%s'
           % (DART, rcp, nd['dcmNo'], nd.get('eleId', '0'), nd.get('offset', '0'), nd.get('length', '0'),
              nd.get('dtd', 'dart3.xsd')))
    return html_text(fetch(url) or '')


SKIP_NODE = re.compile(r'확인서|대표이사\s*등의\s*확인|전문가의\s*확인')


def doc_text(it, k=700):
    nodes = dart_nodes(it['rcp'])
    buf = []
    for nd in [x for x in nodes if not SKIP_NODE.search(x.get('text', ''))][:3]:
        buf.append(dart_view(it['rcp'], nd))
        if sum(len(b) for b in buf) >= k:
            break
    t = '\n'.join(b for b in buf if b)
    i = t.find('\n제1부')
    if i > 0 and '요약정보' in t[:i]:          # 지분 보고서는 앞의 요약정보가 핵심이다
        t = t[:i]
    return cap(t, k)


SECTIONS = [
    ('매출·수주', [r'매출\s*및\s*수주', r'영업의\s*현황'], 1200, None),          # 금융업 서식은 '영업의 현황'
    ('재무상태표(발췌)', [r'연결\s*재무상태표', r'^\s*\d-\d\.\s*재무상태표'], 700,
     r'단위|현금|재고|차입|사채|전환|파생|총계|잉여금|결손|자본금'),
    ('손익계산서(발췌)', [r'연결\s*포괄손익계산서', r'연결\s*손익계산서', r'^\s*\d-\d\.\s*포괄손익계산서', r'^\s*\d-\d\.\s*손익계산서'], 700,
     r'단위|매출|영업수익|영업비용|영업이익|영업손실|금융수익|금융비용|금융원가|파생|지분법|법인세|당기순|반기순|분기순|주당'),
    ('기타 재무', [r'기타\s*재무에\s*관한'], 600, None),
    ('재무건전성', [r'재무건전성'], 700, None),                                   # 금융업 서식에만 있다
    ('주주', [r'주주에\s*관한\s*사항'], 700, None),
    ('우발부채·소송', [r'우발부채'], 600, None),
    ('작성기준일 이후', [r'작성기준일\s*이후'], 700, None),
]


def section_text(rcp, nd, k, rowf):
    t = dart_view(rcp, nd)
    if rowf:
        lines = t.split('\n')
        t = '\n'.join(lines[:2] + [ln for ln in lines[2:] if re.search(rowf, ln.replace(' ', ''))])  # 재무표는 '영 업 이 익'처럼 띄어 쓰는 회사가 있다
    return cap(t, k)


def segment_text(items, k=400):
    """정기보고서의 '매출 및 수주상황' 절만 뽑는다 — 부문별 매출과 수주 잔고가 여기 있다"""
    rep = next((it for it in items if it.get('rcp') and re.search(r'사업보고서|반기보고서|분기보고서', it['title'])), None)
    if not rep:
        return None
    hit = next((nd for nd in dart_nodes(rep['rcp']) if re.search(r'매출\s*및\s*수주|영업의\s*현황', nd.get('text', ''))), None)
    if not hit:
        return None
    txt = section_text(rep['rcp'], hit, k, None)
    return (rep['title'], re.sub(r'\s*\n\s*', ' ', txt).strip()) if txt else None


def periodic(items):
    rep = next((it for it in items if it.get('rcp') and re.search(r'사업보고서|반기보고서|분기보고서', it['title'])), None)
    if not rep:
        return None, []
    nodes = dart_nodes(rep['rcp'])
    jobs = []
    for label, pats, k, rowf in SECTIONS:
        for p in pats:
            hit = next((nd for nd in nodes if re.search(p, nd.get('text', ''))), None)
            if hit:
                jobs.append((label, hit.get('text', ''), EX.submit(section_text, rep['rcp'], hit, k, rowf)))
                break
    return rep, [(label, title, wait(fu, '정기보고서 %s' % label, '(수집 마감 초과로 생략)')) for label, title, fu in jobs]


# ───────────────────────────── 뉴스
def gnews(name, k=6):
    url = ('https://news.google.com/rss/search?q=%s+when:14d&hl=ko&gl=KR&ceid=KR:ko'
           % urllib.parse.quote('"%s"' % name))
    s = fetch(url) or ''
    out, seen = [], set()
    for it in re.findall(r'(?s)<item>(.*?)</item>', s):
        tm = re.search(r'(?s)<title>(.*?)</title>', it)
        dm = re.search(r'<pubDate>(.*?)</pubDate>', it)
        title = strip_tags(html.unescape(tm.group(1))) if tm else ''
        if not name_in(name, title):
            continue
        try:
            dt = datetime.strptime(dm.group(1)[:25], '%a, %d %b %Y %H:%M:%S').replace(tzinfo=timezone.utc).astimezone(KST)
        except (AttributeError, ValueError):
            continue
        key = re.sub(r'\s+-\s+[^-]+$', '', title)
        if key in seen:
            continue
        seen.add(key)
        out.append((dt, title))
    out.sort(key=lambda x: x[0], reverse=True)
    return ['%s %s' % (dt.strftime('%m-%d %H:%M'), t) for dt, t in out[:k]]


# ───────────────────────────── 종목 하나
def days_kr(code):
    d = daum('/api/quote/A%s/days?perPage=250&page=1' % code, quiet=True)
    if d:
        return d
    return daum('/api/quote/Q%s/days?perPage=250&page=1' % code, quiet=True)


def quote_kr(code):
    """주식은 A, ETN은 Q 접두어를 쓴다"""
    q = daum('/api/quotes/A%s?summary=false&changeStatistics=true' % code, quiet=True)
    if q:
        return q
    return daum('/api/quotes/Q%s?summary=false&changeStatistics=true' % code)


def kr_bundle(code, deep, brief=False, news=True):   # brief=자료 카드, news=카드에 뉴스 제목(개요는 받지 않는다)
    code = re.sub(r'^A', '', code.strip().upper())
    fq = EX.submit(quote_kr, code)
    ff = EX.submit(jget, '%s/report-data/%s.json' % (RAW, code), None, True)
    q = fq.result() or {}
    name = q.get('name') or code
    fl = EX.submit(dart_list, code, name)
    fg = EX.submit(gnews, name) if (deep and (news or not brief)) else None
    out = ['', '==== %s(%s) %s ====' % (name, code, q.get('market') or '')]
    ctx = {'q': q, 'name': name, 'code': code}
    is_etp = not (q.get('wicsSectorName') or q.get('companySummary'))     # ETF·ETN은 재무·공시가 없다
    fn_all = EX.submit(daum, '/api/quote/A%s/financials' % code, quiet=True) if (deep and not is_etp) else None
    out.append('#시세 ' + (J(quote_block(q)) if q else '조회 실패'))
    f = ff.result()
    ctx['file'] = f
    if f:
        fdw = EX.submit(days_kr, code)                          # 주봉(철칙 2026-12-10) — 수급 파일엔 주봉을 줄여 넣어서 다음 일봉으로 따로 계산
        fcm = EX.submit(chart_more, code + ('.KQ' if q.get('market') == 'KOSDAQ' else '.KS'))   # 장중·월봉·연봉
        out.append('#수급파일 kfilter report-data · 갱신 %s · 스캔 시점 값(실시간 아님)' % f.get('updated'))
        if deep:
            out.append(FILE_MAP)
        fj = J(slim_file(f, name, deep))
        ctx['file_chars'] = len(fj)
        out.append(fj)
        try:
            ctx['wk'] = weekly_block(((fdw.result() or {}).get('data') or []), round)
        except Exception:
            ctx['wk'] = None
        out.append('#주봉 ' + (J(ctx['wk']) if ctx['wk'] else '확인 불가'))
        ctx['cm'] = fcm.result()
        out.append('#차트 장중·월봉·연봉(일봉은 #수급파일 price_daily, 주봉은 #주봉) ' + (J(ctx['cm']) if ctx['cm'] else '확인 불가'))
    else:
        fd = EX.submit(days_kr, code)
        fi = EX.submit(daum, '/api/investor/days?symbolCode=A%s&perPage=60&page=1' % code)
        fn = fn_all or (None if is_etp else EX.submit(daum, '/api/quote/A%s/financials' % code, quiet=True))
        out.append('#수급파일 없음 — 아래 셋은 다음에서 직접 계산했다')
        ctx['pb'], ctx['sb'], ctx['fin'] = price_block(fd.result()), supply_block(fi.result()), (fn.result() if fn else None)
        ctx['wk'] = (ctx['pb'] or {}).get('주봉')
        out.append('#가격 ' + J(ctx['pb']))
        ctx['cm'] = chart_more(code + ('.KQ' if q.get('market') == 'KOSDAQ' else '.KS'))
        out.append('#차트 장중·월봉·연봉(일봉·주봉은 #가격) ' + (J(ctx['cm']) if ctx['cm'] else '확인 불가'))
        out.append('#수급 ' + J(ctx['sb']))
        if ctx['fin']:
            out.append('#재무확정 ' + J(fin_block(ctx['fin'])))
    items, src = fl.result()
    ctx['items'], ctx['src'] = items, src
    if fn_all is not None and 'fin' not in ctx:
        ctx['fin'] = fn_all.result()
    shown = items if deep else items[:10]
    out.append('#공시목록 출처 %s · 최근 180일 · 최신순 · 날짜|제목|제출인 (%d건 중 %d건)'
               % (src, len(items), min(len(shown), 30)))
    out.extend('%s|%s|%s' % (it['date'], it['title'], it['by']) for it in shown[:30])
    if deep and brief:                               # 자료 카드 — 공시 본문은 카드가 필요한 것만 본다
        ctx['brief'] = True
        ctx['news'] = wait(fg, '뉴스', []) if fg else []
        if news:                                     # 개요는 받지 않는다 — 한 줄에 싣지 않는 자료다
            ctx['seg'] = wait(EX.submit(segment_text, items), '정기보고서 매출·수주', None)
        return out, ctx
    if deep:
        docs = pick_docs(items)
        ctx['docs'] = docs
        futs = [(it, EX.submit(doc_text, it)) for it in docs]
        fp = EX.submit(periodic, items)
        out.append('#공시본문 주요공시 %d건 · 건당 앞부분만' % len(docs))
        for it, fu in futs:
            out.append('▶ %s %s · %s' % (it['date'], it['title'], it['by']))
            out.append(wait(fu, '공시 본문 %s %s' % (it['date'], it['title'][:20]), '(수집 마감 초과로 생략)') or '(본문 없음)')
        rep, secs = wait(fp, '정기보고서 발췌', (None, []))
        ctx['rep'], ctx['secs'] = rep, secs
        if rep:
            out.append('#정기보고서 %s · 접수 %s · 절별 발췌' % (rep['title'], rep['date']))
            for label, title, txt in secs:
                out.append('▷ %s — %s' % (label, title))
                out.append(txt or '(내용 없음)')
        else:
            out.append('#정기보고서 최근 180일 안에 없음')
        news = wait(fg, '뉴스', [])
        ctx['news'] = news
        out.append('#뉴스 최근 14일 · 제목에 종목명 있는 것만 · %d건' % len(news))
        out.extend(news)
    return out, ctx


# ───────────────────────────── 미국 (나스닥 = 시세·재무·실적·수급 대용, 야후 = 시계열만)
NASDAQ = 'https://api.nasdaq.com/api'
NQ_HEAD = {'Accept': 'application/json, text/plain, */*', 'Origin': 'https://www.nasdaq.com'}


def nq(path):
    s = fetch(NASDAQ + path, 'https://www.nasdaq.com/', extra=NQ_HEAD)
    if not s:
        return None
    try:
        j = json.loads(s)
    except ValueError:
        ERR.append('나스닥 JSON 해석 실패 ' + path.split('?')[0])
        return None
    return j.get('data') if isinstance(j, dict) else None


def ychart(sym, rng='2y'):
    d = jget('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d&events=div,splits'
             % (urllib.parse.quote(sym), rng))
    try:
        r = d['chart']['result'][0]
        q = r['indicators']['quote'][0]
    except (TypeError, KeyError, IndexError):
        ERR.append('야후 시계열 없음 ' + sym)
        return None
    rows = []
    close = list(q['close'])
    # ★장이 끝났는데 마지막 봉의 종가가 한동안 비어 있다(국장·ETF 실측 2026-10-17) — 그대로 버리면 하루 전으로 계산된다.
    #   장이 끝난 봉만 메타의 현재가(=마감가)로 채운다. 장중 봉은 채우지 않는다(#시세가 오늘 등락을 맡는다)
    m = r.get('meta') or {}
    end = ((m.get('currentTradingPeriod') or {}).get('regular') or {}).get('end')
    if close and close[-1] is None and q['open'][-1] and m.get('regularMarketPrice') and end and time.time() > end:
        close[-1] = m['regularMarketPrice']
    for i, t in enumerate(r.get('timestamp') or []):
        c = close[i]
        if c is None:
            continue
        rows.append({'date': datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d'),
                     'tradePrice': round(c, 4), 'accTradeVolume': q['volume'][i] or 0,
                     'openingPrice': (q.get('open') or [None] * (i + 1))[i], 'highPrice': (q.get('high') or [None] * (i + 1))[i],
                     'lowPrice': (q.get('low') or [None] * (i + 1))[i]})
    rows.reverse()
    return rows, (r.get('events') or {})


def idx_series(sym):
    y = ychart(sym, '6mo')
    if not y or not y[0]:
        return None
    c = [r['tradePrice'] for r in y[0]]

    def ch(k):
        return round((c[0] / c[k] - 1) * 100, 2) if len(c) > k and c[k] else None
    return [round(c[0], 2), ch(5), ch(20), ch(60)]


US_IDX = [('S&P500', '^GSPC', '미국 S&P 500'), ('러셀2000', '^RUT', None), ('나스닥', '^IXIC', '미국 나스닥 종합'),
          ('필라델피아반도체', '^SOX', '미국 필라델피아 반도체'), ('VIX', '^VIX', None),
          ('미국단기금리(13주)', '^IRX', None), ('미국10년물금리', '^TNX', None), ('미국30년물금리', '^TYX', None),
          ('달러인덱스', 'DX-Y.NYB', None), ('금(선물)', 'GC=F', None), ('비트코인', 'BTC-USD', None)]
# 단기·10년·30년 금리로 금리 곡선을, 금·비트코인으로 안전자산·위험 선호를 본다(2026-10-17 추가)


def us_market_all():
    fut = [(nm, EX.submit(idx_series, sym), gk) for nm, sym, gk in US_IDX]
    g = global_block()
    mk = {}
    for nm, fu, gk in fut:
        v = fu.result()
        if not v:
            continue
        d = {'수준': v[0], '5일%': v[1], '20일%': v[2], '60일%': v[3]}
        if gk and gk in g:
            d['1일%'] = g[gk][1]
            d['기준일'] = g[gk][2]
        mk[nm] = d
    return mk, {k: v for k, v in g.items() if re.search(r'USD/KRW|WTI', k)}


# 미국 시장 심리·신용 — 시황 종합과 미장 리포트의 배경(2026-10-21 추가)
#   공포·탐욕: CNN 지수(0~100, 낮을수록 공포)와 구성 일곱 가지 / 신용: 하이일드 채권 ETF ÷ 중기 국채 ETF(내리면 빚 시장의 위험 회피)
#   VIX 기간 구조: VIX ÷ 3개월 VIX(1을 넘으면 당장의 공포가 석 달 뒤 공포보다 큼) / 2년물: 재무부 금리 곡선(연준 금리 기대)
FG_RATE = {'extreme fear': '극단적 공포', 'fear': '공포', 'neutral': '중립', 'greed': '탐욕', 'extreme greed': '극단적 탐욕'}
FG_PART = [('market_momentum_sp500', '모멘텀(S&P 500 대 125일선)'), ('stock_price_strength', '신고가·신저가'),
           ('stock_price_breadth', '상승·하락 종목 거래량'), ('put_call_options', '풋옵션 비중'), ('market_volatility_vix', '변동성(VIX)'),
           ('junk_bond_demand', '정크본드 수요'), ('safe_haven_demand', '안전자산 쏠림')]


def us_sentiment():
    out = {}
    try:                                                           # 1) CNN 공포·탐욕
        s_ = fetch('https://production.dataviz.cnn.io/index/fearandgreed/graphdata', 'https://edition.cnn.com/markets/fear-and-greed',
                   extra={'Accept': 'application/json', 'Origin': 'https://edition.cnn.com'}, quiet_err=True)
        j = json.loads(s_) if s_ else None
        fg = (j or {}).get('fear_and_greed') or {}
        if fg.get('score') is not None:
            r1 = lambda v: round(v, 1) if isinstance(v, (int, float)) else None
            out['CNN공포탐욕지수(0~100, 낮을수록 공포)'] = {'점수': r1(fg['score']), '상태': FG_RATE.get(fg.get('rating'), fg.get('rating')), '전일': r1(fg.get('previous_close')),
                           '1주전': r1(fg.get('previous_1_week')), '1달전': r1(fg.get('previous_1_month')), '기준': str(fg.get('timestamp') or '')[:10],
                           '구성': {nm: '%s(%s)' % (r1((j.get(k) or {}).get('score')), FG_RATE.get((j.get(k) or {}).get('rating'), '-'))
                                    for k, nm in FG_PART if (j.get(k) or {}).get('score') is not None}}
        else:
            ERR.append('공포·탐욕 지수 받지 못함')
    except Exception as e:
        ERR.append('공포·탐욕 지수 실패 — %s' % type(e).__name__)

    def ratio(a, b, n):                                            # 날짜를 맞춘 두 시계열의 비율(최근이 앞)
        ya, yb = ychart(a, '6mo'), ychart(b, '6mo')
        if not ya or not yb:
            return None
        db = {r['date']: r['tradePrice'] for r in yb[0]}
        return [ra['tradePrice'] / db[ra['date']] for ra in ya[0] if db.get(ra['date'])][:n]
    pc = lambda r, k: round((r[0] / r[k] - 1) * 100, 2) if len(r) > k else None
    try:                                                           # 2) 신용 — 하이일드 채권 ÷ 국채
        r = ratio('HYG', 'IEF', 64)
        if r:
            out['하이일드채권÷국채(하이일드 스프레드가 벌어지면 내려감)'] = {'비율': round(r[0], 4), '5일%': pc(r, 5), '20일%': pc(r, 20),
                                         '60일고점대비%': round((r[0] / max(r) - 1) * 100, 2)}
    except Exception as e:
        ERR.append('신용 비율 실패 — %s' % type(e).__name__)
    try:                                                           # 3) VIX 기간 구조
        r = ratio('^VIX', '^VIX3M', 25)
        if r:
            out['VIX기간구조(VIX÷3개월VIX, 1을 넘으면 당장의 공포가 더 큼)'] = {'비율': round(r[0], 2), '5일전': round(r[5], 2) if len(r) > 5 else None,
                                            '20일전': round(r[20], 2) if len(r) > 20 else None}
    except Exception as e:
        ERR.append('VIX 기간 구조 실패 — %s' % type(e).__name__)
    try:                                                           # 4) 2년물 — 재무부 금리 곡선(올해, 모자라면 작년까지)
        rows = []
        for yr in (NOW.year, NOW.year - 1):
            t = fetch('https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/%d/all'
                      '?type=daily_treasury_yield_curve&field_tdr_date_value=%d&page&_format=csv' % (yr, yr), quiet_err=True)
            if t:
                rows += [r for r in csv.DictReader(io.StringIO(t))]
            if len(rows) > 25:
                break
        f = lambda r, k: float(r[k]) if r.get(k) not in (None, '', 'N/A') else None
        if rows and f(rows[0], '2 Yr') is not None:
            two, ten = f(rows[0], '2 Yr'), f(rows[0], '10 Yr')
            out['미국2년물'] = {'금리': two, '20일전': f(rows[20], '2 Yr') if len(rows) > 20 else None,
                             '10년-2년': round(ten - two, 2) if ten is not None else None, '기준': rows[0].get('Date')}
        else:
            ERR.append('2년물 금리 받지 못함')
    except Exception as e:
        ERR.append('2년물 금리 실패 — %s' % type(e).__name__)
    return out


# ───────── 프롬프트 버전 확인 ─────────
# 사이트 프롬프트(v58부터)는 명령 끝에 --ver vNN을 붙인다. 번들은 실행할 때마다 저장소에서 새로 받아 오므로 지금 최신 버전을 안다.
# 옛 프롬프트(꼬리표가 없거나 최신보다 낮음)면 자료를 내주지 않고 안내 한 줄만 낸다 — 자료가 없으니 리포트를 쓸 수 없다.
# 비교 기준은 배포된 사이트의 버전이고, 최신보다 '낮을 때만' 막는다(사이트 캐시가 늦어도 새 프롬프트는 통과). 직접 실행은 --ver dev.
STALE_MSG = ('★리포트를 쓰지 않는다. 사용자에게 "사이트를 새로고침한 뒤 프롬프트를 다시 복사해 붙여 넣어 주세요."라고만 전한다.')


def version_gate(ver):
    if ver == 'dev':
        return None
    if ver is None:
        return ('#옛 프롬프트 — 버전 꼬리표가 없는 실행이다. 사이트 프롬프트로 실행했다면 v58 이전 판이다. ' + STALE_MSG
                + ' (사이트 프롬프트가 아니라 직접 실행한 것이면 명령 끝에 --ver dev를 붙여 다시 실행한다)')
    m = re.match(r'^v(\d+)$', ver or '')
    if not m:
        return '#옛 프롬프트 — 버전 꼬리표(%s)를 읽지 못했다. ' % ver + STALE_MSG
    # 비교 기준은 사용자가 실제로 복사하는 사이트(GitHub Pages)다. 저장소 파일은 배포보다 먼저 바뀌어서,
    # 그것과 비교하면 배포가 끝나기 전 몇 분 동안 새로고침해도 받을 수 없는 버전을 요구하게 된다(2026-10-23 실측)
    page = fetch('https://dodary-kfilter.github.io/kfilter/?v=%d' % int(time.time()), quiet_err=True) or ''
    mm = re.search(r"const PROMPT_VER='v(\d+)'", page)
    if not mm:
        page = fetch(RAW + '/index.html', quiet_err=True) or ''
        mm = re.search(r"const PROMPT_VER='v(\d+)'", page)
    if not mm:
        ERR.append('최신 프롬프트 버전 확인 불가(저장소 index.html)')
        return None
    if int(m.group(1)) < int(mm.group(1)):
        return '#옛 프롬프트 — 이 프롬프트는 %s, 지금 사이트는 v%s이다. ' % (ver, mm.group(1)) + STALE_MSG
    return None


# ───────── 거시 — cache/macro.json(GitHub Actions가 하루 두 번 모은다)을 읽어 '#거시'로 ─────────
def macro_lines():
    s_ = fetch(RAW + '/cache/macro.json', quiet_err=True)
    try:
        M = json.loads(s_)
    except Exception:
        return ['#거시 확인 불가 — cache/macro.json을 받지 못함']
    NA = '확인 불가'
    md = lambda d: ('%d/%d' % (int(d[5:7]), int(d[8:10]))) if d and re.match(r'\d{4}-\d\d-\d\d', d) else (d or '')
    mon = lambda per: '%d월분' % int(per[5:7]) if per else ''
    pct = lambda v, sign=False: NA if v is None else (('%+.1f%%' if sign else '%.1f%%') % v)
    def rel(d):
        return ('%s 발표' % md(d)) if d else '발표일 확인 불가'
    B, H, R = M.get('bls') or {}, M.get('hist') or {}, M.get('rates') or {}
    def last(key):
        v = H.get(key) or {}
        if not v:
            return None, None
        per = sorted(v)[-1]
        return per, v[per]
    L = []
    age = ''
    try:
        t = datetime.strptime(M.get('collected_at', '')[:16], '%Y-%m-%d %H:%M')
        days = (NOW.replace(tzinfo=None) - t).days
        age = ' · ★모은 지 %d일' % days if days >= 2 else ''
    except Exception:
        pass
    L.append('#거시 모은 시각 %s%s — 값마다 (기준 기간·발표일, 직전). 비어 있으면 확인 불가' % (M.get('collected_at', NA), age))
    # 물가
    c, k = B.get('CPI') or {}, B.get('CORE_CPI') or {}
    pp, pc_ = last('PCE_YOY'); cp, cc = last('CORE_PCE_YOY')
    imp, im = last('ISM_MFG_PRICES'); isp, isv = last('ISM_SVC_PRICES')
    be = R.get('be10') or {}
    a = B.get('AHE') or {}
    L.append('물가 · 소비자물가(CPI) 전년비 %s(%s·%s, 직전 %s) · 전월비 %s(직전 %s) · 근원 CPI(식품·에너지 제외) 전년비 %s(직전 %s) · 근원 CPI 최근 3개월 연율 %s · 근원 개인소비지출(PCE) 물가 전년비 %s(%s·%s, 직전 %s) · 시간당 평균 임금 전년비 %s(%s, 직전 %s) · ISM 제조업 가격지수(기업이 원자재 등을 사들일 때 치르는 가격 흐름, 50을 넘으면 상승) %s(%s·%s, 직전 %s)·서비스업 가격지수 %s(%s, 직전 %s) · 10년 기대인플레이션율(BEI, 10년물 금리 − 물가연동국채 금리) %s(%s, 20일 전 %s)' % (
        pct(c.get('yoy')), mon(c.get('per')), rel(c.get('rel')), pct(c.get('yoy_prev')), pct(c.get('mom')), pct(c.get('mom_prev')),
        pct(k.get('yoy')), pct(k.get('yoy_prev')), pct(k.get('ann3')),
        pct(cc['v']) if cc else NA, mon(cp) if cp else '', rel(cc['rel']) if cc else '', pct(cc.get('prev')) if cc else NA,
        pct(a.get('yoy')), mon(a.get('per')), pct(a.get('yoy_prev')),
        im['v'] if im else NA, mon(imp) if imp else '', rel(im['rel']) if im else '', im.get('prev', NA) if im else NA,
        isv['v'] if isv else NA, mon(isp) if isp else '', isv.get('prev', NA) if isv else NA,
        ('%.2f%%' % be['v']) if be.get('v') is not None else NA, md(be.get('date', '')[6:] + '-' + be.get('date', '')[:2] + '-' + be.get('date', '')[3:5]) if be.get('date') else '',
        ('%.2f%%' % be['d20']) if be.get('d20') is not None else NA))
    # 경기
    n, u = B.get('NFP') or {}, B.get('UNRATE') or {}
    clp, cl = last('CLAIMS4W'); mp, mm = last('ISM_MFG'); sp, sv = last('ISM_SVC')
    kn = lambda v: NA if v is None else '%+dK' % v
    L.append('경기 · 비농업 신규 고용 %s(%s·%s%s, 직전 %s, 3개월 평균 %s) · 실업률 %s(직전 %s) · 샴의 법칙 %s(실업률 3개월 평균이 지난 12개월 최저보다 0.5%%p 이상 오르면 경기 침체 신호, %s) · 신규 실업수당 청구 건수 4주 평균 %s(%s 발표, 직전 %s) · ISM 제조업 구매관리자지수(PMI) %s(%s, 직전 %s)·서비스업 PMI %s(직전 %s) — 50 아래면 경기 위축' % (
        kn(n.get('v')), mon(n.get('per')), rel(n.get('rel')), ', 잠정' if n.get('prelim') else '', kn(n.get('prev')), kn(n.get('avg3')),
        pct(u.get('v')), pct(u.get('prev')), ('%.2f' % u['sahm']) if u.get('sahm') is not None else NA, '신호' if u.get('sahm_on') else '신호 아님' if u.get('sahm') is not None else NA,
        ('%.1fK' % cl['v']) if cl else NA, md(cl['rel']) if cl else '', ('%.1fK' % cl['prev']) if cl and cl.get('prev') is not None else NA,
        mm['v'] if mm else NA, mon(mp) if mp else '', mm.get('prev', NA) if mm else NA, sv['v'] if sv else NA, sv.get('prev', NA) if sv else NA))
    # 정책
    ef, y2, y10, bok = R.get('effr') or {}, R.get('y2') or {}, R.get('y10') or {}, M.get('bok') or {}
    nxt = [f for f in (M.get('fomc') or []) if f.get('end', '') >= NOW.strftime('%Y-%m-%d')]
    gap = round(y2['v'] - ef['v'], 2) if y2.get('v') is not None and ef.get('v') is not None else None
    br = bok.get('rate') or {}
    L.append('정책 · 연준 기준금리 목표 범위 %s(실효 연방기금금리 %s, %s) · 다음 FOMC(연준 통화정책 회의) %s · 2년물 국채 금리 %s(20일 전 %s) − 실효 연방기금금리 = %s(양수면 시장이 앞으로 기준금리를 지금보다 높게 본다는 뜻) · 10년물 국채 금리 %s(20일 전 %s) · 한은 기준금리 %s(%s 결정, 직전 %s) · 다음 한은 금융통화위원회 %s' % (
        ('%.2f~%.2f%%' % (ef['lo'], ef['hi'])) if ef.get('lo') is not None else NA, ('%.2f%%' % ef['v']) if ef.get('v') is not None else NA, md(ef.get('date', '')),
        ('%s~%s%s' % (md(nxt[0]['start']), md(nxt[0]['end']), '(경제 전망 발표)' if nxt[0].get('sep') else '')) if nxt else NA,
        ('%.2f%%' % y2['v']) if y2.get('v') is not None else NA, ('%.2f%%' % y2['d20']) if y2.get('d20') is not None else NA,
        ('%+.2f%%p' % gap) if gap is not None else NA,
        ('%.2f%%' % y10['v']) if y10.get('v') is not None else NA, ('%.2f%%' % y10['d20']) if y10.get('d20') is not None else NA,
        ('%.2f%%' % br['v']) if br.get('v') is not None else NA, md(br.get('since', '')), ('%.2f%%' % br['prev']) if br.get('prev') is not None else NA,
        md(bok.get('next', '')) or NA))
    # 지정학
    oil, g = M.get('oil') or {}, M.get('gpr') or {}
    ol = lambda o, nm: ('%s %.2f달러(5일 %+.1f%%, 20일 %+.1f%%)' % (nm, o['v'], o['d5'], o['d20'])) if o else '%s %s' % (nm, NA)
    news = ' / '.join('%s %s' % (x.get('date', ''), x.get('title', '')) for x in (M.get('geo_news') or [])[:5]) or NA
    L.append('지정학 · %s · %s · 지정학적 위험 지수(GPR, 전쟁·테러 관련 보도량으로 만든 지수, 1985~2019 평균 = 100) %s(%s, 직전 %s, 12개월 평균 %s) · 최근 7일 사건 제목: %s' % (
        ol(oil.get('wti'), 'WTI'), ol(oil.get('brent'), '브렌트'),
        g.get('v', NA) if g else NA, ('%d월' % int(g['month'][5:7])) if g and g.get('month') else '', g.get('prev', NA) if g else NA, g.get('avg12', NA) if g else NA, news))
    # 일정(2주)
    today = NOW.strftime('%Y-%m-%d'); end = (NOW + timedelta(days=14)).strftime('%Y-%m-%d')
    ev = []
    ev += ['%s~%s FOMC' % (md(f['start']), md(f['end'])) for f in (M.get('fomc') or []) if today <= f.get('end', '') <= end]
    if bok.get('next') and today <= bok['next'] <= end:
        ev.append('%s 한은 금융통화위원회' % md(bok['next']))
    KO = {'CPI': '소비자물가(CPI)', 'Core PCE Price Index': '근원 PCE 물가', 'Nonfarm Payrolls': '고용 보고서', 'ISM Manufacturing PMI': 'ISM 제조업 PMI',
          'ISM Non-Manufacturing PMI': 'ISM 서비스업 PMI', 'ISM Services PMI': 'ISM 서비스업 PMI', 'GDP (QoQ)': 'GDP', 'PPI': '생산자물가(PPI)'}
    ev += ['%s %s' % (md(x['date']), KO.get(x['name'], x['name'])) for x in (M.get('upcoming') or []) if today <= x['date'] <= end]
    ev += ['%s %s 실적%s' % (md(x['date']), x['tk'], '(' + x['when'] + ')' if x.get('when') else '') for x in (M.get('earnings') or []) if today <= x['date'] <= end]
    def keyd(sx):
        m_ = re.match(r'(\d+)/(\d+)', sx)
        return (int(m_.group(1)), int(m_.group(2))) if m_ else (99, 99)
    L.append('일정(2주) · ' + (' · '.join(sorted(ev, key=keyd)) if ev else NA))
    if M.get('err'):
        L.append('거시 수집 오류: ' + '; '.join(M['err'][:6]))
    return L


US_STATUS = {'Open': '정규장 중 — 확정 종가 아님', 'Pre-Market': '프리마켓 — 정규장 시세는 전일 종가',
             'After-Hours': '애프터마켓 — 정규장 종가 확정, 장외 시세는 장외 항목', 'Closed': '장 마감 — 확정 종가'}


def clean_name(nm):
    nm = re.sub(r'\s+(Common Stock|Class [A-C].*|Ordinary Shares.*|American Depositary.*|ADS.*)$', '', nm or '')
    return re.sub(r',?\s+(Inc\.?|Incorporated|Corporation|Corp\.?|Co\.?|Ltd\.?|Limited|plc|PLC|N\.V\.|S\.A\.|Holdings?)$', '',
                  nm).strip()


def us_quote(info, summ):
    p = info.get('primaryData') or {}
    sd = {k: (v or {}).get('value') for k, v in ((summ or {}).get('summaryData') or {}).items()}
    st = info.get('marketStatus')
    try:
        cap_ = round(int(str(sd.get('MarketCap')).replace(',', '')) / 1e8)
    except (TypeError, ValueError):
        cap_ = None
    vol = re.sub(r'\.\d+$', '', str(p.get('volume') or ''))
    out = {'종목': info.get('companyName'), '거래소': info.get('exchange'),
           '장상태': '%s (%s)' % (st, US_STATUS.get(st, '장 상태 확인 불가')),
           '시각ET': p.get('lastTradeTimestamp'), '실시간': p.get('isRealTime'),
           '현재가': p.get('lastSalePrice'), '전일대비': p.get('netChange'), '등락률': p.get('percentageChange'),
           '거래량': vol, '평균거래량': sd.get('AverageVolume'), '전일종가': sd.get('PreviousClose'),
           '당일고저': sd.get('TodayHighLow'), '52주고저': sd.get('FiftTwoWeekHighLow'), '시총억달러': cap_,
           '업종': sd.get('Sector'), '산업': sd.get('Industry'), '나스닥1년목표': sd.get('OneYrTarget'),
           '배당_연간·수익률·배당락일': [sd.get('AnnualizedDividend'), sd.get('Yield'), sd.get('ExDividendDate')]}
    s2 = info.get('secondaryData')
    if isinstance(s2, dict):
        out['장외'] = {k: s2.get(k) for k in ('lastSalePrice', 'netChange', 'percentageChange', 'lastTradeTimestamp')
                     if s2.get(k)}
    return out


FIN_ROWS = [('incomeStatementTable', '손익', r'^(Total Revenue|Gross Profit|Research and Development|Operating Income|Net Income)$'),
            ('balanceSheetTable', '재무상태', r'^(Cash and Cash Equivalents|Short-Term Investments|Inventory|Total Assets|'
                                          r'Short-Term Debt / Current Portion of Long-Term Debt|Long-Term Debt|Total Liabilities|Total Equity)$'),
            ('cashFlowTable', '현금흐름', r'^(Net Cash Flow-Operating|Capital Expenditures|Sale and Purchase of Stock|Net Borrowings)$'),
            ('financialRatiosTable', '비율', r'^(Gross Margin|Operating Margin|Profit Margin|After Tax ROE|Current Ratio)$')]


def fin_tables(f, only=None):
    out = {}
    for key, label, rx in FIN_ROWS:
        if only and label not in only:
            continue
        tb = (f or {}).get(key) or {}
        hd = tb.get('headers') or {}
        cols = [hd[k] for k in sorted(hd, key=lambda x: int(re.sub(r'\D', '', x) or 0)) if k != 'value1']
        rows = {}
        for r in tb.get('rows') or []:
            if re.search(rx, r.get('value1') or ''):
                rows[r['value1']] = [r.get('value%d' % i) for i in range(2, 2 + len(cols))]
        if rows:
            out[label] = dict([('기간', cols)] + list(rows.items()))
    return out


def us_earn(su, fo, tg):
    out = {'EPS서프라이즈_분기·발표일·실제·컨센·서프%': [
        [r.get('fiscalQtrEnd'), r.get('dateReported'), r.get('eps'), r.get('consensusForecast'), r.get('percentageSurprise')]
        for r in (((su or {}).get('earningsSurpriseTable') or {}).get('rows') or [])[:4]]}
    for key, lab in (('quarterlyForecast', '컨센EPS_분기'), ('yearlyForecast', '컨센EPS_연도')):
        out[lab + '·평균·최고·최저·추정수·상향·하향'] = [
            [r.get('fiscalEnd'), r.get('consensusEPSForecast'), r.get('highEPSForecast'), r.get('lowEPSForecast'),
             r.get('noOfEstimates'), r.get('up'), r.get('down')] for r in (((fo or {}).get(key) or {}).get('rows') or [])[:3]]
    co = (tg or {}).get('consensusOverview') or {}
    out['목표가'] = {'평균': co.get('priceTarget'), '최저': co.get('lowPriceTarget'), '최고': co.get('highPriceTarget'),
                  '매수·보유·매도': [co.get('buy'), co.get('hold'), co.get('sell')],
                  '의견추이_날짜·매수·보유·매도': [[(h.get('z') or {}).get('date'), (h.get('z') or {}).get('buy'),
                                          (h.get('z') or {}).get('hold'), (h.get('z') or {}).get('sell')]
                                         for h in ((tg or {}).get('historicalConsensus') or [])[-3:]]}
    return out


def us_flow(ins, sh, it):
    ins, sh, it = ins or {}, sh or {}, it or {}
    out = {'기관보유': {v.get('label'): v.get('value') for v in (ins.get('ownershipSummary') or {}).values() if isinstance(v, dict)}}
    pos = {}
    for key in ('activePositions', 'newSoldOutPositions'):
        for r in ((ins.get(key) or {}).get('rows') or []):
            pos[r.get('positions')] = [r.get('holders'), r.get('shares')]
    out['기관포지션_기관수·주식수'] = pos
    out['공매도_결제일·잔고·일평균거래량·커버일수'] = [
        [r.get('settlementDate'), r.get('interest'), r.get('avgDailyShareVolume'), r.get('daysToCover')]
        for r in ((sh.get('shortInterestTable') or {}).get('rows') or [])[:3]]
    for key, lab in (('numberOfTrades', '내부자거래건수'), ('numberOfSharesTraded', '내부자거래주식수')):
        out[lab + '_3개월·12개월'] = {r.get('insiderTrade'): [r.get('months3'), r.get('months12')]
                                    for r in ((it.get(key) or {}).get('rows') or [])}
    tt = it.get('transactionTable') or {}
    out['내부자최근_이름·관계·날짜·유형·주식수·가격'] = [
        [r.get('insider'), r.get('relation'), r.get('lastDate'), r.get('transactionType'), r.get('sharesTraded'), r.get('lastPrice')]
        for r in (((tt.get('table') or {}).get('rows')) or tt.get('rows') or [])[:6]]
    return out


SEC_SKIP = {'3', '4', '5', '144', '3/A', '4/A', '5/A', '144/A'}


def rss_titles(url, ok, k=8):
    s = fetch(url) or ''
    out, seen = [], set()
    for it in re.findall(r'(?s)<item>(.*?)</item>', s):
        tm = re.search(r'(?s)<title>(.*?)</title>', it)
        dm = re.search(r'<pubDate>(.*?)</pubDate>', it)
        title = strip_tags(html.unescape(tm.group(1))) if tm else ''
        if not ok(title):
            continue
        try:
            dt = datetime.strptime(dm.group(1)[:25], '%a, %d %b %Y %H:%M:%S').replace(tzinfo=timezone.utc).astimezone(KST)
        except (AttributeError, ValueError):
            continue
        key = re.sub(r'\s+-\s+[^-]+$', '', title)
        if key in seen:
            continue
        seen.add(key)
        out.append((dt, title))
    out.sort(key=lambda x: x[0], reverse=True)
    return ['%s %s' % (dt.strftime('%m-%d %H:%M'), t) for dt, t in out[:k]]


GENERIC = {'Advanced', 'American', 'Applied', 'United', 'General', 'First', 'International', 'Global', 'National', 'The',
           'Taiwan', 'Texas', 'Southern', 'Western', 'Eastern', 'Northern', 'Bank', 'Royal', 'Marvell', 'Palo'}


def gnews_en(tk, name):
    w = clean_name(name).split()
    key = ' '.join(w[:2]) if w and w[0] in GENERIC else (w[0] if w else tk)
    url = ('https://news.google.com/rss/search?q=%s&hl=en-US&gl=US&ceid=US:en'
           % urllib.parse.quote('"%s" OR %s when:14d' % (key, tk)))
    return rss_titles(url, lambda t: bool(re.search(r'\b%s\b' % re.escape(tk), t)) or key.lower() in t.lower())


def us_bundle(tk):
    tk = tk.strip().upper()
    paths = {'info': '/quote/%s/info?assetclass=stocks', 'summ': '/quote/%s/summary?assetclass=stocks',
             'finq': '/company/%s/financials?frequency=2', 'finy': '/company/%s/financials?frequency=1',
             'sur': '/company/%s/earnings-surprise', 'fore': '/analyst/%s/earnings-forecast', 'tgt': '/analyst/%s/targetprice',
             'ins': '/company/%s/institutional-holdings?limit=5&type=TOTAL', 'sh': '/quote/%s/short-interest?assetClass=stocks',
             'it': '/company/%s/insider-trades?limit=6&type=ALL', 'sec': '/company/%s/sec-filings?limit=40&sortColumn=filed&sortOrder=desc'}
    f = {k: EX.submit(nq, v % tk) for k, v in paths.items()}
    fy = EX.submit(ychart, tk.replace('.', '-'), '2y')     # 야후는 클래스 주식을 BRK-B처럼 하이픈으로 받는다(지수 심볼은 그대로)
    ff = EX.submit(jget, '%s/report-data/%s.json' % (RAW, tk), None, True)
    info = f['info'].result() or {}
    summ = f['summ'].result()
    if not info:      # ★ETF(SPY·QQQ·TLT·GLD·IBIT)는 assetclass=etf로만 열린다 — 주식으로 물으면 빈 응답(실측 2026-10-17)
        fi2 = EX.submit(nq, '/quote/%s/info?assetclass=etf' % tk)
        fs2 = EX.submit(nq, '/quote/%s/summary?assetclass=etf' % tk)
        info, summ = (fi2.result() or {}), fs2.result()
    fn = EX.submit(gnews_en, tk, info.get('companyName') or tk)
    out = ['', '==== %s %s ====' % (tk, clean_name(info.get('companyName')))]
    out.append('#시세 ' + (J(us_quote(info, summ)) if info else '조회 실패'))
    y = fy.result()
    if y:
        ev = y[1]
        spl = sorted([datetime.fromtimestamp(int(v['date']), timezone.utc).strftime('%Y-%m-%d'), v.get('splitRatio')]
                     for v in (ev.get('splits') or {}).values())
        div = sorted([datetime.fromtimestamp(int(v['date']), timezone.utc).strftime('%Y-%m-%d'), v.get('amount')]
                     for v in (ev.get('dividends') or {}).values())[-4:]
        out.append('#가격 야후 일봉 2년으로 계산 · 오늘 등락은 #시세만 ' + J(price_block({'data': y[0]}, nd=2)))
        out.append('#차트 장중·월봉·연봉(일봉·주봉은 #가격) ' + J(chart_more(tk.replace('.', '-'))))
        out.append('#분할·배당 ' + J({'분할': spl or '없음', '최근배당': div or '없음'}))
    fo = ff.result()
    if fo:
        out.append('#수급파일 kfilter report-data(미국 — 국내와 구조가 다르다) ' + J(fo))
    out.append('#재무 분기 · 단위 천 달러 ' + J(fin_tables(f['finq'].result())))
    out.append('#연간손익 · 단위 천 달러 ' + J(fin_tables(f['finy'].result(), only=('손익',))))
    out.append('#실적·컨센·목표가 ' + J(us_earn(f['sur'].result(), f['fore'].result(), f['tgt'].result())))
    out.append('#기관·공매도·내부자 ' + J(us_flow(f['ins'].result(), f['sh'].result(), f['it'].result())))
    sec = [r for r in ((f['sec'].result() or {}).get('rows') or []) if (r.get('formType') or '') not in SEC_SKIP][:15]
    out.append('#SEC 최근 공시 %d건 · 제출일|양식|기간 (내부자 소유 보고 Form 3·4·5·144는 뺐다)' % len(sec))
    out.extend('%s|%s|%s' % (r.get('filed'), r.get('formType'), r.get('period')) for r in sec)
    news = fn.result()
    out.append('#뉴스 최근 14일 · 영문 제목 · %d건' % len(news))
    out.extend(news)
    return out


def safe_us(tk):
    try:
        return us_bundle(tk)
    except Exception as e:
        ERR.append('%s 처리 실패 — %s: %s' % (tk, type(e).__name__, str(e)[:80]))
        return ['', '==== %s ====' % tk, '#처리 실패 — #오류 참조']


# ───────────────────────────── 목차·속독층 (책 읽기: 목차로 1차 이해 → 속독으로 2차 이해 → 원문은 발췌 정독)
def _md(d):
    d = str(d or '')[:10].replace('.', '-')
    if len(d) == 8 and d.isdigit():
        d = '%s-%s-%s' % (d[:4], d[4:6], d[6:])
    try:
        return '%d월 %d일' % (int(d[5:7]), int(d[8:10]))
    except ValueError:
        return d


def _sd(d):
    d = str(d or '')[:10]
    try:
        return '%d/%d' % (int(d[5:7]), int(d[8:10]))
    except ValueError:
        return d


def _c(n):
    return '{:,}'.format(int(round(n))) if isinstance(n, (int, float)) else str(n)


def _pct(v, nd=1, sign=True):
    return ('%+.*f%%' if sign else '%.*f%%') % (nd, v) if isinstance(v, (int, float)) else '확인 불가'


def _chg(cur, prev):
    """두 값의 변화를 말로 — 흑자·적자 전환은 %로 쓰지 않는다"""
    if cur is None or prev is None:
        return '비교 불가'
    if prev <= 0 < cur:
        return '흑자전환'
    if cur <= 0 < prev:
        return '적자전환'
    if cur < 0 and prev < 0:
        return '적자 지속(폭 %s)' % ('축소' if cur > prev else '확대')
    return _pct((cur / prev - 1) * 100, 0) if prev else '비교 불가'


def _streak(rows, col):
    """최근 같은 부호가 이어진 일수와 그 첫날 — 방향이 꺾인 날"""
    if not rows:
        return None
    v0 = rows[0][col]
    if not v0:
        return None
    n = 0
    for r in rows:
        if r[col] and (r[col] > 0) == (v0 > 0):
            n += 1
        else:
            break
    return ('순매수' if v0 > 0 else '순매도'), n, rows[n - 1][0]


DOC_CAT = [('지분', r'대량보유|최대주주|특수관계|소유상황|소유주식|주요주주|임원'),
           ('자금조달', r'전환사채|신주인수권|교환사채|유상증자|무상증자|감자|자기주식|주식소각'),
           ('실적', r'잠정|손익구조|파생상품|손실발생'), ('계약', r'공급계약|판매ㆍ공급|수주'),
           ('소송·제재', r'소송|불성실|횡령|배임|제재'), ('시장조치', r'투자경고|투자주의|투자위험|거래정지|관리종목|단기과열|공매도')]


def _cat(title):
    return next((c for c, rx in DOC_CAT if re.search(rx, title)), '기타')


def digest_kr(x, mk):
    q, f, name = x.get('q') or {}, x.get('file'), x.get('name')
    L = []
    price = q.get('tradePrice')
    st = q.get('marketStatus')
    L.append('기준: %s %s · 현재가 %s원(%s)' % (_md(q.get('tradeDate')), STATUS.get(st, '장 상태 확인 불가').split(' — ')[0],
                                         _c(price), _pct(signed_rate(q.get('changeRate'), q.get('change')), 2)))
    # 시장 대비 — 20일 기준 판정은 모든 종목에 같은 기준
    m = (mk or {}).get(q.get('market') or '') or {}
    s5 = s20 = None
    if f:
        rows = ((f.get('supply_detail') or {}).get('recent_daily') or {}).get('rows') or []
        closes = [r[1] for r in rows]
        if closes and price:
            closes[0] = price
            s5 = (closes[0] / closes[5] - 1) * 100 if len(closes) > 5 else None
            s20 = (closes[0] / closes[20] - 1) * 100 if len(closes) > 20 else None
    elif x.get('pb'):
        s5, s20 = x['pb'].get('수익률5일%'), x['pb'].get('수익률20일%')
    i20 = m.get('20일%')
    if isinstance(s20, (int, float)) and isinstance(i20, (int, float)):
        gap = s20 - i20
        if i20 <= -2 and s20 >= 2:
            v = '시장이 빠질 때 올랐다 — 자기 재료가 있다'
        elif i20 >= 2 and s20 <= -2:
            v = '시장이 오를 때 혼자 빠졌다 — 이 종목만의 사유가 있다'
        elif abs(gap) < 3:
            v = '시장과 같이 움직였다'
        else:
            v = '시장보다 %s' % ('강했다' if gap > 0 else '약했다')
        line = '시장 대비: %s 20일 %s · 이 종목 20일 %s → %s' % (q.get('market'), _pct(i20), _pct(s20), v)
        ir = (f or {}).get('idxRel') or {}
        if ir.get('m6Excess') is not None:
            line += ' · 지수 대비 초과 1개월 %s%%p · 6개월 %s%%p' % (('%+.1f' % ir['m1Excess']), ('%+.1f' % ir['m6Excess']))
        L.append(line)
    else:
        L.append('시장 대비: 확인 불가')
    # 가격 위치
    parts = []
    if f and f.get('price_daily'):
        vs = ((f['price_daily'].get('ma') or {}).get('vs')) or {}
        for k, lab in (('ma20', '20일선'), ('ma60', '60일선'), ('ma120', '120일선')):
            if vs.get(k) is not None:
                parts.append('%s보다 %s' % (lab, ('%.0f%% 위' % vs[k]) if vs[k] >= 0 else ('%.0f%% 아래' % -vs[k])))
        ir = f.get('idxRel') or {}
        if ir.get('peakClose'):
            parts.append('고점(%s 종가 %s원) 대비 %s' % (_md(ir.get('peakDate')), _c(ir['peakClose']), _pct(ir.get('ddFromPeak'), 0)))
    elif x.get('pb'):
        pb = x['pb']
        for k, lab in (('이평20_이격%', '20일선'), ('이평60_이격%', '60일선'), ('이평120_이격%', '120일선')):
            if pb.get(k):
                g = pb[k][1]
                parts.append('%s보다 %s' % (lab, ('%.0f%% 위' % g) if g >= 0 else ('%.0f%% 아래' % -g)))
        if pb.get('고점대비%') is not None:
            parts.append('1년 종가 고점 대비 %s' % _pct(pb['고점대비%'], 0))
    hi, lo = q.get('high52wPrice'), q.get('low52wPrice')
    if price and hi and lo and hi > lo:
        parts.append('52주 최고·최저 사이 %d%% 지점' % round((price - lo) / (hi - lo) * 100))
    L.append('가격 위치: ' + (' · '.join(parts) if parts else '확인 불가'))
    L.append('주봉: ' + wk_line(x.get('wk')))                    # 철칙(2026-12-10): 차트는 장중·일·주·월·연봉을 다 본다
    L.extend(chart_lines(x.get('cm')))
    # 거래량
    vsx = (f or {}).get('volume_stats') or {}
    if vsx.get('ratio_20_60') is not None:
        L.append('거래량: 최근 20일 평균이 60일 평균의 %.2f배 · 오늘은 60일 평균의 %.1f배%s' % (
            vsx['ratio_20_60'], vsx.get('today_vs_60') or 0, ' (장중이라 오늘 값은 덜 찼다)' if STATUS.get(st, '').startswith('장중') else ''))
    elif x.get('pb') and x['pb'].get('거래량배수_20대60·당일대60'):
        a, b = x['pb']['거래량배수_20대60·당일대60']
        L.append('거래량: 최근 20일 평균이 60일 평균의 %.2f배 · 오늘은 60일 평균의 %.1f배' % (a, b))
    # 수급
    listed = q.get('listedShareCount')
    if f and f.get('supply_detail'):
        sd, sdv = f['supply_detail'], f.get('supply_derived') or {}
        pat = sdv.get('pattern') or {}
        seg = ['%s %s' % (k, pat[k]) for k in ('외국인', '기관계', '연기금', '개인') if pat.get(k)]
        c20 = sd.get('cum_20d') or {}
        rd = sd.get('recent_daily') or {}
        cols, rows = rd.get('cols') or [], rd.get('rows') or []
        extra = []
        for who in ('외국인', '기관계'):
            if who in c20:
                extra.append('%s 20일 %s %s주' % (who, '순매수' if c20[who] >= 0 else '순매도', _c(abs(c20[who]))))
            if who in cols:
                ci = cols.index(who)
                sk = _streak(rows, ci)
                if sk and sk[1] == 1:
                    if len(rows) > 1 and rows[1][ci]:
                        extra.append('%s %s %s로 돌아섰다' % (who, _md(sk[2]), sk[0]))
                elif sk:
                    extra.append('%s 최근 %d거래일 연속 %s(%s부터)' % (who, sk[1], sk[0], _md(sk[2])))
        fa = sdv.get('foreign_avg_price')
        if fa and price:
            g = (price / fa - 1) * 100
            extra.append('외국인 평균 매수단가 %s원 — 현재가가 %s' % (_c(fa), ('%.0f%% 위' % g) if g >= 0 else ('%.0f%% 아래' % -g)))
        _who = '·'.join(k for k in c20) or '주체 없음'                                    # 자료에 있는 주체만(지금 외국인·기관계)
        L.append('수급(%s, 수급파일 %s 기준): %s · %s' % (_who, _sd(f.get('updated')), ' · '.join(seg) or '판정 없음', ' · '.join(extra)))
        if 'foreignRatio' in cols and '외국인' in cols and len(rows) > 20 and listed:
            fr = cols.index('foreignRatio')
            dshare = (rows[0][fr] - rows[20][fr]) / 100 * listed
            onm = sum(r[cols.index('외국인')] for r in rows[:20])
            if abs(dshare - onm) > max(0.15 * max(abs(dshare), abs(onm)), 0.001 * listed):
                L.append('지분율·순매수 어긋남: 외국인 지분율이 20거래일간 %+.2f%%p(약 %s주) 변했는데 장내 순매수 합은 %s주 — 차이 약 %s주는 시간외·블록딜 등 장외 이동 가능, 사유 확인 불가' % (
                    rows[0][fr] - rows[20][fr], _c(dshare), _c(onm), _c(dshare - onm)))
    elif x.get('sb'):
        sb = x['sb']
        fv, iv = sb.get('외국인순매수주_5·20·60일') or [], sb.get('기관순매수주_5·20·60일') or []
        seg = []
        if len(fv) > 1:
            seg.append('외국인 20일 %s %s주' % ('순매수' if fv[1] >= 0 else '순매도', _c(abs(fv[1]))))
        if len(iv) > 1:
            seg.append('기관 20일 %s %s주' % ('순매수' if iv[1] >= 0 else '순매도', _c(abs(iv[1]))))
        L.append('수급(장내 외국인·기관만, 개인·연기금 없음): ' + (' · '.join(seg) or '확인 불가'))
        fr = sb.get('외국인지분율%_오늘·20일전·60일전') or []
        if len(fr) > 1 and None not in fr[:2] and listed and len(fv) > 1:
            dshare = (fr[0] - fr[1]) / 100 * listed
            if abs(dshare - fv[1]) > max(0.15 * max(abs(dshare), abs(fv[1])), 0.001 * listed):
                L.append('지분율·순매수 어긋남: 외국인 지분율 20거래일 %+.2f%%p(약 %s주) vs 장내 순매수 %s주 — 차이 약 %s주는 시간외·블록딜 등 장외 이동 가능, 사유 확인 불가' % (
                    fr[0] - fr[1], _c(dshare), _c(fv[1]), _c(dshare - fv[1])))
    else:
        L.append('수급: 확인 불가')
    # 실적 — 다음 확정 분기(연결)
    Q = ((x.get('fin') or {}).get('data') or {}).get('QUARTER') or []
    if Q:
        q0 = Q[0]
        q1 = Q[1] if len(Q) > 1 else {}
        yoy = next((r for r in Q[1:] if (r.get('date') or '')[:7] == '%d%s' % (int(q0['date'][:4]) - 1, q0['date'][4:7])), None)
        def one(k, lab):
            v = q0.get(k)
            t = '%s %s억' % (lab, _c((v or 0) / 1e8)) if v is not None else '%s 확인 불가' % lab
            t += '(전분기 %s' % _chg(v, q1.get(k))
            t += ', 전년 동기 %s)' % _chg(v, yoy.get(k)) if yoy else ')'
            return t
        fin_co = bool(re.search(r'은행|보험|증권|금융|카드|캐피탈', q.get('wicsSectorName') or ''))
        L.append('실적(확정, %s년 %d월 분기): %s · %s · %s' % (q0['date'][:4], int(q0['date'][5:7]), one('sales', '영업수익' if fin_co else '매출'),
                                                    one('operatingProfit', '영업이익'), one('netIncome', '순이익')))
        flags = []
        op, ni, sa = q0.get('operatingProfit'), q0.get('netIncome'), q0.get('sales')
        if op is not None and ni is not None and op > 0 > ni:
            flags.append('영업이익은 흑자인데 순손실 — 영업외 손익이 갈랐다')
        if q1 and sa and q1.get('sales') and op and q1.get('operatingProfit') and op > 0 and q1['operatingProfit'] > 0:
            if sa > q1['sales'] * 1.05 and op < q1['operatingProfit'] * 0.95:
                flags.append('매출은 늘었는데 영업이익이 줄었다')
        if q1 and op and ni and q1.get('operatingProfit') and q1.get('netIncome') and min(op, ni, q1['operatingProfit'], q1['netIncome']) > 0:
            if op > q1['operatingProfit'] * 1.05 and ni < q1['netIncome'] * 0.95:
                flags.append('영업이익은 늘었는데 순이익이 줄었다')
        if flags:
            L.append('손익 어긋남: ' + ' · '.join(flags))
    else:
        L.append('실적: 확인 불가')
    pre = next((it for it in x.get('items') or [] if '잠정' in it['title']), None)
    if pre:
        L.append('잠정실적 공시: %s%s' % (_md(pre['date']), ' — 확정 재무보다 새로우니 공시 본문으로 본다' if Q and pre['date'][:7] > (Q[0]['date'][:4] + '-' + '%02d' % min(12, int(Q[0]['date'][5:7]) + 1)) else ''))
    # 밸류
    eps = [r.get('eps') for r in Q[:4]]
    vparts = []
    if len(eps) == 4 and None not in eps and price:
        ttm = sum(eps)
        vparts.append(('최근 4분기 PER %.1f배' % (price / ttm)) if ttm > 0 else ('최근 4분기 EPS 합 %s원(적자)이라 PER 없음' % _c(ttm)))
        a2 = (eps[0] + eps[1]) * 2
        vparts.append(('최근 2분기 연환산 PER %.1f배' % (price / a2)) if a2 > 0 else '최근 2분기 연환산도 적자')
        if ttm <= 0 < eps[0]:
            vparts.append('최근 분기는 흑자, 4분기 합은 적자')
    sp = q.get('sectorPer')
    if isinstance(sp, (int, float)):
        vparts.append(('업종 PER %.1f배' % sp) if 0 < sp <= 200 else ('업종 PER %.1f배 — 비교 무효' % sp))
    vd = (f or {}).get('valuation_derived') or {}
    if vd.get('verdict'):
        vparts.append('PBR 판정: %s%s' % (vd['verdict'], ' (ROE 상한 적용 %s%%)' % vd.get('roe_used_pct') if vd.get('roe_capped') else ''))
    L.append('밸류: ' + (' · '.join(vparts) if vparts else '확인 불가'))
    # 목표를 부른 뒤에만 볼 줄 둘
    con = (f or {}).get('consensus') or {}
    try:
        tgt = float(str(con.get('priceTargetMean')).replace(',', ''))
    except ValueError:
        tgt = None
    if tgt and price:
        L.append('컨센(목표를 부른 뒤에만 본다): 목표가 평균 %s원 — 현재가 대비 %s · 투자의견 %s (%s)' % (
            _c(tgt), _pct((tgt / price - 1) * 100), con.get('recommMean'), _md(con.get('createDate'))))
    tc = (f or {}).get('target_context') or {}
    if tc.get('n'):
        L.append('과거 상승폭(목표를 부른 뒤에만 본다): %s거래일 창 %s개 표본 — 중앙 %s · 상위 25%% %s · 상위 10%% %s · 최대 %s' % (
            tc.get('holdDays'), tc.get('n'), _pct(tc.get('median')), _pct(tc.get('p75')), _pct(tc.get('p90')), _pct(tc.get('max'))))
    # 직전 판단
    pt = (f or {}).get('prev_track') or {}
    if pt.get('prevDate'):
        path = pt.get('path') or {}
        cur, mx = path.get('curReached', pt.get('reachedPct')), path.get('maxReached')
        if path.get('hitTarget'):
            w = '목표를 %s거래일 만에 찍었고 지금은 목표폭의 %.0f%% 지점 — 방향은 맞았다' % (path.get('daysToTarget'), cur or 0)
        elif isinstance(cur, (int, float)) and cur >= 100:
            w = '목표를 넘어섰다'
        elif isinstance(cur, (int, float)) and cur < 0:
            w = '반대로 갔다' + ('' if cur < -100 else '(목표폭의 %.0f%%)' % cur)
        elif isinstance(cur, (int, float)):
            w = '목표폭의 %.0f%% 지점%s' % (cur, '(장중 최대 %.0f%%)' % mx if isinstance(mx, (int, float)) else '')
        else:
            w = '진척 확인 불가'
        try:
            left = (datetime.strptime(pt['horizon'][:10], '%Y-%m-%d').date() - NOW.date()).days
            lt = ('판정일 %s(%d일 남음)' % (_md(pt['horizon']), left)) if left >= 0 else ('판정일 %s 지남' % _md(pt['horizon']))
        except (KeyError, ValueError, TypeError):
            lt = '판정일 확인 불가'
        L.append('직전 판단: %s %s · 목표 %s원(당시 %s원) · %s · %s · 판정 %s · 그때 근거 "%s"' % (
            _md(pt['prevDate']), pt.get('prevGrade'), _c(pt.get('prevTarget')), _c(pt.get('prevPrice')), lt, w,
            path.get('verdict') or '-', pt.get('prevThesis')))
    else:
        L.append('직전 판단: 없음')
    # 변화 신호 — 최근 30일 공시
    cut = (NOW - timedelta(days=30)).strftime('%Y-%m-%d')
    got = {}
    for it in x.get('items') or []:
        if it['date'] >= cut:
            c = _cat(it['title'])
            if c != '기타':
                got.setdefault(c, []).append(_sd(it['date']))
    sig = ['%s %d건(%s)' % (c, len(v), ', '.join(sorted(set(v), key=lambda d: v.index(d))[:3])) for c, v in got.items()]
    warn = (q.get('stockState') or {}).get('marketWarning')
    if warn and warn != 'NONE':
        sig.append('시장경보 표시(%s)' % warn)
    far = ['%s %s' % (_sd(it['date']), '손익구조 변경' if '손익구조' in it['title'] else '파생상품 손실')
           for it in x.get('items') or [] if re.search(r'손익구조|파생상품거래손실', it['title'].replace(' ', ''))]
    L.append('변화 신호(최근 30일 공시): ' + (' · '.join(sig) if sig else '주요 공시 없음') +
             (' · 180일 안 손익구조 변경·파생손실 공시: ' + ', '.join(far[:4]) if far else ''))
    spl = (f or {}).get('splits')
    if spl:
        L.append('권리락: 있음 — 파일 안 주가는 보정됐고 공시·뉴스 속 과거 주가는 보정 전이다 · ' + J(spl)[:160])
    gaps = []
    if not f:
        gaps.append('수급파일 없음(주체별 수급·컨센·직전 판단 없음)')
    if not str(x.get('src', '')).startswith('DART'):
        gaps.append('DART 목록 실패(거래소 공시만)')
    if not x.get('rep') and not x.get('brief'):
        gaps.append('정기보고서 없음')
    if ERR:
        gaps.append('조회 실패 %d건(#오류)' % len(ERR))
    L.append('빈칸: ' + (' · '.join(gaps) if gaps else '없음'))
    return L


def valuation_facts(x):
    """밸류는 사실만 — 목표가는 계산해 주지 않는다. 배수로 잴 종목인지는 리포트가 정한다"""
    q, f = x.get('q') or {}, x.get('file')
    price = q.get('tradePrice')
    Q = ((x.get('fin') or {}).get('data') or {}).get('QUARTER') or []
    eps = [r.get('eps') for r in Q[:4]]
    out = []
    if price and len(eps) >= 2 and None not in eps[:2]:
        a2 = (eps[0] + eps[1]) * 2
        out.append('최근 2분기 연환산 EPS %s원%s' % (_c(a2), ' · PER %.1f배' % (price / a2) if a2 > 0 else ' (적자)'))
    vd = (f or {}).get('valuation_derived') or {}
    if vd.get('pbr'):
        out.append('PBR %.2f배' % vd['pbr'])
    sp = q.get('sectorPer')
    if isinstance(sp, (int, float)) and 0 < sp <= 200:
        out.append('업종 PER %.1f배' % sp)
    return '밸류: ' + (' · '.join(out) if out else '확인 불가')


def digest_brief(x, mk):
    """총평판 속독 9줄 — 거래량·컨센·과거 상승폭·권리락은 빼고, 어긋남은 해당 줄에 합치고, 목표 재료를 더한다"""
    keep, gaps = [], None
    for ln in digest_kr(x, mk):
        if ln.startswith(('거래량:', '컨센(', '과거 상승폭(', '권리락:')):
            continue
        if ln.startswith('빈칸:'):
            gaps = ln[len('빈칸: '):]
            continue
        if ln.startswith(('지분율·순매수 어긋남:', '손익 어긋남:', '잠정실적 공시:')):
            tag = '수급' if ln.startswith('지분율') else '실적'
            idx = [i for i, k in enumerate(keep) if k.startswith(tag)]
            if idx:
                keep[idx[-1]] += ' · ' + ln
                continue
        keep.append(ln)
    if gaps and gaps != '없음' and keep:
        keep[0] += ' (빈칸: %s)' % gaps
    return keep


# ───────────────────────────── 판단 카드 (총평판) — 줄마다 판정 한 마디 + 숫자 하나
def _num(t):
    m = re.search(r'(-?[\d,]{4,})', t or '')
    return int(m.group(1).replace(',', '')) if m else None


def _row(txt, label):
    for ln in txt.split('\n'):
        if ln.startswith(label) or re.match(r'^\d?\.?\s*' + re.escape(label), ln):
            return ln
    return ''


def event_line(it, txt):
    """주요 공시 한 줄 — 금액이 정해진 자리에 있는 것만. 금액이 없으면 빈 문자열(카드에서 빠진다)"""
    t = it['title']
    if re.search(r'단일판매|공급계약|수주', t):
        amt, pct = _num(_row(txt, '2. 계약내역')), None
        m = re.search(r'매출액대비\(%\)\s*\|\s*([\d.]+)', txt)
        term = re.search(r'시작일\s*\|\s*([\d-]+).*?종료일\s*\|\s*([\d-]+)', txt, re.S)
        if amt:
            return '공급계약 %s억%s%s' % (_c(amt / 1e8), ' · 매출 대비 %s%%' % m.group(1) if m else '',
                                     ' · %s~%s 공급' % (term.group(1)[:7], term.group(2)[:7]) if term else '')
    if re.search(r'잠정|손익구조', t):
        got = []
        for k, lab in (('영업이익', '영업이익'), ('매출액', '매출')):
            ln = _row(txt, k)
            v = re.findall(r'\|\s*(-?[\d,]{3,})\s*\|', ln)
            pc = re.findall(r'\|\s*(-?[\d.]+)\s*\|', ln)
            if v:
                got.append('%s %s억%s' % (lab, _c(int(v[0].replace(',', '')) / 100), ' (전분기 %s%%)' % pc[0] if pc else ''))
        if got:
            return '잠정실적 ' + ' · '.join(got)
    if re.search(r'자기주식', t):
        amt = _num(_row(txt, '1. 계약금액')) or _num(_row(txt, '2. 취득예정금액'))
        if amt:
            return '자기주식 %s억%s' % (_c(amt / 1e8), ' (소각 아님 — 주식 수 안 줄어듦)' if '소각' not in txt else ' (소각)')
    if re.search(r'차입', t):
        amt = _num(_row(txt, '1. 단기차입내역')) or _num(_row(txt, '차입금액'))
        if amt:
            return '차입 %s억' % _c(amt / 1e8)
    if re.search(r'소송|제재|횡령|배임', t):
        return re.sub(r'\[[^\]]*\]|\s', '', t)[:26]           # 금액이 없어도 판단을 바꾸는 종류
    return ''


EV_PICK = re.compile(r'단일판매|공급계약|수주|잠정|손익구조|자기주식|전환사채|유상증자|차입|소송|파생상품거래손실')


def events(items, days=45, k=4):
    cut = (NOW - timedelta(days=days)).strftime('%Y-%m-%d')
    picked = [it for it in items if it.get('rcp') and it['date'] >= cut and EV_PICK.search(it['title'])
              and not SKIP.search(it['title'])][:k]
    futs = [(it, EX.submit(doc_text, it, 1400)) for it in picked]
    out = []
    for it, fu in futs:
        try:
            out.append('%s %s' % (_sd(it['date']), event_line(it, wait(fu, '공시 %s' % it['title'][:16], '') or '')))
        except Exception:
            pass
    return [ln for ln in out if re.search(r'\d', ln.split(' ', 1)[1] if ' ' in ln else '')]   # 금액이 잡힌 공시만


def digest_card(x, mk, light=False):
    """자료 카드 — 원자료에서 계산한 수치와 사실만 싣는다. 판정·지시 문구는 싣지 않는다"""
    src = {re.split(r'[(:]', ln)[0].strip(): ln for ln in digest_kr(x, mk)}
    q = x.get('q') or {}
    is_etp = not (q.get('wicsSectorName') or q.get('companySummary'))
    out = []
    base = src.get('기준', '')
    gap = src.get('빈칸', '빈칸: 없음')[len('빈칸: '):]
    cap_ = q.get('marketCap')
    if cap_:
        base += ' · 시총 %s억' % _c(cap_ / 1e8)
        if q.get('listedShareCount'):
            base += ' · 상장주식 %s주' % _c(q['listedShareCount'])
    out.append(base + ('' if gap == '없음' or is_etp else ' · 빈칸 %s' % gap))
    biz = re.sub(r'\s+', ' ', (q.get('companySummary') or '')).strip()
    if biz:
        out.append('사업: %s' % biz)                     # 자르지 않는다 — 회사 파악의 재료다
    mkt = src.get('시장 대비', '')
    i20 = re.search(r'(\S+) 20일 (\S+) · 이 종목 20일 (\S+)', mkt)
    ex = re.search(r'지수 대비 초과 1개월 (\S+) · 6개월 (\S+)', mkt)
    out.append(('시장 대비: 20일 지수 %s · 종목 %s' % (i20.group(2), i20.group(3))
                + (' · 지수 대비 초과 1개월 %s · 6개월 %s' % (ex.group(1), ex.group(2)) if ex else '')) if i20 else '시장 대비: 확인 불가')
    out.append(src.get('가격 위치') or '가격 위치: 확인 불가')
    out.append(src.get('주봉') or '주봉: 확인 불가')            # 철칙(2026-12-10): 차트는 장중·일·주·월·연봉을 다 본다
    for k in ('장중', '월봉', '연봉'):
        out.append(src.get(k) or '%s: 확인 불가' % k)
    if src.get('거래량'):
        out.append(src['거래량'])
    sup = src.get('수급', '')
    body = sup.split('): ', 1)[1] if '): ' in sup else ''
    c20 = (((x.get('file') or {}).get('supply_detail') or {}).get('cum_20d') or {})
    nums = ['%s %s %s주' % (w, '순매수' if c20[w] >= 0 else '순매도', _c(abs(c20[w])))
            for w in ('외국인', '기관계', '연기금', '개인') if isinstance(c20.get(w), (int, float))]
    if not nums:                                       # 수급파일 없는 종목 — 장내 외국인·기관 20일 수치
        nums = [re.sub(r' 20일 ', ' ', p.strip()) for p in body.split(' · ')
                if re.match(r'(외국인|기관|기관계|연기금|개인) 20일 (순매수|순매도) ', p.strip())]
    out.append('수급(20일): ' + (' · '.join(nums) if nums else '확인 불가') + (' · 장외 이동 의심' if '어긋남' in sup else ''))
    flow = [p.strip() for p in body.split(' · ') if re.search(r'돌아섰다|연속|평균 매수단가', p)]
    if flow:
        out.append('수급 흐름: ' + ' · '.join(flow))
    if is_etp:
        return [ln for ln in out if ln != '수급(20일): 확인 불가']
    fin = src.get('실적', '')
    body = fin.split('): ', 1)[1] if '): ' in fin else ''
    qm = re.search(r'실적\(확정, (\S+년 \d+월) 분기\)', fin)
    if body:
        parts, tail = [], []
        for p in body.split(' · '):
            if p.startswith(('손익 어긋남', '잠정실적 공시')):
                tail.append(p)
            else:
                parts.append(re.sub(r'\(전분기 ([^,)]+)(?:, 전년 동기 [^)]+)?\)', r'(전분기 \1)', p))
        out.append('실적(%s): %s%s' % (qm.group(1) if qm else '확정', ' · '.join(parts),
                                     ' · ' + ' · '.join(tail) if tail else ''))
    else:
        out.append('실적: 확인 불가')
    Q = [r for r in (((x.get('fin') or {}).get('data') or {}).get('QUARTER') or [])
         if str(r.get('isConsensus') or '').upper() not in ('Y', 'TRUE')][:4]
    if Q:
        fin_co = bool(re.search(r'은행|보험|증권|금융|카드|캐피탈', q.get('wicsSectorName') or ''))
        cell = lambda v: _c(v / 1e8) if isinstance(v, (int, float)) else '—'
        out.append('분기 실적 추이(억원, %s·영업이익·순이익): %s' % ('영업수익' if fin_co else '매출', ' | '.join(
            '%s.%s %s·%s·%s' % ((r.get('date') or '')[:4], (r.get('date') or '')[5:7], cell(r.get('sales')),
                                cell(r.get('operatingProfit')), cell(r.get('netIncome'))) for r in Q)))
    out.append(valuation_facts(x))
    cs = src.get('컨센', '')
    if '): ' in cs:
        out.append('컨센: ' + cs.split('): ', 1)[1])
    prev = src.get('직전 판단', '직전 판단: 없음')
    pm = re.search(r'직전 판단: (.+?) (\S+) · 목표 ([\d,]+)원.*?· ([^·]+) · 판정 (\S+)', prev)
    if pm:
        hit = re.sub(r'\(장중[^)]*\)', '', pm.group(4)).strip()
        hit = '방향 맞음' if '방향은 맞았다' in hit or '넘어섰다' in hit else ('반대로 갔다' if '반대로' in hit else hit)
        left = re.search(r'(\d+)일 남음', prev)
        out.append('직전 판단: %s %s 목표 %s원 · %s%s' % (pm.group(1), pm.group(2), pm.group(3), hit,
                                                    ' · 판정일까지 %s일' % left.group(1) if left else ''))
    else:
        out.append(prev)
    if not light:                                      # 개요는 공시 본문을 받지 않는다 — 한 줄에 싣지 않는 자료다
        ev = events(x.get('items') or [])
        out.append('최근 공시(45일): ' + (' | '.join(ev) if ev else '주요 공시 없음'))
        seg = x.get('seg')
        if seg:                                        # 부문별 매출·수주 — 특징 자리에서 쓰인다
            out.append('사업부문·수주(%s 발췌): %s' % (seg[0], seg[1]))
        nw = x.get('news') or []
        if nw:                                         # 무슨 일이 있었는지 찾아볼 색인 — 제목만 싣는다
            out.append('최근 뉴스(14일): ' + ' | '.join(re.sub(r'^(\d\d-\d\d) \d\d:\d\d ', r'\1 ', n) for n in nw))
    warn = src.get('변화 신호', '')
    if '시장경보' in warn or '손익구조' in warn:
        out.append('경보: ' + ' · '.join(p for p in warn.split(' · ') if re.search(r'시장경보|손익구조|파생', p)))
    return out


def market_news(fu):
    """시장 뉴스 제목 한 줄 — 받지 못했으면 싣지 않는다"""
    nws = wait(fu, '시장 뉴스', []) if fu else []
    return ['#시장 뉴스(최근) ' + ' | '.join(re.sub(r'^(\d\d-\d\d) \d\d:\d\d ', r'\1 ', n) for n in nws)] if nws else []


def overview_line(x, card):
    """후보 개요 한 줄 — 상세를 열지 않고도 한 줄 판단을 쓸 수 있게, 자료 카드에서 값만 뽑는다"""
    q = x.get('q') or {}
    get = lambda p: next((ln for ln in card if ln.startswith(p)), '')
    put = lambda v: parts.append(v)
    parts = ['%s(%s)' % (x.get('name'), x.get('code'))]
    if q.get('wicsSectorName'):
        put(q['wicsSectorName'])
    b = get('기준:')
    m = re.search(r'현재가 ([\d,]+원\([^)]*\))', b)
    if m:
        put(m.group(1))
    m = re.search(r'시총 ([\d,]+억)', b)
    if m:
        put('시총 ' + m.group(1))
    fin = get('실적(')
    rev = re.search(r'매출 (-?[\d,]+)억', fin)
    op = re.search(r'영업이익 (-?[\d,]+)억', fin)
    ni = re.search(r'순이익 (-?[\d,]+)억', fin)
    if rev and op:
        r, o = float(rev.group(1).replace(',', '')), float(op.group(1).replace(',', ''))
        put('매출 %s억 · 영업이익 %s억%s%s' % (rev.group(1), op.group(1),
                                        ('(%.1f%%)' % (o / r * 100)) if r else '',
                                        (' · 순이익 %s억' % ni.group(1)) if ni else ''))
    tr = re.findall(r'\d{4}\.\d{2} (-?[\d,]+)·(-?[\d,]+)·(-?[\d,]+)', get('분기 실적 추이'))
    if len(tr) > 1:
        put('영업이익 추이 ' + '·'.join(t[1] for t in reversed(tr)) + '억')   # 지난 분기부터 최근 분기 순
    v = get('밸류:')
    m = re.search(r'(?<!업종 )PER ([\d.]+배)', v)
    ind = re.search(r'업종 PER ([\d.]+배)', v)
    if m:
        put('PER %s%s' % (m.group(1), '(업종 %s)' % ind.group(1) if ind else ''))
    elif '적자' in v:
        put('연환산 적자')
    m = re.search(r'20일 지수 (\S+) · 종목 (\S+)', get('시장 대비:'))
    if m:
        put('20일 종목 %s·지수 %s' % (m.group(2), m.group(1)))
    pos = get('가격 위치:')
    m = re.search(r'고점[^·]*?대비 (-?[\d.]+%)', pos)
    if m:
        put('고점 대비 ' + m.group(1))
    m = re.search(r'52주 최고·최저 사이 (\d+)% 지점', pos)
    if m:
        put('52주 위치 ' + m.group(1) + '%')
    m = re.search(r'최근 20일 평균이 60일 평균의 ([\d.]+)배', get('거래량:'))
    if m:
        put('거래량 ' + m.group(1) + '배')
    sup = get('수급(20일):')[len('수급(20일): '):]
    if sup and sup != '확인 불가':
        put(sup)
    m = re.search(r'현재가 대비 ([-+][\d.]+%)', get('컨센:'))
    if m:
        put('컨센 목표가 ' + m.group(1))
    if get('경보:'):
        put(get('경보:'))
    return ' · '.join(parts)


def toc_kr(x):
    docs = x.get('docs') or []
    cnt = {}
    for it in docs:
        c = _cat(it['title'])
        cnt[c] = cnt.get(c, 0) + 1
    return ('#목차 ①속독 %d줄 ②시장·해외 ③시세 ④수급파일 %s ⑤공시목록 %d건 ⑥공시본문 %d건(%s) ⑦정기보고서 %s ⑧뉴스 %d건 ⑨오류 %d건'
            % (x.get('digest_n', 0), ('%s자(키 지도 포함)' % _c(x.get('file_chars', 0))) if x.get('file') else '없음 — 가격·수급·재무확정으로 대신',
               len(x.get('items') or []), len(docs), ' · '.join('%s %d' % kv for kv in cnt.items()) or '없음',
               ('%s 절 %d개' % (x['rep']['title'], len(x.get('secs') or []))) if x.get('rep') else '없음',
               len(x.get('news') or []), len(ERR)))


def safe_bundle(code, deep, brief=False, news=True):
    try:
        return kr_bundle(code, deep, brief, news)
    except Exception as e:      # 한 종목이 깨져도 나머지는 낸다
        ERR.append('%s 처리 실패 — %s: %s' % (code, type(e).__name__, str(e)[:80]))
        return ['', '==== %s ====' % code, '#처리 실패 — #오류 참조'], {}


def main(argv):
    if len(argv) < 2 or argv[0] not in ('kr', 'us'):
        print(__doc__)
        return 1
    ver = None
    if '--ver' in argv:
        i = argv.index('--ver')
        ver = argv[i + 1] if i + 1 < len(argv) else ''
        argv = argv[:i] + argv[i + 2:]
    stop = version_gate(ver)
    if stop:
        print(stop)
        return 0
    overview = '--overview' in argv
    brief = '--brief' in argv or overview
    mode, codes = argv[0], [a for a in argv[1:] if a not in ('--brief', '--overview')]
    deep = len(codes) == 1
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=5) as top:
        if mode == 'kr':
            fm = top.submit(market_all)
            fus = EX.submit(us_market_all) if brief else None          # 국장 카드에도 미국 금리·달러
            fnews = EX.submit(gnews, '코스피', 8) if brief else None     # 시장에서 무슨 일이 있었는지 찾아볼 색인
            parts, ctxs = zip(*top.map(lambda c: safe_bundle(c, deep or brief, brief, not overview), codes))
        else:
            fm = top.submit(us_market_all)
            fus, fnews = None, EX.submit(gnews, '뉴욕증시', 8)
            fsent = EX.submit(us_sentiment)
            parts, ctxs = list(top.map(safe_us, codes)), []
        mk, gl = fm.result()
    head_note = '깊게' if deep else '얕게 %d종목' % len(codes)
    if brief and mode == 'kr' and ctxs and any(ctxs):
        out = ['#번들 kfilter 국장 %s · 수집 %s KST · %d종목'
               % ('후보 개요' if overview else '총평판', NOW.strftime('%Y-%m-%d %H:%M:%S'), len(codes)),
               '#후보 개요 — 종목마다 한 줄, 코드가 원자료에서 계산했다' if overview else '#자료 카드 — 코드가 원자료에서 계산했다',
               '#시장 ' + J(mk), '#해외·환율 ' + J(gl)]
        out[1:1] = macro_lines()                               # 거시 — 국장 총평판·후보 개요에도(2026-10-26: 이 경로엔 빠져 있었음)
        usr = wait(fus, '미국 금리·달러', None) if fus else None
        if usr and usr[0]:
            out.append('#미국 금리·달러 ' + J({k: usr[0][k] for k in ('미국10년물금리', '달러인덱스', 'VIX') if k in usr[0]}))
        out += market_news(fnews)
        if overview:
            out.append('')
        for x in ctxs:
            if not x:
                continue
            try:
                card = digest_card(x, mk, light=overview)
            except Exception as e:
                ERR.append('판단 카드 계산 실패 %s — %s' % (x.get('code'), str(e)[:80]))
                continue
            if overview:
                try:
                    out.append(overview_line(x, card))
                except Exception as e:
                    ERR.append('개요 계산 실패 %s — %s' % (x.get('code'), str(e)[:80]))
                continue
            if len(codes) > 1:
                out.append('')
                out.append('==== %s(%s) ====' % (x.get('name'), x.get('code')))
            out += card
        print('\n'.join(out))
        print('#오류 ' + (J(ERR) if ERR else '없음'))
        print('#수집시간 %.1f초' % (time.time() - t0))
        sys.stdout.flush()
        os._exit(0)
    head = ['#번들 kfilter %s · 수집 %s KST · %s'
            % ('국장' if mode == 'kr' else '미장', NOW.strftime('%Y-%m-%d %H:%M:%S'), head_note)]
    if mode == 'kr' and deep and ctxs and ctxs[0]:
        try:
            dg = digest_kr(ctxs[0], mk)
            ctxs[0]['digest_n'] = len(dg)
            head.append(toc_kr(ctxs[0]))
            head.append('#속독 — 코드가 원자료에서 계산했다. 판단의 출발점이고, 원문은 이 줄들을 뒤집을 신호를 확인할 때만 연다')
            head.extend(dg)
        except Exception as e:
            ERR.append('속독층 계산 실패 — %s: %s' % (type(e).__name__, str(e)[:100]))
            head.append('#속독 계산 실패 — 원문 블록으로 판단한다')
    if mode == 'kr':
        head += ['#시장 ' + J(mk), '#해외·환율 ' + J(gl)]
    else:
        head += ['#미국시장 ' + J(mk), '#미국 심리·신용 ' + J(fsent.result()), '#환율·유가 ' + J(gl)] + market_news(fnews)
    head[1:1] = macro_lines()                                  # 거시 — kr·us 공통, 맨 앞 머리줄 바로 다음
    MAXB = int(os.environ.get('BUNDLE_MAX_BYTES', '40000'))
    body = [ln for part in parts for ln in part]
    size = lambda ls: sum(len(ln.encode('utf-8')) + 1 for ln in ls)
    used, cut = size(head) + size(body) + 400, 0          # 400 = 오류·수집시간 줄 몫
    while used > MAXB and len(body) > 5:                   # 넘으면 뒤쪽 원문(뉴스·정기보고서·공시본문)부터 줄 단위로
        used -= len(body.pop().encode('utf-8')) + 1
        cut += 1
    print('\n'.join(head + body))
    if cut:
        print('#출력 상한(%d바이트)으로 뒤 %d줄 생략 — 생략분은 확인 불가' % (MAXB, cut))
    print('#오류 ' + (J(ERR) if ERR else '없음'))
    print('#수집시간 %.1f초' % (time.time() - t0))
    sys.stdout.flush()
    os._exit(0)          # 마감으로 버린 조회가 종료를 붙잡지 않게

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
