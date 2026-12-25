#!/usr/bin/env python3
"""Import ExamSIDE NEET/AIPMT papers into the separate NEET study stream.

Run locally (not in CI):

    python scripts/scrape-neet.py                         # every paper currently listed
    python scripts/scrape-neet.py --years 2020-2026
    python scripts/scrape-neet.py --papers neet-2024 --check-only

Pages are cached under .cache/examside/. Requests are serial and rate-limited; question HTML
is stored in small shards so the app still lazy-loads its data. Run only where you have
permission to retain and use the source material.
"""
import argparse
import collections
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('textbook_scraper', os.path.join(HERE, 'scrape-textbook.py'))
tb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tb)
ROOT = tb.ROOT
tb.CACHE_DIR = os.path.join(ROOT, '.cache', 'examside')
tb.UA = 'Mozilla/5.0 BoardDeckNeetScraper/1.0'

SITE = 'https://questions.examside.com'
LIST_URL = SITE + '/past-years/year-wise/medical/neet'
CHAPTER_ROOT = SITE + '/past-years/medical/neet'
PDF_ROOT = 'https://pdf.questions.examgoal.com/download/paper/medical/neet'
DATA_URL = 'data/neet.json'
SHARD_DIR = 'data/neet'
SHARD_SIZE = 25
SUBJECTS = {
    'Physics': ('neetp', 'Physics', 'physics'),
    'Chemistry': ('neetc', 'Chemistry', 'chemistry'),
    'Biology': ('neetb', 'Biology', 'biology'),
}


def parse_date(value):
    value = value.strip()
    for fmt in ('%a, %b %d, %Y %I:%M %p', '%a, %b %d, %Y'):
        try:
            return datetime.datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise ValueError(f'Unsupported ExamSIDE paper date: {value!r}')


def paper_links(delay):
    page = tb.fetch(LIST_URL, delay)
    out, seen = [], set()
    pattern = re.compile(
        r'<h3 class="yw-paper-title[^"]*"><a href="/past-years/year-wise/medical/neet/([\w-]+)"'
        r'[^>]*>(.*?)</a></h3>\s*<div class="yw-paper-date[^"]*">([^<]*)</div>',
        re.S,
    )
    for match in pattern.finditer(page):
        slug, title_html, date_text = match.groups()
        if slug in seen:
            continue
        seen.add(slug)
        date = parse_date(date_text)
        out.append({
            'slug': slug,
            'label': tb.to_text(title_html),
            'date': date.isoformat(),
            'year': date.year,
            'url': f'{LIST_URL}/{slug}',
            'pdf': f'{PDF_ROOT}/{slug}/en.pdf',
        })
    if not out:
        raise RuntimeError('No NEET papers found; ExamSIDE listing markup may have changed.')
    return out


def paper_questions(paper, delay):
    """Return ordered subject -> [(paper question number, qid, preview HTML)]."""
    page = tb.fetch(paper['url'], delay)
    result = collections.OrderedDict()
    groups = re.finditer(
        r'<section class="yp-group[^"]*" id="subject-\d+"><h2 class="section-title">([^<]+)',
        page,
    )
    for match in groups:
        subject = match.group(1).strip()
        if subject not in SUBJECTS:
            raise RuntimeError(f'{paper["slug"]}: unsupported subject group {subject!r}')
        section, _ = tb.balanced(page, match.start(), 'section')
        rows = []
        for row in re.finditer(
            r'<a class="preview-row" href="/past-years/year-wise/medical/neet/[\w-]+/([\w-]+)"',
            section,
        ):
            link, _ = tb.balanced(section, row.start(), 'a')
            number = re.search(r'<span class="preview-index">(\d+)</span>', link)
            body_match = re.search(r'<div class="preview-body\b[^"]*"', link)
            if not number or not body_match:
                continue
            body, _ = tb.balanced(link, body_match.start(), 'div')
            rows.append((int(number.group(1)), row.group(1), tb.inner(body)))
        if rows:
            result[subject] = rows
    if not result:
        raise RuntimeError(f'{paper["slug"]}: no subject questions found.')
    return result


