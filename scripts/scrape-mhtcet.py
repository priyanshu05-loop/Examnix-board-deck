#!/usr/bin/env python3
"""Scrape MHT CET (PCM) past papers, 2020-2026, every shift, from questions.examside.com
into data/mhtcet-{phy,chem,math}.json (light question index), data/mhtcet/<subj>/*.json
(question/option/solution HTML, loaded on demand) and data/mhtcet/glyphs.svg (the MathJax
glyphs the HTML points at), and register the three streams in data/manifest.json.

Needs pypdf for the answer keys (scripts/requirements.txt). Run locally (not in CI):

    python3 scripts/scrape-mhtcet.py                                  # everything, 2020-2026
    python3 scripts/scrape-mhtcet.py --papers mht-cet-2024-16th-may-morning-shift   # quick test
    python3 scripts/scrape-mhtcet.py --years 2025-2026 --delay 1.5

Everything fetched is cached under .cache/examside/, so a stopped run can be restarted.

Sources:
  * paper list   /past-years/year-wise/jee/mht-cet            (label, slug, date)
  * paper page   /past-years/year-wise/jee/mht-cet/<slug>     (question ids per subject, in order)
  * question pages /.../<slug>/<qid>                          (4 question cards each: stem, options,
                                                               marks, explanation; math is MathJax SVG)
  * paper PDF    pdf.questions.examgoal.com/download/paper/jee/mht-cet/<slug>/en.pdf
                 (answer key; its "Open solution" links give the question id of each Q number)
  * chapter pages /past-years/jee/mht-cet/<subject>/<chapter> (paper label + stem preview per
                 question -> chapter). Unmatched questions get the closest chapter by wording.
"""
import argparse
import collections
import datetime
import hashlib
import html
import importlib.util
import io
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbscrape', os.path.join(HERE, 'scrape-textbook.py'))
tb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tb)
ROOT = tb.ROOT
tb.CACHE_DIR = os.path.join(ROOT, '.cache', 'examside')
tb.UA = 'Mozilla/5.0 (X11; Linux x86_64) BoardDeckCetScraper/1.0'

SITE = 'https://questions.examside.com'
LIST_URL = SITE + '/past-years/year-wise/jee/mht-cet'
CHAPTER_ROOT = SITE + '/past-years/jee/mht-cet'
PDF_URL = 'https://pdf.questions.examgoal.com/download/paper/jee/mht-cet/{slug}/en.pdf'
SHARD_SIZE = 25
OUT_DIR = 'data/mhtcet'

# examside subject -> (stream id, subject key, chapter-page slug, stream metadata)
SUBJECTS = {
    'Physics': ('mhtcet-phy', 'cetp', 'physics', {
        'name': 'Physics', 'code': 'PCM', 'short': 'PHY CET', 'navTitle': 'Physics · MHT CET',
        'title': 'MHT CET Physics (50 Q · 1M each)', 'mins': 45}),
    'Chemistry': ('mhtcet-chem', 'cetc', 'chemistry', {
        'name': 'Chemistry', 'code': 'PCM', 'short': 'CHEM CET', 'navTitle': 'Chemistry · MHT CET',
        'title': 'MHT CET Chemistry (50 Q · 1M each)', 'mins': 45}),
    'Mathematics': ('mhtcet-math', 'cetm', 'mathematics', {
        'name': 'Mathematics', 'code': 'PCM', 'short': 'MATH CET', 'navTitle': 'Mathematics · MHT CET',
        'title': 'MHT CET Mathematics (50 Q · 2M each)', 'mins': 90}),
}
MONTHS = {m: i for i, m in enumerate(
    ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september',
     'october', 'november', 'december'], 1)}


# ---------------------------------------------------------------- fetching

_last = [0.0]


def fetch_bytes(url, name, delay):
    """Cached binary GET (PDFs)."""
    path = os.path.join(tb.CACHE_DIR, 'pdf', name)
    if os.path.exists(path):
        with open(path, 'rb') as f:
            return f.read()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wait = delay - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    body = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': tb.UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
            break
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                raise
            print(f'  retry {url}: {e}', file=sys.stderr)
            time.sleep(3 * (attempt + 1))
    _last[0] = time.time()
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(body)
    os.replace(tmp, path)
    return body


