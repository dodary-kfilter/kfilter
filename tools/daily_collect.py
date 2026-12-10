# -*- coding: utf-8 -*-
"""매일 판단 입력 — 거시·시장·뉴스·TOP 20 종목 상태를 한 번에 모은다 (tools/daily_judge.md 절차의 1단계)

사용(저장소 루트): python3 tools/daily_collect.py > /tmp/today.txt      (판단 실행)
                  python3 tools/daily_collect.py --notes                (노트 쌓기 실행 — 노트 쓸 차례 6개만)
  - 번들(tools/bundle.py)을 국장·미장 한 번씩 돌려 머리 줄(#거시·#시장·#미국시장·#미국 심리·신용·#환율·유가·시장 뉴스)과
    지수·자산 자료 카드(시황 종합과 같은 대용 ETF 7개 — 가격 위치·거래량·수급·분배금·공매도)를 가져온다(2026-11-25)
  - 지정학·정책 뉴스 제목(최근 2일): 휴전·공습·관세·금리·수출 규제 등 — 판단을 바꿀 사건을 놓치지 않으려고
  - 후보 표 전체의 가격(야후 6개월 일봉 한 번): 지금·1일·5일·1개월 등락·평소 일주일 움직임·20일선 대비·거래량 배수(2026-11-29) —
    TOP 20은 매일 대상과 목표가를 새로 잡으므로(절차서 4~6단계) 판단은 이 '지금' 가격에서 숫자를 잡는다. /tmp/kf_px.json에 써 두면
    8단계 점검(top20/tools/build.py --check)이 picks.json의 ref가 오늘 가격인지 견준다. 어제 TOP 20의 숫자는 찍지 않는다 — 판단은 매일 처음부터
  - 깔때기 재료(2026-11-03): 재료가 오래됐으면 여기서 새로 받고(업종 추세·공시 사건은 매번, 미장 재무는 20시간 넘으면),
    거르기(tools/funnel_screen.py)를 돌려 업종 점수·후보 표·공시 사건·기업 노트 현황을 붙인다
  - 실적 추정치·목표가 변화(2026-12-09): cache/revisions.json(tools/revisions_fetch.py) — 시장 전체 전망 흐름, 지금 TOP 20·추천의 전망, 후보 표의 '애널' 칸
  - 지표 판(점수판, 2026-11-26): 주요 지수 8개(S&P 500·나스닥·필라델피아 반도체·코스피·코스닥·니케이·대만 가권·중국 상해, 2026-11-27)와
    공포·탐욕·VIX·미국 2년·10년·연준·한은 기준금리·원/달러·달러 인덱스·WTI를 코드가 모아
    /tmp/kf_dash.json에 쓴다 → top20/tools/build.py가 top20.json의 meta.dash로 넣고, 사이트가 시황 리포트 맨 위에 보여 준다.
    판단도 같은 값을 보도록 출력에도 찍는다. 저장소 밖(/tmp)에 쓰는 건 판단 커밋에 섞이지 않게(판단 반영 워크플로가 허용 파일만 옮긴다)
받지 못한 것은 '확인 불가'로 적고 멈추지 않는다.
"""
import csv, html, io, json, math, os, re, subprocess, sys, time, datetime as dt, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36'
KST = dt.timezone(dt.timedelta(hours=9))
HEAD_KR = ('#거시', '물가 ·', '경기 ·', '정책 ·', '지정학 ·', '일정(2주)', '거시 수집 오류', '#시장 ', '#해외·환율', '#미국 금리·달러', '#시장 뉴스')
HEAD_US = ('#미국시장', '#미국 심리·신용', '#환율·유가', '#시장 뉴스')
# 지수·자산 자료 카드(2026-11-25) — 사이트의 '시황 종합' 프롬프트와 같은 자료로 리포트를 쓰려고. 대용: KODEX 200=코스피, KODEX 코스닥150=코스닥,
#   SPY=S&P 500, IWM=러셀 2000, QQQ=나스닥, SOXX=필라델피아 반도체, TLT=미국 장기 국채(금·비트코인은 #미국시장 줄)
IDX_KR = ['069500', '229200']
IDX_US = ['SPY', 'IWM', 'QQQ', 'SOXX', 'TLT']
CARD_US = ('#시세', '#가격', '#분할·배당', '#기관·공매도·내부자')       # ETF라 재무·실적·SEC·영문 뉴스는 뺀다
# 뉴스는 고정 주제가 아니라 마감 시황·정책으로 받는다(2026-12-04 — 주제를 박아 두면 국면이 바뀔 때 시장을 움직인 뉴스를 놓친다)
NEWS_KO = ['코스피 마감', '코스닥 마감', '외국인 순매수 업종', '이번주 증시 일정', '정부 정책 증시']
NEWS_EN = ['stock market today', 'Wall Street close stocks', 'sector rotation stocks', 'week ahead Wall Street', 'policy stocks Washington']
DASH_TMP = '/tmp/kf_dash.json'
PX_TMP = '/tmp/kf_px.json'                 # 오늘 판단에 쓴 가격 — build.py --check가 ref와 견준다
RAW = 'https://raw.githubusercontent.com/dodary-kfilter/kfilter/main'
TREASURY = ('https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/%d/all'
            '?type=daily_treasury_yield_curve&field_tdr_date_value=%d&page&_format=csv')


def get(url, tries=2, headers=None):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=dict({'User-Agent': UA}, **(headers or {}))), timeout=20).read().decode('utf-8', 'replace')
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None


def bundle(args):
    try:
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'bundle.py')] + args + ['--ver', 'dev'],
                           capture_output=True, text=True, timeout=150, cwd=ROOT)
        return r.stdout
    except Exception as e:
        return '#오류 번들 실행 실패 — %s' % type(e).__name__


def heads(text, keys):
    out = []
    for l in (text or '').split('\n'):
        if l.startswith(keys):
            out.append(l[:1600])
    return out or ['확인 불가']


def cards(text, us):
    """번들의 자료 카드(==== 이름 ====)에서 지수·자산 판단에 쓸 줄만 — 국장 카드는 전부, 미장 카드는 시세·가격·분배금·공매도"""
    out, on = [], False
    for l in (text or '').split('\n'):
        if l.startswith('===='):
            on = True; out.append(l); continue
        if not on:
            continue
        if l.startswith(('#오류', '#수집시간')):
            on = False; continue
        if (l.startswith(CARD_US) if us else l.strip()):
            out.append(l[:1600])
    return out or ['확인 불가']


def news(q, en=False):
    url = 'https://news.google.com/rss/search?q=%s+when:2d&%s' % (urllib.parse.quote(q), 'hl=en-US&gl=US&ceid=US:en' if en else 'hl=ko&gl=KR&ceid=KR:ko')
    t = get(url) or ''
    out = []
    for it in re.findall(r'<item>(.*?)</item>', t, re.S)[:5]:
        ti = html.unescape(re.sub(r'<[^>]+>', '', (re.search(r'<title>(.*?)</title>', it, re.S) or [None, ''])[1])).strip()
        pd = (re.search(r'<pubDate>(.*?)</pubDate>', it) or [None, ''])[1]
        try:
            d = dt.datetime.strptime(pd[:25], '%a, %d %b %Y %H:%M:%S').replace(tzinfo=dt.timezone.utc).astimezone(KST).strftime('%m-%d %H:%M')
        except Exception:
            d = ''
        out.append('%s %s' % (d, ti[:120]))
    return out


# ── 주봉(2026-12-10 철칙: 차트를 볼 때 주봉도 꼭 본다) ─────────────────────────────
# 일봉(야후 1년)을 주(월~금)로 묶어 주봉을 만든다: 이번 주 등락·봉 모양·연속 주·10/20/40주선 이격·10주선 방향·배열·주봉 RSI(14)·52주 고점 대비
# 지수·자산 차트 표(장중·일·주·월·연)
WEEKLY_IDX = [('^KS11', '코스피'), ('^KQ11', '코스닥'), ('^GSPC', 'S&P 500'), ('^IXIC', '나스닥'), ('^SOX', '필라델피아 반도체'),
              ('^RUT', '러셀 2000'), ('^N225', '닛케이 225'), ('^TWII', '대만 가권'), ('KRW=X', '원/달러'), ('^TNX', '미국 10년 금리'),
              ('TLT', '미국 장기 국채(TLT)'), ('GC=F', '금'), ('BTC-USD', '비트코인')]


