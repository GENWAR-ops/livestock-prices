#!/usr/bin/env python3
"""Refresh data.json from USDA Market News reports (www.ams.usda.gov/mnreports) and Google News.

Needs Python 3.9+ and pdftotext (poppler-utils). Run every 2-3 hours:  python3 update.py
A report that cannot be fetched or parsed keeps its previous numbers and its previous date, so the site never shows
old prices under a new date. Exit code 1 means nothing at all could be refreshed.
"""
import datetime as dt, io, json, math, os, re, subprocess, sys, tempfile, time, urllib.parse, urllib.request, zipfile
import email.utils, xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, 'data.json')
# Market News' own archive (mymarketnews.ams.usda.gov) does not answer GitHub's servers; USDA posts the newest copy of each report here.
REPORT = 'https://www.ams.usda.gov/mnreports/ams_{}.pdf'
STATES = [1821, 1831, 1895, 1955, 2056, 2167]
CATTLE = [1245, 3654, 1810, 1811, 1812, 1813, 1814, 1815, 1816, 1817, 1819, 1800, 1801, 1837, 1838, 1841, 1842, 1845, 1847]
SHEEP = [1833, 1803, 1804, 1805, 1806, 1807]
HIST_C = ['S4', 'S5', 'S6', 'S7', 'S8', 'H4', 'H5', 'H6', 'H7', 'bo', 'bu', 'bc', 'bh', 'cp']
HIST_S = ['LH40', 'LH60', 'LH80', 'EH', 'K140', 'K160', 'ND']
NEWS = {'cattle': 'cattle market OR "feeder cattle" OR "cattle on feed"', 'hogs': 'hog prices OR pork producers',
        'sheep': 'sheep OR lamb OR goat prices producers', 'poultry': 'egg prices OR broiler OR turkey producers',
        'health': 'screwworm OR "avian influenza" livestock', 'feed': 'hay prices OR corn prices livestock',
        'missouri': 'Missouri livestock OR Missouri cattle OR Missouri farmers'}


def get(url, tries=2):
    for i in range(tries):
        try:
            rq = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (livestock price board)'})
            with urllib.request.urlopen(rq, timeout=40) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(4 * (i + 1))


def report_date(t):
    """'12/21/2026' or '12/13/2026 - 12/19/2026', as printed on the report."""
    m = re.search(r'Report for:?\s+(\d{1,2}/\d{1,2}/\d{4})(?:\s*(?:-|to)\s*(\d{1,2}/\d{1,2}/\d{4}))?', t, re.I)
    if m:
        d = [dt.datetime.strptime(x, '%m/%d/%Y').strftime('%m/%d/%Y') for x in m.groups() if x]
        return ' - '.join(d)
    m = re.search(r'Agricultural Marketing Service\s+([A-Z][a-z]+ \d{1,2}, \d{4})', t)
    if m:
        return dt.datetime.strptime(m.group(1), '%B %d, %Y').strftime('%m/%d/%Y')
    raise ValueError('no report date found')


def latest(slug):
    """(report date, report text) of the newest copy USDA has posted."""
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, 'r.pdf')
        with open(p, 'wb') as f:
            f.write(get(REPORT.format(slug)))
        text = subprocess.run(['pdftotext', '-layout', p, '-'], check=True, capture_output=True, text=True).stdout
    return report_date(text), text


HDR = re.compile(r'^([A-Z][A-Z/ \-]+?(?: - .+?)?)\s*\((Per [^)]*)\)')
ROW = re.compile(r'^(?:(\S+) (O|T\d(?:-\d)?|E|\S{1,5}) )?(\d[\d,]*) (\d[\d,]*(?:-[\d,]+)?) (\d[\d,]*) (\d[\d,.]*(?:-[\d,.]+)?) (\d[\d,.]*)(?: (.*))?$')


