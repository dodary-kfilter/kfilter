# -*- coding: utf-8 -*-
"""TOP 20 v4 — 애널리스트 판단 목록(안정형 20·적극형 20)을 지금 가격으로 다시 계산

사용(저장소 루트): python3 top20/tools/build.py           # top20/top20.json을 새로 만든다
                 python3 top20/tools/build.py --dry     # 쓰지 않고 요약만
                 python3 top20/tools/build.py --check   # 매일 판단 8단계 — 판단을 점검하고, 어긋나면 쓰지 않는다(아래)
GitHub Actions(.github/workflows/top20.yml)가 매주 토요일 08:30(한국시간)에 돌린다 — 판단(picks.json)은 그대로, 가격만 새로.
판단은 매일 07:30 예약 작업(tools/daily_judge.md)이 대상과 숫자를 새로 잡는다(2026-11-29 — 단기에 오를 종목, 기간은 길어도 일주일):
  목표가·손절가를 판단한 날 값으로 두면 오른 종목은 남은 폭이 줄어 기대 수익이 저절로 깎이고 내린 종목은 저절로 올라왔다.
  그래서 매일 오늘 가격(ref)에서 모든 종목의 숫자를 새로 잡고, --check가 그렇게 됐는지 본다.
--check가 보는 것: 목록마다 20개 이하·같은 시장 두 목록 겹침 없음 · 판단일이 오늘 · ref가 오늘 수집기 가격(/tmp/kf_px.json)과 같음 ·
  목표가 > ref > 손절가 · 지금 가격으로 계산한 기대 수익이 0보다 큼(기대 수익이 마이너스인 종목은 TOP 20에 두지 않는다) ·
  목표까지·손절까지를 공식처럼 찍지 않았음(절반 넘게 같은 폭이거나, 목표까지가 모두 평소 움직임의 같은 배수면 막는다)

판단(top20/picks.json — 채팅에서 Claude가 애널리스트로서 고른다)
  - 안정형: 크게 흔들리지 않으면서 오를 가능성이 분명한 종목 / 적극형: 위험을 감수하되 맞으면 크게 오를 종목
  - 종목마다 상승 확률(p), 목표가(target), 손절가(stop, 이 판단이 틀렸다고 볼 가격), 권하는 이유 1~3줄(why — 짧아도 된다, 2026-12-03), 핵심 위험(risk)
계산
  - 오를 폭 = 목표가 ÷ 지금 가격 − 1, 내릴 폭 = 손절가 ÷ 지금 가격 − 1
  - 기대 수익 = 상승 확률 × 오를 폭 + 하락 확률 × 내릴 폭
  - 순서: 안정형은 상승 확률 높은 순, 적극형은 기대 수익 큰 순
  - 지금 가격이 목표가 이상이면 '목표 도달', 손절가 이하면 '손절 도달' — 판단 뒤 가격이 움직였다는 표시일 뿐, 빼라는 뜻이 아니다(다음 판단이 오늘 가격에서 새로 잡는다)
  - 점검: 목표까지의 폭이 이 종목의 평소 일주일 움직임(최근 120거래일 일봉의 흔들림 × √5 × 0.8)의 몇 배인지 — 판단이 현실적인지 보는 참고(순서에는 쓰지 않음)
(이전 v3의 공식 계산기는 top20/tools/build_v3_formula.py — 2026-10-24 애널리스트 판단 방식으로 바꾸며 쓰지 않음)
지표 판(meta.dash, 2026-11-26) — 사이트 시황 리포트 맨 위의 공포·탐욕·금리·환율 등. tools/daily_collect.py가 판단 자료를 모을 때
  /tmp/kf_dash.json에 쓴 것(6시간 안)을 넣고, 없으면(토요일 가격만 새로 할 때 등) 지금 top20.json에 있던 것을 그대로 둔다.
  판단 시각과 6시간 넘게 떨어진 지표 판은 그 판단의 것이 아니라 넣지 않는다(엉뚱한 날의 숫자가 리포트 위에 붙지 않게)
"""
import json, math, os, sys, time, datetime as dt, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
OUT = os.path.join(ROOT, 'top20', 'top20.json')
PICKS = os.path.join(ROOT, 'top20', 'picks.json')
FUND = os.path.join(ROOT, 'cache', 'fundamentals.json')
NAMES = os.path.join(ROOT, 'lists', 'names_ko.json')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36'
KST = dt.timezone(dt.timedelta(hours=9))
DASH_TMP = '/tmp/kf_dash.json'
DASH_GAP = dt.timedelta(hours=6)
PX_TMP = '/tmp/kf_px.json'                     # tools/daily_collect.py가 판단 자료를 모을 때 쓴 오늘 가격
MCAP = os.path.join(ROOT, 'lists', 'mcap.json')
KR_FUND = os.path.join(ROOT, 'lists', 'kr_fund.json')


