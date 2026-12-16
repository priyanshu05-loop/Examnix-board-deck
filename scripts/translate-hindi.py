#!/usr/bin/env python3
"""Translate SSC (Class 10) Maths and Science questions into Hindi for Hindi-medium papers.

Reads the English question bank (board PYQs + Balbharati textbook questions) and writes
data/<stream>-hi.json = { uid: { "p": prompt_html, "o": [option html...], "s": solution_html } },
then registers it in data/manifest.json as `hindiUrl`. The paper generator uses it when
"Paper Language" is set to Hindi; questions missing from the file print in English.

Uses the Claude Message Batches API (half price, results usually within an hour). Run locally:

    pip install -r scripts/requirements.txt
    ant auth login                     # or: export ANTHROPIC_API_KEY=...

    python3 scripts/translate-hindi.py --stream ssc-sci --dry-run        # count + cost estimate
    python3 scripts/translate-hindi.py --stream ssc-sci --sample 20      # try 20, check the Hindi
    python3 scripts/translate-hindi.py --stream ssc                      # everything (sci + math)

Without the API (no login): translate by hand or inside Claude Code, a chunk at a time:

    python3 scripts/translate-hindi.py --stream ssc-sci --export 20      # writes .cache/hindi/todo-ssc-sci.json
    # put {uid: {"p": ..., "o": [...], "s": ...}} in a file, then:
    python3 scripts/translate-hindi.py --stream ssc-sci --import FILE    # checks and merges into data/

The run is resumable: submitted batch ids live in .cache/hindi/state.json. Re-running picks up
batches still in progress, then translates only questions not yet in the output file. Results that
lose an image, table or formula are not saved and are retried on the next run (max 3 tries).
Exact duplicate questions reuse a valid existing translation in both API and export runs.
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, '.cache', 'hindi')
STATE_PATH = os.path.join(CACHE_DIR, 'state.json')
MODEL = 'claude-opus-5-5'
MAX_TRIES = 3
BATCH_LIMIT = 10000  # requests per batch (API allows 100k; smaller batches finish sooner)

STREAMS = {
    'ssc-sci': ['ssc-sci.json', 'ssc-sci-textbook.json'],
    'ssc-math': ['ssc-math.json', 'ssc-math-textbook.json'],
}

SYSTEM_PROMPT = """You translate exam questions for Maharashtra State Board (MSBSHSE) Class 10 into Hindi, for students of Hindi-medium schools. The subjects are Mathematics (Algebra, Geometry) and Science & Technology (Parts 1 and 2).

Write the Hindi used in the Balbharati Hindi-medium textbooks and in Hindi-medium board question papers: clear, formal, school-level Hindi (not Urdu-heavy, not over-Sanskritised beyond the textbook terms). Use the standard textbook terms, for example: अपवर्तनांक (refractive index), अभिक्रिया (reaction), विस्थापन अभिक्रिया (displacement reaction), धातु / अधातु (metal / non-metal), आवर्त सारणी (periodic table), विद्युत धारा (electric current), लेंस की क्षमता (power of a lens), गुरुत्वाकर्षण (gravitation), पलायन वेग (escape velocity), हाइड्रोकार्बन, अपचयन (reduction), ऑक्सीकरण (oxidation), द्विघात समीकरण (quadratic equation), अंकगणितीय श्रेढ़ी (arithmetic progression), समरूपता (similarity), पाइथागोरस का प्रमेय, त्रिकोणमिति, संभाव्यता (probability), सांख्यिकी (statistics), मूल (roots), गुणांक (coefficient). When a scientific term is usually kept in English in Hindi textbooks (names of scientists, units, chemical names like सोडियम क्लोराइड), transliterate it into Devanagari or keep it as the textbook does. Instructions are polite imperatives: "लिखिए", "हल कीजिए", "स्पष्ट कीजिए", "कारण लिखिए", "सही विकल्प चुनिए".