def html_blocks(card):
    return [(match.start(), match.group(1)) for match in re.finditer(
        r'<!-- HTML_TAG_START -->(.*?)<!-- HTML_TAG_END -->', card, re.S
    )]


def block_after(blocks, offset):
    for start, content in blocks:
        if start >= offset:
            return content.strip()
    return ''


def parse_question_cards(page):
    """Parse all question cards on a page; ExamSIDE includes adjacent cards for navigation."""
    cards = {}
    pattern = re.compile(
        r'<div class="question-component card"[^>]*data-qid="([\w-]+)"[^>]*data-type="([\w-]+)"'
    )
    for match in pattern.finditer(page):
        card, _ = tb.balanced(page, match.start(), 'div')
        blocks = html_blocks(card)
        body = card.find('class="q-body"')
        prompt = block_after(blocks, body) if body >= 0 else ''
        options = []
        for option in re.finditer(r'data-option="(\d+)"', card):
            options.append((int(option.group(1)), block_after(blocks, option.end())))
        options = [content for _, content in sorted(options)]
        heading = re.search(r'>Explanation</h2>', card)
        solution = block_after(blocks, heading.end()) if heading else ''
        marks = re.search(r'class="[^"]*marks-plus[^"]*">\s*\+([\d.]+)', card)
        if not prompt:
            raise RuntimeError(f'{match.group(1)}: question prompt was not found.')
        cards[match.group(1)] = {
            'type': match.group(2),
            'marks': float(marks.group(1)) if marks else 4.0,
            'prompt': prompt,
            'options': options,
            'solution': solution,
        }
    return cards