def kst_time(s):
    try:
        return dt.datetime.strptime(str(s)[:16], '%Y-%m-%d %H:%M').replace(tzinfo=KST)
    except Exception:
        return None


def dash_for(meta):
    """이 판단에 붙일 지표 판 — 방금 모은 것(6시간 안) → 지금 top20.json의 것 순서로, 판단 시각과 6시간 안인 첫 번째. 없으면 None"""
    cand = []
    try:
        x = json.load(open(DASH_TMP, encoding='utf-8'))
        a = kst_time(x.get('at'))
        if a and dt.timedelta(0) <= dt.datetime.now(KST) - a <= DASH_GAP:
            cand.append(x)
    except Exception:
        pass
    try:
        cand.append((json.load(open(OUT, encoding='utf-8')).get('meta') or {}).get('dash'))
    except Exception:
        pass
    j = kst_time(meta.get('judged_at'))
    for d in cand:
        a = kst_time((d or {}).get('at'))
        if d and d.get('items') and a and (not j or abs(j - a) <= DASH_GAP):
            return d
    return None


def get(url, tries=3):
    for i in range(tries):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=25).read())
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None


def daily(sym):
    j = get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1y&interval=1d' % urllib.parse.quote(sym))
    try:
        r = j['chart']['result'][0]; q = r['indicators']['quote'][0]; close = list(q['close']); m = r.get('meta') or {}
        if close and close[-1] is None and m.get('regularMarketPrice'):
            close[-1] = m['regularMarketPrice']
        c = [(dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime('%Y-%m-%d'), v) for ts, v in zip(r['timestamp'], close) if v]
        return c, m.get('longName') or m.get('shortName') or ''
    except Exception:
        return None, ''


def check_picks(P, res, miss):
    """매일 판단 8단계 점검 — (어긋남 목록, 참고 목록). 어긋남이 있으면 top20.json을 쓰지 않는다"""
    errs, warns = [], []
    now = dt.datetime.now(KST)
    M = P.get('meta') or {}
    if M.get('judged') != now.date().isoformat():
        errs.append('meta.judged가 오늘(%s)이 아니다: %s' % (now.date().isoformat(), M.get('judged')))
    ja = kst_time(M.get('judged_at'))
    if not ja or abs(now - ja) > dt.timedelta(hours=3):
        errs.append('meta.judged_at이 지금 검토 시각이 아니다: %s' % M.get('judged_at'))
    px, px_at = {}, None
    try:
        x = json.load(open(PX_TMP, encoding='utf-8'))
        px_at = kst_time(x.get('at'))
        if px_at and dt.timedelta(0) <= now - px_at <= DASH_GAP:
            px = {mk: x.get(mk) or {} for mk in ('kr', 'us')}
        else:
            warns.append('오늘 수집기 가격(%s)이 6시간 넘게 지났다 — ref를 지금 가격과 견준다' % PX_TMP)
    except Exception:
        warns.append('오늘 수집기 가격(%s)이 없다 — ref를 지금 가격과 견준다' % PX_TMP)
    for c in miss:
        errs.append('%s: 지금 가격을 받지 못했다 — 오늘 숫자를 잡을 수 없으니 넣지 않는다' % c)
    for mk in ('kr', 'us'):
        seen = {}
        for t in ('stable', 'aggressive'):
            L = P[mk][t]
            lab = '%s %s' % (mk, '안정형' if t == 'stable' else '적극형')
            if len(L) > 20:
                errs.append('%s: %d개 — 20개까지' % (lab, len(L)))
            elif len(L) < 20:
                warns.append('%s: %d개 — 기대 수익이 플러스인 종목이 20개가 안 되면 빈칸으로 둔다' % (lab, len(L)))
            for x in L:
                c = x.get('code')
                if c in seen:
                    errs.append('%s %s: %s에도 있다 — 같은 시장 두 목록(또는 한 목록)에 두 번 넣지 않는다' % (lab, c, seen[c]))
                seen[c] = lab
                try:
                    ok = 0 < float(x['p']) < 100 and float(x['target']) > 0 and float(x['stop']) > 0 and 1 <= len(x['why']) <= 3 and x['risk']
                except Exception:
                    ok = False
                if not ok:
                    errs.append('%s %s: 상승 확률·목표가·손절가·이유(1~3줄)·위험 중 빠지거나 틀린 것이 있다' % (lab, c)); continue
                if float(x['p']) <= 50:                                 # 예측이다 — 오른다고 예측한 종목만 추천한다(2026-12-03)
                    errs.append('%s %s: 상승 확률 %s%% — 오른다고 예측하지 못한 종목(50%% 이하)은 추천하지 않는다' % (lab, c, x['p']))
                ref = x.get('ref')
                if not isinstance(ref, (int, float)) or ref <= 0:
                    errs.append('%s %s: ref(오늘 판단에 쓴 가격)가 없다' % (lab, c)); continue
                if not (x['target'] > ref > x['stop']):
                    errs.append('%s %s: 목표가 %s > ref %s > 손절가 %s 가 아니다' % (lab, c, x['target'], ref, x['stop']))
                row = next((z for z in res[mk][t] if z['code'] == c), None)
                base = ((px.get(mk) or {}).get(c) or {}).get('cur')
                tol = 0.005 if base else 0.02
                base = base or (row or {}).get('cur')
                if base and abs(ref / base - 1) > tol:
                    errs.append('%s %s: ref %s가 오늘 가격 %s와 다르다(%.1f%%) — 지난 숫자를 가져오지 말고 오늘 가격에서 새로 잡는다' % (lab, c, ref, base, (ref / base - 1) * 100))
                if row and row['exp'] <= 0:
                    errs.append('%s %s: 지금 가격 %s로 기대 수익 %+.1f%% — 플러스가 아니면 넣지 않는다' % (lab, c, row['cur'], row['exp']))
    # 공식으로 찍었는지 — 11/29 10:29 첫 판단이 모든 종목을 '지금 가격 ± 평소 움직임'으로 찍어 기대 수익이 상승 확률만 따라갔다
    allz = [z for mk in ('kr', 'us') for t in ('stable', 'aggressive') for z in res[mk][t] if z.get('move')]
    if len(allz) >= 10:
        sym = [z for z in allz if abs(z['up'] + z['dn']) <= 0.1 * z['move']]
        ru = [z['up'] / z['move'] for z in allz]
        if len(sym) > len(allz) / 2:
            errs.append('목표까지와 손절까지가 같은 폭인 종목이 %d/%d개 — 오를 폭과 내릴 폭은 종목마다 각자의 근거로 따로 정한다(같으면 기대 수익이 상승 확률만 따라간다)' % (len(sym), len(allz)))
        if max(ru) - min(ru) < 0.15:
            errs.append('목표까지가 모든 종목에서 평소 일주일 움직임의 같은 배수(%.2f~%.2f배) — 공식이 아니라 종목마다 오를 근거가 데려갈 자리로 잡는다' % (min(ru), max(ru)))
    return errs, warns


