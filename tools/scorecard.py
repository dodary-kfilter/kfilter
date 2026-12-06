# -*- coding: utf-8 -*-
"""지수와의 대결 — 채점 (2026-12-06)

목표는 하나다: 무조건 돈을 벌고, 지수를 이긴다. 경쟁자는 국장 코스피, 미장 S&P 500.
이긴 것은 돈을 벌면서(+) 지수보다 더 번 것 하나다 — 지수보다 덜 빠졌어도 잃었으면 진 것이고, 벌었어도 지수보다 덜 벌었으면 진 것이다.
지난 판단(top20/picks.json의 git 기록)을 그대로 따랐다면 어떻게 됐는지를 매긴다.
  - TOP 20: 판단마다 그 목록(안정형·적극형)을 똑같이 나눠 사서 다음 판단까지 들고 간 셈. 목록이 비면 현금(0%).
  - 계좌: 전체 비중(meta.alloc)대로 국장=코스피, 미장=S&P 500, 채권=TLT, 금=금 선물, 비트코인=BTC-USD, 현금=0을 든 셈(환율은 뺌).
    계좌의 경쟁자는 코스피·S&P 500 반반이다.
  - 사고파는 값은 판단 시각 직전의 마감가다(국장 15:30, 미장 다음 날 06:00, 비트코인 다음 날 09:00 — 한국시간).
    그래서 판단 시각 뒤 첫 마감부터 그 판단의 목록이 돈을 벌거나 잃는다.

사용(저장소 루트): python3 tools/scorecard.py          # 판단 자료용 마크다운(tools/daily_collect.py가 맨 앞에 붙인다)
                  python3 tools/scorecard.py --json   # 사이트용 요약(top20/tools/build.py가 top20.json meta.score로 넣는다)
한 번 계산하면 /tmp/kf_score.json에 두고 3시간 안에는 다시 쓴다(판단 한 번에 자료 모으기·8단계 점검이 같은 계산을 두 번 하지 않게).
"""
import json, os, re, subprocess, sys, time, datetime as dt, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
KST = dt.timezone(dt.timedelta(hours=9))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36'
CACHE = '/tmp/kf_score.json'
CACHE_AGE = dt.timedelta(hours=3)
LOOKBACK = 45                       # 판단 기록을 거슬러 받는 날수(최근 20거래일 + 그 전에 걸려 있던 판단)
WINS = ((1, '직전 거래일'), (5, '최근 5거래일'), (20, '최근 20거래일'))   # 이름은 실제 거래일 수로 다시 붙인다
IX = {'kr': ('^KS11', '코스피'), 'us': ('^GSPC', 'S&P 500')}
ASSETS = {'kr': ('kr', '^KS11'), 'us': ('us', '^GSPC'), 'bond': ('us', 'TLT'), 'gold': ('us', 'GC=F'), 'btc': ('btc', 'BTC-USD')}
LAB = {'stable': '안정형', 'aggressive': '적극형'}


def git(*a):
    try:
        return subprocess.run(['git', '-C', ROOT] + list(a), capture_output=True, text=True, timeout=180).stdout
    except Exception:
        return ''


def kst_time(s):
    s = str(s or '').strip().replace('T', ' ')
    try:
        if len(s) >= 16:
            return dt.datetime.strptime(s[:16], '%Y-%m-%d %H:%M').replace(tzinfo=KST)
        if len(s) >= 10:
            return dt.datetime.strptime(s[:10], '%Y-%m-%d').replace(hour=7, minute=30, tzinfo=KST)
    except ValueError:
        pass
    return None


def stance_of(md):
    """리포트 '4. 오늘 판단'의 '위험을 늘릴 때·유지할 때·줄일 때' — 시장마다 다르게 썼으면('/'로 나눠) 이어 붙인다"""
    i = md.find('오늘 판단')
    head = [l for l in (md[i:i + 600] if i >= 0 else '').split('\n') if l.strip().startswith('###')][:1]
    out = []
    for part in (head[0].split('/') if head else []):
        v = re.search(r'(늘릴|유지할|줄일)\s*때', part)
        if v:
            m = '국장 ' if '국장' in part else ('미장 ' if '미장' in part else '')
            out.append(m + '위험을 ' + v.group(1) + ' 때')
    return ' · '.join(out)