def answer_index(solution):
    """Answer keys are stated in the explanation; leave non-standard cases unscored."""
    text = tb.to_text(solution)
    patterns = (
        r'\bcorrect\s+answer\s+(?:is|:)\s*(?:option\s*)?[\[(]?([A-D1-4])[\])]?',
        r'\bcorrect\s+option\s+(?:is|:)?\s*[\[(]?([A-D1-4])[\])]?',
        r'\banswer\s*:\s*(?:option\s*)?[\[(]?([A-D1-4])[\])]?',
        r'\boption\s*[\[(]?([A-D1-4])[\])]?\s+is\s+correct\b',
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            value = match.group(1).upper()
            return 'ABCD'.index(value) if value in 'ABCD' else int(value) - 1
    return -1


def pdf_answer_keys(paper, subject_questions, delay):
    """Map the PDF's printed key to subject question order only when the counts align."""
    try:
        import pypdf
    except ImportError:
        sys.exit('pypdf is needed for NEET answer keys: pip install -r scripts/requirements.txt')

    cache_dir = os.path.join(tb.CACHE_DIR, 'pdf')
    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, f'neet-{paper["slug"]}.pdf')
    if os.path.exists(cache_path):
        with open(cache_path, 'rb') as file:
            body = file.read()
    else:
        wait = delay - (time.time() - tb._last_fetch[0])
        if wait > 0:
            time.sleep(wait)
        request = urllib.request.Request(paper['pdf'], headers={'User-Agent': tb.UA})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read()
        except Exception as error:
            print(f'  {paper["slug"]}: PDF unavailable; answer key left unmapped ({error})', file=sys.stderr)
            return {}
        tb._last_fetch[0] = time.time()
        temp_path = cache_path + '.tmp'
        with open(temp_path, 'wb') as file:
            file.write(body)
        os.replace(temp_path, cache_path)

    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        pages = '\n'.join(page.extract_text() or '' for page in reader.pages)
    except Exception as error:
        print(f'  {paper["slug"]}: could not read PDF answer key ({error})', file=sys.stderr)
        return {}
    heading = re.search(r'(?im)^\s*Answer Key\s*$', pages)
    if not heading:
        print(f'  {paper["slug"]}: no PDF answer key found', file=sys.stderr)
        return {}
    key_text = pages[heading.end():]
    key_by_subject = {}
    subject_headings = list(re.finditer(r'(?im)^\s*(Biology|Chemistry|Physics)\s*$', key_text))
    for index, subject_heading in enumerate(subject_headings):
        end = subject_headings[index + 1].start() if index + 1 < len(subject_headings) else len(key_text)
        block = key_text[subject_heading.end():end]
        pairs = [(int(number), letter.upper()) for number, letter in re.findall(
            r'(?<![\d.])(\d{1,3})\.\s*([A-D])\b', block
        )]
        key_by_subject[subject_heading.group(1)] = pairs

    out = {}
    if all(subject in key_by_subject for subject in subject_questions):
        next_question = 1
        aligned = True
        for subject, rows in subject_questions.items():
            pairs = key_by_subject[subject]
            expected_numbers = list(range(next_question, next_question + len(rows)))
            if len(pairs) < len(rows) or [number for number, _ in pairs[:len(rows)]] != expected_numbers:
                aligned = False
                break
            out[subject] = {
                qid: 'ABCD'.index(letter)
                for (_, letter), (_, qid, _) in zip(pairs[:len(rows)], rows)
            }
            if len(pairs) > len(rows):
                print(f'  {paper["slug"]}: ignoring {len(pairs) - len(rows)} PDF keys absent from {subject} listing',
                      file=sys.stderr)
            next_question += len(rows)
        if aligned:
            return out
        out.clear()

    all_pairs = [(int(number), letter.upper()) for number, letter in re.findall(
        r'(?<![\d.])(\d{1,3})\.\s*([A-D])\b', key_text
    )]
    total = sum(len(rows) for rows in subject_questions.values())
    if len(all_pairs) == total and [number for number, _ in all_pairs] == list(range(1, total + 1)):
        offset = 0
        for subject, rows in subject_questions.items():
            out[subject] = {
                qid: 'ABCD'.index(letter)
                for (_, qid, _), (_, letter) in zip(rows, all_pairs[offset:offset + len(rows)])
            }
            offset += len(rows)
        return out

    print(f'  {paper["slug"]}: PDF key numbering did not align with subject questions; keys left unmapped',
          file=sys.stderr)
    return {}


def preview_key(value):
    return re.sub(r'[^a-z0-9]+', '', tb.to_text(value).lower())


def chapter_lists(delay):
    chapters = {}
    for _, (_, _, subject_slug) in SUBJECTS.items():
        page = tb.fetch(f'{CHAPTER_ROOT}/{subject_slug}', delay)
        found, seen = [], set()
        pattern = re.compile(
            rf'<a [^>]*href="/past-years/medical/neet/{subject_slug}/([\w-]+)"[^>]*>(.*?)</a>',
            re.S,
        )
        for match in pattern.finditer(page):
            slug, title_html = match.groups()
            title = tb.to_text(title_html)
            if slug not in seen and title:
                seen.add(slug)
                found.append((slug, title))
        chapters[subject_slug] = found
    return chapters


def chapter_index(subject_slug, chapters, delay):
    index = {}
    for slug, _ in chapters:
        page = tb.fetch(f'{CHAPTER_ROOT}/{subject_slug}/{slug}', delay)
        for row in re.finditer(r'<div class="preview-body\b[^"]*"', page):
            body, _ = tb.balanced(page, row.start(), 'div')
            key = preview_key(tb.inner(body))
            if key:
                index.setdefault(key, slug)
    return index


def clean_html(value):
    value = value.replace('<!-- HTML_TAG_START -->', '').replace('<!-- HTML_TAG_END -->', '')
    value = tb.fix_html(value)
    return re.sub(r'\s*\n\s*', '\n', value).strip()


def question_signature(subject_key, question):
    value = f'{subject_key}:{preview_key(question["prompt"])}'
    return hashlib.sha1(value.encode('utf-8')).hexdigest()