# ---------------------------------------------------------------- html helpers

MJX_RE = re.compile(r'<mjx-container\b.*?</mjx-container>', re.S)


def norm(text):
    return re.sub(r'[^a-z0-9]+', '', text.lower())


def plain(h):
    """Searchable text: math becomes [math]."""
    return tb.to_text(MJX_RE.sub(' [math] ', h))


def preview_key(h):
    """Text of a stem preview without its math, for matching paper pages to chapter pages."""
    return norm(tb.to_text(MJX_RE.sub(' ', h)))


def round_nums(m):
    return re.sub(r'-?\d+\.\d+', lambda n: ('%.1f' % float(n.group(0))).rstrip('0').rstrip('.'), m.group(0))


def compact(h):
    """Shrink examside's MathJax SVG and image markup without changing how it renders."""
    h = h.replace('<!-- HTML_TAG_START -->', '').replace('<!-- HTML_TAG_END -->', '')
    h = re.sub(r' (?:role="img"|focusable="false"|jax="SVG"|overflow="overflow"|aria-hidden="true"'
               r'|stroke="currentColor"|fill="currentColor"|stroke-width="0"'
               r'|data-mjx-texclass="\w*"|xmlns(?::xlink)?="[^"]*")', '', h)
    h = re.sub(r'(?:transform|viewBox|width|height|x|y)="[^"]*"', round_nums, h)
    h = re.sub(r'style="vertical-align: (-?[\d.]+)ex;"', lambda m: 'style="vertical-align:%sex"' % (
        ('%.2f' % float(m.group(1))).rstrip('0').rstrip('.')), h)

    def img(m):
        tag = m.group(0)
        src = re.search(r'\bsrc="([^"]+)"', tag)
        if not src:
            return tag
        url = html.unescape(src.group(1))
        if url.startswith('/'):
            url = SITE + url
        style = re.search(r'\bstyle="([^"]*)"', tag)
        st = 'max-width:100%;height:auto'
        if style and 'max-height' in style.group(1):
            st += ';max-height:40vh'
        return f'<img src="{html.escape(url)}" loading="lazy" referrerpolicy="no-referrer" style="{st}" alt="">'
    h = re.sub(r'<img\b[^>]*>', img, h)
    h = re.sub(r'\s*\n\s*', '\n', h)
    return h.strip()


def blocks(card):
    """(start, end, html) of each server-rendered HTML block of a question card."""
    out = []
    for m in re.finditer(r'<!-- HTML_TAG_START -->(.*?)<!-- HTML_TAG_END -->', card, re.S):
        out.append((m.start(), m.end(), m.group(1)))
    return out


def block_after(bl, pos):
    for s, _, h in bl:
        if s >= pos:
            return h
    return ''


# ---------------------------------------------------------------- examside pages

def paper_links(delay):
    page = tb.fetch(LIST_URL, delay)
    out, seen = [], set()
    for m in re.finditer(r'<h3 class="yw-paper-title[^"]*"><a href="/past-years/year-wise/jee/mht-cet/([\w-]+)"[^>]*>'
                         r'(.*?)</a></h3>\s*<div class="yw-paper-date[^"]*">([^<]*)</div>', page, re.S):
        slug, label, when = m.group(1), tb.to_text(m.group(2)), m.group(3).strip()
        if slug in seen:
            continue
        seen.add(slug)
        try:
            date = datetime.datetime.strptime(when, '%a, %b %d, %Y %I:%M %p').date()
        except ValueError:
            date = None
        lm = re.search(r'MHT CET (\d{4}) (\d+)\w* (\w+)\s+(Morning|Evening|Afternoon)?', label)
        if not date and lm and lm.group(3).lower()[:3] in [k[:3] for k in MONTHS]:
            mon = [v for k, v in MONTHS.items() if k[:3] == lm.group(3).lower()[:3]][0]
            date = datetime.date(int(lm.group(1)), mon, int(lm.group(2)))
        if not date:
            print(f'  no date for {slug} ({label!r}), skipped', file=sys.stderr)
            continue
        shift = 'Morning' if 'morning' in label.lower() else 'Evening' if 'evening' in label.lower() else ''
        out.append({'slug': slug, 'label': label, 'date': date.isoformat(), 'year': date.year, 'shift': shift,
                    'url': f'{LIST_URL}/{slug}'})
    return out