def weekly_feats(rows, today=None):
    """rows: 오래된 것부터 {'d': 'YYYY-MM-DD', 'o','h','l','c'} — 주봉 특징 dict. 주가 12개 안 되면 None"""
    W = []
    for r in rows:
        if not r.get('c'):
            continue
        k = dt.date.fromisoformat(r['d']).isocalendar()[:2]
        o, h, l, c = r.get('o') or r['c'], r.get('h') or r['c'], r.get('l') or r['c'], r['c']
        if not W or W[-1]['k'] != k:
            W.append({'k': k, 'o': o, 'h': h, 'l': l, 'c': c})
        else:
            w = W[-1]; w['h'] = max(w['h'], h); w['l'] = min(w['l'], l); w['c'] = c
    if len(W) < 12:
        return None
    C = [w['c'] for w in W]
    cur, last = C[-1], W[-1]
    today = today or dt.datetime.now(KST).date()
    ma = lambda n, end=None: (sum(C[-n:]) / n) if end is None else (sum(C[-n - end:-end]) / n)
    gap = lambda n: round((cur / ma(n) - 1) * 100, 1) if len(C) >= n else None
    st, i = 0, len(C) - 1
    sgn = 1 if C[-1] > C[-2] else (-1 if C[-1] < C[-2] else 0)
    while sgn and i > 0 and (C[i] - C[i - 1]) * sgn > 0:
        st += sgn; i -= 1
    d10 = None
    if len(C) >= 14:
        a, b = ma(10), ma(10, 4)
        d10 = '오름' if a > b * 1.005 else ('내림' if a < b * 0.995 else '평평')
    al = None
    if len(C) >= 40:
        m10, m20, m40 = ma(10), ma(20), ma(40)
        al = '정배열' if m10 > m20 > m40 else ('역배열' if m10 < m20 < m40 else '엇갈림')
    rsi = _rsi14(C)
    rng = last['h'] - last['l']
    shape = '양봉' if last['c'] >= last['o'] else '음봉'
    if rng > 0:
        if (last['h'] - max(last['o'], last['c'])) / rng >= 0.5:
            shape += '·긴 위꼬리'
        elif (min(last['o'], last['c']) - last['l']) / rng >= 0.5:
            shape += '·긴 아래꼬리'
    hi52 = max(w['h'] for w in W[-52:])
    return {'wk': round((cur / C[-2] - 1) * 100, 1), 'shape': shape, 'live': last['k'] == today.isocalendar()[:2],
            'streak': st, 'g10': gap(10), 'g20': gap(20), 'g40': gap(40), 'd10': d10, 'align': al, 'rsi': rsi,
            'hi52': round((cur / hi52 - 1) * 100, 1)}


def wk_text(w):
    """주봉 한 줄 — 판단 자료용"""
    if not w:
        return '주봉 확인 불가'
    f = lambda v: '-' if v is None else '%+.1f%%' % v
    st = ('%d주 연속 오름' % w['streak']) if w['streak'] > 1 else (('%d주 연속 내림' % -w['streak']) if w['streak'] < -1 else '연속 없음')
    return '이번 주 %s %s%s · %s · 10주선 %s(%s) · 20주선 %s · 40주선 %s · %s · RSI %s · 52주 고점 %s' % (
        f(w['wk']), w['shape'], '(진행 중)' if w['live'] else '', st, f(w['g10']), w['d10'] or '-', f(w['g20']), f(w['g40']),
        w['align'] or '-', '-' if w['rsi'] is None else '%.0f' % w['rsi'], f(w['hi52']))


def _rsi14(C):
    if len(C) < 15:
        return None
    ch = [C[j] - C[j - 1] for j in range(1, len(C))]
    g = sum(max(x, 0) for x in ch[:14]) / 14; L_ = sum(max(-x, 0) for x in ch[:14]) / 14
    for x in ch[14:]:
        g = (g * 13 + max(x, 0)) / 14; L_ = (L_ * 13 + max(-x, 0)) / 14
    return round(100 - 100 / (1 + g / L_)) if L_ > 0 else 100


def _gap(C, n):
    return round((C[-1] / (sum(C[-n:]) / n) - 1) * 100, 1) if len(C) >= n else None


def _shape(b):
    rng = b['h'] - b['l']
    sh = '양봉' if b['c'] >= b['o'] else '음봉'
    if rng > 0:
        if (b['h'] - max(b['o'], b['c'])) / rng >= 0.5:
            sh += '·긴 위꼬리'
        elif (min(b['o'], b['c']) - b['l']) / rng >= 0.5:
            sh += '·긴 아래꼬리'
    return sh


def _streak(C):
    st, i = 0, len(C) - 1
    sgn = 1 if C[-1] > C[-2] else (-1 if C[-1] < C[-2] else 0)
    while sgn and i > 0 and (C[i] - C[i - 1]) * sgn > 0:
        st += sgn; i -= 1
    return st


def daily_feats(rows):
    """일봉 — 5·20·60·120일선 이격, 배열(5>20>60>120), 20일선 방향(5거래일 전 대비), 일봉 RSI(14)"""
    C = [r['c'] for r in rows if r.get('c')]
    if len(C) < 25:
        return None
    ma = lambda n, end=0: sum(C[len(C) - n - end:len(C) - end]) / n
    al = None
    if len(C) >= 120:
        a = [ma(n) for n in (5, 20, 60, 120)]
        al = '정배열' if a[0] > a[1] > a[2] > a[3] else ('역배열' if a[0] < a[1] < a[2] < a[3] else '엇갈림')
    d20 = None
    if len(C) >= 25:
        x, y = ma(20), ma(20, 5)
        d20 = '오름' if x > y * 1.003 else ('내림' if x < y * 0.997 else '평평')
    return {'g5': _gap(C, 5), 'g20': _gap(C, 20), 'g60': _gap(C, 60), 'g120': _gap(C, 120), 'align': al, 'd20': d20, 'rsi': _rsi14(C)}


def monthly_feats(rows, today=None):
    """월봉(야후 월봉 전체) — 이번 달 등락·봉 모양·연속 달·12·24·60개월선 이격·12개월선 방향(3달 전 대비)·배열·월봉 RSI·5년 고점·역대 고점 대비"""
    M = [r for r in rows if r.get('c')]
    if len(M) < 13:
        return None
    C = [r['c'] for r in M]
    today = today or dt.datetime.now(KST).date()
    last = {'o': M[-1].get('o') or C[-1], 'h': M[-1].get('h') or C[-1], 'l': M[-1].get('l') or C[-1], 'c': C[-1]}
    ma = lambda n, end=0: sum(C[len(C) - n - end:len(C) - end]) / n
    d12 = None
    if len(C) >= 15:
        x, y = ma(12), ma(12, 3)
        d12 = '오름' if x > y * 1.005 else ('내림' if x < y * 0.995 else '평평')
    al = None
    if len(C) >= 60:
        a = [ma(n) for n in (12, 24, 60)]
        al = '정배열' if a[0] > a[1] > a[2] else ('역배열' if a[0] < a[1] < a[2] else '엇갈림')
    H = [r.get('h') or r['c'] for r in M]
    return {'mo': round((C[-1] / C[-2] - 1) * 100, 1), 'shape': _shape(last), 'live': M[-1]['d'][:7] == today.isoformat()[:7],
            'streak': _streak(C), 'g12': _gap(C, 12), 'g24': _gap(C, 24), 'g60': _gap(C, 60), 'd12': d12, 'align': al, 'rsi': _rsi14(C),
            'hi5y': round((C[-1] / max(H[-60:]) - 1) * 100, 1), 'ath': round((C[-1] / max(H) - 1) * 100, 1), 'since': M[0]['d'][:4]}


def yearly_feats(rows, today=None):
    """연봉(월봉을 해마다 묶음) — 올해 등락(진행 중)·지난 5년 해마다 등락·연속 해·5년·10년 수익률"""
    Y = []
    for r in rows:
        if not r.get('c'):
            continue
        y = r['d'][:4]
        if not Y or Y[-1]['y'] != y:
            Y.append({'y': y, 'c': r['c']})
        else:
            Y[-1]['c'] = r['c']
    if len(Y) < 3:
        return None
    C = [b['c'] for b in Y]
    today = today or dt.datetime.now(KST).date()
    past = [(Y[i]['y'], round((C[i] / C[i - 1] - 1) * 100, 1)) for i in range(max(1, len(Y) - 6), len(Y) - 1)]
    return {'ytd': round((C[-1] / C[-2] - 1) * 100, 1), 'live': Y[-1]['y'] == str(today.year), 'past': past[-5:], 'streak': _streak(C),
            'r5': round((C[-1] / C[-6] - 1) * 100, 1) if len(C) >= 6 else None, 'r10': round((C[-1] / C[-11] - 1) * 100, 1) if len(C) >= 11 else None}


def intraday_feats(r):
    """장중(야후 5분봉, 가장 최근 거래일) — 시가 갭·지금·고가·저가(전날 종가 대비), 하루 범위 안 위치, 시가 대비, 마지막 1시간, VWAP 대비, 모양"""
    try:
        m = r.get('meta') or {}
        rows = yahoo_rows(r)
        if not rows:
            return None
        day = rows[-1]['d']
        B = [x for x in rows if x['d'] == day]
        prev = m.get('chartPreviousClose') or m.get('previousClose')
        if not B or not prev:
            return None
        q = r['indicators']['quote'][0]
        o = B[0].get('o') or B[0]['c']; hi = max(x.get('h') or x['c'] for x in B); lo = min(x.get('l') or x['c'] for x in B)
        last = m.get('regularMarketPrice') or B[-1]['c']
        hi, lo = max(hi, last), min(lo, last)
        pc = lambda v: round((v / prev - 1) * 100, 2)
        vw = None
        vols = [(x['c'], v) for x, v in zip([x for x in rows], (q.get('volume') or [])[-len(rows):]) if x['d'] == day and v]
        if vols and sum(v for _, v in vols) > 0:
            vw = round((last / (sum(c * v for c, v in vols) / sum(v for _, v in vols)) - 1) * 100, 2)
        gap, fo = pc(o), round((last / o - 1) * 100, 2)
        pos = round((last - lo) / (hi - lo) * 100) if hi > lo else 50
        hour = round((last / B[-13]['c'] - 1) * 100, 2) if len(B) > 13 else None
        reg = (m.get('currentTradingPeriod') or {}).get('regular') or {}
        start, end = reg.get('start'), reg.get('end')
        lastts = (r.get('timestamp') or [0])[-1]
        shape = ('갭 상승 뒤 밀림' if gap >= 0.5 and fo <= -0.5 else '갭 하락 뒤 회복' if gap <= -0.5 and fo >= 0.5 else
                 '갭 상승 뒤 더 오름' if gap >= 0.5 and fo >= 0.5 else '갭 하락 뒤 더 내림' if gap <= -0.5 and fo <= -0.5 else
                 '시가 근처에서 오름' if fo >= 0.5 else '시가 근처에서 내림' if fo <= -0.5 else '시가 근처 횡보')
        return {'day': day, 'live': bool(start and end and start <= time.time() < end and lastts >= start), 'gap': gap, 'now': pc(last), 'hi': pc(hi), 'lo': pc(lo),
                'pos': pos, 'fo': fo, 'hour': hour, 'vwap': vw, 'shape': shape}
    except Exception:
        return None