def rows(text):
    out, sec, unit = [], None, None
    for line in text.splitlines():
        line = re.sub(r'\s*-\s*(?=\d)', '-', ' '.join(line.split())) if re.match(r'^\s*[\d<>]', line) else ' '.join(line.split())
        h = HDR.match(line)
        if h:
            sec, unit = h.group(1).strip(), 'cwt' if 'cwt' in h.group(2).lower() else 'family' if 'family' in h.group(2).lower() else 'head'
            continue
        m = ROW.match(line)
        if m and sec:
            n = lambda x: float(x.replace(',', ''))
            pr = [n(x) for x in m.group(6).split('-')]
            out.append(dict(sec=sec, unit=unit, hd=n(m.group(3)), w=n(m.group(5)), lo=pr[0], hi=pr[-1], p=n(m.group(7)), note=m.group(8) or ''))
    return out


def receipts(text):
    m = re.search(r'Total Receipts:\s*([\d,]+)\s*([\d,]*)\s*([\d,]*)', text)
    return [int(x.replace(',', '') or 0) for x in m.groups()] if m else []


def num(v):
    v = round(v, 2)
    return int(v) if v == int(v) else v


def wavg(rs, f):
    x = [r for r in rs if f(r)]
    h = sum(r['hd'] for r in x)
    return [num(sum(r['hd'] * r['p'] for r in x) / h), int(h), num(min(r['lo'] for r in x)), num(max(r['hi'] for r in x))] if h else None


def cattle(rs):
    o = {}
    for k, name in (('S', 'STEERS'), ('H', 'HEIFERS')):
        for b in range(300, 1000, 100):
            o[f'{k}{b // 100}'] = wavg(rs, lambda r: r['sec'] == name + ' - Medium and Large 1' and r['unit'] == 'cwt' and b <= r['w'] < b + 100)
    for k, pre in (('br', 'COWS - Breaker'), ('bo', 'COWS - Boner'), ('le', 'COWS - Lean'), ('bu', 'BULLS - 1')):
        o[k] = wavg(rs, lambda r: r['sec'].startswith(pre) and r['note'] == 'Average')
    for k, pat in (('bc', r'^BRED COWS - Medium and Large 1(-2)?$'), ('bh', r'^BRED HEIFERS - Medium and Large 1(-2)?$'),
                   ('cp', r'^COW-CALF PAIRS - Medium and Large 1(-2)? ')):
        o[k] = wavg(rs, lambda r: re.match(pat, r['sec']) and r['unit'] == 'head')
    return {k: v for k, v in o.items() if v}


def sheep(rs):
    o, rs = {}, [r for r in rs if r['unit'] == 'cwt']
    for a, b in ((40, 60), (60, 80), (80, 100), (100, 130)):
        o[f'LH{a}'] = wavg(rs, lambda r: r['sec'].startswith('HAIR BREEDS - Choice') and a <= r['w'] < b)
    for k, pat in (('LW', '^WOOLED'), ('LF', '^(HAIR )?LAMBS -'), ('EH', '^HAIR EWES - .*(Good|Utility)'), ('EW', '^EWES - '),
                   ('ER', '^HAIR EWES - (Small|Medium)'), ('K2', '^KIDS - Selection 2$'), ('ND', '^NANNIES'), ('BB', '^BUCKS')):
        o[k] = wavg(rs, lambda r: re.match(pat, r['sec']))
    for a, b in ((20, 40), (40, 60), (60, 80), (80, 120)):
        o[f'K1{a}'] = wavg(rs, lambda r: r['sec'] == 'KIDS - Selection 1' and a <= r['w'] < b)
    return {k: v for k, v in o.items() if v}


def end_iso(d):
    m, a, y = d[-10:].split('/')
    return f'{y}-{m}-{a}'


def _q(v, p):
    v = sorted(v)
    i = (len(v) - 1) * p
    a = int(i)
    return v[a] + (v[min(a + 1, len(v) - 1)] - v[a]) * (i - a)


def _fc(p, t, h):
    """Expected log move h months after month t: half the average past move plus half the seasonal difference from it."""
    mv = [(p[a + h] - p[a], (a + h - 1) % 12) for a in p if a + h in p]
    avg, tm = sum(m for m, _ in mv) / len(mv), (t + h - 1) % 12
    ss = [m for m, x in mv if min((x - tm) % 12, (tm - x) % 12) <= 1]
    return .5 * avg + (.5 * (sum(ss) / len(ss) - avg) if len(ss) > 4 else 0)