You receive one question as JSON with "prompt_html", "options" (list, may be empty) and "solution_html" (may be empty). Return the same three fields translated, as "p", "o" and "s".

Rules (the HTML is printed exactly as you return it):
1. Translate only human-readable text. Keep every HTML tag, attribute and entity exactly as given, in the same order: <p>, <br>, <table>/<tr>/<td>, <sup>/<sub>, <strong>, <ol>/<li>, <img ...> (never change or drop an img src), class and style attributes.
2. Do not touch mathematics or chemistry: anything between backticks `...`, \\( ... \\), \\[ ... \\], $ ... $, $$ ... $$, \\ce{...}, and also plain formulas, equations, chemical formulas (H2O, CuSO4), numbers, variables (x, y, a, b), units (cm, kg, m/s, N, J, °C, Ω), and labels in figures or tables that are single letters or symbols (A, B, ∠ABC, ΔPQR).
3. Keep sub-question markers as they are: (i), (ii), a., b., (A), (B), 1., 2.
4. Keep blanks like ______ and the same number of options, in the same order.
5. Translate the full solution, step by step; keep every calculation line unchanged except its words.
6. If a field is empty, return it empty. Do not add explanations, notes or extra text."""

SCHEMA = {
    'type': 'object',
    'properties': {
        'p': {'type': 'string'},
        'o': {'type': 'array', 'items': {'type': 'string'}},
        's': {'type': 'string'},
    },
    'required': ['p', 'o', 's'],
    'additionalProperties': False,
}

# Things that must survive translation unchanged in number.
KEEP = [
    ('<img', re.compile(r'<img\b', re.I)),
    ('<table', re.compile(r'<table\b', re.I)),
    ('<tr', re.compile(r'<tr\b', re.I)),
    ('`', re.compile(r'`')),
    ('\\(', re.compile(r'\\\(')),
    ('\\[', re.compile(r'\\\[')),
    ('\\ce{', re.compile(r'\\ce\{')),
    ('$', re.compile(r'\$')),
]


def load_json(path, default=None):
    try:
        with open(path, encoding='utf8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def questions_of(stream):
    """All questions of a stream (board PYQs + textbook) with their English fields."""
    out = []
    for name in STREAMS[stream]:
        data = load_json(os.path.join(ROOT, 'data', name))
        if not data:
            continue
        if 'subjects' in data:
            qs = [q for sub in data['subjects'].values() for q in sub.get('questions', [])]
        else:
            qs = data.get('questions', [])
        for q in qs:
            opts = q.get('options_html') or q.get('options') or []
            if isinstance(opts, str):
                opts = []
            out.append({
                'uid': q['uid'],
                'prompt_html': q.get('prompt_html') or '',
                'options': [str(o) for o in opts],
                'solution_html': q.get('solution_html') or '',
            })
    return out


def request_for(q, solutions):
    payload = {'prompt_html': q['prompt_html'], 'options': q['options'],
               'solution_html': q['solution_html'] if solutions else ''}
    return {
        'custom_id': q['uid'],
        'params': {
            'model': MODEL,
            'max_tokens': 16000,
            'system': [{'type': 'text', 'text': SYSTEM_PROMPT, 'cache_control': {'type': 'ephemeral'}}],
            'messages': [{'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}],
            'output_config': {'effort': 'low', 'format': {'type': 'json_schema', 'schema': SCHEMA}},
        },
    }


def check(src, out, solutions):
    """Returns a problem description, or '' when the translation kept everything it must."""
    if len(out.get('o', [])) != len(src['options']):
        return f"options {len(src['options'])} -> {len(out.get('o', []))}"
    pairs = [(src['prompt_html'], out.get('p', ''))] + list(zip(src['options'], out.get('o', [])))
    if solutions:
        pairs.append((src['solution_html'], out.get('s', '')))
    for en, hi in pairs:
        if en.strip() and not hi.strip():
            return 'empty field'
        for name, rx in KEEP:
            a, b = len(rx.findall(en)), len(rx.findall(hi))
            if a != b:
                return f'{name} {a} -> {b}'
    return ''


def question_key(q, solutions):
    return (q['prompt_html'], tuple(q['options']),
            q['solution_html'] if solutions else '')


def reuse_translations(qs, out, solutions):
    """Copies valid Hindi for identical source questions and returns the number copied."""
    translated = {}
    for q in qs:
        entry = out.get(q['uid'])
        if entry is None:
            continue
        normalized = {
            'p': entry.get('p', ''),
            'o': entry.get('o') or [],
            's': entry.get('s', ''),
        }
        if not check(q, normalized, solutions):
            translated.setdefault(question_key(q, solutions), normalized)

    reused = 0
    for q in qs:
        if q['uid'] in out:
            continue
        entry = translated.get(question_key(q, solutions))
        if entry is None:
            continue
        if not solutions:
            entry = {key: value for key, value in entry.items() if key != 's'}
        if check(q, entry, solutions):
            continue
        out[q['uid']] = entry.copy()
        reused += 1
    return reused


def register(stream, count):
    man_path = os.path.join(ROOT, 'data', 'manifest.json')
    man = load_json(man_path)
    for st in man['streams']:
        if st['id'] == stream:
            if count:
                st['hindiUrl'] = f'data/{stream}-hi.json'
                st['hindiCount'] = count
            else:
                st.pop('hindiUrl', None)
                st.pop('hindiCount', None)
    with open(man_path, 'w', encoding='utf8') as f:
        f.write(json.dumps(man, ensure_ascii=False))


def estimate(qs, solutions):
    en = sum(len(q['prompt_html']) + sum(len(o) for o in q['options']) + (len(q['solution_html']) if solutions else 0) for q in qs)
    tin = en / 3.5 + len(qs) * (len(SYSTEM_PROMPT) / 3.0) * 0.2  # system prompt mostly cache reads
    tout_lo, tout_hi = en / 3.0, en / 1.8  # Devanagari takes more tokens than English
    # Batch prices for claude-opus-5-5: half of $4 in / $20 out per million tokens.
    lo = tin / 1e6 * 2 + tout_lo / 1e6 * 10
    hi = tin / 1e6 * 2 + tout_hi / 1e6 * 10
    return en, tin, (tout_lo, tout_hi), (lo, hi)


def collect(client, state, stream, src_by_uid, solutions):
    """Waits for this stream's submitted batches, saves good results, records failures."""
    st = state.setdefault(stream, {'batches': [], 'tries': {}, 'failed': {}})
    out_path = os.path.join(ROOT, 'data', f'{stream}-hi.json')
    out = load_json(out_path, {})
    for bid in list(st['batches']):
        while True:
            b = client.messages.batches.retrieve(bid)
            if b.processing_status == 'ended':
                break
            c = b.request_counts
            print(f'[{stream}] batch {bid}: {c.succeeded} done, {c.processing} in progress… (checking again in 60 s)')
            time.sleep(60)
        ok = bad = 0
        usage_in = usage_out = 0
        for r in client.messages.batches.results(bid):
            uid = r.custom_id
            if r.result.type != 'succeeded':
                st['failed'][uid] = r.result.type
                bad += 1
                continue
            msg = r.result.message
            usage_in += (msg.usage.input_tokens or 0) + (msg.usage.cache_read_input_tokens or 0) + (msg.usage.cache_creation_input_tokens or 0)
            usage_out += msg.usage.output_tokens or 0
            if msg.stop_reason in ('refusal', 'max_tokens'):
                st['failed'][uid] = msg.stop_reason
                bad += 1
                continue
            text = next((blk.text for blk in msg.content if blk.type == 'text'), '')
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                st['failed'][uid] = 'invalid json'
                bad += 1
                continue
            src = src_by_uid.get(uid)
            problem = check(src, data, solutions) if src else 'unknown uid'
            if problem:
                st['failed'][uid] = problem
                bad += 1
                continue
            entry = {'p': data['p']}
            if data['o']:
                entry['o'] = data['o']
            if solutions and data['s']:
                entry['s'] = data['s']
            out[uid] = entry
            st['failed'].pop(uid, None)
            ok += 1
        print(f'[{stream}] batch {bid}: {ok} saved, {bad} to retry · tokens in {usage_in:,} / out {usage_out:,}'
              f' · about ${usage_in / 1e6 * 2 + usage_out / 1e6 * 10:.2f}')
        st['batches'].remove(bid)
        save_json(out_path, out)
        register(stream, len(out))
        save_json(STATE_PATH, state)
    return out


