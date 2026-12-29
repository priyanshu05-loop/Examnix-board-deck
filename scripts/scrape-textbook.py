#!/usr/bin/env python3
"""Scrape Shaalaa textbook (Balbharati) back-exercise questions + solutions into
data/<stream>-textbook.json and register it in data/manifest.json.

Standard library only. Run locally (not in CI):

    python3 scripts/scrape-textbook.py --stream all          # phy, chem, bio, math (HSC 12)
    python3 scripts/scrape-textbook.py --stream ssc          # ssc-math, ssc-sci (SSC 10)
    python3 scripts/scrape-textbook.py --stream sst          # ssc-hist, ssc-geog (SSC 10)
    python3 scripts/scrape-textbook.py --stream phy
    python3 scripts/scrape-textbook.py --stream phy --chapters 1,2 --no-solutions   # quick test

Pages are cached under .cache/shaalaa/ so re-runs are incremental and polite.
"""
import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, '.cache', 'shaalaa')
BASE = 'https://www.shaalaa.com'
UA = 'Mozilla/5.0 (X11; Linux x86_64) BoardDeckTextbookScraper/1.0'

# Book index page(s) per stream. A book's chapter N becomes chapter id <subj>-(N+ch_offset);
# subj defaults to the stream id.
TB = BASE + '/textbook-solutions/balbharati-solutions-'
BOOKS = {
    'phy': {
        'title': 'Balbharati Physics Std 12 · Textbook Solutions',
        'books': [{'url': TB + 'physics-english-standard-12-maharashtra-state-board_194', 'ch_offset': 0}],
    },
    'chem': {
        'title': 'Balbharati Chemistry Std 12 · Textbook Solutions',
        'books': [{'url': TB + 'chemistry-english-standard-12-maharashtra-state-board_239', 'ch_offset': 0}],
    },
    'bio': {
        'title': 'Balbharati Biology Std 12 · Textbook Solutions',
        'books': [{'url': TB + 'biology-english-standard-12-maharashtra-state-board_203', 'ch_offset': 0}],
    },
    'math': {
        'title': 'Balbharati Mathematics & Statistics Std 12 (Part 1 + 2) · Textbook Solutions',
        'books': [
            {'url': TB + 'mathematics-and-statistics-1-arts-and-science-english-standard-12-maharashtra-state-board_196', 'ch_offset': 0},
            {'url': TB + 'mathematics-and-statistics-2-arts-and-science-english-standard-12-maharashtra-state-board_198', 'ch_offset': 7},
        ],
    },
    # SSC Class 10 (Maharashtra State Board, English medium)
    'ssc-math': {
        'title': 'Balbharati Mathematics Std 10 (Algebra + Geometry) · Textbook Solutions',
        'books': [
            {'url': TB + 'algebra-mathematics-1-english-standard-10-maharashtra-state-board_52', 'ch_offset': 0, 'subj': 'alg'},
            {'url': TB + 'geometry-mathematics-2-english-standard-10-maharashtra-state-board_50', 'ch_offset': 0, 'subj': 'geo'},
        ],
    },
    'ssc-sci': {
        'title': 'Balbharati Science & Technology Std 10 (Part 1 + 2) · Textbook Solutions',
        'books': [
            {'url': TB + 'science-and-technology-part-1-english-standard-10-maharashtra-state-board_51', 'ch_offset': 0, 'subj': 'sci1'},
            {'url': TB + 'science-and-technology-2-english-standard-10-maharashtra-state-board_53', 'ch_offset': 0, 'subj': 'sci2'},
        ],
    },
    'ssc-hist': {
        'title': 'Balbharati History & Political Science Std 10 · Textbook Solutions',
        # One book, two parts that both number their chapters from 1 (History 1-9, then Civics 1-5).
        'books': [{'url': TB + 'history-and-political-science-english-standard-10-maharashtra-state-board_105', 'ch_offset': 0, 'subjs': ['hist', 'civ']}],
    },
    'ssc-geog': {
        'title': 'Balbharati Geography Std 10 · Textbook Solutions',
        'books': [{'url': TB + 'geography-english-standard-10-maharashtra-state-board_104', 'ch_offset': 0, 'subj': 'geog'}],
    },
}
GROUPS = {'all': ['phy', 'chem', 'bio', 'math'], 'ssc': ['ssc-math', 'ssc-sci'], 'sst': ['ssc-hist', 'ssc-geog']}