def fit(series):
    """series: [[date, price], ...], one sale a month. Returns, for 1-12 months ahead:
    [expected log move, 80% band half-width, average % error, same for "no change", tests, % of tests a band set beforehand held]."""
    mi = {int(d[:4]) * 12 + int(d[5:7]): math.log(v) for d, v in series}
    t0, t1, out = min(mi), max(mi), []
    for h in range(1, 13):
        e, fl = [], []
        for t in range(t0 + 36, t1 - h + 1):
            if t in mi and t + h in mi:
                y = mi[t + h] - mi[t]
                e.append(y - _fc({a: b for a, b in mi.items() if a <= t}, t, h))
                fl.append(abs(math.exp(-y) - 1))
        ab = [abs(x) for x in e]
        cov = [ab[i + h] <= _q(ab[:i + 1], .8) for i in range(20, len(e) - h)]
        out.append([round(_fc(mi, t1, h), 4), round(_q(ab, .8), 4), round(100 * sum(abs(math.exp(-x) - 1) for x in e) / len(e), 1),
                    round(100 * sum(fl) / len(fl), 1), len(e), round(100 * sum(cov) / len(cov))])
    return out


def add_model(D, slug, date, q):
    """The first sale of each month joins the forecast history and the forecast is refitted."""
    if slug == 1811:
        x = [q[k] for k in ('bo', 'le') if k in q]
        n = sum(v[1] for v in x)
        new = {'cow': [num(sum(v[0] * v[1] for v in x) / n), n]} if n >= 8 else {}
    else:
        new = {k: q[k] for k in ('S5', 'S7', 'H5', 'H7') if k in q and q[k][1] >= 20}
    for k, v in new.items():
        m = D['model'][k]
        if m['s'][-1][0][:7] < date[:7]:
            m['s'].append([date, v[0]])
            m['h'] = fit(m['s'])


def add_hist(hist, date, rec, q, keys):
    row = [date, rec] + [round(q[k][0]) if k in q else None for k in keys]
    hist[:] = sorted([r for r in hist if r[0] != date] + [row])[-110:]


def daily(D):
    """Hogs, chicken and eggs: single lines out of three national reports."""
    def hog(t):
        return float(re.search(r'Carcass Base Price.*?([\d.]+)\s*$', t, re.M).group(1))

    def chick(t):
        return float(re.search(r'National Composite Whole\s+[\d.]+\s*-\s*[\d.]+\s+([\d.]+)', t).group(1))

    def egg(t):
        s = t[t.index('Midwest Shell Eggs'):]
        return float(re.search(r'^\s*Large\s+[\d.]+\s*-\s*[\d.]+\s+([\d.]+)', s, re.M).group(1))
    for key, slug, f in (('hog', 2511, hog), ('chick', 3646, chick), ('egg', 2848, egg)):
        yield key, slug, f


# Headlines about other countries' farms and shops; news on imports or tariffs that affect US prices still gets through.
FOREIGN = re.compile(r'Sri Lanka|South Australia|Riverland|Queensland|Ireland|Irish|Scottish|Wales|\\bUK\\b|India\\b|Pakistan|Nigeria|Kenya|Ghana|'
                     r'Philippine|Indonesia|Malaysia|Korea|Vietnam|Bangladesh|Nepal|Namibia|Fiji|Manitoba|Alberta|Hiru News|InDaily|Farmers Guardian', re.I)


def news(D):
    items = {}
    for tag, q in NEWS.items():
        url = 'https://news.google.com/rss/search?' + urllib.parse.urlencode({'q': f'({q}) when:7d', 'hl': 'en-US', 'gl': 'US', 'ceid': 'US:en'})
        for it in ET.fromstring(get(url)).iter('item'):
            link, title = it.findtext('link') or '', it.findtext('title') or ''
            src = it.findtext('source') or ''
            if not link.startswith('https://') or (FOREIGN.search(f'{title} {src}') and not re.search(r'U\.?S\.? |tariff|import', title)):
                continue
            t = re.sub(r'\s+-\s+' + re.escape(src) + r'$', '', title) if src else title
            d = email.utils.parsedate_to_datetime(it.findtext('pubDate')).date().isoformat()
            e = items.setdefault(re.sub(r'\W+', '', t.lower())[:70], dict(d=d, t=t, s=src, u=link, k=[]))
            if tag not in e['k']:
                e['k'].append(tag)
        time.sleep(1)
    if items:
        D['news'] = sorted(items.values(), key=lambda x: x['d'], reverse=True)[:90]