def main(argv):
    dry, chk = '--dry' in argv, '--check' in argv
    P = json.load(open(PICKS, encoding='utf-8'))
    fd = (json.load(open(FUND, encoding='utf-8')).get('data') or {}) if os.path.exists(FUND) else {}
    names = json.load(open(NAMES, encoding='utf-8')) if os.path.exists(NAMES) else {}
    kf = (json.load(open(KR_FUND, encoding='utf-8')).get('items') or {}) if os.path.exists(KR_FUND) else {}
    kosdaq = {y['code'] for y in ((json.load(open(MCAP, encoding='utf-8')).get('kosdaq') or []) if os.path.exists(MCAP) else [])}
    syms = {}
    for mk in ('kr', 'us'):
        for t in ('stable', 'aggressive'):
            for x in P[mk][t]:
                if mk == 'kr':
                    m_ = (fd.get('A' + x['code']) or {}).get('market') or (kf.get(x['code']) or {}).get('market') or ('KOSDAQ' if x['code'] in kosdaq else 'KOSPI')
                    syms[(mk, x['code'])] = x['code'] + ('.KQ' if m_ == 'KOSDAQ' else '.KS')
                else:
                    syms[(mk, x['code'])] = x['code'].replace('.', '-')
    with ThreadPoolExecutor(6) as ex:
        D = dict(zip(syms, ex.map(daily, syms.values())))
    miss, last = [], {}
    res = {}
    for mk in ('kr', 'us'):
        res[mk] = {}
        for t in ('stable', 'aggressive'):
            rows = []
            for x in P[mk][t]:
                d, longname = D.get((mk, x['code'])) or (None, '')
                if not d:
                    miss.append(x['code']); continue
                c = [v for _, v in d]; cur = c[-1]
                rets = [math.log(c[i + 1] / c[i]) for i in range(max(0, len(c) - 121), len(c) - 1)]
                sd = (sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / (len(rets) - 1)) ** 0.5 if len(rets) > 20 else None
                move = sd * math.sqrt(5) * 0.8 if sd else None                   # 평소 일주일 움직임(오르거나 내릴 때 평균 크기, 2026-11-29 석 달→단기·길어도 일주일)
                p = x['p'] / 100; up = x['target'] / cur - 1; dn = x['stop'] / cur - 1
                f = fd.get('A' + x['code']) or {}
                r = {'code': x['code'], 'sym': syms[(mk, x['code'])], 'p_up': x['p'], 'cur': round(cur, 2),
                     'target': x['target'], 'stop': x['stop'], 'ref': x.get('ref'),
                     'up': round(up * 100, 1), 'dn': round(dn * 100, 1), 'exp': round((p * up + (1 - p) * dn) * 100, 1),
                     'move': round(move * 100, 1) if move else None, 'reach': round(up / move, 1) if move and up > 0 else None,
                     'hit': '목표 도달' if cur >= x['target'] else ('손절 도달' if cur <= x['stop'] else ''),
                     'why': x['why'], 'risk': x['risk'], 'peak': round(max(c[-250:]), 2), 'dd': round((cur / max(c[-250:]) - 1) * 100, 1)}
                if mk == 'kr':
                    r.update(name=f.get('name') or x['code'], market=f.get('market') or '', sector=f.get('sector') or '')
                else:
                    r.update(name=longname or x['code'], name_ko=names.get(x['code'], ''), sector='')
                rows.append(r)
                last[mk] = max(last.get(mk, ''), d[-1][0])
            rows.sort(key=(lambda z: (-z['p_up'], -z['exp'])) if t == 'stable' else (lambda z: -z['exp']))
            for i, z in enumerate(rows, 1):
                z['rank'] = i
            res[mk][t] = rows
        both = {z['code'] for z in res[mk]['stable']} & {z['code'] for z in res[mk]['aggressive']}
        for t in ('stable', 'aggressive'):
            for z in res[mk][t]:
                z['both'] = z['code'] in both
    if len(miss) > 8:
        sys.exit('★ 시세를 받지 못한 종목 %d개(%s…) — 쓰지 않음' % (len(miss), ', '.join(miss[:5])))
    if chk:
        errs, warns = check_picks(P, res, miss)
        for w in warns:
            print('· 참고:', w)
        if errs:
            print('★ 점검 실패 %d건 — top20.json을 쓰지 않았다. picks.json을 고쳐 다시 돌린다' % len(errs))
            for e in errs[:40]:
                print('  -', e)
            return 1
        print('점검 통과 — 목록 %s' % ', '.join('%s %s %d개' % (mk, '안정형' if t == 'stable' else '적극형', len(res[mk][t])) for mk in ('kr', 'us') for t in ('stable', 'aggressive')))
    M = dict(P['meta']); M.update(version=4, record_date=dt.datetime.now(KST).date().isoformat(), stale=miss,
                                  basis='가격 국장 %s, 미장 %s 기준' % (last.get('kr', '-'), last.get('us', '-')))
    M.pop('dash', None)
    dash = dash_for(M)
    if dash:
        M['dash'] = dash
    print('지표 판:', ('%s 모음 %d개' % (dash['at'], len(dash['items']))) if dash else '없음(이 판단 때 모은 것이 없음)')
    # 지수와의 대결(meta.score, 2026-12-06) — 그동안 판단을 따랐다면 코스피·S&P 500보다 더 먹고 덜 깨졌나. 사이트 리포트 점수판 아래·TOP 20 목록 아래에 나온다.
    # 계산하지 못하면 지금 top20.json에 있던 것을 그대로 둔다
    M.pop('score', None)
    try:
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import scorecard
        sc = scorecard.site(scorecard.compute())
        if sc:
            M['score'] = sc
    except Exception as e:
        print('· 참고: 지수와의 대결 채점 실패 —', str(e)[:160])
    if 'score' not in M and os.path.exists(OUT):
        try:
            old = (json.load(open(OUT, encoding='utf-8')).get('meta') or {}).get('score')
            if old:
                M['score'] = old
        except Exception:
            pass
    print('지수와의 대결:', ('%s 계산' % M['score']['at']) if M.get('score') else '없음')
    out = {'meta': M, 'kr': res['kr'], 'us': res['us']}
    for mk in ('kr', 'us'):
        for t, lab in (('stable', '안정형'), ('aggressive', '적극형')):
            print('[%s %s]' % (mk, lab), ', '.join('%s %d%%·%+.1f' % (z.get('name_ko') or z['name'][:10], z['p_up'], z['exp']) for z in res[mk][t][:8]), '…')
    if dry:
        return 0
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1); f.write('\n')
    print('저장:', os.path.relpath(OUT, ROOT), '· 받지 못함', miss or '없음')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