def build_stream(rows, chapters, no_chapters, delay):
    questions_by_subject = {}
    archive = []
    paper_counts = collections.Counter()
    all_questions = []
    for subject_name, items in rows.items():
        subject_key, subject_title, subject_slug = SUBJECTS[subject_name]
        chapter_list = chapters.get(subject_slug, [])
        chapter_map = {} if no_chapters else chapter_index(subject_slug, chapter_list, delay)
        chapter_titles = dict(chapter_list)
        subject_questions = []
        for paper, number, qid, preview, card in items:
            chapter_slug = chapter_map.get(preview_key(preview), 'general')
            chapter_id = f'{subject_key}-{chapter_slug}'
            uid = f'{subject_key}-{paper["slug"]}-{qid}'
            opts = card['options']
            is_mcq = card['type'].lower().startswith('mcq') and len(opts) >= 2
            solution = clean_html(card['solution'])
            q = {
                'uid': uid,
                'year': f'{paper["year"]} · {paper["label"]}',
                'paper_date': paper['date'],
                'paper_label': paper['label'],
                'paper_url': f'{paper["url"]}/{qid}',
                'source_name': 'ExamSIDE',
                'q_num': f'Q{number}',
                'marks': card['marks'],
                'is_mcq': is_mcq,
                'prompt_text': tb.to_text(card['prompt']),
                'options': [tb.to_text(option) for option in opts] if is_mcq else [],
                'correct_idx': card.get('answer_idx', answer_index(solution)) if is_mcq else -1,
                'chapter_id': chapter_id,
                'section_id': 'mcq',
                'repeat_years': [],
                'repeat_count': 1,
                '_sig': question_signature(subject_key, card),
                '_chapter_title': chapter_titles.get(
                    chapter_slug, 'General' if chapter_slug == 'general' else 'Unmapped'
                ),
                '_html': {
                    'prompt_html': clean_html(card['prompt']),
                    'options_html': [clean_html(option) for option in opts] if is_mcq else [],
                    'solution_html': solution,
                },
            }
            if not q['prompt_text']:
                raise RuntimeError(f'{uid}: empty question text.')
            if is_mcq and len(q['options']) < 2:
                raise RuntimeError(f'{uid}: MCQ has fewer than two options.')
            subject_questions.append(q)
            all_questions.append(q)
            paper_counts[paper['slug']] += 1
        questions_by_subject[subject_key] = {
            'title': subject_title,
            'subject_slug': subject_slug,
            'chapters': chapter_list,
            'questions': subject_questions,
        }

    signatures = collections.defaultdict(set)
    for q in all_questions:
        signatures[q['_sig']].add(q['year'])
    for q in all_questions:
        other_years = signatures[q['_sig']] - {q['year']}
        q['repeat_years'] = sorted(other_years)
        q['repeat_count'] = len(other_years) + 1

    all_papers = {}
    for subject_rows in rows.values():
        for paper, _, _, _, _ in subject_rows:
            all_papers[paper['slug']] = paper
    for paper in sorted(all_papers.values(), key=lambda row: row['date'], reverse=True):
        archive.append({
            'paper': paper['label'],
            'year': str(paper['year']),
            'paper_date': paper['date'],
            'format': f'{paper_counts[paper["slug"]]} MCQs · +4/−1 · full solutions',
            'url': paper['url'],
            'pdf': paper['pdf'],
        })

    shard_stage = os.path.join(ROOT, 'data', '.neet-shards.tmp')
    if os.path.isdir(shard_stage):
        shutil.rmtree(shard_stage)
    os.makedirs(shard_stage)
    shard_count = 0
    for subject_key, subject in questions_by_subject.items():
        qs = subject['questions']
        chapters_used = collections.defaultdict(list)
        for q in qs:
            chapters_used[q['chapter_id']].append(q)
        chapter_meta = []
        chapter_order = {
            f'{subject_key}-{slug}': index
            for index, (slug, _) in enumerate(subject['chapters'])
        }
        ordered_ids = sorted(chapters_used, key=lambda cid: (
            1 if cid.endswith('-general') else 0,
            chapter_order.get(cid, len(chapter_order)),
            cid,
        ))
        for index, chapter_id in enumerate(ordered_ids, 1):
            chapter_questions = chapters_used[chapter_id]
            title = chapter_questions[0]['_chapter_title']
            chapter_meta.append({
                'id': chapter_id,
                'title': f'{index}. {title}',
                'marks': f'{len(chapter_questions)} questions',
                'roi': f'{len(chapter_questions)} PYQs',
            })
            chapter_questions.sort(key=lambda q: (q['paper_date'], q['paper_label'], q['q_num']), reverse=True)
            for offset in range(0, len(chapter_questions), SHARD_SIZE):
                relative = f'{SHARD_DIR}/{subject_key}/{chapter_id}-{offset // SHARD_SIZE + 1}.json'
                target = os.path.join(shard_stage, subject_key, f'{chapter_id}-{offset // SHARD_SIZE + 1}.json')
                os.makedirs(os.path.dirname(target), exist_ok=True)
                chunk = {}
                for q in chapter_questions[offset:offset + SHARD_SIZE]:
                    q['html_shard'] = relative
                    chunk[q['uid']] = q.pop('_html')
                with open(target, 'w', encoding='utf8') as file:
                    json.dump(chunk, file, ensure_ascii=False, separators=(',', ':'))
                shard_count += 1
        for q in qs:
            q.pop('_sig', None)
            q.pop('_chapter_title', None)
        qs.sort(key=lambda q: (q['paper_date'], q['paper_label'], q['q_num']), reverse=True)
        subject['questions'] = qs
        subject['meta'] = chapter_meta
        subject['stream'] = 'neet'
        subject['code'] = f'NEET {subject["title"][:3].upper()}'
        subject['navTitle'] = f'{subject["title"]} · NEET'

    question_count = sum(len(subject['questions']) for subject in questions_by_subject.values())
    repeat_count = sum(q['repeat_count'] > 1 for subject in questions_by_subject.values() for q in subject['questions'])
    mcq_count = sum(q['is_mcq'] for subject in questions_by_subject.values() for q in subject['questions'])
    paper_count = len(all_papers)
    years = sorted(paper['year'] for paper in all_papers.values())
    year_range = f'{years[0]}–{years[-1]}' if years else ''
    data = {
        'id': 'neet',
        'group': 'neet',
        'name': 'NEET',
        'code': 'UG',
        'short': 'NEET',
        'papersCount': paper_count,
        'yearRange': f'{year_range} · NEET/AIPMT',
        'tagline': f'NEET and AIPMT papers from {year_range}, across Biology, Chemistry and Physics with answer explanations.',
        'defaultSubj': 'neetb',
        'defaultCh': next(iter(questions_by_subject['neetb']['meta']))['id'],
        'sections': [['mcq', 'Multiple Choice (+4/−1)', 'Paper questions']],
        'archiveTitle': 'NEET · Paper Archive',
        'archiveSub': f'{paper_count} NEET/AIPMT papers · answer explanations and source PDFs (ExamSIDE).',
        'archiveRows': archive,
        'slotStrategy': [
            {'slot': 'Biology', 'dist': f'{len(questions_by_subject.get("neetb", {}).get("questions", []))} questions',
             'tip': 'Filter by chapter and work through the papers in chronological order.'},
            {'slot': 'Chemistry', 'dist': f'{len(questions_by_subject.get("neetc", {}).get("questions", []))} questions',
             'tip': 'Review the full explanation after attempting each MCQ.'},
            {'slot': 'Physics', 'dist': f'{len(questions_by_subject.get("neetp", {}).get("questions", []))} questions',
             'tip': 'Unknown answer keys remain unscored rather than guessed.'},
        ],
        'examMinutes': 180,
        'htmlShards': True,
        'subjects': {
            key: {k: v for k, v in subject.items() if k not in ('subject_slug', 'chapters')}
            for key, subject in questions_by_subject.items()
        },
    }

    if not question_count:
        raise RuntimeError('No NEET questions were parsed; refusing to write an empty stream.')
    return data, shard_stage, shard_count


