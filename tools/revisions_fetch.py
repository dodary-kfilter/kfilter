# -*- coding: utf-8 -*-
"""실적 추정치·목표가 변화 — 애널리스트가 이익 전망과 목표가를 올리고 있나 내리고 있나 (2026-12-09)

주가는 이익 전망을 따라간다 — 전망이 올라가는 종목에 있어야 돈을 번다. 판단 자료(tools/daily_collect.py)가
cache/revisions.json을 읽어 후보 표의 칸과 '실적 추정치·목표가 변화' 묶음으로 붙인다.

  - 미장(S&P 500·나스닥 100 전 종목) — 나스닥 API
      estimate-momentum: 이번 분기·올해(회계연도) EPS 컨센서스의 지금·1주 전·1달 전 값, 최근 추정치를 올린·내린 곳 수
      targetprice: 목표가 컨센서스(최저·최고), 매수·보유·매도 수와 그 1·3달 전 값(달마다 1일 기록 — 그 기록의 y는 주가라 목표가 추이는 없다)
  - 국장(코스피 200·코스닥 150) — 한경 컨센서스(국내 증권사 기업 리포트), 최근 150일
      증권사마다 마지막 목표가의 중앙값, 최근 30일 같은 증권사가 목표가를 올린·내린 리포트 수와 그 변화의 평균, 마지막 리포트 날짜, 의견 분포
      한경에 올라오는 국내 증권사(유안타·한화·메리츠·iM·IBK·SK·대신 등 — 대형사 일부는 없음) 리포트만이라 빈 종목이 많다 — 없으면 없다고 둔다

시계(tools/clock.py)가 06:50(미장 마감 뒤, 07:30 매일 판단 전)·18:10(국장 리포트가 나온 뒤)에 부른다(.github/workflows/revisions.yml).
사용(저장소 루트): python3 tools/revisions_fetch.py [--only kr|us] [--limit N]
"""
import html, json, os, re, sys, time, datetime as dt, statistics, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
OUT = os.path.join(ROOT, 'cache', 'revisions.json')
KST = dt.timezone(dt.timedelta(hours=9))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36'
H_NQ = {'User-Agent': UA, 'Accept': 'application/json, text/plain, */*', 'Origin': 'https://www.nasdaq.com', 'Referer': 'https://www.nasdaq.com/'}
H_HK = {'User-Agent': UA, 'Referer': 'https://consensus.hankyung.com/'}
KR_DAYS = 150


FAIL = {}


def get(url, headers, tries=3, timeout=25, pause=0.0, backoff=1.5):
    for i in range(tries):
        if pause:
            time.sleep(pause)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            FAIL[e.code] = FAIL.get(e.code, 0) + 1
            if e.code in (404, 400):
                return None
        except Exception as e:
            k = type(e).__name__
            FAIL[k] = FAIL.get(k, 0) + 1
        time.sleep(backoff * (i + 1))
    return None


def chg(cur, prev):
    """변화율(%) — 적자처럼 기준이 0 이하이면 절댓값으로 나눈다. 못 구하면 None"""
    try:
        cur, prev = float(cur), float(prev)
    except (TypeError, ValueError):
        return None
    if prev == 0:
        return None
    return round((cur - prev) / abs(prev) * 100, 2)


# ── 미장 ─────────────────────────────────────────────────────────────
PT_FOR = set()                                                  # 목표가·의견 수까지 받을 종목(후보·지금 TOP 20) — 나머지는 EPS 추정 변화만


def us_one(tk):
    sym = tk                                                    # 나스닥 API는 BRK.B를 그대로 받는다
    out = {}
    b = get('https://api.nasdaq.com/api/analyst/%s/estimate-momentum' % urllib.parse.quote(sym), H_NQ)
    try:
        d = (json.loads(b) or {}).get('data') or {}
        c = d.get('changeInConsensus') or {}
        cur, wk, mo = c.get('currentData') or {}, c.get('weekData') or {}, c.get('monthData') or {}
        out.update({'eq': cur.get('qtrMean'), 'ey': cur.get('yrMean'),
                    'eq1m': chg(cur.get('qtrMean'), mo.get('qtrMean')), 'ey1m': chg(cur.get('yrMean'), mo.get('yrMean')),
                    'eq1w': chg(cur.get('qtrMean'), wk.get('qtrMean')), 'ey1w': chg(cur.get('yrMean'), wk.get('yrMean')),
                    'fy': (c.get('fiscalYearEndText') or '').replace('Fiscal Year End ', '')})
        e = d.get('estimatesChanged') or {}
        v = lambda k: int(((e.get(k) or {}).get('changeValue')) or 0)
        out.update({'up': v('quarterDataUp') + v('yearDataUp'), 'dn': v('quarterDataDown') + v('yearDataDown')})
    except Exception:
        pass
    b = get('https://api.nasdaq.com/api/analyst/%s/targetprice' % urllib.parse.quote(sym), H_NQ) if (not PT_FOR or tk in PT_FOR) else None
    try:
        d = (json.loads(b) or {}).get('data') or {}
        o = d.get('consensusOverview') or {}
        # historicalConsensus의 y는 그달 1일의 주가다(목표가가 아니다) — 목표가 추이는 없고, z의 매수·보유·매도 수 추이만 쓴다
        hist = sorted(((int(h['x']), h.get('z') or {}) for h in (d.get('historicalConsensus') or []) if h.get('x')), key=lambda z: z[0])
        now = time.time()
        def ago(days):
            old = [z for x, z in hist if x <= now - days * 86400]
            return [old[-1].get('buy'), old[-1].get('hold'), old[-1].get('sell')] if old else None
        out.update({'pt': o.get('priceTarget'), 'pt_lo': o.get('lowPriceTarget'), 'pt_hi': o.get('highPriceTarget'),
                    'bhs': [o.get('buy'), o.get('hold'), o.get('sell')], 'bhs1m': ago(25), 'bhs3m': ago(85)})
    except Exception:
        pass
    if not any(v not in (None, '', 0, [None, None, None]) for k, v in out.items() if k not in ('up', 'dn')):
        return tk, None                                         # 나스닥에 애널 자료가 없는 종목(BRK.B 등)
    return tk, (out or None)