def run_stream(client, state, stream, args):
    solutions = not args.no_solutions
    qs = questions_of(stream)
    src_by_uid = {q['uid']: q for q in qs}
    if client:
        collect(client, state, stream, src_by_uid, solutions)  # finish anything from an earlier run
    out = load_json(os.path.join(ROOT, 'data', f'{stream}-hi.json'), {})
    st = state.setdefault(stream, {'batches': [], 'tries': {}, 'failed': {}})
    reused = reuse_translations(qs, out, solutions)
    if reused:
        print(f'[{stream}] reused the Hindi of {reused} identical questions')
        if not args.dry_run:
            save_json(os.path.join(ROOT, 'data', f'{stream}-hi.json'), out)
            register(stream, len(out))
    todo = [q for q in qs if q['uid'] not in out and st['tries'].get(q['uid'], 0) < MAX_TRIES
            and (q['prompt_html'] or q['options'])]
    if args.sample:
        step = max(1, len(todo) // args.sample)  # spread the sample over chapters and sources
        todo = todo[::step][:args.sample]
    en, tin, tout, cost = estimate(todo, solutions)
    print(f'[{stream}] {len(out)} already translated · {len(todo)} to translate'
          f' ({en:,} chars{"" if solutions else ", without solutions"})'
          f' · about {tin / 1e3:,.0f}k input + {tout[0] / 1e3:,.0f}k–{tout[1] / 1e3:,.0f}k output tokens'
          f' · about ${cost[0]:.2f}–{cost[1]:.2f}')
    if args.dry_run or not todo:
        return
    for i in range(0, len(todo), BATCH_LIMIT):
        chunk = todo[i:i + BATCH_LIMIT]
        batch = client.messages.batches.create(requests=[request_for(q, solutions) for q in chunk])
        for q in chunk:
            st['tries'][q['uid']] = st['tries'].get(q['uid'], 0) + 1
        st['batches'].append(batch.id)
        save_json(STATE_PATH, state)
        print(f'[{stream}] submitted batch {batch.id} with {len(chunk)} questions')
    if args.no_wait:
        print(f'[{stream}] not waiting; run the same command again later to collect the results')
        return
    out = collect(client, state, stream, src_by_uid, solutions)
    failed = {u: why for u, why in st['failed'].items() if u not in out}
    print(f'[{stream}] done: {len(out)} of {len(qs)} questions in Hindi')
    if failed:
        print(f'[{stream}] {len(failed)} not saved yet (run again to retry, up to {MAX_TRIES} tries):')
        for u, why in list(failed.items())[:20]:
            print(f'    {u}: {why}')


def export_todo(stream, n, solutions):
    """Next n untranslated questions of a stream, for translating without the API."""
    out_path = os.path.join(ROOT, 'data', f'{stream}-hi.json')
    out = load_json(out_path, {})
    qs = questions_of(stream)
    reused = reuse_translations(qs, out, solutions)
    if reused:
        save_json(out_path, out)
        register(stream, len(out))
        print(f'[{stream}] reused the Hindi of {reused} identical questions')
    todo = [q for q in qs if q['uid'] not in out and (q['prompt_html'] or q['options'])]
    chunk = todo[:n]
    if not solutions:
        chunk = [dict(q, solution_html='') for q in chunk]
    path = os.path.join(CACHE_DIR, f'todo-{stream}.json')
    save_json(path, chunk)
    print(f'[{stream}] {len(out)} translated · {len(todo)} left · wrote {len(chunk)} to {path}')


def import_file(stream, path, solutions):
    """Merges {uid: {p, o, s}} from a file into data/<stream>-hi.json after the same checks as the API run."""
    src_by_uid = {q['uid']: q for q in questions_of(stream)}
    out_path = os.path.join(ROOT, 'data', f'{stream}-hi.json')
    out = load_json(out_path, {})
    got = load_json(path, {})
    if not isinstance(out, dict):
        raise ValueError(f'Existing Hindi data must be an object: {out_path}')
    if not isinstance(got, dict):
        raise ValueError('Translations file must be a JSON object keyed by question UID')
    ok, bad = 0, {}
    for uid, tr in got.items():
        src = src_by_uid.get(uid)
        if not src:
            bad[uid] = 'unknown uid'
            continue
        if not isinstance(tr, dict):
            bad[uid] = 'translation must be an object'
            continue
        opts = tr.get('o', [])
        if (not isinstance(tr.get('p', ''), str) or not isinstance(tr.get('s', ''), str)
                or not isinstance(opts, list) or any(not isinstance(option, str) for option in opts)):
            bad[uid] = 'p and s must be strings; o must be a list of strings'
            continue
        tr = {'p': tr.get('p', ''), 'o': opts, 's': tr.get('s', '')}
        why = check(src, tr, solutions)
        if why:
            bad[uid] = why
            continue
        entry = {'p': tr['p']}
        if tr['o']:
            entry['o'] = tr['o']
        if solutions and tr['s']:
            entry['s'] = tr['s']
        elif isinstance(out.get(uid), dict) and out[uid].get('s'):
            entry['s'] = out[uid]['s']
        out[uid] = entry
        ok += 1
    if out:
        save_json(out_path, out)
    register(stream, len(out))
    print(f'[{stream}] merged {ok} · {len(bad)} rejected · {len(out)} of {len(src_by_uid)} now in Hindi')
    for uid, why in bad.items():
        print(f'    {uid}: {why}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--stream', default='ssc', choices=['ssc', 'ssc-sci', 'ssc-math'])
    ap.add_argument('--sample', type=int, default=0, help='translate only N questions (to check quality and cost)')
    ap.add_argument('--no-solutions', action='store_true', help='translate questions and options only')
    ap.add_argument('--dry-run', action='store_true', help='count questions and estimate cost; no API calls')
    ap.add_argument('--no-wait', action='store_true', help='submit and exit; run again later to collect')
    ap.add_argument('--export', type=int, default=0, metavar='N', help='write the next N untranslated questions to .cache/hindi/todo-<stream>.json (no API)')
    ap.add_argument('--import', dest='import_path', metavar='FILE', help='merge translations {uid: {p, o, s}} from FILE (no API)')
    args = ap.parse_args()
    if args.export or args.import_path:
        streams = ['ssc-sci', 'ssc-math'] if args.stream == 'ssc' else [args.stream]
        for s in streams:
            if args.export:
                export_todo(s, args.export, not args.no_solutions)
            else:
                import_file(s, args.import_path, not args.no_solutions)
        return

    client = None
    if not args.dry_run:
        try:
            import anthropic
        except ImportError:
            sys.exit('Install the SDK first: pip install -r scripts/requirements.txt')
        client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or an `ant auth login` profile
    state = load_json(STATE_PATH, {})
    streams = ['ssc-sci', 'ssc-math'] if args.stream == 'ssc' else [args.stream]
    for s in streams:
        run_stream(client, state, s, args)


if __name__ == '__main__':
    main()