def year_label(p):
    d = datetime.date.fromisoformat(p['date'])
    s = f'{d.year} · {d.day} {d.strftime("%b")}'
    return s + (f' · {p["shift"]}' if p['shift'] else '')


def paper_qids(slug, delay):
    """{subject: [(qid, preview_html), ...]} in on-page order."""
    page = tb.fetch(f'{LIST_URL}/{slug}', delay)
    out = collections.OrderedDict()
    for m in re.finditer(r'<section class="yp-group[^"]*" id="subject-\d+"><h2 class="section-title">([^<]+)', page):
        subj = m.group(1).strip()
        sec, _ = tb.balanced(page, m.start(), 'section')
        rows = []
        for r in re.finditer(r'<a class="preview-row" href="/past-years/year-wise/jee/mht-cet/[\w-]+/([\w-]+)">.*?'
                             r'<div class="preview-body">(.*?)</div>', sec, re.S):
            rows.append((r.group(1), r.group(2)))
        out[subj] = rows
    return out


def parse_cards(page, glyphs):
    """Every question card on a question page -> {qid: card}; collects MathJax glyph paths."""
    gc = re.search(r'<svg[^>]*id="MJX-SVG-global-cache"[^>]*>(.*?)</svg>', page, re.S)
    if gc:
        for g in re.finditer(r'<path id="(MJX-[^"]+)" d="([^"]*)"\s*/?>(?:</path>)?', gc.group(1)):
            glyphs.setdefault(g.group(1), g.group(2))
    cards = {}
    for m in re.finditer(r'<div class="question-component card"[^>]*data-qid="([\w-]+)"[^>]*data-type="([\w-]+)"', page):
        card, _ = tb.balanced(page, m.start(), 'div')
        bl = blocks(card)
        body = card.find('class="q-body"')
        prompt = block_after(bl, body) if body >= 0 else (bl[0][2] if bl else '')
        opts = []
        for om in re.finditer(r'data-option="(\d+)"', card):
            opts.append(block_after(bl, om.end()))
        ex = re.search(r'>Explanation</h2>', card)
        sol = block_after(bl, ex.end()) if ex else ''
        mk = re.search(r'marks-plus">\+([\d.]+)', card)
        cards[m.group(1)] = {
            'type': m.group(2),
            'marks': float(mk.group(1)) if mk else 1.0,
            'prompt': prompt,
            'options': opts,
            'solution': sol,
        }
    return cards