LRP = 'https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/livestock_and_dairy_participation/lrp_{}.zip'


def lrp(D):
    """USDA Livestock Risk Protection: newest expected end value for each weight class and length, from RMA's sales file.
    Fields (0-based): 7 commodity, 11 type, 14 sale date, 15 weeks, 17 expected end value, 21 end date."""
    def date(x):
        for f in ('%Y-%m-%d', '%m/%d/%Y', '%Y%m%d', '%d-%b-%y', '%d-%b-%Y'):
            try:
                return dt.datetime.strptime(x.strip()[:11].strip(), f).date().isoformat()
            except ValueError:
                pass
    types = {f'{s} Weight {n}' for s in ('Steers', 'Heifers') for n in (1, 2)}
    today = dt.date.today()
    g, first = {}, (today - dt.timedelta(days=21)).isoformat()
    for year in {today.year, (today + dt.timedelta(days=190)).year}:      # RMA's year starts July 1
        try:
            z = zipfile.ZipFile(io.BytesIO(get(LRP.format(year))))
        except Exception:
            continue
        for name in z.namelist():
            for line in z.read(name).decode('latin-1').splitlines():
                f = [x.strip() for x in line.split('|')]
                if len(f) < 22 or not f[0][:4].isdigit() or 'feeder' not in f[7].lower() or f[11] not in types:
                    continue
                sale, end = date(f[14]), date(f[21])
                try:
                    weeks, eev = int(float(f[15])), float(f[17])
                except ValueError:
                    continue
                eev = eev / 1000 if eev > 2000 else eev
                if sale and end and first <= sale and eev > 0 and sale > g.get((f[11], weeks), ('',) * 5)[4]:
                    g[f[11], weeks] = (f[11], weeks, end, round(eev, 3), sale)
    if len(g) < 6:
        raise ValueError('too few insurance rows')
    D['lrp'] = [list(v) for _, v in sorted(g.items())]


def main():
    with open(DATA, encoding='utf-8') as f:
        D = json.load(f)
    ok, bad = 0, []
    for slug in STATES + CATTLE + SHEEP:
        try:
            d, t = latest(slug)
            old = D['rep'].get(str(slug), {}).get('d')
            if old and end_iso(d) < end_iso(old):
                raise ValueError(f'posted copy ({d}) is older than the one on file ({old})')
            q = (sheep if slug in SHEEP else cattle)(rows(t))
            if not q:
                raise ValueError('no price rows parsed')
            D['rep'][str(slug)] = dict(D['rep'].get(str(slug), {}), d=d, r=receipts(t), q=q)
            if slug in (1245, 1811):
                add_model(D, slug, end_iso(d), q)
            if slug == 1821:
                add_hist(D['histC'], end_iso(d), receipts(t)[0], q, HIST_C)
            if slug == 1833:
                add_hist(D['histS'], end_iso(d), receipts(t)[0], q, HIST_S)
            ok += 1
        except Exception as e:
            bad.append(f'{slug}: {type(e).__name__}: {e}')
        time.sleep(1)
    for key, slug, f in daily(D):
        try:
            d, t = latest(slug)
            v, iso = f(t), end_iso(d)
            if D['daily'][key] and iso < D['daily'][key][-1][0]:
                raise ValueError(f'posted copy ({d}) is older than the one on file')
            D['daily'][key] = sorted([x for x in D['daily'][key] if x[0] != iso] + [[iso, v]])[-400:]
            ok += 1
        except Exception as e:
            bad.append(f'{slug}: {type(e).__name__}: {e}')
        time.sleep(1)
    try:
        lrp(D)
        ok += 1
    except Exception as e:
        bad.append(f'insurance: {type(e).__name__}: {e}')
    try:
        news(D)
    except Exception as e:
        bad.append(f'news: {type(e).__name__}: {e}')
    D['checked'] = dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes')
    D['failed'] = bad
    with open(DATA + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(D, f, separators=(',', ':'), ensure_ascii=False)
    os.replace(DATA + '.tmp', DATA)
    print(f'{ok} reports refreshed; {len(bad)} failed', *bad, sep='\n  ')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