def validate_stream(data):
    seen = set()
    section_ids = {row[0] for row in data['sections']}
    for subject_key, subject in data['subjects'].items():
        chapter_ids = {chapter['id'] for chapter in subject['meta']}
        if not chapter_ids:
            raise RuntimeError(f'{subject_key}: no chapter metadata was generated.')
        for question in subject['questions']:
            uid = question.get('uid')
            if not uid or uid in seen:
                raise RuntimeError(f'{subject_key}: missing or duplicate question uid {uid!r}.')
            seen.add(uid)
            if not question.get('prompt_text') or question['chapter_id'] not in chapter_ids:
                raise RuntimeError(f'{uid}: prompt or chapter mapping is invalid.')
            if question['section_id'] not in section_ids:
                raise RuntimeError(f'{uid}: unknown section {question["section_id"]!r}.')
            if question['is_mcq'] and (
                len(question['options']) < 2 or
                not -1 <= question['correct_idx'] < len(question['options'])
            ):
                raise RuntimeError(f'{uid}: MCQ answer key or options are invalid.')


def replace_path(source, target):
    for attempt in range(5):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.5)


def write_outputs(data, shard_stage):
    data_dir = os.path.join(ROOT, 'data')
    target_shards = os.path.join(ROOT, SHARD_DIR)
    backup_shards = os.path.join(data_dir, '.neet-shards.bak')
    if os.path.isdir(backup_shards):
        shutil.rmtree(backup_shards)
    moved_old = False
    try:
        if os.path.isdir(target_shards):
            replace_path(target_shards, backup_shards)
            moved_old = True
        replace_path(shard_stage, target_shards)
    except Exception:
        if moved_old and not os.path.exists(target_shards):
            replace_path(backup_shards, target_shards)
        raise
    if os.path.isdir(backup_shards):
        shutil.rmtree(backup_shards)

    data_path = os.path.join(ROOT, DATA_URL)
    temp_data_path = data_path + '.tmp'
    with open(temp_data_path, 'w', encoding='utf8') as file:
        json.dump(data, file, ensure_ascii=False, separators=(',', ':'))
    os.replace(temp_data_path, data_path)

    manifest_path = os.path.join(data_dir, 'manifest.json')
    with open(manifest_path, encoding='utf8') as file:
        manifest = json.load(file)
    entry = {
        key: data[key] for key in (
            'id', 'group', 'name', 'code', 'short', 'papersCount', 'yearRange', 'tagline',
            'defaultSubj', 'defaultCh',
        )
    }
    questions = [q for subject in data['subjects'].values() for q in subject['questions']]
    entry.update({
        'questionCount': len(questions),
        'repeatCount': sum(q['repeat_count'] > 1 for q in questions),
        'mcqCount': sum(q['is_mcq'] for q in questions),
        'subLabels': [subject['title'] for subject in data['subjects'].values()],
        'dataUrl': DATA_URL,
        'uids': [q['uid'] for q in questions],
        'mcqUids': {q['uid']: q['correct_idx'] for q in questions if q['is_mcq']},
    })
    manifest['streams'] = [stream for stream in manifest['streams'] if stream['id'] != 'neet']
    manifest['streams'].append(entry)
    ranks = {'neet': 0, 'mhtcet-phy': 1, 'mhtcet-chem': 2, 'mhtcet-math': 3}
    manifest['streams'].sort(key=lambda stream: (
        stream.get('group') in ('neet', 'mhtcet'),
        {'neet': 0, 'mhtcet': 1}.get(stream.get('group'), -1),
        ranks.get(stream['id'], 0),
    ))
    temp_manifest_path = manifest_path + '.tmp'
    with open(temp_manifest_path, 'w', encoding='utf8') as file:
        json.dump(manifest, file, ensure_ascii=False, separators=(',', ':'))
    os.replace(temp_manifest_path, manifest_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--years', default='all', help='all, a year, or a range such as 2020-2026')
    parser.add_argument('--papers', default='', help='comma-separated paper slugs (quick test)')
    parser.add_argument('--delay', type=float, default=1.0, help='minimum seconds between uncached requests')
    parser.add_argument('--no-chapters', action='store_true', help='put questions into one general chapter per subject')
    parser.add_argument('--check-only', action='store_true', help='parse and report without changing app data')
    args = parser.parse_args()
    if args.delay < 0:
        parser.error('--delay cannot be negative')
    papers = paper_links(args.delay)
    if args.years != 'all':
        years = [int(value) for value in args.years.split('-')]
        first, last = min(years), max(years)
        papers = [paper for paper in papers if first <= paper['year'] <= last]
    if args.papers:
        wanted = {slug.strip() for slug in args.papers.split(',') if slug.strip()}
        papers = [paper for paper in papers if paper['slug'] in wanted]
        missing = wanted - {paper['slug'] for paper in papers}
        if missing:
            parser.error('unknown paper slug(s): ' + ', '.join(sorted(missing)))
    if not papers:
        raise RuntimeError('No papers match the requested year range.')
    papers.sort(key=lambda paper: (paper['date'], paper['slug']))
    print(f'{len(papers)} papers: {papers[0]["year"]}–{papers[-1]["year"]}', flush=True)

    rows = collections.defaultdict(list)
    missing_cards = []
    for paper_index, paper in enumerate(papers, 1):
        cards_cache = {}
        subject_questions = paper_questions(paper, args.delay)
        answer_keys = pdf_answer_keys(paper, subject_questions, args.delay)
        for subject_name, questions in subject_questions.items():
            for number, qid, preview in questions:
                if qid not in cards_cache:
                    page = tb.fetch(f'{paper["url"]}/{qid}', args.delay)
                    cards_cache.update(parse_question_cards(page))
                card = cards_cache.get(qid)
                if not card:
                    missing_cards.append(f'{paper["slug"]}/{qid}')
                    continue
                card = dict(card)
                if qid in answer_keys.get(subject_name, {}):
                    card['answer_idx'] = answer_keys[subject_name][qid]
                rows[subject_name].append((paper, number, qid, preview, card))
        counts = ', '.join(
            f'{subject}: {len(questions)}'
            for subject, questions in subject_questions.items()
        )
        print(f'[{paper_index}/{len(papers)}] {paper["label"]}: {counts}', flush=True)
    if missing_cards:
        raise RuntimeError(f'{len(missing_cards)} question cards were not parsed: {", ".join(missing_cards[:8])}')
    for required in SUBJECTS:
        if not rows[required]:
            raise RuntimeError(f'No {required} questions found in selected papers.')

    chapters = {} if args.no_chapters else chapter_lists(args.delay)
    data, shard_stage, shard_count = build_stream(rows, chapters, args.no_chapters, args.delay)
    validate_stream(data)
    questions = [q for subject in data['subjects'].values() for q in subject['questions']]
    missing_keys = sum(q['is_mcq'] and q['correct_idx'] < 0 for q in questions)
    unmapped_chapters = sum(q['chapter_id'].endswith('-general') for q in questions)
    print(
        f'Parsed {len(questions)} questions across {data["papersCount"]} papers; '
        f'{missing_keys} answer keys not recognized; {unmapped_chapters} chapter mappings missing; '
        f'{shard_count} HTML shards.',
        flush=True,
    )
    if args.check_only:
        shutil.rmtree(shard_stage)
        return
    write_outputs(data, shard_stage)
    print(f'Wrote {DATA_URL}, {SHARD_DIR}/ and NEET manifest card.')


if __name__ == '__main__':
    main()