def _f(v, p=1):
    return '-' if v is None else ('%+.' + str(p) + 'f%%') % v


def _st(n, unit):
    return ('%d%s 연속 오름' % (n, unit)) if n > 1 else (('%d%s 연속 내림' % (-n, unit)) if n < -1 else '연속 없음')


def d_text(d):
    if not d:
        return '확인 불가'
    return '5일선 %s · 20일선 %s(%s) · 60일선 %s · 120일선 %s · %s · RSI %s' % (
        _f(d['g5']), _f(d['g20']), d['d20'] or '-', _f(d['g60']), _f(d['g120']), d['align'] or '-', d['rsi'] if d['rsi'] is not None else '-')


def m_text(m):
    if not m:
        return '확인 불가'
    return '이번 달 %s %s%s · %s · 12개월선 %s(%s) · 24개월선 %s · 60개월선 %s · %s · RSI %s · 5년 고점 %s · 역대 고점 %s(%s년~)' % (
        _f(m['mo']), m['shape'], '(진행 중)' if m['live'] else '', _st(m['streak'], '달'), _f(m['g12']), m['d12'] or '-', _f(m['g24']),
        _f(m['g60']), m['align'] or '-', m['rsi'] if m['rsi'] is not None else '-', _f(m['hi5y']), _f(m['ath']), m['since'])


def y_text(y):
    if not y:
        return '확인 불가'
    return '올해 %s%s · 지난 해들 %s · %s · 5년 %s · 10년 %s' % (
        _f(y['ytd']), '(진행 중)' if y['live'] else '', ' / '.join('%s %s' % (a, _f(b)) for a, b in y['past']) or '-',
        _st(y['streak'], '년'), _f(y['r5']), _f(y['r10']))


def i_text(i):
    if not i:
        return '확인 불가'
    return '%s%s: 시가 갭 %s → %s %s · 고가 %s·저가 %s(전날 종가 대비) · 하루 범위의 %d%% 지점 · 시가 대비 %s · 마지막 1시간 %s%s · %s' % (
        i['day'][5:], ' 진행 중' if i['live'] else ' 마감', _f(i['gap'], 2), '지금' if i['live'] else '종가', _f(i['now'], 2), _f(i['hi'], 2), _f(i['lo'], 2), i['pos'],
        _f(i['fo'], 2), _f(i['hour'], 2), (' · VWAP 대비 %s' % _f(i['vwap'], 2)) if i.get('vwap') is not None else '', i['shape'])


def ychart_get(sym, interval, rng):
    t = get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=%s' % (urllib.parse.quote(sym), rng, interval))
    try:
        return json.loads(t)['chart']['result'][0]
    except Exception:
        return None


def chart_all(sym, intraday=True):
    """한 종목·지수의 장중·일·주·월·연 — 야후 세 번(5분봉 하루, 일봉 1년, 월봉 전체)"""
    d1 = ychart_get(sym, '1d', '1y'); mo = ychart_get(sym, '1mo', 'max'); i5 = ychart_get(sym, '5m', '1d') if intraday else None
    out = {}
    try:
        rows = yahoo_rows(d1) if d1 else []
        out['d'], out['w'] = daily_feats(rows), weekly_feats(rows)
    except Exception:
        pass
    try:
        rows = yahoo_rows(mo) if mo else []
        out['m'], out['y'] = monthly_feats(rows), yearly_feats(rows)
    except Exception:
        pass
    out['i'] = intraday_feats(i5) if i5 else None
    return out


def yahoo_rows(r):
    """야후 차트 결과 → 오래된 것부터 [{'d','o','h','l','c'}] — 날짜는 그 거래소 현지 날짜"""
    q = r['indicators']['quote'][0]; off = int((r.get('meta') or {}).get('gmtoffset') or 0)
    out = []
    for i, t in enumerate(r.get('timestamp') or []):
        c = (q.get('close') or [None])[i]
        if c:
            out.append({'d': dt.datetime.fromtimestamp(t + off, dt.timezone.utc).strftime('%Y-%m-%d'),
                        'o': (q.get('open') or [None])[i], 'h': (q.get('high') or [None])[i], 'l': (q.get('low') or [None])[i], 'c': c})
    return out


def chart_cell(h):
    """후보 표 한 칸 — 일·주·월·연봉 요약"""
    d, w, m, y = h.get('dly'), h.get('w'), h.get('m'), h.get('y')
    parts = []
    parts.append('일: ' + ('20일선 %s·60일선 %s·120일선 %s·%s·RSI %s' % (_f(d['g20']), _f(d['g60']), _f(d['g120']), d['align'] or '-', d['rsi']) if d else '확인 불가'))
    parts.append('주: ' + ('이번 주 %s %s·%s·10주선 %s(%s)·20주선 %s·40주선 %s·%s·RSI %s' % (
        _f(w['wk']), w['shape'], _st(w['streak'], '주'), _f(w['g10']), w['d10'] or '-', _f(w['g20']), _f(w['g40']), w['align'] or '-', w['rsi']) if w else '확인 불가'))
    parts.append('월: ' + ('이번 달 %s·12개월선 %s(%s)·24개월선 %s·60개월선 %s·%s·RSI %s·역대 고점 %s' % (
        _f(m['mo']), _f(m['g12']), m['d12'] or '-', _f(m['g24']), _f(m['g60']), m['align'] or '-', m['rsi'], _f(m['ath'])) if m else '확인 불가'))
    parts.append('연: ' + ('올해 %s·5년 %s·10년 %s' % (_f(y['ytd']), _f(y['r5']), _f(y['r10'])) if y else '확인 불가'))
    return ' | '.join(parts)


def weekly_section():
    """지수·자산 차트 — 장중·일·주·월·연봉을 다 본다(철칙 2026-12-10)"""
    with ThreadPoolExecutor(6) as ex:
        got = list(ex.map(lambda x: (x[1], chart_all(x[0])), WEEKLY_IDX))
    print('\n## 차트 — 지수·자산 (철칙: 장중·일·주·월·연봉을 다 보고 판단한다)')
    print('장중은 가장 최근 거래일의 5분봉(전날 종가 대비), 일봉 1년, 주봉(월~금 한 봉), 월봉·연봉은 야후에 있는 전체 기간. 이격은 지금 값이 그 선(최근 N개 평균)보다 몇 % 위·아래인지. '
          '배열: 짧은 선이 긴 선 위에 차례로 있으면 정배열. 금리(미국 10년)는 값 자체의 등락이다')
    for name, c in got:
        print('- %s' % name)
        print('  - 장중 %s' % i_text(c.get('i')))
        print('  - 일봉: %s' % d_text(c.get('d')))
        print('  - 주봉: %s' % wk_text(c.get('w')))
        print('  - 월봉: %s' % m_text(c.get('m')))
        print('  - 연봉: %s' % y_text(c.get('y')))


def intraday_section(P):
    """지금 TOP 20·추천 종목의 장중 — 판단 시각에 가장 최근 거래일의 하루 흐름"""
    PXS = []
    try:
        fd = json.load(open(os.path.join(ROOT, 'cache', 'fundamentals.json'), encoding='utf-8')).get('data') or {}
    except Exception:
        fd = {}
    try:
        kosdaq = {y['code'] for y in (json.load(open(os.path.join(ROOT, 'lists', 'mcap.json'), encoding='utf-8')).get('kosdaq') or [])}
    except Exception:
        kosdaq = set()
    seen = set()
    for mk in ('kr', 'us'):
        for t in ('stable', 'aggressive'):
            for x in (P.get(mk) or {}).get(t) or []:
                if (mk, x['code']) not in seen:
                    seen.add((mk, x['code'])); PXS.append((mk, x['code']))
        for x in (P.get('meta') or {}).get('recos') or []:
            if x.get('mk') == mk and (mk, x['code']) not in seen:
                seen.add((mk, x['code'])); PXS.append((mk, x['code']))
    sym = lambda mk, c: (kr_sym(c, fd, {}, kosdaq) if mk == 'kr' else c.replace('.', '-'))
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda z: (z, intraday_feats(ychart_get(sym(*z), '5m', '1d') or {})), PXS))
    try:
        C = json.load(open(os.path.join(ROOT, 'lists', 'candidates.json'), encoding='utf-8'))
    except Exception:
        C = {}
    names = {(m_, r['code']): r.get('name') for m_ in ('us', 'kr') for r in C.get(m_) or []}
    try:
        NK = json.load(open(os.path.join(ROOT, 'lists', 'names_ko.json'), encoding='utf-8'))
    except Exception:
        NK = {}
    print('\n## 장중 — 지금 TOP 20·추천 종목 (가장 최근 거래일 5분봉, 전날 종가 대비)')
    for (mk, c), i in got:
        print('- %s %s(%s): %s' % (mk, names.get((mk, c)) or (NK.get(c) if isinstance(NK, dict) else '') or '', c, i_text(i)))

