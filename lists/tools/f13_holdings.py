#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""13F 보유 현황 — Dataroma의 슈퍼투자자 보유 내역을 있는 그대로 모아 lists/13f/holdings.json을 만든다 (2026-11-30)

왜: 13F 탭은 분기 거래(신규·확대·축소·청산)만 보여 줘서, 누가 무엇을 얼마나 들고 있는지 알 수 없었다.
    같은 출처(Dataroma)의 보유 내역을 그대로 옮긴다 — 판단·추천은 넣지 않는다.

사용(저장소 루트에서):
  python3 lists/tools/f13_holdings.py            # 6일 안에 받았고 공시 인원이 그대로면 건너뛴다
  python3 lists/tools/f13_holdings.py --force    # 바로 다시 받는다
  python3 lists/tools/f13_holdings.py --dry      # 쓰지 않고 요약만
  13F 자동 수집(.github/workflows/f13.yml)이 거래 수집 다음에 부른다(시계가 매일 03:00).

받는 것
  - 전체 보유(g/portfolio.php 1~3쪽, 300종목): 종목, 슈퍼투자자 전체 포트폴리오에서 차지하는 비중(%), 보유 인원,
    공시 기준가(분기 말 가격), 가장 크게 담은 사람의 비중(최대 비중), 지금 가격, 52주 저점·고점
  - 거물별 보유(holdings.php?m=코드, 추적하는 슈퍼투자자 전원): 기간·기준일·종목 수·포트폴리오 규모와
    종목마다 비중(%), 최근 분기 활동(Buy·Add·Reduce), 보유 금액, 공시 기준가, 지금 가격
  지금 가격은 Dataroma가 보여 주는 값(받은 날 기준)이다.
