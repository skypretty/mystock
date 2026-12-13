#!/usr/bin/env python3
"""index.html 의 데이터를 소스에서 받아 최신화한다 (밀린 날짜 전부).

  KOFIA_SERVICE_KEY=... python3 tools/update_data.py

국내 수급 4종: 다음 금융 / 코스피 종가: 네이버 차트 API / 신용공여: data.go.kr KOFIA
미국 지수·달러: 네이버 / 금리: FRED. 키가 없으면 신용공여만 건너뛴다.
끝나면 tools/audit_data.py --fix 로 최근 구간을 재대조하라.
한 갈래가 실패해도 나머지는 진행하고, 실패한 갈래는 exit code 2 로 알린다.
"""

import os

import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from audit_data import (HTML, read_array, write_array, src_kospi,  # noqa: E402
                        src_investor, src_us_index, src_rates, src_fx, src_credit)
import re  # noqa: E402


def update_domestic(s, tmp):
    inv = src_investor(tmp, pages=1)
    kospi = src_kospi(tmp)
    labels = read_array(s, 'labels2026')[1]
    new = sorted(d for d in inv if d > labels[-1] and d in kospi)
    if not new:
        return s, '국내: 새 날짜 없음'
    names = ['dailyIndividual2026', 'dailyForeign2026', 'dailyInstitution2026', 'dailyPension2026']
    for k, n in enumerate(names):
        s = write_array(s, n, read_array(s, n)[1] + [inv[d][k] for d in new])
    s = write_array(s, 'labels2026', labels + new)
    kb = re.search(r'(const kospiIndex2026 = \{)(.*?)(\};)', s, re.S)
    body = kb.group(2).rstrip().rstrip(',') + ',' + ','.join("'%s':%s" % (d, kospi[d]) for d in new)
    s = s[:kb.start(2)] + body + s[kb.end(2):]
    s = re.sub(r'(id="pageSubtitle">2026\.01\.02 ~ 2026\.)\d\d\.\d\d', r'\g<1>' + new[-1], s)
    return s, '국내: %s~%s %d일 추가' % (new[0], new[-1], len(new))


def update_credit(s, tmp):
    cr = src_credit(tmp)
    if cr is None:
        return s, '신용공여: 건너뜀 (KOFIA_SERVICE_KEY 없음)'
    cm = re.search(r'(const creditData2026 = \[)(.*?)(\];)', s, re.S)
    prev = re.findall(r"\{date:'(\d\d\.\d\d)'", cm.group(2))[-1]
    new = sorted(d for d in cr if d > prev)
    if not new:
        return s, '신용공여: 새 날짜 없음'
    parts = []
    for d in new:
        w, sc, kq = cr[d]
        parts.append("{date:'%s',bal:%.2f,chg:%d,scrs:%.2f,kosdaq:%.2f}" % (
            d, w / 1e12, round((w - cr[prev][0]) / 1e8), sc / 1e12, kq / 1e12))
        prev = d
    body = cm.group(2)
    tail = body[len(body.rstrip()):]
    body = body.rstrip() + ',' + ','.join(parts) + tail
    s = s[:cm.start(2)] + body + s[cm.end(2):]
    return s, '신용공여: %s~%s %d일 추가' % (new[0], new[-1], len(new))