# ── 국장 ─────────────────────────────────────────────────────────────
BUY = ('매수', 'buy', 'outperform', '비중확대', 'overweight', 'trading buy', 'strong buy', 'add', 'accumulate')
HOLD = ('중립', 'hold', 'neutral', '보유', 'marketperform', 'market perform', 'trading', '시장수익률')
SELL = ('매도', 'sell', 'underperform', '비중축소', 'underweight', 'reduce')


def op_kind(s):
    s = (s or '').strip().lower()
    if not s or '없음' in s or 'not rated' in s or s == 'nr':
        return None
    if any(k in s for k in SELL):
        return 's'
    if any(k in s for k in BUY):
        return 'b'
    if any(k in s for k in HOLD):
        return 'h'
    return None


def kr_reports(code, today):
    s = (today - dt.timedelta(days=KR_DAYS)).isoformat()
    u = ('https://consensus.hankyung.com/analysis/list?search_text=%s&report_type=CO&pagenum=100&sdate=%s&edate=%s&now_page=1'
         % (code, s, today.isoformat()))
    b = get(u, H_HK, tries=4, timeout=30, pause=0.4, backoff=4)   # GitHub 서버에서 몰아 받으면 3분의 2가 막혔다(12/9) — 천천히
    if b is None:
        return None
    for enc in ('utf-8', 'euc-kr'):
        try:
            t = b.decode(enc); break
        except UnicodeDecodeError:
            t = None
    if t is None:
        return None
    rows = []
    for r in re.findall(r'<tr[^>]*>(.*?)</tr>', t, re.S):
        tds = re.findall(r'<td[^>]*>(.*?)</td>', r, re.S)
        if len(tds) < 6:
            continue
        c = [re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', x))).strip() for x in tds]
        if not re.match(r'\d{4}-\d\d-\d\d$', c[0]) or ('(%s)' % code) not in c[1]:
            continue                                            # 다른 종목 리포트(검색어가 제목에 걸린 것)는 뺀다
        try:
            tp = float(c[2].replace(',', '') or 0)
        except ValueError:
            tp = 0
        rows.append({'d': c[0], 'tp': tp, 'op': c[3], 'firm': c[5]})
    return rows


def kr_one(code, today):
    rows = kr_reports(code, today)
    if rows is None:
        return code, None
    if not rows:
        return code, {'n': 0}
    rows.sort(key=lambda r: r['d'])
    d30 = (today - dt.timedelta(days=30)).isoformat()

    def cons(asof):
        last = {}
        for r in rows:
            if r['d'] <= asof and r['tp'] > 0:
                last[r['firm']] = r['tp']
        return statistics.median(last.values()) if last else None, len(last)
    now_c, nf = cons(today.isoformat())
    up = dn = 0
    prev, moves = {}, []
    for r in rows:
        if r['tp'] > 0:
            p = prev.get(r['firm'])
            if r['d'] > d30 and p:                              # 같은 증권사가 앞서 낸 목표가와 견준다(증권사 구성이 바뀌어 생기는 착시를 피함)
                up += r['tp'] > p * 1.001
                dn += r['tp'] < p * 0.999
                moves.append((r['tp'] / p - 1) * 100)
            prev[r['firm']] = r['tp']
    lastop = {}
    for r in rows:
        k = op_kind(r['op'])
        if k:
            lastop[r['firm']] = k
    ops = list(lastop.values())
    return code, {'n': len(rows), 'n30': sum(r['d'] > d30 for r in rows), 'firms': nf, 't': now_c,
                  'rev30': round(sum(moves) / len(moves), 2) if moves else None,    # 최근 30일 같은 증권사 목표가 변화의 평균(%)
                  'up30': up, 'dn30': dn, 'last': rows[-1]['d'], 'bhs': [ops.count('b'), ops.count('h'), ops.count('s')]}


def universe():
    m = json.load(open(os.path.join(ROOT, 'lists', 'mcap.json'), encoding='utf-8'))
    code = lambda y: y['code'] if isinstance(y, dict) else y
    kr = [code(y) for y in (m.get('kospi') or []) + (m.get('kosdaq') or [])]
    us = []
    for y in (m.get('sp500') or []) + (m.get('ndx') or []):
        c = code(y)
        if c not in us:
            us.append(c)
    # 지금 TOP 20·후보에 있는데 목록 밖인 종목도 함께(범위 밖이면 거의 없다). 후보·TOP 20은 목표가·의견 수까지 받는다
    try:
        C = json.load(open(os.path.join(ROOT, 'lists', 'candidates.json'), encoding='utf-8'))
        kr += [r['code'] for r in C.get('kr') or [] if r['code'] not in kr]
        us += [r['code'] for r in C.get('us') or [] if r['code'] not in us]
        PT_FOR.update(r['code'] for r in C.get('us') or [])
    except Exception:
        pass
    try:
        P = json.load(open(os.path.join(ROOT, 'top20', 'picks.json'), encoding='utf-8'))
        PT_FOR.update(x['code'] for t in ('stable', 'aggressive') for x in (P.get('us') or {}).get(t) or [])
        PT_FOR.update(x['code'] for x in (P.get('meta') or {}).get('recos') or [] if x.get('mk') == 'us')
    except Exception:
        pass
    return kr, us


def main():
    args = sys.argv[1:]
    only = args[args.index('--only') + 1] if '--only' in args else None
    lim = int(args[args.index('--limit') + 1]) if '--limit' in args else None
    now = dt.datetime.now(KST)
    kr, us = universe()
    if lim:
        kr, us = kr[:lim], us[:lim]
    old = {}
    try:
        old = json.load(open(OUT, encoding='utf-8'))
    except Exception:
        pass
    out = {'collected_at': now.strftime('%Y-%m-%d %H:%M KST'),
           'note': '미장: 나스닥 API(EPS 컨센서스 1주·1달 변화, 추정치 올림·내림 수, 목표가 컨센서스, 매수·보유·매도 수와 1·3달 전 값) · '
                   '국장: 한경 컨센서스의 국내 증권사 리포트(최근 150일 — 증권사별 마지막 목표가의 중앙값, 최근 30일 같은 증권사 목표가 변화의 평균과 올림·내림 수)',
           'us': old.get('us') or {}, 'kr': old.get('kr') or {}, 'err': []}
    t0 = time.time()
    if only in (None, 'us'):
        with ThreadPoolExecutor(6) as ex:
            got = dict(ex.map(us_one, us))
        prev = out['us'] or {}
        for k, v in got.items():                                # 목표가를 이번에 안 받은 종목은 지난 목표가·의견 수를 이어 쓴다
            if v and 'pt' not in v and prev.get(k):
                v.update({x: prev[k].get(x) for x in ('pt', 'pt_lo', 'pt_hi', 'bhs', 'bhs1m', 'bhs3m') if x in prev[k]})
        ok = {k: v for k, v in got.items() if v}
        out['us'] = ok if len(ok) >= len(us) * 0.5 else (out['us'] or ok)      # 절반도 못 받으면 지난 것을 둔다
        if len(ok) < len(us) * 0.9:
            out['err'].append('미장 %d/%d만 받음' % (len(ok), len(us)))
    if only in (None, 'kr'):
        with ThreadPoolExecutor(2) as ex:
            got = dict(ex.map(lambda c: kr_one(c, now.date()), kr))
        ok = {k: v for k, v in got.items() if v is not None}
        out['kr'] = ok if len(ok) >= len(kr) * 0.5 else (out['kr'] or ok)
        if len(ok) < len(kr) * 0.9:
            out['err'].append('국장 %d/%d만 받음' % (len(ok), len(kr)))
    if FAIL:
        out['err'].append('받다 실패한 요청: ' + ', '.join('%s %d' % (k, v) for k, v in sorted(FAIL.items(), key=lambda z: -z[1])))
    out['counts'] = {'us': len(out['us']), 'kr': len(out['kr']), 'kr_with_reports': sum(1 for v in out['kr'].values() if v.get('n'))}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
        f.write('\n')
    print('실적 추정치·목표가 변화: 미장 %d · 국장 %d(리포트 있는 종목 %d) · %.0f초 · 문제 %s' % (
        out['counts']['us'], out['counts']['kr'], out['counts']['kr_with_reports'], time.time() - t0, out['err'] or '없음'))


if __name__ == '__main__':
    main()
