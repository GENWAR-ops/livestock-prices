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


def pdf_text(url):
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, 'r.pdf')
        with open(p, 'wb') as f:
            f.write(get(url))
        return subprocess.run(['pdftotext', '-layout', p, '-'], check=True, capture_output=True, text=True).stdout


WEEKLY = 'https://agriculture.mo.gov/Market/pdf/weeklysummary.pdf'       # Missouri Department of Agriculture
MON = {m: i for i, m in enumerate('Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(), 1)}


def newer(old, d):
    """Refuse a posted copy older than the one on file."""
    if old and d < old:
        raise ValueError(f'posted copy ({d}) is older than the one on file ({old})')


def futures(D, t):
    """Feeder cattle closes from the state's weekly summary: the last day of the week with a price."""
    m = re.search(r'Jefferson City.*?([A-Z][a-z]{2} \d{1,2}, \d{4})', t)
    head = dt.datetime.strptime(m.group(1), '%b %d, %Y').date()
    fri = head - dt.timedelta(days=(head.weekday() - 4) % 7)
    blk = t[t.index('Fdr Cattle'):]
    blk = blk[:blk.index('Milk')]
    table = []
    for line in blk.splitlines():
        r = re.search(r'\b(' + '|'.join(MON) + r')\s+((?:(?:\d+\.\d+|-{2,})\s+){4}(?:\d+\.\d+|-{2,}))\s*$', line)
        if r:
            table.append((MON[r.group(1)], [None if '-' in x else float(x) for x in r.group(2).split()]))
    day = max(i for _, v in table for i in range(5) if v[i] is not None)
    d = (fri - dt.timedelta(days=4 - day)).isoformat()
    out, y, last = {}, int(d[:4]), int(d[5:7])
    for mo, v in table:
        if mo < last:
            y += 1
        last = mo
        if v[day] is not None:
            out[f'{y}-{mo:02d}'] = v[day]
    if len(out) < 4 or not all(80 < x < 800 for x in out.values()):
        raise ValueError(f'feeder futures not read: {out}')
    newer(D['fut']['d'], d)
    D['fut'] = {'d': d, 'feeder': out}


def pigs(D, t):
    s = t[t.index('NATIONAL DIRECT DELIVERED FEEDER PIG REPORT'):]
    d = dt.datetime.strptime(re.search(r'(\d\d/\d\d/\d\d)\s+Receipts', s).group(1), '%m/%d/%y').date().isoformat()
    line = r'([\d,]+) head,\s+([\d.]+)-([\d.]+), weighted.*?average\s+(\d+\.\d+)'
    a = re.search(r'\bCash:\s+' + line, s[:1500], re.S)
    b = re.search(r'Feeder pigs 40 pounds basis: Cash\s+' + line, s[:3000], re.S)
    rows = [[n, *map(float, m.group(2, 3, 4)), int(m.group(1).replace(',', ''))]
            for n, m in (('Weaned pigs, cash', a), ('Feeder pigs, 40 lb, cash', b))]
    if not all(r[1] <= r[3] <= r[2] for r in rows):
        raise ValueError(f'feeder pigs not read: {rows}')
    newer(D['pigs']['d'], d)
    D['pigs'] = {'d': d, 'rows': rows}


def on_feed(D, t):
    """Cattle on Feed appears in the state summary once a month; other weeks keep the last one."""
    if not re.search(r'Cattle on Feed (Up|Down|Unchanged)', t):
        return
    s = ' '.join(re.sub(r'\s{6,}.*', '', x).strip() for x in t[re.search(r'Cattle on Feed (Up|Down|Unchanged)', t).start():].splitlines()[:30])
    a = re.search(r'totaled ([\d.]+) million head on ([A-Z][a-z]+) 1, (\d{4})', s)
    b = re.search(r'was (\d+) percent (below|above)', s)
    c = re.search(r'Placements in feedlots during ([A-Z][a-z]+) totaled ([\d.]+) million head, (\d+) percent (below|above)', s)
    if not (a and b and c):
        raise ValueError('cattle on feed text not read')
    word = {'below': 'down', 'above': 'up'}
    month = dt.datetime.strptime(f'{a.group(2)} {a.group(3)}', '%B %Y').date()
    tail = {'down': 'Smaller supplies support feeder prices.', 'up': 'Larger supplies weigh on feeder prices.'}[word[b.group(2)]]
    if month.isoformat() < D.get('cof', ''):
        return
    if month.isoformat() == D.get('cof'):
        return
    m = re.search(r'Jefferson City.*?([A-Z][a-z]{2} \d{1,2}, \d{4})', t)
    head = dt.datetime.strptime(m.group(1), '%b %d, %Y').date()
    d = (head - dt.timedelta(days=(head.weekday() - 4) % 7)).isoformat()      # USDA releases it on a Friday
    sign = '−' if c.group(4) == 'below' else '+'
    D['facts'][0] = {'n': f'{a.group(1)} million', 't': f'cattle on feed {a.group(2)} 1, {word[b.group(2)]} {b.group(1)}% from a year ago. {tail}',
                     's': 'USDA Cattle on Feed', 'd': d}
    D['facts'][1] = {'n': f'{sign}{c.group(3)}%', 't': f'cattle placed on feed in {c.group(1)}, against a year ago.', 's': 'USDA Cattle on Feed', 'd': d}
    D['cof'] = month.isoformat()


def hay(D):
    t = pdf_text(REPORT.format(2929))
    d = dt.datetime.strptime(re.search(r'(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) ([A-Z][a-z]{2} \d{1,2}, \d{4})', t).group(1), '%b %d, %Y').date().isoformat()
    out, cur = {}, None
    for line in t.splitlines():
        h = re.match(r'\s*(Alfalfa|Mixed Grass) - ([A-Za-z/]+) \((?:Ask|Bid|Trade)?/?Per (Ton|Bale)\)', line)
        if h:
            g = h.group(2).split('/')
            g = ' to '.join(sorted(g, key=['Utility', 'Fair', 'Good', 'Premium', 'Supreme'].index) if {*g} <= {'Utility', 'Fair', 'Good', 'Premium', 'Supreme'} else g)
            cur = f'{h.group(1).capitalize()}, {g.lower()}' if h.group(3) == 'Ton' else None
        elif re.match(r'\s*[A-Z][A-Za-z ]+ - .*\(', line):
            cur = None
        elif cur:
            r = re.search(r'\s(\d+\.\d\d)(?:-(\d+\.\d\d))?\s', line + ' ')
            if r:
                lo, hi = float(r.group(1)), float(r.group(2) or r.group(1))
                o = out.get(cur, (lo, hi))
                out[cur] = (min(lo, o[0]), max(hi, o[1]))
    if len(out) < 3 or not all(20 <= a <= b <= 900 for a, b in out.values()):
        raise ValueError(f'hay not read: {out}')
    newer(D['hay']['d'], d)
    D['hay'] = {'d': d, 'rows': [[k, *v] for k, v in out.items()]}


def corn(D):
    t = pdf_text(REPORT.format(2932))
    d = dt.datetime.strptime(re.search(r'Grain Report for (\d{1,2}/\d{1,2}/\d{4})', t).group(1), '%m/%d/%Y').date().isoformat()
    s = t[t.index('Yellow Corn (Bulk)'):t.index('Sorghum (Bulk)')]
    rows = []
    for name, pat in (('Corn, Kansas City', r'Kansas City'), ('Corn, St. Louis', r'St\. Louis[A-Za-z ]*?'), ('Corn, central Missouri', r'Central'),
                      ('Corn, southeast Missouri', r'Southeast Missouri')):
        m = re.search(r'^\s*' + pat + r'\s+Bid\s.*?\s(\d\.\d{4})(?:-(\d\.\d{4}))?\s', s, re.M)
        if m:
            rows.append([name, round(float(m.group(1)), 2), round(float(m.group(2) or m.group(1)), 2)])
    if len(rows) < 3 or not all(1 < a <= b < 15 for _, a, b in rows):
        raise ValueError(f'corn not read: {rows}')
    newer(D['corn']['d'], d)
    D['corn'] = {'d': d, 'rows': rows}


def boxed(D):
    r = json.loads(get('https://mpr.datamart.ams.usda.gov/services/v1.1/reports/2453/Current%20Cutout%20Values?lastReports=8'))['results']
    p = sorted((dt.datetime.strptime(x['report_date'], '%m/%d/%Y').date(), float(x['choice_600_900_current'])) for x in r)
    d, v = p[-1]
    ago = [x for x in p if x[0] <= d - dt.timedelta(days=7)]
    if not ago or not 100 < v < 900:
        raise ValueError('boxed beef not read')
    c = v - ago[-1][1]
    newer(D['facts'][2]['d'], d.isoformat())
    D['facts'][2] = {'n': f'${v:.2f}', 't': f'Choice boxed beef per cwt, {"up" if c >= 0 else "down"} ${abs(c):.2f} on the week. It sets what packers can pay for finished cattle.',
                     's': 'USDA', 'd': d.isoformat()}


def farm_copy(D):
    """farm.json: a copy of public figures the owner's own models download each day. EIA, FRED and USDA's outlook files refuse
    GitHub's servers, so this is the only automatic source for fuel and the USDA outlook."""
    with open(os.path.join(os.path.dirname(DATA), 'farm.json'), encoding='utf-8') as f:
        F = json.load(f)
    for k, lo, hi in (('diesel', 1, 15), ('gas', 1, 12)):
        if F.get(k):
            d, p = F[k][-1]
            if lo < p < hi and d >= D['fuel'][k]['d']:
                D['fuel'][k] = {'p': p, 'd': d, 's': 'EIA, Midwest'}
    by = D['ers'].setdefault('by', {})
    for k, s in (F.get('outlook') or {}).items():
        if k in ('fed', 'hog', 'chick', 'turkey', 'egg') and s['d'] >= by.get(k, {}).get('d', '') and len(s['q']) == len(s['v']) >= 5:
            base = D['ers']
            old = dict(zip(base['q'][:base['from_']], base[k]))
            same = [(old[q], v) for q, v in list(zip(s['q'], s['v']))[:s['from_']] if q in old]
            if not all(abs(a - b) <= .1 * a for a, b in same):
                raise ValueError(f'outlook for {k} does not match the quarters already on file')
            by[k] = {x: s[x] for x in ('d', 'q', 'v', 'from_')}
    return F


def drought(D, F):
    """Missouri's share in severe drought or worse; the newer of the Drought Monitor's own service and the farm copy."""
    now, year = dt.date.today(), None
    rows = [r for r in (F or {}).get('drought', [])]
    try:
        u = ('https://usdmdataservices.unl.edu/api/StateStatistics/GetDroughtSeverityStatisticsByAreaPercent?aoi=29&startdate='
             f'{(now - dt.timedelta(days=400)):%-m/%-d/%Y}&enddate={now:%-m/%-d/%Y}&statisticsType=1')
        L = [x.strip().split(',') for x in get(u).decode().splitlines()]
        i, j = L[0].index('MapDate'), L[0].index('D2')
        rows += [[f'{x[i][:4]}-{x[i][4:6]}-{x[i][6:8]}', None, float(x[j])] for x in L[1:] if len(x) > j]
    except Exception:
        if not rows:
            raise
    rows.sort(key=lambda r: r[0])
    d, _, v = rows[-1]
    ago = (dt.date.fromisoformat(d) - dt.timedelta(days=364)).isoformat()
    past = [r for r in rows if r[0] <= ago]
    newer(D['facts'][3]['d'], d)
    tail = '' if not past else f', {"unchanged from" if round(v) == round(past[-1][2]) else "up from" if v > past[-1][2] else "down from"} {past[-1][2]:.0f}% a year ago'
    D['facts'][3] = {'n': f'{v:.0f}%', 't': f'of Missouri in severe drought or worse{tail}. Short grass and hay can force early selling.', 's': 'U.S. Drought Monitor', 'd': d}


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
    weekly, copy = [], []

    def state(f):
        if not weekly:
            weekly.append(pdf_text(WEEKLY))
        f(D, weekly[0])
    for name, f in (('feeder futures', lambda: state(futures)), ('feeder pigs', lambda: state(pigs)), ('cattle on feed', lambda: state(on_feed)),
                    ('hay', lambda: hay(D)), ('corn', lambda: corn(D)), ('boxed beef', lambda: boxed(D)),
                    ('fuel and outlook', lambda: copy.append(farm_copy(D))), ('drought', lambda: drought(D, copy[0] if copy else None))):
        try:
            f()
            ok += 1
        except Exception as e:
            bad.append(f'{name}: {type(e).__name__}: {e}')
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