def hist(sym):
    """야후 1년 일봉 한 번 → 지금 가격·1일·5일·1개월(21거래일) 등락·평소 일주일 움직임·20일선 대비·거래량 배수·주봉(w). 못 받으면 None
    지금 가격은 top20/tools/build.py와 같은 방식(마지막 종가, 비어 있으면 장중 가격)이라 판단의 ref와 계산이 같은 값을 본다.
    평소 일주일 움직임 = 최근 120거래일 일별 흔들림(로그 수익률의 표준편차) × √5 × 0.8 — 일주일(5거래일) 동안 오르거나 내릴 때 보통 움직이는 크기(%)
    거래량 배수 = 마지막 거래일 거래량 ÷ 그 앞 20거래일 평균 — 단기 판단에서 돈이 몰리는지 보는 재료(2026-11-29 기간을 단기 — 길어도 일주일로)"""
    t = get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1y&interval=1d' % urllib.parse.quote(sym))   # 1년 — 주봉 40주선·52주 고점까지(2026-12-10)
    try:
        r = json.loads(t)['chart']['result'][0]; q = r['indicators']['quote'][0]; close = list(q['close']); m = r.get('meta') or {}
        if close and close[-1] is None and m.get('regularMarketPrice'):
            close[-1] = m['regularMarketPrice']
        c = [v for v in close if v]
        if not c:
            return None
        cur = c[-1]
        ch = lambda n: round((cur / c[-1 - n] - 1) * 100, 1) if len(c) > n else None
        rets = [math.log(c[i + 1] / c[i]) for i in range(max(0, len(c) - 121), len(c) - 1)]
        mv = None
        if len(rets) > 20:
            mu = sum(rets) / len(rets)
            mv = round(((sum((x - mu) ** 2 for x in rets) / (len(rets) - 1)) ** 0.5) * math.sqrt(5) * 0.8 * 100, 1)
        ma20 = round((cur / (sum(c[-20:]) / 20) - 1) * 100, 1) if len(c) >= 20 else None     # 20일선 대비 % — 추세가 꺾이는 자리(손절가)를 가늠
        vo = [v for v in (q.get('volume') or []) if v]
        vr = round(vo[-1] / (sum(vo[-21:-1]) / 20), 1) if len(vo) >= 21 and sum(vo[-21:-1]) > 0 else None
        try:
            rows = yahoo_rows(r)
            wk, dly = weekly_feats(rows), daily_feats(rows)
        except Exception:
            wk = dly = None
        mf = yf = None
        try:                                                    # 월봉 전체 — 월·연봉(철칙 2026-12-10: 장중·일·주·월·연을 다 본다)
            mrows = yahoo_rows(ychart_get(sym, '1mo', 'max') or {})
            mf, yf = monthly_feats(mrows), yearly_feats(mrows)
        except Exception:
            pass
        return {'cur': round(cur, 2), 'd1': ch(1), 'd5': ch(5), 'r1m': ch(21), 'mv': mv, 'ma20': ma20, 'vr': vr, 'w': wk, 'dly': dly, 'm': mf, 'y': yf}
    except Exception:
        return None


def kr_sym(code, fd, kf, kosdaq):
    """국장 야후 기호 — 시장(코스피 .KS·코스닥 .KQ)은 build.py와 같은 순서로: 재무 캐시 → 깔때기 숫자 → 시총 목록"""
    m = (fd.get('A' + code) or {}).get('market') or (kf.get(code) or {}).get('market') or ('KOSDAQ' if code in kosdaq else 'KOSPI')
    return code + ('.KQ' if m == 'KOSDAQ' else '.KS')


def frgn_own(code):
    """국장 외국인 지분율 흐름 — 60거래일 전 → 20거래일 전 → 지금(%). 다음 금융 투자자별 매매(2026-12-04).
    국장은 외국인 돈이 대형주의 방향을 정한다 — 매수일 수가 아니라 지분율의 흐름으로 읽는다. 못 받으면 None"""
    t = get('https://finance.daum.net/api/investor/days?symbolCode=A%s&page=1&perPage=61' % code,
            headers={'Referer': 'https://finance.daum.net/quotes/A%s' % code, 'Accept': 'application/json'})
    try:
        d = [x for x in json.loads(t)['data'] if x.get('foreignOwnSharesRate') is not None]
        r = lambda i: round(float(d[min(i, len(d) - 1)]['foreignOwnSharesRate']) * 100, 2)
        return [r(60), r(20), r(0)] if d else None
    except Exception:
        return None


def fetch_prices():
    """후보 표 전체의 가격 — {mk: {code: hist()}}. 판단은 이 '지금' 가격에서 목표가·손절가를 새로 잡고 ref로 적는다.
    /tmp/kf_px.json에도 써 둔다 — 8단계 점검(build.py --check)이 ref가 오늘 가격인지 이것과 견준다(저장소 밖이라 커밋에 섞이지 않는다)"""
    L = lambda p_: json.load(open(os.path.join(ROOT, p_), encoding='utf-8')) if os.path.exists(os.path.join(ROOT, p_)) else {}
    C, kf = L('lists/candidates.json'), (L('lists/kr_fund.json').get('items') or {})
    fd = L('cache/fundamentals.json').get('data') or {}
    kosdaq = {x['code'] for x in (L('lists/mcap.json').get('kosdaq') or [])}
    codes = {mk: [r['code'] for r in (C.get(mk) or [])] for mk in ('kr', 'us')}       # 그날 후보 표만 — 어제 TOP 20은 따로 받지 않는다(2026-11-29)
    jobs = [(mk, c, kr_sym(c, fd, kf, kosdaq) if mk == 'kr' else c.replace('.', '-')) for mk in ('kr', 'us') for c in codes[mk]]
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda j: hist(j[2]), jobs))
    out = {'at': dt.datetime.now(KST).strftime('%Y-%m-%d %H:%M'), 'kr': {}, 'us': {}}
    for (mk, c, sym), h in zip(jobs, got):
        if h:
            h['sym'] = sym; out[mk][c] = h
    with ThreadPoolExecutor(8) as ex:                                                    # 국장 외국인 지분율 흐름(2026-12-04)
        out['fo'] = {c: v for c, v in zip(codes['kr'], ex.map(frgn_own, codes['kr'])) if v}
    try:
        with open(PX_TMP, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False)
    except Exception:
        pass
    out['miss'] = ['%s %s' % (mk, c) for (mk, c, _), h in zip(jobs, got) if not h]
    return out


def px_lookup(args):
    """후보 표 밖 종목의 숫자(2026-12-03 — TOP 20은 범위 안 어느 종목이든 고를 수 있다)
    python3 tools/daily_collect.py --px kr 000660 005930 us NVDA MU
    후보 표와 같은 가격 열을 찍고 /tmp/kf_px.json에 더해 둔다 — 8단계 점검이 ref를 이것과 견준다"""
    L = lambda p_: json.load(open(os.path.join(ROOT, p_), encoding='utf-8')) if os.path.exists(os.path.join(ROOT, p_)) else {}
    kf, fd, M = (L('lists/kr_fund.json').get('items') or {}), (L('cache/fundamentals.json').get('data') or {}), L('lists/mcap.json')
    kosdaq = {x['code'] for x in (M.get('kosdaq') or [])}
    names = {('kr' if k in ('kospi', 'kosdaq') else 'us', x['code']): x.get('name_ko') or x.get('name') for k in ('kospi', 'kosdaq', 'sp500', 'ndx') for x in (M.get(k) or [])}
    mk, jobs = None, []
    for a in args:
        if a in ('kr', 'us'):
            mk = a
        elif mk:
            c = a.upper() if mk == 'us' else a
            jobs.append((mk, c, kr_sym(c, fd, kf, kosdaq) if mk == 'kr' else c.replace('.', '-')))
    if not jobs:
        print('사용: python3 tools/daily_collect.py --px kr 종목코드 … us 티커 …'); return 1
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda j: hist(j[2]), jobs))
    now = dt.datetime.now(KST)
    try:
        x = json.load(open(PX_TMP, encoding='utf-8'))
        if not str(x.get('at', '')).startswith(now.strftime('%Y-%m-%d')):
            raise ValueError
    except Exception:
        x = {'at': now.strftime('%Y-%m-%d %H:%M'), 'kr': {}, 'us': {}}
    print('시장|코드|이름|지금|1일%|5일%|1개월%|일주일 움직임±%|20일선%|거래량 배수|범위')
    for (mk, c, sym), h in zip(jobs, got):
        inside = (mk, c) in names
        if not h:
            print('%s|%s|%s|가격 없음 — 오늘 숫자를 잡을 수 없으니 넣지 않는다' % (mk, c, names.get((mk, c)) or '')); continue
        h['sym'] = sym; x.setdefault(mk, {})[c] = h
        print('%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s' % (mk, c, names.get((mk, c)) or '', px_s(h.get('cur'), mk), fmt(h.get('d1'), pct=True), fmt(h.get('d5'), pct=True),
                                                  fmt(h.get('r1m'), pct=True), fmt(h.get('mv')), fmt(h.get('ma20'), pct=True), fmt(h.get('vr')),
                                                  '안' if inside else '밖 — TOP 20에 넣지 않는다'))
    try:
        with open(PX_TMP, 'w', encoding='utf-8') as f:
            json.dump(x, f, ensure_ascii=False)
    except Exception:
        pass
    return 0


def head_json(text, key):
    """번들 머리 줄 '#키 {json}'의 json — 없거나 깨졌으면 {}"""
    for l in (text or '').split('\n'):
        if l.startswith(key + ' {'):
            try:
                return json.loads(l[len(key) + 1:])
            except Exception:
                return {}
    return {}


def get_h(url, headers, tries=2):
    """머리글(Referer 등)이 있어야 열리는 곳 — 다음 환율·CNN"""
    h = {'User-Agent': UA}
    h.update(headers)
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=20).read().decode('utf-8', 'replace')
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None