def update_overseas(s, tmp):
    msgs = []
    # 미국 지수: API 창이 ~110거래일이라 기존 값과 병합
    idx = src_us_index(tmp)
    il = read_array(s, 'idxLabels')[1]
    names = ('idxSP500', 'idxNasdaq', 'idxDow')
    cols = [read_array(s, n)[1] for n in names]
    m = {d: [c[i] for c in cols] for i, d in enumerate(il)}
    for d, v in idx.items():
        if d >= '02.11' and len(v) == 3:
            m[d] = [v['sp'], v['nq'], v['dj']]
    il2 = sorted(m)
    s = write_array(s, 'idxLabels', il2)
    for k, n in enumerate(names):
        s = write_array(s, n, [m[d][k] for d in il2])
    msgs.append('미국지수 ~%s' % il2[-1])

    # 금리: FRED 전체 재구성 (교집합)
    rate = src_rates(tmp)
    rl = sorted(d for d in rate if d >= '02.11' and len(rate[d]) == 2)
    s = write_array(s, 'rateLabels', rl)
    s = write_array(s, 'rateUS10Y', [rate[d]['y10'] for d in rl])
    s = write_array(s, 'rateUS2Y', [rate[d]['y2'] for d in rl])
    msgs.append('금리 ~%s' % rl[-1])

    # 달러: 합집합 재구성. 기존 앞부분은 소스 창 밖이면 유지
    fx = src_fx(tmp, pages=6)
    fl = read_array(s, 'fxLabels')[1]
    fcols = [read_array(s, 'fxDollarIndex')[1], read_array(s, 'fxUsdKrw')[1]]
    fm = {d: {'usdx': fcols[0][i], 'krw': fcols[1][i]} for i, d in enumerate(fl)}
    lo = min(fx)
    fm = {d: v for d, v in fm.items() if d < lo}
    for d, v in fx.items():
        if d >= '02.11':
            fm[d] = {'usdx': v.get('usdx'), 'krw': v.get('krw')}
    fl2 = sorted(fm)
    s = write_array(s, 'fxLabels', fl2)
    s = write_array(s, 'fxDollarIndex', [fm[d]['usdx'] for d in fl2])
    s = write_array(s, 'fxUsdKrw', [fm[d]['krw'] for d in fl2])
    msgs.append('달러 ~%s' % fl2[-1])

    # 금리·달러 괴리 (YY.MM.DD, 2023~): 최근 60일만 다시 만든다
    gl, gu, gd = (read_array(s, n)[1] for n in ('gapLabels', 'gapUS10Y', 'gapDollarIdx'))
    tail = sorted(set(d for d in rate if 'y10' in rate[d]) |
                  set(d for d in fx if fx[d].get('usdx') is not None))[-60:]
    cut = '26.' + tail[0]
    keep = [i for i, d in enumerate(gl) if d < cut]
    gl = [gl[i] for i in keep] + ['26.' + d for d in tail]
    gu = [gu[i] for i in keep] + [rate.get(d, {}).get('y10') for d in tail]
    gd = [gd[i] for i in keep] + [fx.get(d, {}).get('usdx') for d in tail]
    s = write_array(s, 'gapLabels', gl)
    s = write_array(s, 'gapUS10Y', gu)
    s = write_array(s, 'gapDollarIdx', gd)
    return s, '해외: ' + ', '.join(msgs)


def main():
    s = open(HTML, encoding='utf-8').read()
    tmp = tempfile.mkdtemp(prefix='mystock-update-')
    failed = False
    for step in (update_domestic, update_credit, update_overseas):
        try:
            s, msg = step(s, tmp)
        except Exception as e:  # 한 갈래 실패가 나머지를 막지 않게
            failed = True
            msg = '%s 실패: %r' % (step.__name__, e)
        print(msg)
    # 배열 길이 검증
    groups = [['labels2026', 'dailyIndividual2026', 'dailyForeign2026', 'dailyInstitution2026', 'dailyPension2026'],
              ['idxLabels', 'idxSP500', 'idxNasdaq', 'idxDow'], ['rateLabels', 'rateUS10Y', 'rateUS2Y'],
              ['fxLabels', 'fxDollarIndex', 'fxUsdKrw'], ['gapLabels', 'gapUS10Y', 'gapDollarIdx']]
    for g in groups:
        lens = {len(read_array(s, n)[1]) for n in g}
        if len(lens) != 1:
            sys.exit('배열 길이 불일치 %s %s — index.html 저장 안 함' % (g, lens))
    open(HTML, 'w', encoding='utf-8').write(s)
    return 2 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