def judgments(now):
    """git 기록에서 판단마다 걸려 있던 목록·비중·시황 판단 — 같은 판단 시각은 마지막 것"""
    since = (now - dt.timedelta(days=LOOKBACK)).strftime('%Y-%m-%d')
    if git('rev-parse', '--is-shallow-repository').strip() == 'true':
        git('fetch', '-q', '--shallow-since=' + since, 'origin', 'main')          # 얕은 복제면 그만큼 기록을 더 받는다(실패하면 있는 만큼)
    by = {}
    for h in git('log', '--reverse', '--since=' + since, '--format=%H', 'HEAD', '--', 'top20/picks.json').split():
        try:
            d = json.loads(git('show', h + ':top20/picks.json'))
        except Exception:
            continue
        m = d.get('meta') or {}
        t = kst_time(m.get('judged_at') or m.get('judged'))
        if not t:
            continue
        by[t] = {'t': t, 'at': t.strftime('%Y-%m-%d %H:%M'), 'alloc': m.get('alloc') or {}, 'stance': stance_of(m.get('report') or ''),
                 'lists': {mk: {k: [x['code'] for x in ((d.get(mk) or {}).get(k) or []) if x.get('code')] for k in LAB} for mk in IX}}
    return [by[t] for t in sorted(by)]


def close_time(cal, d):
    y, m, dd = map(int, d.split('-'))
    if cal == 'kr':
        return dt.datetime(y, m, dd, 15, 30, tzinfo=KST)
    return dt.datetime(y, m, dd, 6 if cal == 'us' else 9, 0, tzinfo=KST) + dt.timedelta(days=1)


def yahoo(sym, t0, t1):
    u = 'https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=%d&period2=%d&interval=1d' % (
        urllib.parse.quote(sym), int(t0.timestamp()), int(t1.timestamp()))
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': UA}), timeout=20) as r:
                j = json.load(r)
            res = j['chart']['result'][0]
            c = res['indicators']['quote'][0]['close']
            out = {dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime('%Y-%m-%d'): v for ts, v in zip(res['timestamp'], c) if v}
            if out:
                return out
        except Exception:
            time.sleep(1 + i)
    return None


def kr_syms():
    try:
        m = json.load(open(os.path.join(ROOT, 'lists', 'mcap.json'), encoding='utf-8'))
        return {y['code'] for y in (m.get('kospi') or [])}, {y['code'] for y in (m.get('kosdaq') or [])}
    except Exception:
        return set(), set()


def prices(J, now):
    t0 = J[0]['t'] - dt.timedelta(days=7)
    kospi, kosdaq = kr_syms()
    want = {('ix', s) for _, s in ASSETS.values()}
    for o in J:
        for mk in IX:
            for k in LAB:
                want.update((mk, c) for c in o['lists'][mk][k])

    def one(key):
        mk, c = key
        if mk == 'ix':
            return key, yahoo(c, t0, now)
        if mk == 'us':
            return key, yahoo(c.replace('.', '-'), t0, now)
        first = '.KQ' if c in kosdaq else '.KS'
        return key, (yahoo(c + first, t0, now) or (None if (c in kospi or c in kosdaq) else yahoo(c + ('.KS' if first == '.KQ' else '.KQ'), t0, now)))
    with ThreadPoolExecutor(8) as ex:
        return dict(ex.map(one, sorted(want)))


def comp(xs):
    v = 1.0
    for x in xs:
        v *= 1 + x
    return (v - 1) * 100


def in_force(J, t):
    o = None
    for x in J:
        if x['t'] < t:
            o = x
        else:
            break
    return o


def market_rows(J, P, mk, now):
    """하루하루: 그날 마감 전에 걸려 있던 판단의 목록이 전날 마감 → 그날 마감에 번 것"""
    s = P.get(('ix', IX[mk][0])) or {}
    ds = [d for d in sorted(s) if close_time(mk, d) <= now]
    rows = []
    for d0, d1 in zip(ds, ds[1:]):
        o = in_force(J, close_time(mk, d1))
        if not o:
            continue
        r = {'d': d1, 'ix': s[d1] / s[d0] - 1, 'judge': o['at']}
        for k in LAB:
            L = o['lists'][mk][k]
            rs = []
            for c in L:
                q = P.get((mk, c)) or {}
                if d0 in q and d1 in q:
                    rs.append(q[d1] / q[d0] - 1)
            r[k] = sum(rs) / len(rs) if rs else 0.0
            r[k + '_n'] = len(L)
        rows.append(r)
    return rows


def acct_events(J, P, now):
    ev = {}
    for a, (cal, sym) in ASSETS.items():
        s = P.get(('ix', sym)) or {}
        ds = [d for d in sorted(s) if close_time(cal, d) <= now]
        for d0, d1 in zip(ds, ds[1:]):
            ct = close_time(cal, d1)
            o = in_force(J, ct)
            if not o:
                continue
            w = float((o['alloc'] or {}).get(a) or 0) / 100
            e = ev.setdefault(ct, {'d': d1, 'c': 0.0})
            e['c'] += w * (s[d1] / s[d0] - 1)
    return [ev[t] for t in sorted(ev)]