# ── 지표 판(점수판) 자료 — 값과 전 거래일 대비 변화를 한 출처의 일별 값에서 같이 받는다(DASH_N일 — 휴장이 끼어도 전 거래일이 들어오게)
DASH_N = 10


def ych(sym):
    """야후 일봉 — (지금 값, 종가 목록 오래된 것부터). 마지막 봉이 오늘 것이면 그 종가가 지금 값이다"""
    t = get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1mo&interval=1d' % urllib.parse.quote(sym))
    try:
        r = json.loads(t)['chart']['result'][0]
        c = [v for v in r['indicators']['quote'][0]['close'] if v]
        cur = (r.get('meta') or {}).get('regularMarketPrice') or c[-1]
        if c and abs(c[-1] - cur) > 1e-9 * max(1, abs(cur)):
            c[-1] = cur                                         # 오늘 봉의 종가가 늦게 채워지는 경우 지금 값으로
        return cur, c[-DASH_N:]
    except Exception:
        return None


def treasury():
    """재무부 금리 곡선(일별) — {'2 Yr': [오래된 것부터], '10 Yr': [...]}"""
    yr, rows = dt.datetime.now(KST).year, []
    for y in (yr, yr - 1):
        t = get(TREASURY % (y, y))
        if t:
            rows += list(csv.DictReader(io.StringIO(t)))
        if len(rows) >= DASH_N:
            break
    f = lambda r, k: float(r[k]) if r.get(k) not in (None, '', 'N/A') else None
    out = {}
    for k in ('2 Yr', '10 Yr'):
        v = [f(r, k) for r in rows[:DASH_N]]
        v = [x for x in v if x is not None][::-1]
        if len(v) >= 2:
            out[k] = v
    return out


def cnn_fg():
    """CNN 공포·탐욕 — (지금 점수, 상태, 날짜별 점수 오래된 것부터). 날짜마다 마지막 값, 끝의 이월된 같은 값(장 열기 전)은 뺀다"""
    t = get_h('https://production.dataviz.cnn.io/index/fearandgreed/graphdata',
              {'Accept': 'application/json', 'Origin': 'https://edition.cnn.com', 'Referer': 'https://edition.cnn.com/markets/fear-and-greed'})
    try:
        j = json.loads(t)
        fg = j['fear_and_greed']
        day = {}
        for p in (j.get('fear_and_greed_historical') or {}).get('data') or []:
            day[dt.datetime.fromtimestamp(p['x'] / 1000, dt.timezone.utc).strftime('%Y-%m-%d')] = p['y']
        h = [day[d] for d in sorted(day)]
        if len(h) >= 2 and h[-1] == h[-2]:
            h.pop()
        s = fg['score']
        if not h or abs(h[-1] - s) > 0.05:
            h.append(s)
        return s, FG_RATE.get(fg.get('rating'), fg.get('rating') or ''), h[-DASH_N:]
    except Exception:
        return None


def daum_fx():
    """다음 원/달러(매매기준율) 일별 — (지금 값, 오래된 것부터)"""
    t = get_h('https://finance.daum.net/api/exchanges/FRX.KRWUSD/days?symbolCode=FRX.KRWUSD&terms=days&page=1&perPage=%d' % DASH_N,
              {'Referer': 'https://finance.daum.net/exchanges/FRX.KRWUSD'})
    try:
        v = [r['basePrice'] for r in json.loads(t)['data'] if r.get('basePrice')][::-1]
        return (v[-1], v) if len(v) >= 2 else None
    except Exception:
        return None


FG_RATE = {'extreme fear': '극단적 공포', 'fear': '공포', 'neutral': '중립', 'greed': '탐욕', 'extreme greed': '극단적 탐욕'}


# 점수판의 주요 지수(2026-11-27) — 다음 금융 한 곳에서(번들의 #시장·#해외·환율과 같은 출처). 국장은 시장 지수 일별, 해외는 지수 일별
DASH_IDX = [('S&P 500', 'US.SP500'), ('나스닥', 'US.COMP'), ('필라델피아 반도체', 'US.SOX'), ('코스피', 'KOSPI'), ('코스닥', 'KOSDAQ'),
            ('니케이', 'JP.NI225'), ('대만 가권', 'TW.TAIEX'), ('중국 상해', 'CN000001')]


def daum_idx(code):
    """다음 지수 일별 — (마지막 날짜, 종가 오래된 것부터). 장 열기 전 거래량 0인 줄은 뺀다"""
    if code in ('KOSPI', 'KOSDAQ'):
        url, ref = ('https://finance.daum.net/api/market_index/days?page=1&perPage=%d&market=%s&pagination=true' % (DASH_N, code),
                    'https://finance.daum.net/domestic')
    else:
        url, ref = 'https://finance.daum.net/api/quote/%s/days?page=1&perPage=%d' % (code, DASH_N), 'https://finance.daum.net/global/quotes/' + code
    try:
        rows = [r for r in json.loads(get_h(url, {'Referer': ref}))['data'] if r.get('tradePrice')]
        if code in ('KOSPI', 'KOSDAQ'):
            rows = [r for r in rows if r.get('accTradeVolume') != 0]
        c = [r['tradePrice'] for r in rows][::-1]
        return (rows[0]['date'][:10], c) if len(c) >= 2 else None
    except Exception:
        return None


def dash_indices():
    """점수판 지수 칸 — (칸 목록, 지수 코드별 마지막 거래일). 다른 지수보다 날짜가 늦은 칸(휴장 등)엔 그 날짜를 적는다"""
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda x: daum_idx(x[1]), DASH_IDX))
    dates = {code: (g[0] if g else None) for (_, code), g in zip(DASH_IDX, got)}
    last = max((g[0] for g in got if g), default='')
    out = []
    for (nm, _), g in zip(DASH_IDX, got):
        if not g:
            out.append({'g': 'idx', 'name': nm, 'value': '확인 불가', 'chg': '', 'dir': '', 'sub': ''}); continue
        d, c = g
        r = (c[-1] / c[-2] - 1) * 100 if c[-2] else None
        out.append({'g': 'idx', 'name': nm, 'value': '{:,.2f}'.format(c[-1]), 'chg': '%+.2f%%' % r if r is not None else '',
                    'dir': ('up' if r > 0 else 'down' if r < 0 else '') if r is not None else '',
                    'sub': ('%d/%d 기준' % (int(d[5:7]), int(d[8:10]))) if d < last else ''})
    return out, dates


def dash_snapshot(kr, us):
    """지표 판(점수판) — 리포트 맨 위에 박아 두고 매일 추적하는 값. 받지 못한 값은 '확인 불가'(추정하지 않는다).
    변화는 전 거래일 대비 — 값과 변화를 같은 출처에서 받는다(그래프는 넣지 않는다, 2026-11-27)"""
    now = dt.datetime.now(KST)
    with ThreadPoolExecutor(7) as ex:
        F = {k: ex.submit(*a) for k, a in {'vix': (ych, '^VIX'), 'dxy': (ych, 'DX-Y.NYB'), 'wti': (ych, 'CL=F'), 'tr': (treasury,),
                                            'fg': (cnn_fg,), 'fx': (daum_fx,), 'mac': (get, RAW + '/cache/macro.json')}.items()}
        R = {k: f.result() for k, f in F.items()}
    try:
        M = json.loads(R['mac'] or '{}')
    except Exception:
        M = {}
    NA = '확인 불가'
    sign = lambda v: 'up' if v and v > 0 else ('down' if v and v < 0 else '')
    def item(name, value, chg=None, sub='', d=None):
        return {'name': name, 'value': value if value else NA, 'chg': chg or '', 'dir': sign(d) if chg else '', 'sub': sub}
    def mkt(name, got, fmt, pct_dp):                            # 야후·다음 일봉: 값, 전 거래일 대비 %
        if not got or len(got[1]) < 2:
            return item(name, None)
        cur, h = got
        d = (cur / h[-2] - 1) * 100 if h[-2] else None
        return item(name, fmt % cur if '%' in fmt else fmt.format(cur), ('%+.' + str(pct_dp) + 'f%%') % d if d is not None else None, '', d)
    out = []
    fg = R['fg']
    if fg:
        s, rate, h = fg
        d = round(h[-1] - h[-2], 1) if len(h) >= 2 else None
        out.append(item('공포·탐욕', '%.1f' % s, '%+.1f' % d if d is not None else None, rate, d))
    else:                                                       # CNN을 직접 못 받으면 번들이 본 값(추이 없이)
        sent = head_json(us, '#미국 심리·신용')
        b = next((v for k, v in sent.items() if k.startswith('CNN공포탐욕')), None) or {}
        s = b.get('점수')
        out.append(item('공포·탐욕', '%.1f' % s if isinstance(s, (int, float)) else None, sub=b.get('상태') or ''))
    out.append(mkt('VIX', R['vix'], '%.2f', 1))
    tr, usm, sent = R['tr'] or {}, head_json(us, '#미국시장'), head_json(us, '#미국 심리·신용')
    for nm, k, alt in (('미국 10년', '10 Yr', (usm.get('미국10년물금리') or {}).get('수준')), ('미국 2년', '2 Yr', (sent.get('미국2년물') or {}).get('금리'))):
        h = tr.get(k)
        if h:
            bp = round((h[-1] - h[-2]) * 100)
            out.append(item(nm, '%.2f%%' % h[-1], '%+dbp' % bp, '', bp))
        else:                                                   # 재무부 표를 못 받으면 번들이 본 값(변화·추이 없이)
            out.append(item(nm, '%.2f%%' % alt if isinstance(alt, (int, float)) else None))
    E, B = (M.get('rates') or {}).get('effr') or {}, M.get('bok') or {}
    md = lambda s: '%d/%d' % (int(s[5:7]), int(s[8:10])) if s and re.match(r'\d{4}-\d\d-\d\d', s) else ''
    nx = next((f for f in (M.get('fomc') or []) if (f.get('end') or '') >= now.date().isoformat()), None)
    fomc = ''
    if nx:
        a, b = nx.get('start') or nx['end'], nx['end']
        fomc = '다음 ' + (md(a) + ('~%d' % int(b[8:10]) if a[5:7] == b[5:7] else '~' + md(b)) if a != b else md(b))
    num = lambda v: isinstance(v, (int, float))
    out.append(item('연준 기준금리', '%.2f~%.2f%%' % (E['lo'], E['hi']) if num(E.get('lo')) and num(E.get('hi')) else None, sub=fomc))
    br = (B.get('rate') or {}).get('v')
    out.append(item('한은 기준금리', '%.2f%%' % br if num(br) else None, sub=('다음 ' + md(B.get('next'))) if md(B.get('next')) else ''))
    if R['fx']:
        out.append(mkt('원/달러', R['fx'], '{:,.1f}원', 2))
    else:                                                       # 다음 환율을 못 받으면 번들이 본 값(추이 없이)
        gl = head_json(kr, '#해외·환율') or head_json(us, '#환율·유가')
        fx = next((v for k, v in gl.items() if 'USD/KRW' in k), None)
        ok = fx and num(fx[0])
        out.append(item('원/달러', '{:,.1f}원'.format(fx[0]) if ok else None, '%+.2f%%' % fx[1] if ok and num(fx[1]) else None, '', ok and fx[1]))
    out.append(mkt('달러 인덱스', R['dxy'], '%.2f', 2))
    out.append(mkt('WTI', R['wti'], '%.2f달러', 1))
    for x in out:
        x['g'] = 'mac'
    idx, dates = dash_indices()
    # 각 시장의 마지막 거래일(국장 = 코스피, 미장 = S&P 500) — 다음 판단 때 어느 시장에 새 거래가 있나를 이걸로 본다(검토의 출발점, 절차서 0-4)
    return {'at': now.strftime('%Y-%m-%d %H:%M'), 'sessions': {'kr': dates.get('KOSPI'), 'us': dates.get('US.SP500')}, 'items': idx + out}