def answer_key(slug, delay, expected_qids):
    """{qid: answer} from the PDF only when its key numbering matches the paper order."""
    try:
        import pypdf  # noqa: PLC0415
    except ImportError:
        sys.exit('pypdf is needed for answer keys: pip install -r scripts/requirements.txt (or use --no-pdf)')
    try:
        data = fetch_bytes(PDF_URL.format(slug=slug), slug + '.pdf', delay)
        reader = pypdf.PdfReader(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        print(f'  {slug}: PDF unavailable ({e})', file=sys.stderr)
        return {}
    qids, text, in_key = [], [], False
    for page in reader.pages:
        for a in page.get('/Annots') or []:
            uri = a.get_object().get('/A', {}).get('/URI', '')
            m = re.search(r'/past-years/jee/question/([\w-]{6,24})\?', str(uri))
            if m and (not qids or qids[-1] != m.group(1)):
                qids.append(m.group(1))
        t = page.extract_text() or ''
        key_heading = re.search(r'(?im)^\s*Answer Key\s*$', t)
        if key_heading:
            in_key = True
            t = t[key_heading.start():]
        if in_key:
            text.append(t)
    key = {}
    for m in re.finditer(r'(?<![\d.])(\d{1,3})\.\s+([A-D](?:\s*,\s*[A-D])*|-?\d+(?:\.\d+)?(?:\s*(?:-|to)\s*-?\d+(?:\.\d+)?)?)(?=\s|$)',
                         '\n'.join(text)):
        key.setdefault(int(m.group(1)), m.group(2).replace(' ', ''))
    # Some question ids can repeat in the link list (QR + text link); keep first-seen order.
    seen, order = set(), []
    for q in qids:
        if q not in seen:
            seen.add(q)
            order.append(q)
    if not key:
        print(f'  {slug}: no answer key found in PDF', file=sys.stderr)
        return {}
    if order != expected_qids:
        print(f'  {slug}: PDF question-link order does not match paper page; answer key left unmapped', file=sys.stderr)
        return {}
    expected_numbers = set(range(1, len(expected_qids) + 1))
    if set(key) != expected_numbers:
        print(f'  {slug}: PDF key has {len(key)} answers for {len(expected_qids)} questions; missing answers remain unmapped',
              file=sys.stderr)
        if not set(key).issubset(expected_numbers):
            return {}
    return {order[n - 1]: answer for n, answer in key.items()}


def chapter_lists(delay):
    """{examside subject: [(slug, title), ...]} in syllabus order."""
    out = {}
    for subj, (_, _, cslug, _) in SUBJECTS.items():
        page = tb.fetch(f'{CHAPTER_ROOT}/{cslug}', delay)
        chs, seen = [], set()
        for m in re.finditer(rf'<a [^>]*href="/past-years/jee/mht-cet/{cslug}/([\w-]+)"[^>]*>(.*?)</a>', page, re.S):
            t = re.search(r'class="cc-title[^"]*">(.*?)</span>', m.group(2), re.S)
            slug, title = m.group(1), tb.to_text(t.group(1) if t else re.sub(r'<svg.*?</svg>', '', m.group(2), flags=re.S))
            if slug in seen or not title:
                continue
            seen.add(slug)
            chs.append((slug, re.sub(r'\s*\d+\s*(?:questions?|Qs?)?\s*$', '', title, flags=re.I).strip() or slug))
        out[subj] = chs
    return out


def chapter_index(subj, chs, delay):
    """{normalized stem: chapter slug} from every chapter page of a subject."""
    cslug = SUBJECTS[subj][2]
    idx = {}
    for slug, _ in chs:
        page = tb.fetch(f'{CHAPTER_ROOT}/{cslug}/{slug}', delay)
        for m in re.finditer(r'<a class="preview-row"[^>]*>.*?<div class="preview-body">(.*?)</div>\s*'
                             r'<div class="preview-meta">(.*?)</div>', page, re.S):
            key = preview_key(m.group(1))
            if key:
                idx.setdefault(key, slug)
    return idx


# ---------------------------------------------------------------- chapter similarity fallback

STOP = set(('the and for that with this from which are was its into than then when what will has have '
            'following given find value correct statement option options math let').split())


def tokens(text):
    return [w for w in re.findall(r'[a-z]{3,}', text.lower()) if w not in STOP]


class ChapterIndex:
    """TF-IDF vector per chapter, trained on the questions whose chapter is known."""

    def __init__(self, docs):
        df = collections.Counter()
        for _, text in docs:
            df.update(set(tokens(text)))
        self.idf = {w: math.log(len(docs) / (1 + c)) for w, c in df.items()} if docs else {}
        raw = collections.defaultdict(collections.Counter)
        for ch, text in docs:
            raw[ch].update(tokens(text))
        self.vec = {ch: self._norm(tf) for ch, tf in raw.items()}

    def _norm(self, tf):
        v = {w: (1 + math.log(c)) * self.idf.get(w, 0) for w, c in tf.items()}
        n = math.sqrt(sum(x * x for x in v.values())) or 1
        return {w: x / n for w, x in v.items()}

    def predict(self, text):
        q = self._norm(collections.Counter(tokens(text)))
        best, score = None, -1.0
        for ch, v in self.vec.items():
            sc = sum(x * v.get(w, 0) for w, x in q.items())
            if sc > score:
                best, score = ch, sc
        return best


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--years', default='2020-2026', help='e.g. 2020-2026 or 2024')
    ap.add_argument('--papers', default='', help='comma-separated paper slugs (quick test)')
    ap.add_argument('--delay', type=float, default=1.0)
    ap.add_argument('--no-pdf', action='store_true', help='skip answer keys')
    ap.add_argument('--no-chapters', action='store_true', help='skip chapter pages (similarity only)')
    args = ap.parse_args()
    y = [int(x) for x in args.years.split('-')]
    first, last = y[0], y[-1]

    papers = [p for p in paper_links(args.delay) if first <= p['year'] <= last]
    if args.papers:
        want = {s.strip() for s in args.papers.split(',') if s.strip()}
        papers = [p for p in papers if p['slug'] in want]
    papers.sort(key=lambda p: (p['date'], p['shift']))
    per_year = collections.Counter(p['year'] for p in papers)
    print(f'{len(papers)} papers:', dict(sorted(per_year.items())), flush=True)

    glyphs = {}
    items = collections.defaultdict(list)   # examside subject -> [(paper, q)]
    archive = collections.defaultdict(list)
    no_key = collections.Counter()
    for i, p in enumerate(papers, 1):
        subjects = paper_qids(p['slug'], args.delay)
        all_qids = [q for rows in subjects.values() for q, _ in rows]
        key = {} if args.no_pdf else answer_key(p['slug'], args.delay, all_qids)
        cards, n_total = {}, 0
        for qid in all_qids:
            if qid not in cards:
                cards.update(parse_cards(tb.fetch(f'{LIST_URL}/{p["slug"]}/{qid}', args.delay), glyphs))
        counts = []
        for subj, rows in subjects.items():
            if subj not in SUBJECTS:
                print(f'  {p["slug"]}: unknown subject {subj!r} skipped', file=sys.stderr)
                continue
            for n, (qid, preview) in enumerate(rows, 1):
                c = cards.get(qid)
                if not c:
                    print(f'  {p["slug"]}: question {qid} not found', file=sys.stderr)
                    continue
                items[subj].append((p, dict(c, qid=qid, q_num=n, preview=preview, answer=key.get(qid))))
                n_total += 1
                if key.get(qid) is None:
                    no_key[subj] += 1
            counts.append(f'{subj[:4]} {len(rows)}')
            archive[subj].append({
                'paper': f'MHT CET {year_label(p)} Shift',
                'year': year_label(p),
                'paper_date': p['date'],
                'shift': p['shift'],
                'format': f'{len(rows)} MCQs · solutions on examside · PDF with answer key',
                'url': p['url'],
                'pdf': PDF_URL.format(slug=p['slug']),
            })
        print(f'[{i}/{len(papers)}] {p["label"]}: {", ".join(counts)}; key {len(key)}/{len(all_qids)}', flush=True)

    # chapters
    chs = {} if args.no_chapters else chapter_lists(args.delay)
    stats = collections.Counter()
    by_stream = {}
    for subj, rows in items.items():
        stream, skey, _, meta = SUBJECTS[subj]
        clist = chs.get(subj, [])
        cidx = chapter_index(subj, clist, args.delay) if clist else {}
        slug_title = dict(clist)
        found = {}
        for p, q in rows:
            ch = cidx.get(preview_key(q['preview'])) if preview_key(q['preview']) else None
            if ch:
                found[q['qid']] = ch
        sim = ChapterIndex([(found[q['qid']], plain(q['prompt']) + ' ' + plain(q['solution'])[:600])
                            for _, q in rows if q['qid'] in found])
        for p, q in rows:
            ch = found.get(q['qid'])
            if ch:
                stats[subj + ' page'] += 1
            else:
                ch = sim.predict(plain(q['prompt']) + ' ' + plain(q['solution'])[:600]) if sim.vec else None
                stats[subj + (' similarity' if ch else ' none')] += 1
            q['chapter_slug'] = ch or 'general'
        used = collections.Counter(q['chapter_slug'] for _, q in rows)
        order = [s for s, _ in clist if s in used] + sorted(s for s in used if s not in slug_title)
        ch_id = {s: f'{skey}-{n:02d}' for n, s in enumerate(order, 1)}
        by_stream[stream] = (subj, rows, order, ch_id, slug_title)

    os.makedirs(os.path.join(ROOT, OUT_DIR), exist_ok=True)
    for stream, (subj, rows, order, ch_id, slug_title) in by_stream.items():
        write_stream(stream, subj, rows, order, ch_id, slug_title, archive[subj], papers)
    if glyphs:
        merge_glyphs(glyphs)
    print('chapters:', dict(stats))
    print('questions without answer key:', dict(no_key) or 0)


def merge_glyphs(glyphs):
    path = os.path.join(ROOT, OUT_DIR, 'glyphs.svg')
    if os.path.exists(path):
        old = open(path, encoding='utf8').read()
        for g in re.finditer(r'<path id="([^"]+)" d="([^"]*)"', old):
            glyphs.setdefault(g.group(1), g.group(2))
    body = ''.join(f'<path id="{k}" d="{v}"/>' for k, v in sorted(glyphs.items()))
    with open(path, 'w', encoding='utf8') as f:
        f.write('<svg xmlns="http://www.w3.org/2000/svg" style="display:none" aria-hidden="true">'
                f'<defs>{body}</defs></svg>\n')
    print(f'wrote {OUT_DIR}/glyphs.svg: {len(glyphs)} glyphs')


def signature(q):
    """Same question in two papers: same text and same math glyph sequence."""
    uses = ''.join(re.findall(r'href="#(MJX-[^"]+)"', q['prompt']))
    return hashlib.sha1((norm(plain(q['prompt'])) + '|' + uses).encode()).hexdigest()


def write_stream(stream, subj, rows, order, ch_id, slug_title, archive, papers):
    _, skey, _, meta = SUBJECTS[subj]
    qs = []
    for p, q in rows:
        opts = q['options']
        letters = 'ABCD'
        ans = q['answer'] or ''
        correct = letters.index(ans) if len(ans) == 1 and ans in letters and letters.index(ans) < len(opts) else -1
        is_mcq = len(opts) >= 2
        prompt_html = compact(q['prompt'])
        if not is_mcq and ans:
            q['solution'] = f'<p><strong>Answer: {html.escape(ans)}</strong></p>' + q['solution']
        qs.append({
            'uid': f'{skey}-{q["qid"]}',
            'year': year_label(p),
            'paper_date': p['date'],
            'paper_label': p['label'],
            'paper_url': f'{p["url"]}/{q["qid"]}',
            'source_name': 'ExamSIDE',
            'q_num': f'Q{q["q_num"]}',
            'q_order': q['q_num'],
            'marks': int(q['marks']) if q['marks'] == int(q['marks']) else q['marks'],
            'is_mcq': is_mcq,
            'prompt_text': plain(q['prompt']),
            'options': [plain(o) or f'Option {letters[i]}' for i, o in enumerate(opts)] if is_mcq else [],
            'correct_idx': correct if is_mcq else -1,
            'chapter_id': ch_id[q['chapter_slug']],
            'section_id': 'mcq',
            '_html': {
                'prompt_html': f'<div class="html_text cet-html">{prompt_html}</div>',
                'options_html': [compact(o) for o in opts] if is_mcq else [],
                'solution_html': f'<div class="html_text cet-html">{compact(q["solution"])}</div>' if q['solution'] else '',
            },
            '_sig': signature(q),
        })

    # repeats across shifts
    groups = collections.defaultdict(set)
    for q in qs:
        groups[q['_sig']].add(q['year'])
    for q in qs:
        years = groups[q['_sig']] - {q['year']}
        q['repeat_years'] = sorted(years)
        q['repeat_count'] = len(years) + 1

    # html shards: per chapter, newest first, SHARD_SIZE each
    shard_dir = os.path.join(ROOT, OUT_DIR, skey)
    if os.path.isdir(shard_dir):
        shutil.rmtree(shard_dir)
    os.makedirs(shard_dir)
    by_ch = collections.defaultdict(list)
    for q in qs:
        by_ch[q['chapter_id']].append(q)
    for ch, lst in by_ch.items():
        lst.sort(key=lambda q: (q['paper_date'], q['paper_label'], -q['q_order']), reverse=True)
        for n in range(0, len(lst), SHARD_SIZE):
            rel = f'{OUT_DIR}/{skey}/{ch}-{n // SHARD_SIZE + 1}.json'
            chunk = {}
            for q in lst[n:n + SHARD_SIZE]:
                q['html_shard'] = rel
                chunk[q['uid']] = q.pop('_html')
            with open(os.path.join(ROOT, rel), 'w', encoding='utf8') as f:
                json.dump(chunk, f, ensure_ascii=False, separators=(',', ':'))
    for q in qs:
        q.pop('_sig', None)
    qs.sort(key=lambda q: (q['paper_date'], q['paper_label'], -q['q_order']), reverse=True)
    for q in qs:
        q.pop('q_order', None)

    # chapter meta + strategy
    cnt = collections.Counter(q['chapter_id'] for q in qs)
    n_papers = len({q['paper_label'] for q in qs}) or 1
    title_of = {ch_id[s]: slug_title.get(s, s.replace('-', ' ').title()) for s in order}
    meta_rows = []
    for n, s in enumerate(order, 1):
        cid = ch_id[s]
        reps = sum(1 for q in qs if q['chapter_id'] == cid and q['repeat_count'] > 1)
        meta_rows.append({'id': cid, 'title': f'{n}. {title_of[cid]}',
                          'marks': f'{cnt[cid] / n_papers:.1f} Q/shift',
                          'roi': f'{cnt[cid]} PYQs' + (f' · {reps} repeats' if reps else '')})
    top = [cid for cid, _ in cnt.most_common()]
    mark = qs[0]['marks'] if qs else 1
    strategy = [
        {'slot': 'Highest weightage', 'dist': ', '.join(title_of[c] for c in top[:4]),
         'tip': 'About a third of each shift comes from these chapters. Drill them first.'},
        {'slot': 'Steady scorers', 'dist': ', '.join(title_of[c] for c in top[4:9]),
         'tip': 'Asked in almost every shift; one or two questions each.'},
        {'slot': 'Exam pattern', 'dist': f'50 MCQs · {mark}M each · no negative marking · {meta["mins"]} min',
         'tip': 'Attempt every question: a wrong answer costs nothing.'},
    ]
    years = sorted({p['year'] for p in papers})
    yr = f'{years[0]}–{years[-1]}' if years else ''
    data = {
        'id': stream, 'group': 'mhtcet', 'name': meta['name'], 'code': meta['code'], 'short': meta['short'],
        'papersCount': n_papers, 'yearRange': f'{yr} · all shifts',
        'tagline': f'MHT CET {meta["name"]}: every {yr} shift from ExamSIDE, chapter-mapped, with answer keys and full solutions.',
        'defaultSubj': skey, 'defaultCh': top[0] if top else f'{skey}-01',
        'sections': [['mcq', f'Multiple Choice ({mark}M each, no negative marking)', '50 MCQs']],
        'archiveTitle': f'MHT CET {meta["name"]} · Shift Archive',
        'archiveSub': f'Every {yr} MHT CET shift on ExamSIDE, with free PDF answer keys.',
        'archiveRows': sorted(archive, key=lambda r: (r['paper_date'], r['shift']), reverse=True),
        'slotStrategy': strategy,
        'examMinutes': meta['mins'],
        'htmlShards': True,
        'glyphsUrl': f'{OUT_DIR}/glyphs.svg',
        'subjects': {skey: {'stream': stream, 'code': meta['short'], 'title': meta['title'],
                            'navTitle': meta['navTitle'], 'meta': meta_rows, 'questions': qs}},
    }
    rel = f'data/{stream}.json'
    tmp = os.path.join(ROOT, rel + '.tmp')
    with open(tmp, 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, os.path.join(ROOT, rel))

    man_path = os.path.join(ROOT, 'data', 'manifest.json')
    man = json.load(open(man_path, encoding='utf8'))
    entry = {k: data[k] for k in ('id', 'group', 'name', 'code', 'short', 'papersCount', 'yearRange', 'tagline',
                                  'defaultSubj', 'defaultCh')}
    entry.update({
        'questionCount': len(qs),
        'repeatCount': sum(1 for q in qs if q['repeat_count'] > 1),
        'mcqCount': sum(1 for q in qs if q['is_mcq']),
        'subLabels': [meta['title']],
        'dataUrl': rel,
        'uids': [q['uid'] for q in qs],
        'mcqUids': {q['uid']: q['correct_idx'] for q in qs if q['is_mcq']},
    })
    man['streams'] = [s for s in man['streams'] if s['id'] != stream]
    man['streams'].append(entry)
    rank = {'mhtcet-phy': 0, 'mhtcet-chem': 1, 'mhtcet-math': 2}
    man['streams'].sort(key=lambda s: (s.get('group') == 'mhtcet', rank.get(s['id'], 0)))
    with open(man_path, 'w', encoding='utf8') as f:
        f.write(json.dumps(man, ensure_ascii=False))
    print(f'[{stream}] wrote {rel}: {len(qs)} questions, {len(order)} chapters, {len(by_ch)} chapter shard groups')


if __name__ == '__main__':
    main()