"""
import html, json, os, re, sys, datetime as dt
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import f13_fetch as F                                  # fetch(쿠키 확인 화면 처리)·managers()·DR을 같이 쓴다

OUT = os.path.join(F.DIR, 'holdings.json')
IX = os.path.join(F.DIR, 'index.json')
GRAND_PAGES = 3
MAX_AGE = dt.timedelta(days=6)
MAX_FAIL = 10


def cells(row):
    return [html.unescape(re.sub(r'<[^>]+>', ' ', c)).replace('\xa0', ' ').strip() for c in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]


def num(s):
    """'$1,234.5' · '24.95' · '7.66%' · '-' → float 또는 None"""
    s = (s or '').replace('$', '').replace(',', '').replace('%', '').strip()
    try:
        return float(s)
    except ValueError:
        return None


def rows(t):
    return re.findall(r'<tr[^>]*>(.*?)</tr>', re.sub(r'<script.*?</script>', '', t or '', flags=re.S), re.S)


def grand():
    """전체 보유 — 300종목"""
    out = []
    for p in range(1, GRAND_PAGES + 1):
        t = F.fetch(F.DR + 'g/portfolio.php?L=%d' % p)
        if t is None:
            return None
        for r in rows(t):
            c = cells(r)
            if len(c) < 10 or c[0] == 'Symbol' or not re.match(r'^[A-Z0-9.\-]+$', c[0]):
                continue
            hp, cp = num(c[4]), num(c[6])
            out.append({'t': c[0], 'n': c[1], 'p': num(c[2]), 'o': int(num(c[3]) or 0), 'hp': hp, 'mx': num(c[5]), 'cp': cp,
                        'ch': round((cp / hp - 1) * 100, 1) if hp and cp else None, 'lo': num(c[7]), 'hi': num(c[9])})
    return out


def holdings(code):
    """거물 한 명의 보유 — {q, d, s, v, h:[...]} 또는 None(못 받음)"""
    t = F.fetch(F.DR + 'holdings.php?m=%s' % code)
    if t is None:
        return None
    txt = html.unescape(re.sub(r'<[^>]+>', ' ', t))
    g = lambda pat: (re.search(pat, txt) or [None, None])[1]
    out = {'q': (g(r'Period:\s*([^\n]+?)\s{2,}') or '').strip(), 'd': (g(r'Portfolio date:\s*([^\n]+?)\s{2,}') or '').strip(),
           's': int(num(g(r'No\. of stocks:\s*([\d,]+)')) or 0), 'v': num(g(r'Portfolio value:\s*\$?([\d,]+)')), 'h': []}
    for r in rows(t):
        c = cells(r)
        if len(c) < 10 or ' - ' not in c[1]:
            continue
        tk, nm = [x.strip() for x in c[1].split(' - ', 1)]
        rp, cp, v = num(c[5]), num(c[8]), num(c[6])
        out['h'].append({'t': tk, 'n': nm, 'w': num(c[2]), 'a': re.sub(r'\s+', ' ', c[3]).strip(),
                         'v': round(v / 1e6, 1) if v else None, 'rp': rp, 'cp': cp, 'ch': num(c[9])})
    return out


def main(argv):
    dry, force = '--dry' in argv, '--force' in argv
    now = dt.datetime.now(F.KST)
    ix = json.load(open(IX, encoding='utf-8')) if os.path.exists(IX) else {}
    filed = (ix.get('check') or {}).get('filed')
    prev = json.load(open(OUT, encoding='utf-8')) if os.path.exists(OUT) else None
    if prev and not (force or dry):
        try:
            age = now - dt.datetime.strptime(prev.get('updated', ''), '%Y-%m-%d %H:%M').replace(tzinfo=F.KST)
        except ValueError:
            age = MAX_AGE
        if age < MAX_AGE and prev.get('filed_seen') == filed:
            print('보유 현황: %s에 받았고 공시 인원(%s명)이 그대로라 건너뜀' % (prev.get('updated'), filed)); return 0
    mg = F.managers()
    if len(mg) < 50:
        sys.exit('★ 매니저 목록을 받지 못함(%d명) — 쓰지 않음' % len(mg))
    with ThreadPoolExecutor(4) as ex:
        hs = list(ex.map(lambda c: holdings(c[0]), mg))
    failed = [n for (c, n), h in zip(mg, hs) if h is None]
    if len(failed) > MAX_FAIL:
        sys.exit('★ 거물 %d명의 보유 내역을 받지 못함 — 쓰지 않음' % len(failed))
    gr = grand()
    if not gr:
        sys.exit('★ 전체 보유(g/portfolio.php)를 받지 못함 — 쓰지 않음')
    names = json.load(open(F.NAMES, encoding='utf-8')) if os.path.exists(F.NAMES) else {}
    for x in gr:
        x['k'] = names.get(x['t'], '')
    mgr = []
    for (code, nm), h in zip(mg, hs):
        if not h:
            continue
        for y in h['h']:
            y['k'] = names.get(y['t'], '')
            if y['k']:
                y.pop('n', None)                       # 한글명이 있으면 영문명은 뺀다(파일 크기 — 거물별 보유가 4천 줄 넘는다)
        mgr.append(dict({'c': code, 'n': nm}, **h))
    mgr.sort(key=lambda m: -(m.get('v') or 0))
    out = {'updated': now.strftime('%Y-%m-%d %H:%M'), 'source': 'Dataroma — 전체 보유(g/portfolio.php)·거물별 보유(holdings.php)',
           'filed_seen': filed, 'grand': gr, 'managers': mgr, 'failed': failed,
           'note': '있는 그대로 옮긴 값 — 비중·인원·기준가는 각 거물의 마지막 13F(분기 말) 기준, 지금 가격은 받은 날 기준'}
    periods = {}
    for m in mgr:
        periods[m['q']] = periods.get(m['q'], 0) + 1
    print('보유 현황: 거물 %d명(못 받음 %s) · 기간 %s · 전체 보유 %d종목 · 1위 %s(보유 %d명, 비중 %.2f%%)' % (
        len(mgr), failed or '없음', periods, len(gr), gr[0]['t'], gr[0]['o'], gr[0]['p'] or 0))
    if dry:
        return 0
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':')); f.write('\n')
    print('저장:', os.path.relpath(OUT, F.ROOT), '%.0fKB' % (os.path.getsize(OUT) / 1024))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