# ── 새 거래 확인(2026-11-29) — 지난 판단 뒤로 국장·미장 어디에 새 거래가 있나. 판단은 매번 검토하고 필요한 만큼만 고친다
#   (절차서 0-4) — 새 거래가 있는 시장은 숫자를 새로, 없으면(주말·휴장) 뉴스로 판단이 바뀐 부분만 고친다. 휴장일에도 검토는 한다
WEEK = '월화수목금토일'


def mdw(s):
    return '%d/%d(%s)' % (int(s[5:7]), int(s[8:10]), WEEK[dt.date(int(s[:4]), int(s[5:7]), int(s[8:10])).weekday()]) if s and re.match(r'\d{4}-\d\d-\d\d', s) else '확인 불가'


def session_check():
    """(새 거래가 있는 시장 목록, 설명 줄들). 지난 판단의 거래일은 top20/top20.json의 meta.dash.sessions"""
    with ThreadPoolExecutor(2) as ex:
        k, u = ex.submit(daum_idx, 'KOSPI'), ex.submit(daum_idx, 'US.SP500')
        cur = {'kr': (k.result() or [None])[0], 'us': (u.result() or [None])[0]}
    try:
        m = json.load(open(os.path.join(ROOT, 'top20', 'top20.json'), encoding='utf-8')).get('meta') or {}
    except Exception:
        m = {}
    last, ja = (m.get('dash') or {}).get('sessions') or {}, str(m.get('judged_at') or '')
    lines = ['국장 마지막 거래 %s · 미장 마지막 거래 %s' % (mdw(cur['kr']), mdw(cur['us'])),
             '지난 판단 %s — 국장 %s · 미장 %s 거래까지 반영' % (ja[:16] or '확인 불가', mdw(last.get('kr')), mdw(last.get('us')))]
    if not last or not (cur['kr'] or cur['us']):
        return None, lines + ['→ 새 거래 여부 확인 불가 — 숫자는 입력대로 보고 평소대로 검토한다']
    new = [k for k in ('kr', 'us') if cur.get(k) and last.get(k) and cur[k] > last[k]]
    if new:
        return new, lines + ['→ 새 거래: ' + ' · '.join('%s %s' % ('국장' if x == 'kr' else '미장', mdw(cur[x])) for x in new)
                             + ' — 이 시장의 숫자는 새로, 나머지는 뉴스로 바뀐 것만 고친다']
    return [], lines + ['→ 새 거래 없음(주말·휴장) — 숫자는 그대로, 지난 판단 뒤의 뉴스·일정 결과로 검토하고 판단이 바뀐 부분만 고친다']


def run_tool(args, timeout):
    try:
        r = subprocess.run([sys.executable] + args, capture_output=True, text=True, timeout=timeout, cwd=ROOT)
        return (r.stdout or '').strip().split('\n')[0][:160] or (r.stderr or '').strip()[-160:]
    except Exception as e:
        return '실패 — %s' % type(e).__name__


def age_h(path, key='updated'):
    try:
        u = json.load(open(os.path.join(ROOT, path), encoding='utf-8')).get(key)
        t = dt.datetime.strptime(str(u)[:16], '%Y-%m-%d %H:%M').replace(tzinfo=KST)
        return (dt.datetime.now(KST) - t).total_seconds() / 3600
    except Exception:
        return 999


def refresh_materials():
    """깔때기 재료 — GitHub 예약이 빠져도 묵은 재료로 판단하지 않게 여기서 새로 받는다(이 세션 안에서만 쓰고 커밋하지 않는다)"""
    log = []
    log.append('업종 추세: ' + run_tool(['tools/sector_fetch.py'], 60))
    log.append('국장 공시: ' + run_tool(['tools/kr_events_fetch.py'], 120))
    if age_h('lists/us_fund.json') > 20:
        log.append('미장 재무·공시: ' + run_tool(['tools/us_fund_fetch.py'], 400))
    else:
        log.append('미장 재무·공시: %.0f시간 전 자료 사용(20시간 안)' % age_h('lists/us_fund.json'))
    log.append('국장 기업 숫자: %.0f시간 전 자료(수급 스캔이 만든다)' % age_h('lists/kr_fund.json'))
    log.append('거르기: ' + run_tool(['tools/funnel_screen.py'], 60))
    return log


def fmt(v, d=1, pct=False):
    if v is None or v == '': return '-'
    if isinstance(v, (int, float)): return ('%+.' + str(d) + 'f' if pct else '%.' + str(d) + 'f') % v
    return str(v)


def note_info(mk, code):
    p = os.path.join(ROOT, 'notes', mk, code.replace('/', '_') + '.md')
    if not os.path.exists(p): return '없음'
    m = re.search(r'업데이트:\s*(\d{4}-\d{2}-\d{2})', open(p, encoding='utf-8').read(400))
    return m.group(1) if m else '있음'


def px_s(v, mk):
    """판단이 ref로 그대로 옮겨 적을 가격 — 국장 원 정수, 미장 달러 소수 둘째 자리(쉼표 없음)"""
    if not isinstance(v, (int, float)): return '확인 불가'
    return '%d' % round(v) if mk == 'kr' else '%.2f' % v


# ── 실적 추정치·목표가 변화(2026-12-09) — 애널리스트가 이익 전망·목표가를 올리나 내리나. cache/revisions.json(tools/revisions_fetch.py, 06:50·18:10)
REV = None


def rev_load():
    global REV
    if REV is None:
        try:
            REV = json.load(open(os.path.join(ROOT, 'cache', 'revisions.json'), encoding='utf-8'))
        except Exception:
            REV = {}
    return REV


def rev_cell(mk, code, cur=None):
    """후보 표 한 칸 — 미장: 올해·이번 분기 EPS 컨센서스 1달 변화, 최근 올림·내림 수, 목표가(지금 대비), 매수·보유·매도(3달 전 매수)
    국장: 최근 30일 같은 증권사 목표가 변화 평균(올림·내림 수), 목표가 중앙값(지금 대비), 마지막 리포트, 매수 의견 수"""
    v = (rev_load().get(mk) or {}).get(code)
    if not v:
        return '자료 없음'
    up = lambda t: ('(%+.0f%%)' % ((t / cur - 1) * 100)) if (t and cur) else ''
    if mk == 'us':
        b = v.get('bhs') or [None] * 3
        b3 = (v.get('bhs3m') or [None])[0]
        parts = []
        if v.get('ey1m') is not None:
            parts.append('EPS 1달 %+.1f%%(분기 %s)' % (v['ey1m'], ('%+.1f%%' % v['eq1m']) if v.get('eq1m') is not None else '-'))
        parts.append('올림%d·내림%d' % (v.get('up') or 0, v.get('dn') or 0))
        if v.get('pt'):
            parts.append('목표 %s%s' % ('{:,.0f}'.format(v['pt']) if v['pt'] >= 100 else '%.1f' % v['pt'], up(v['pt'])))
        if b[0] is not None:
            parts.append('매수%s·보유%s·매도%s%s' % (b[0], b[1], b[2], ('(3달 전 매수%s)' % b3) if b3 is not None else ''))
        return ' · '.join(parts)
    if not v.get('n'):
        return '리포트 없음(한경)'
    parts = []
    if v.get('rev30') is not None:
        parts.append('목표가 30일 %+.1f%%(올림%d·내림%d)' % (v['rev30'], v.get('up30') or 0, v.get('dn30') or 0))
    else:
        parts.append('30일 새 리포트 없음')
    if v.get('t'):
        parts.append('목표 중앙 {:,.0f}{}'.format(v['t'], up(v['t'])))
    parts.append('마지막 %s' % (v.get('last') or '-')[5:])
    b = v.get('bhs') or [0, 0, 0]
    parts.append('매수%d·보유%d·매도%d' % tuple(b))
    return ' · '.join(parts)