_last_fetch = [0.0]


def fetch(url, delay):
    os.makedirs(CACHE_DIR, exist_ok=True)
    key = hashlib.sha1(url.encode('utf8')).hexdigest()
    path = os.path.join(CACHE_DIR, key + '.html')
    if os.path.exists(path):
        with open(path, encoding='utf8') as f:
            return f.read()
    wait = delay - (time.time() - _last_fetch[0])
    if wait > 0:
        time.sleep(wait)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read().decode('utf8', errors='replace')
            break
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                raise
            print(f'  retry {url}: {e}', file=sys.stderr)
            time.sleep(3 * (attempt + 1))
    _last_fetch[0] = time.time()
    with open(path, 'w', encoding='utf8') as f:
        f.write(body)
    return body


def balanced(s, start, tag='div'):
    """Return (outer_html, end_index) of the element whose open tag starts at `start`."""
    open_re = re.compile(r'<' + tag + r'\b', re.I)
    close_re = re.compile(r'</' + tag + r'\s*>', re.I)
    depth = 0
    pos = start
    while True:
        o = open_re.search(s, pos)
        c = close_re.search(s, pos)
        if not c:
            return s[start:], len(s)
        if o and o.start() < c.start():
            depth += 1
            pos = o.end()
        else:
            depth -= 1
            pos = c.end()
            if depth == 0:
                return s[start:pos], pos


def inner(outer):
    a = outer.find('>') + 1
    b = outer.rfind('</')
    return outer[a:b]


def fix_html(h):
    h = re.sub(r'src="/', 'src="' + BASE + '/', h)
    h = re.sub(r'<img(?![^>]*loading=)', '<img loading="lazy" referrerpolicy="no-referrer"', h)
    return h.strip()


def to_text(h):
    t = re.sub(r'<[^>]+>', ' ', h)
    return re.sub(r'\s+', ' ', html.unescape(t)).strip()


def clean_label(t):
    t = to_text(t)
    return re.sub(r'\s*\[Pages?[^\]]*\]\s*$', '', t).strip()


def parse_chapter_links(book_html):
    links = {}
    for m in re.finditer(r'href="(/textbook-solutions/c/[^"#]*-chapter-(\d+)-[^"#]*_\d+)"', book_html):
        links[int(m.group(2))] = BASE + m.group(1)
    return dict(sorted(links.items()))


def parse_chapter_parts(book_html, subjs):
    """[(subj, chapter number, url)] for a book whose parts each restart at chapter 1."""
    out, seen, part, last = [], set(), 0, 0
    for m in re.finditer(r'href="(/textbook-solutions/c/[^"#]*-chapter-(\d+)-[^"#]*_\d+)"', book_html):
        if m.group(1) in seen:
            continue
        seen.add(m.group(1))
        num = int(m.group(2))
        if num <= last:
            part += 1
        last = num
        if part >= len(subjs):
            raise ValueError(f'more book parts than {subjs}: {m.group(1)}')
        out.append((subjs[part], num, BASE + m.group(1)))
    return out


def parse_chapter(page):
    """Yield dicts: group, subgroup, q_num, page, prompt_html, options_html, solution_url, sid."""
    out = []
    wraps = list(re.finditer(r'<div class="textbook_solutions_wrap" data-id="(\d+)"', page))
    for wm in wraps:
        wrap_html, _ = balanced(page, wm.start())
        hm = re.search(r'<span class="header_text">(.*?)</span>', wrap_html, re.S)
        group = clean_label(hm.group(1)) if hm else 'Exercise'
        tokens = []
        for m in re.finditer(r'<h4[^>]*>(.*?)</h4>', wrap_html, re.S):
            tokens.append((m.start(), 'h4', to_text(m.group(1))))
        for m in re.finditer(r'<div class="qp_result_data" data-id="(\d+)"', wrap_html):
            tokens.append((m.start(), 'q', m.group(1)))
        tokens.sort()
        sub = ''
        for pos, kind, val in tokens:
            if kind == 'h4':
                sub = val
                continue
            block, _ = balanced(wrap_html, pos)
            mm = re.search(r'qp_result_data_data_meta">(.*?)<span class="pg_no">(.*?)</span>', block, re.S)
            q_num = to_text(mm.group(1)) if mm else ''
            pg = to_text(mm.group(2)) if mm else ''
            pi = block.find('<div class="html_text"')
            prompt_inner = inner(balanced(block, pi)[0]) if pi >= 0 else ''
            opts = []
            ul = re.search(r'<ul class="qbq_items">(.*?)</ul>', block, re.S)
            if ul:
                opts = [m.group(1) for m in re.finditer(r'<li[^>]*>(.*?)</li>', ul.group(1), re.S)]
            sm = re.search(r'class="button_link view_solution" href="([^"]+)"', block)
            sol_url = BASE + html.unescape(sm.group(1)) if sm else ''
            out.append({
                'sid': val, 'group': group, 'subgroup': sub, 'q_num': q_num, 'page': pg,
                'prompt_inner': prompt_inner, 'opts': opts, 'solution_url': sol_url,
            })
    return out