def summarize(rows):
    up = [r for r in rows if r['ix'] > 0]
    dn = [r for r in rows if r['ix'] < 0]
    f = lambda R, k: round(comp([r[k] for r in R]), 2)
    return {'from': rows[0]['d'], 'to': rows[-1]['d'], 'n': len(rows), 'ix': f(rows, 'ix'),
            'stable': f(rows, 'stable'), 'aggressive': f(rows, 'aggressive'),
            'held': {k: round(sum(r[k + '_n'] for r in rows) / len(rows), 1) for k in LAB},
            'up': {'n': len(up), 'ix': f(up, 'ix'), 'stable': f(up, 'stable'), 'aggressive': f(up, 'aggressive')},
            'dn': {'n': len(dn), 'ix': f(dn, 'ix'), 'stable': f(dn, 'stable'), 'aggressive': f(dn, 'aggressive')}}


def window_ix(P, sym, cal, lo, hi, now):
    s = P.get(('ix', sym)) or {}
    ds = [d for d in sorted(s) if close_time(cal, d) <= now]
    before = [d for d in ds if d < lo]
    inside = [d for d in ds if lo <= d <= hi]
    if not before or not inside:
        return None
    return round((s[inside[-1]] / s[before[-1]] - 1) * 100, 2)


def compute(force=False):
    now = dt.datetime.now(KST)
    if not force and os.path.exists(CACHE):
        try:
            c = json.load(open(CACHE, encoding='utf-8'))
            if now - dt.datetime.fromisoformat(c['at_iso']) < CACHE_AGE and c.get('head') == git('rev-parse', 'HEAD').strip():
                return c
        except Exception:
            pass
    J = judgments(now)
    if not J:
        return None
    P = prices(J, now)
    out = {'at': now.strftime('%Y-%m-%d %H:%M'), 'at_iso': now.isoformat(), 'head': git('rev-parse', 'HEAD').strip(),
           'first_judge': J[0]['at'], 'mk': {}, 'acct': [], 'stance': None}
    for mk in IX:
        rows = market_rows(J, P, mk, now)
        out['mk'][mk] = [dict(summarize(rows[-n:]), lab=('직전 거래일' if n == 1 else '최근 %d거래일' % len(rows[-n:]))) for n, _ in WINS if rows]
    ev = acct_events(J, P, now)
    for w in out['mk'].get('kr') or []:
        E = [e for e in ev if w['from'] <= e['d'] <= w['to']]
        if not E:
            continue
        kr = window_ix(P, '^KS11', 'kr', w['from'], w['to'], now)
        us = window_ix(P, '^GSPC', 'us', w['from'], w['to'], now)
        out['acct'].append({'lab': w['lab'], 'from': w['from'], 'to': w['to'], 'acct': round(comp([e['c'] for e in E]), 2),
                            'kr': kr, 'us': us, 'bench': round((kr + us) / 2, 2) if kr is not None and us is not None else None})
    # 시황 판단이 언제부터 같은가 — 리포트에 '위험을 … 때'가 있는 판단만 센다
    S = [o for o in J if o['stance']]
    if S:
        cur = S[-1]['stance']
        i = len(S) - 1
        while i > 0 and S[i - 1]['stance'] == cur:
            i -= 1
        since = S[i]
        lo = since['t']
        def from_judge(sym, cal):
            s = P.get(('ix', sym)) or {}
            ds = [d for d in sorted(s) if close_time(cal, d) <= now]
            b = [d for d in ds if close_time(cal, d) <= lo]
            return round((s[ds[-1]] / s[b[-1]] - 1) * 100, 2) if b and ds else None
        out['stance'] = {'text': cur, 'since': since['at'], 'first_known': S[0]['at'], 'days': (now.date() - lo.date()).days,
                         'kr': from_judge('^KS11', 'kr'), 'us': from_judge('^GSPC', 'us')}
    missing = sorted(c for (mk, c), v in P.items() if not v and mk != 'ix')
    out['missing'] = missing[:20]
    try:
        json.dump(out, open(CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    except Exception:
        pass
    return out


def md_(d):
    """'2026-12-04' 또는 '2026-12-04 07:51' → '12/4' · '12/4 07:51'"""
    d = str(d or '')
    try:
        return '%d/%d' % (int(d[5:7]), int(d[8:10])) + d[10:16]
    except ValueError:
        return d


def pct(v):
    return '확인 불가' if v is None else '%+.1f%%' % v


def vs(v, ix):
    """승은 돈을 벌면서(+) 지수보다 더 번 것 하나"""
    if v is None or ix is None:
        return pct(v)
    d = v - ix
    if v > 0 and d > 0:
        return '%s 승(지수 대비 %+.1f%%p)' % (pct(v), d)
    why = '잃고 지수에도 짐' if (v <= 0 and d <= 0) else ('잃음' if v <= 0 else '지수에 짐')
    return '%s 패: %s(지수 대비 %+.1f%%p)' % (pct(v), why, d)


def md(sc):
    if not sc:
        return '## 지수와의 대결 — 채점\n- 확인 불가(판단 기록이나 가격을 받지 못함)\n'
    L = ['## 지수와의 대결 — 채점 (목표는 하나: 무조건 돈을 벌고, 지수를 이긴다 — 돈을 벌면서 지수보다 더 벌어야 승)',
         '그동안 판단을 그대로 따랐다면 — TOP 20은 판단마다 그 목록을 똑같이 나눠 사서 다음 판단까지 든 셈(빈 목록은 현금), '
         '계좌는 전체 비중대로 든 셈(환율 뺌). 경쟁자: 국장 코스피, 미장 S&P 500, 계좌는 코스피·S&P 500 반반. %p는 경쟁자와의 차이.']
    W = sc['mk'].get('kr') or sc['mk'].get('us') or []
    L.append('| | ' + ' | '.join('%s(%s~%s)' % (w['lab'], md_(w['from']), md_(w['to'])) if w['n'] > 1 else '%s(%s)' % (w['lab'], md_(w['to'])) for w in W) + ' |')
    L.append('|---|' + '---|' * len(W))
    for mk in IX:
        R = sc['mk'].get(mk) or []
        if not R:
            continue
        L.append('| %s %s | %s |' % ('국장' if mk == 'kr' else '미장', IX[mk][1], ' | '.join(pct(w['ix']) for w in R)))
        for k in LAB:
            L.append('| %s %s | %s |' % ('국장' if mk == 'kr' else '미장', LAB[k], ' | '.join(vs(w[k], w['ix']) for w in R)))
    if sc['acct']:
        L.append('| 비중대로 계좌 | %s |' % ' | '.join(vs(a['acct'], a['bench']) for a in sc['acct']))
    for mk in IX:
        R = sc['mk'].get(mk) or []
        if not R:
            continue
        w = R[-1]
        L.append('- %s %s 지수가 오른 %d일: %s %s · 안정형 %s · 적극형 %s / 빠진 %d일: %s %s · 안정형 %s · 적극형 %s · 든 종목 수 평균 안정형 %s·적극형 %s' % (
            '국장' if mk == 'kr' else '미장', w['lab'], w['up']['n'], IX[mk][1], pct(w['up']['ix']), pct(w['up']['stable']), pct(w['up']['aggressive']),
            w['dn']['n'], IX[mk][1], pct(w['dn']['ix']), pct(w['dn']['stable']), pct(w['dn']['aggressive']), w['held']['stable'], w['held']['aggressive']))
    st = sc.get('stance')
    if st:
        L.append("- 시황 판단 '%s'가 %s 판단부터 %d일째 — 그 판단 뒤 코스피 %s, S&P 500 %s%s" % (
            st['text'], md_(st['since']), st['days'], pct(st['kr']), pct(st['us']),
            ' (리포트에 판단이 적힌 기록이 이때부터라 실제로는 더 길 수 있다)' if st['since'] == st['first_known'] else ''))
    if sc.get('missing'):
        L.append('- 가격을 받지 못해 빠진 종목: ' + ', '.join(sc['missing']))
    return '\n'.join(L) + '\n'


def site(sc):
    """top20.json meta.score — 사이트 '지수와의 대결' 표"""
    if not sc:
        return None
    keep = ('lab', 'from', 'to', 'n', 'ix', 'stable', 'aggressive', 'held', 'up', 'dn')
    return {'at': sc['at'], 'mk': {mk: [{k: w[k] for k in keep} for w in (sc['mk'].get(mk) or [])] for mk in IX},
            'acct': sc['acct'], 'stance': sc.get('stance')}


if __name__ == '__main__':
    s = compute(force='--force' in sys.argv)
    if '--json' in sys.argv:
        print(json.dumps(site(s), ensure_ascii=False, indent=1))
    else:
        print(md(s))