def rev_section(PX, P):
    """판단 자료 묶음 — 시장 전체의 전망 흐름(넓이), 지금 TOP 20·추천의 전망, 후보 중 크게 오른·내린 곳"""
    R = rev_load()
    print('\n## 실적 추정치·목표가 변화 — 애널리스트가 이익 전망·목표가를 올리나 내리나(%s 수집)' % (R.get('collected_at') or '확인 불가'))
    if not R:
        print('- 확인 불가(cache/revisions.json 없음)'); return
    print('출처: ' + (R.get('note') or '') + (' · 문제: ' + ', '.join(R['err']) if R.get('err') else ''))
    us = R.get('us') or {}
    e = [v['ey1m'] for v in us.values() if v.get('ey1m') is not None]
    if e:
        upn, dnn = sum(x > 0.05 for x in e), sum(x < -0.05 for x in e)
        med = sorted(e)[len(e) // 2]
        print('- 미장 %d종목(S&P 500·나스닥 100): 올해 EPS 전망이 1달 새 오른 종목 %d%% · 내린 종목 %d%% · 중앙값 %+.2f%% · 최근 추정치 올림 %d건·내림 %d건' % (
            len(e), round(upn / len(e) * 100), round(dnn / len(e) * 100), med, sum(v.get('up') or 0 for v in us.values()), sum(v.get('dn') or 0 for v in us.values())))
    kr = R.get('kr') or {}
    if kr:
        print('- 국장 %d종목(코스피 200·코스닥 150): 최근 30일 국내 증권사 목표가 올림 %d건·내림 %d건(같은 증권사 기준, 한경에 올라온 리포트만) · 30일 새 리포트가 있는 종목 %d개' % (
            len(kr), sum(v.get('up30') or 0 for v in kr.values()), sum(v.get('dn30') or 0 for v in kr.values()), sum(1 for v in kr.values() if v.get('n30'))))
    cur = lambda mk, c: ((PX.get(mk) or {}).get(c) or {}).get('cur')
    try:
        C = json.load(open(os.path.join(ROOT, 'lists', 'candidates.json'), encoding='utf-8'))
    except Exception:
        C = {}
    names = {(mk, r['code']): r.get('name') or r['code'] for mk in ('us', 'kr') for r in C.get(mk) or []}
    try:
        NK = json.load(open(os.path.join(ROOT, 'lists', 'names_ko.json'), encoding='utf-8'))
    except Exception:
        NK = {}
    nm = lambda mk, x: x.get('name') or names.get((mk, x['code'])) or (NK.get(x['code']) if isinstance(NK, dict) else None) or ''
    print('- 지금 TOP 20·추천 종목:')
    seen = set()
    for mk in ('kr', 'us'):
        for t in ('stable', 'aggressive'):
            for x in (P.get(mk) or {}).get(t) or []:
                if (mk, x['code']) in seen:
                    continue
                seen.add((mk, x['code']))
                print('  - %s %s %s(%s): %s' % (mk, '안정형' if t == 'stable' else '적극형', nm(mk, x), x['code'], rev_cell(mk, x['code'], cur(mk, x['code']) or x.get('ref'))))
    uc = [(us[c]['ey1m'], c) for (mk, c) in names if mk == 'us' and (us.get(c) or {}).get('ey1m') is not None and abs(us[c]['ey1m']) <= 60]
    if uc:
        uc.sort()
        f = lambda L: ', '.join('%s(%s) %+.1f%%' % (names[('us', c)], c, x) for x, c in L)
        print('- 미장 후보 중 올해 EPS 전망 1달 변화 — 가장 많이 오른 8: ' + f(uc[::-1][:8]))
        print('  가장 많이 내린 8: ' + f(uc[:8]) + ' (기준 EPS가 0 가까워 ±60% 넘게 튄 종목은 뺌)')
    kc = [(kr[c]['rev30'], c) for (mk, c) in names if mk == 'kr' and (kr.get(c) or {}).get('rev30') is not None]
    if kc:
        kc.sort()
        f = lambda L: ', '.join('%s(%s) %+.1f%%' % (names[('kr', c)], c, x) for x, c in L)
        print('- 국장 후보 중 최근 30일 목표가 변화(같은 증권사 기준) — 올린 곳: ' + (f([z for z in kc[::-1] if z[0] > 0][:8]) or '없음'))
        print('  내린 곳: ' + (f([z for z in kc if z[0] < 0][:8]) or '없음') + ' (±40% 넘는 변화는 액면 변경·감자일 수 있으니 확인)')


def print_funnel(PX=None):
    PX = PX or {}
    C = {}
    try:
        C = json.load(open(os.path.join(ROOT, 'lists', 'candidates.json'), encoding='utf-8'))
    except Exception:
        print('\n## 깔때기 재료 — 확인 불가(후보 파일 없음)'); return
    print('\n## 업종 점수 (코드 계산 — 3개월·1개월 지수 대비 초과, 50·200일선 추세, 업종 기업 매출 성장 중앙값. 국면 적합성·앞으로의 이익은 네가 판단)')
    for mk in ('us', 'kr'):
        print('%s|업종|점수|3개월 초과%%p|1개월 초과%%p|3개월%%|고점 대비%%|200일선 위|매출 성장 중앙값%%' % ('미장' if mk == 'us' else '국장'))
        for x in (C.get('sectors') or {}).get(mk) or []:
            print('%s|%s|%.0f|%s|%s|%s|%s|%s|%s' % (mk, x['name'], x['score'], fmt(x.get('rs3m'), pct=True), fmt(x.get('rs1m'), pct=True), fmt(x.get('r3m'), pct=True),
                                                  fmt(x.get('hi52')), '예' if x.get('above_ma200') else '아니오', fmt(x.get('growth_med'))))
    print('\n## 후보 — 재료(그날 새로 뽑은 100개 + 시총 상위 20 + 꼭 볼 것). 범위 안이면 표에 없는 종목도 고른다(--px). 어제 목록은 보지 않는다(절차서 4~6단계)')
    print('지금=오늘 판단에 쓰는 가격(목표가·손절가를 이 가격에서 잡고 picks.json의 ref로 그대로 적는다) · 일주일 움직임=평소 일주일(5거래일) 동안 오르거나 내릴 때 보통 움직이는 크기(목표가·손절가 거리의 잣대)'
          ' · 거래량 배수=마지막 거래일 거래량 ÷ 그 앞 20거래일 평균'
          ' · 뽑힌 갈래=후보 표에 들어온 갈래(바닥 반등·모멘텀·실적·업황·방어·시총 상위·꼭 볼 것) — 예측이 아니라 재료 · 노트=기업 노트 마지막 업데이트')
    for mk in ('us', 'kr'):
        if mk == 'us':
            print('시장|코드|이름|업종(점수)|뽑힌 갈래|지금|1일%|5일%|1개월%|3개월%|일주일 움직임±%|20일선%|거래량 배수|고점 대비%|매출 성장%|최근 분기 성장%|영업이익률%|PER|애널|13F|사건|노트|애널 추정·목표가|차트 일·주·월·연(철칙)')
        else:
            print('시장|코드|이름|업종(점수)|뽑힌 갈래|지금|1일%|5일%|1개월%|6개월%|일주일 움직임±%|20일선%|거래량 배수|고점 대비%|외국인(열흘 매수일 · 지분율% 60일→20일→지금)|기관|매출 성장%|영업이익률%(업종)|PER|사건|노트|애널 목표가(국내 증권사)|차트 일·주·월·연(철칙)')
        for r in (C.get(mk) or []):
            f = r.get('facts') or {}; h = (PX.get(mk) or {}).get(r['code']) or {}
            why = '·'.join(w.replace(' 점수 상위', '').replace('(사건·애널·13F·동시 수급)', '') for w in r.get('why_pick') or [])
            ev = '; '.join('%s %s' % (e['date'][5:], e['kind']) for e in (r.get('events') or [])[:3]) or '-'
            sec = '%s(%s)' % (r.get('bucket') or '-', fmt(r.get('sector_score'), 0))
            px = '%s|%s|%s|%s' % (px_s(h.get('cur'), mk), fmt(h.get('d1'), pct=True), fmt(h.get('d5'), pct=True), fmt(h.get('r1m'), pct=True))
            mv = '%s|%s|%s' % (fmt(h.get('mv')), fmt(h.get('ma20'), pct=True), fmt(h.get('vr')))
            if r.get('no_numbers'):
                print('%s|%s|%s|%s|%s|%s|-|%s|-|숫자 없음(적자이거나 목록 밖) — 번들로 볼 것|%s|%s|%s|%s' % (mk, r['code'], r.get('name') or '', sec, why, px, mv, ev, note_info(mk, r['code']), rev_cell(mk, r['code'], h.get('cur')), chart_cell(h))); continue
            if mk == 'us':
                print('us|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s' % (
                    r['code'], r.get('name'), sec, why, px,
                    fmt(f.get('r3m'), pct=True), mv, fmt(f.get('hi52')),
                    fmt(f.get('rev_g')), fmt(f.get('rev_q_yoy')), fmt(f.get('op_margin')), fmt(f.get('per')),
                    r.get('analysts') or 0, ','.join(r.get('f13') or []) or '-', ev, note_info(mk, r['code']), rev_cell(mk, r['code'], h.get('cur')), chart_cell(h)))
            else:
                print('kr|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s(%s)|%s|%s|%s|%s|%s' % (
                    r['code'], r.get('name'), sec, why, px,
                    fmt(f.get('r6'), pct=True), mv, fmt(f.get('dd_close')),
                    '%s · %s' % (f.get('f_buydays') or '-', '→'.join('%.1f' % v for v in PX['fo'][r['code']]) if r['code'] in (PX.get('fo') or {}) else '지분율 확인 불가'),
                    f.get('p_buydays') or '-',
                    fmt(f.get('sales_growth')), fmt(f.get('opm_recent')), fmt(f.get('sector_opm')), fmt(f.get('per')), ev, note_info(mk, r['code']), rev_cell(mk, r['code'], h.get('cur')), chart_cell(h)))
    if PX.get('miss'):
        print('가격을 받지 못한 종목(오늘 숫자를 잡을 수 없으니 넣지 않는다): ' + ', '.join(PX['miss']))
    try:
        E = json.load(open(os.path.join(ROOT, 'lists', 'events.json'), encoding='utf-8'))
        big = ('합병', '인수', '공개매수', '양수도', '분할', '지배권', '공급계약', '계약 해지', '파산', '정정', '상장 유지')
        print('\n## 중대 공시 사건 — 후보 밖 기업 포함(최근 3일). 업계 재편·경쟁 구도 변화로 같은 업종 종목을 다시 볼지 판단')
        for mk in ('us', 'kr'):
            for e in ((E.get(mk) or {}).get('items') or []):
                if any(b in e['kind'] for b in big):
                    print('- %s %s %s(%s) [%s] %s' % (mk, e['date'], e.get('name'), e['code'], e.get('sector') or '', e['kind'] + ((' — ' + e['title'][:60]) if e.get('title') else '')))
    except Exception:
        pass


def notes_queue(n=6):
    """노트 쓸 차례 — ① 오늘 편입된 종목 ② 사건이 난 지금 TOP 20 ③ 노트 없는 지금 TOP 20 ④ 노트 없는 새 후보 상위 (노트 쌓기 실행용)"""
    C = json.load(open(os.path.join(ROOT, 'lists', 'candidates.json'), encoding='utf-8'))
    P = json.load(open(os.path.join(ROOT, 'top20', 'picks.json'), encoding='utf-8'))
    rows = {(mk, r['code']): (mk, r) for mk in ('kr', 'us') for r in (C.get(mk) or [])}
    out, seen = [], set()
    def add(mk, code, why):
        if (mk, code) in seen: return
        r = (rows.get((mk, code)) or (mk, {'code': code}))[1]
        nd = note_info(mk, code)
        if why.startswith('사건') and nd not in ('없음', '있음'):
            if any(e['date'] <= nd for e in (r.get('events') or [])): return     # 사건 뒤에 이미 노트를 고쳤으면 건너뜀
        elif nd != '없음' and not why.startswith('사건'):
            return
        seen.add((mk, code)); out.append((mk, r, why, nd))
    for x in ((P.get('meta') or {}).get('moves') or []):
        if x.get('move') == '편입': add(x['mk'], x['code'], '오늘 편입')
    for mk in ('kr', 'us'):
        for r in (C.get(mk) or []):
            if r.get('member') and r.get('events'): add(mk, r['code'], '사건 — ' + ', '.join(e['kind'] for e in r['events'][:2]))
    for t in ('stable', 'aggressive'):
        for i in range(20):
            for mk in ('kr', 'us'):
                L = (P.get(mk) or {}).get(t) or []
                if i < len(L): add(mk, L[i]['code'], '지금 TOP 20(' + ('안정형' if t == 'stable' else '적극형') + ' %d위)' % (i + 1))
    for mk in ('kr', 'us'):
        for r in sorted([r for r in (C.get(mk) or []) if not r.get('member') and r.get('stable') is not None],
                        key=lambda r: -max(r.get('stable') or 0, r.get('aggressive') or 0))[:15]:
            add(mk, r['code'], '새 후보(점수 상위)')
    print('# 노트 쓸 차례 — 위에서 2개만 쓴다 (모은 시각 %s KST)' % dt.datetime.now(KST).strftime('%Y-%m-%d %H:%M'))
    print('시장|코드|이름|왜 지금|업종|안정·적극 점수|사건|노트')
    for mk, r, why, nd in out[:n]:
        ev = '; '.join('%s %s' % (e['date'][5:], e['kind']) for e in (r.get('events') or [])[:3]) or '-'
        print('%s|%s|%s|%s|%s|%s·%s|%s|%s' % (mk, r.get('code'), r.get('name') or '', why, r.get('bucket') or '-', fmt(r.get('stable'), 0), fmt(r.get('aggressive'), 0), ev, nd))
    print('\n깊이 볼 때: python3 tools/bundle.py kr 종목코드 --brief --ver dev / python3 tools/bundle.py us 티커 --ver dev — 숫자는 lists/candidates.json의 facts')


def main():
    if '--notes' in sys.argv:
        return notes_queue()
    if '--px' in sys.argv:
        return px_lookup(sys.argv[sys.argv.index('--px') + 1:])
    if '--sessions' in sys.argv:                                 # 빠른 확인 — 새 거래만
        print('## 새 거래 확인\n' + '\n'.join(session_check()[1]))
        return 0
    now = dt.datetime.now(KST)
    print('# 매일 판단 입력 — 모은 시각 %s KST' % now.strftime('%Y-%m-%d %H:%M'))
    # 성적표(2026-12-06) — 목표는 하나, 무조건 돈을 많이 번다. 그동안 판단을 따랐다면 돈을 벌었는지(지수는 비교)가 입력 맨 앞이다
    try:
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import scorecard
        print(scorecard.md(scorecard.compute()))
    except Exception as e:
        print('## 성적표 — 그동안 판단대로 샀다면 돈을 벌었나\n- 확인 불가(%s)\n' % str(e)[:120])
    print('## 새 거래 확인 — 절차서 0-4 검토의 출발점')
    print('\n'.join(session_check()[1]))
    print('## 깔때기 재료 새로 받기')
    for l in refresh_materials():
        print('- ' + l)
    P = json.load(open(os.path.join(ROOT, 'top20', 'picks.json'), encoding='utf-8'))
    with ThreadPoolExecutor(4) as ex:
        fk = ex.submit(bundle, ['kr'] + IDX_KR + ['--brief']); fu = ex.submit(bundle, ['us'] + IDX_US)
        fp = ex.submit(fetch_prices)
        fn = [ex.submit(news, q) for q in NEWS_KO] + [ex.submit(news, q, True) for q in NEWS_EN]
        kr, us = fk.result(), fu.result()
        nw = [f.result() for f in fn]
        PX = fp.result()
    dash = dash_snapshot(kr, us)
    try:
        with open(DASH_TMP, 'w', encoding='utf-8') as f:
            json.dump(dash, f, ensure_ascii=False)
    except Exception as e:
        print('(지표 판 저장 실패 — %s)' % type(e).__name__)
    ss = dash.get('sessions') or {}
    print('\n## 거래일 — 국장 마지막 거래 %s · 미장 마지막 거래 %s. 각 시장의 숫자는 이 날짜 기준이다. 장이 열리지 않은 날(주말·휴장)의 이야기는 리포트에 쓰지 않는다'
          % (mdw(ss.get('kr')), mdw(ss.get('us'))))
    print('\n## 지표 판 — 사이트 시황 리포트 맨 위에 점수판으로 이대로 박힌다(코드가 %s KST에 모음, 변화는 전 거래일 대비).'
          ' 본문에서 이 숫자를 다시 읽어 주지 않는다. 아래 머리 줄의 같은 지표와 숫자가 다르면 이 줄이 기준' % dash['at'][11:])
    for g, lab in (('idx', '지수'), ('mac', '지표')):
        print(lab + ': ' + ' · '.join('%s %s%s' % (x['name'], x['value'], '(' + ', '.join(s for s in (x['chg'], x['sub']) if s) + ')' if (x['chg'] or x['sub']) else '')
                                    for x in dash['items'] if x.get('g') == g))
    print('\n## 거시·국장 시장 (번들 국장 머리 줄)')
    print('\n'.join(heads(kr, HEAD_KR)))
    print('\n## 미장 시장·심리·신용 (번들 미장 머리 줄)')
    print('\n'.join(heads(us, HEAD_US)))
    weekly_section()
    print('\n## 지수·자산 자료 카드 — 시황 종합 리포트와 같은 자료 (대용 ETF: KODEX 200=코스피 · KODEX 코스닥150=코스닥 · SPY=S&P 500 · '
          'IWM=러셀 2000 · QQQ=나스닥 · SOXX=필라델피아 반도체 · TLT=미국 장기 국채, 금·비트코인은 위 #미국시장 줄)')
    print('\n'.join(cards(kr, False) + cards(us, True)))
    print('\n## 마감 시황·정책 뉴스 제목(최근 2일) — 시장이 그날 무엇 때문에 움직였다고 말하나')
    for q, items in zip(NEWS_KO + NEWS_EN, nw):
        print('- %s: %s' % (q, ' / '.join(items) if items else '없음'))
    print('\n## 지난 판단 요지')
    print('국장:', P['meta'].get('view_kr', '')); print('미장:', P['meta'].get('view_us', ''))
    print('지난 변경:', ' / '.join(P['meta'].get('changes') or []) or '없음')
    rev_section(PX, P)
    intraday_section(P)
    print_funnel(PX)


if __name__ == '__main__':
    main()