def parse_solution(page):
    answers = []
    for m in re.finditer(r'<div id="answer\d+"', page):
        outer, _ = balanced(page, m.start())
        answers.append(fix_html(outer))
    correct = -1
    ul = re.search(r'<ul class="qbq_items">(.*?)</ul>', page, re.S)
    if ul:
        lis = re.findall(r'<li([^>]*)>', ul.group(1))
        for i, attrs in enumerate(lis):
            if 'question_item_answer' in attrs:
                correct = i
                break
    return '\n'.join(answers), correct


def sst_section(ch_id, text, is_mcq):
    """(section_id, marks or None) of a Social Studies textbook question: the board question it
    would be asked as. Marks are only set where they differ from the section's own marks."""
    t = text.lower()
    chart = re.search(r'(complete|fill|prepare|draw)\b.{0,60}\b(map|chart|table|diagram|time ?line|tree|flow|graph|picture)', t)
    if ch_id.startswith('civ-'):
        if 'true or false' in t or 'right or wrong' in t:
            return 'ctf', None
        if is_mcq:
            return 'cmcq', None
        if chart:
            return 'cmap', None
        return ('ccon' if re.search(r'explain the (following )?concept|short note|write a note', t) else 'cans'), None
    if ch_id.startswith('hist-'):
        if 'wrong pair' in t:
            return 'pair', None
        if is_mcq:
            return 'mcq', None
        if chart:
            return 'hmap', None
        if re.search(r'short notes?|write (a )?notes?|explain the (following )?concept', t):
            return 'hnote', None
        if re.search(r'with (its |their )?reasons?|give reasons?', t):
            return 'sa2', None
        if re.search(r'read the (following|given) (passage|extract)', t):
            return 'la4', None
        return 'sa3', None
    # Geography
    if 'match the' in t:
        return 'vsa', 4
    if 'odd man' in t or 'odd one' in t or 'odd factor' in t or 'wrong pair' in t:
        return 'vsa', None
    if re.search(r'right or wrong|true or false|one sentence|correct or incorrect', t):
        return 'one', None
    if is_mcq:
        return 'mcq', None
    if re.search(r'\bgraph\b|bar diagram|pyramid|statistical', t):
        return 'graph', None
    if re.search(r'outline map|(on|in|observe|study|read|with the help of) (the |a |given |following )*maps?\b', t):
        # Q.4 (A) marks things on an outline map, Q.4 (B) reads a printed one.
        return ('gmap' if re.search(r'outline map|\bshow the\b|\bmark the\b', t) else 'gmap2'), None
    if re.search(r'short notes?|write (a )?notes?', t):
        return 'sa2', None
    if re.search(r'geographical reasons?|give reasons?|with reasons?', t):
        return 'sa3', None
    return 'la4', None


def strip_p(h):
    h = h.strip()
    m = re.fullmatch(r'<p>(.*)</p>', h, re.S)
    return m.group(1).strip() if m and '<p>' not in m.group(1) else h


def write_output(stream, book, questions):
    out = {
        'stream': stream,
        'kind': 'textbook',
        'title': book['title'],
        'sourceUrl': book['books'][0]['url'],
        'questions': questions,
    }
    rel = f'data/{stream}-textbook.json'
    tmp = os.path.join(ROOT, f'{rel}.{os.getpid()}.tmp')
    with open(tmp, 'w', encoding='utf8') as f:
        json.dump(out, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(ROOT, rel))
    man_path = os.path.join(ROOT, 'data', 'manifest.json')
    with open(man_path, encoding='utf8') as f:
        man = json.load(f)
    for st in man['streams']:
        if st['id'] == stream:
            st['textbookUrl'] = rel
            st['textbookCount'] = len(questions)
    with open(man_path, 'w', encoding='utf8') as f:
        f.write(json.dumps(man, ensure_ascii=False))
    return rel


def scrape_stream(stream, args):
    book = BOOKS[stream]
    with open(os.path.join(ROOT, 'data', stream + '.json'), encoding='utf8') as f:
        data = json.load(f)
    valid_ch = {m['id'] for sub in data['subjects'].values() for m in sub['meta']}
    want = {int(x) for x in args.chapters.split(',') if x.strip()} if args.chapters else None

    questions = []
    seen = set()
    for b in book['books']:
        book_html = fetch(b['url'], args.delay)
        if 'subjs' in b:
            chapters = parse_chapter_parts(book_html, b['subjs'])
        else:
            chapters = [(b.get('subj', stream), num, url) for num, url in parse_chapter_links(book_html).items()]
        print(f'[{stream}] {len(chapters)} chapters in {b["url"].rsplit("/", 1)[-1]}')
        for subj, num, url in chapters:
            n = num + b['ch_offset']
            if want and n not in want:
                continue
            ch_id = f'{subj}-{n:02d}'
            if ch_id not in valid_ch:
                print(f'  skip chapter {num}: {ch_id} not in {stream}.json meta', file=sys.stderr)
                continue
            items = parse_chapter(fetch(url, args.delay))
            print(f'  {ch_id}: {len(items)} questions', flush=True)
            for it in items:
                uid = f'{stream}-tb-{it["sid"]}'
                if uid in seen:
                    continue
                seen.add(uid)
                sol_html, correct = '', -1
                if not args.no_solutions and it['solution_url']:
                    try:
                        sol_html, correct = parse_solution(fetch(it['solution_url'].split('#')[0], args.delay))
                    except Exception as e:  # noqa: BLE001
                        print(f'  solution failed {uid}: {e}', file=sys.stderr)
                opts_html = [fix_html(strip_p(o)) for o in it['opts']]
                is_mcq = len(opts_html) >= 2
                subgroup = it['subgroup']
                # Shaalaa often keeps the "Choose the correct option" heading over the
                # whole exercise; don't stamp it on written-answer questions.
                if not is_mcq and 'correct option' in subgroup.lower():
                    subgroup = ''
                exercise = it['group'] + (' · ' + subgroup if subgroup else '')
                questions.append({
                    'uid': uid,
                    'chapter_id': ch_id,
                    'exercise': exercise,
                    'q_num': it['q_num'],
                    'page': it['page'],
                    'marks': None,
                    'is_mcq': is_mcq,
                    'prompt_text': to_text(it['prompt_inner']),
                    'prompt_html': '<div class="html_text">' + fix_html(it['prompt_inner']) + '</div>',
                    'options': [to_text(o) for o in opts_html] if is_mcq else [],
                    'options_html': opts_html if is_mcq else [],
                    'correct_idx': correct if is_mcq and correct < len(opts_html) else -1,
                    'solution_url': it['solution_url'],
                    'solution_html': sol_html,
                    'source_name': 'Shaalaa',
                })
                if stream in GROUPS['sst']:
                    q = questions[-1]
                    q['section_id'], q['marks'] = sst_section(ch_id, q['prompt_text'], is_mcq)
            # Save after every chapter so an interrupted run keeps its progress.
            write_output(stream, book, questions)

    rel = write_output(stream, book, questions)
    print(f'[{stream}] wrote {rel}: {len(questions)} questions (manifest updated)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--stream', default='phy', choices=sorted(BOOKS) + sorted(GROUPS))
    ap.add_argument('--chapters', default='', help='comma list of chapter ids, e.g. 1,2 (math: 8 = Part 2 ch 1)')
    ap.add_argument('--no-solutions', action='store_true', help='skip solution pages (fast test)')
    ap.add_argument('--delay', type=float, default=1.5, help='seconds between live requests')
    args = ap.parse_args()
    streams = GROUPS.get(args.stream, [args.stream])
    for st in streams:
        scrape_stream(st, args)


if __name__ == '__main__':
    main()
