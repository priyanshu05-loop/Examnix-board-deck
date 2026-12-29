#!/usr/bin/env python3
"""Scrape Maharashtra SSC Class 10 board papers (PYQs, 2020-2026) for Algebra, Geometry,
Science & Technology 1 and 2 from Shaalaa into data/ssc-math.json and data/ssc-sci.json,
and update data/manifest.json.

Standard library only. Run locally (not in CI), after scrape-textbook.py --stream ssc
(textbook questions are used to map board questions to chapters):

    python3 scripts/scrape-ssc-pyq.py                     # all four papers
    python3 scripts/scrape-ssc-pyq.py --subject alg --papers 1 --no-solutions   # quick test
    python3 scripts/scrape-ssc-pyq.py --subject sst       # History & Civics, Geography only

'all' is Maths + Science; Social Studies ('sst') needs scrape-textbook.py --stream sst first.
Shares the page cache (.cache/shaalaa/) and helpers with scrape-textbook.py.
Chapter mapping: (1) same Shaalaa question as a textbook question, (2) a concept already
mapped by (1), (3) closest textbook chapter by wording (TF-IDF over the textbook questions and
solutions, plus a small bonus from the keyword table below; ~95% right on questions with a
known chapter). Questions mapped by (3) are listed in .cache/ssc-pyq-mapping.txt for review.
"""
import argparse
import collections
import importlib.util
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbscrape', os.path.join(HERE, 'scrape-textbook.py'))
tb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tb)
ROOT, BASE = tb.ROOT, tb.BASE

LIST = BASE + '/search-question-papers/maharashtra-board-10th-standard-ssc-english-medium_662?subjects='
SUBJECTS = {
    # subj: (stream, listing filter, uid prefix)
    'alg': ('ssc-math', 'algebra-mathematics-1_3277', 'sscm'),
    'geo': ('ssc-math', 'geometry-mathematics-2_3278', 'sscm'),
    'sci1': ('ssc-sci', 'science-and-tech-1_3355', 'sscs'),
    'sci2': ('ssc-sci', 'science-and-tech-2_3285', 'sscs'),
    'hist': ('ssc-hist', 'history-and-political-science-social-science-1_3287', 'sschist'),
    'geog': ('ssc-geog', 'geography-social-science-2_3289', 'sscgeog'),
}
# 'all' stays Maths + Science; Social Studies has its own group, so a refresh of one never
# renumbers the uids (student progress, Hindi translations) of the other.
SUBJECT_GROUPS = {'all': ['alg', 'geo', 'sci1', 'sci2'], 'sst': ['geog', 'hist']}
SST_STREAMS = ('ssc-hist', 'ssc-geog')
FIRST_YEAR, LAST_YEAR = 2020, 2026
TITLES = {'alg': 'Algebra (Maths Part 1)', 'geo': 'Geometry (Maths Part 2)',
          'sci1': 'Science & Technology Part 1', 'sci2': 'Science & Technology Part 2',
          'hist': 'History & Political Science', 'geog': 'Geography'}

# Keyword fallback: chapter -> regex over concept + question text (lower case).
KEYWORDS = {
    'alg-01': r"linear equation|two variables|simultaneous|cramer|determinant|graph|reducible|\bx\s*\+\s*y\b",
    'alg-02': r"quadratic|discriminant|roots? of|nature of roots|completing the square|sum of the roots|product of the roots",
    'alg-03': r"arithmetic progression|\ba\.?p\.?\b|common difference|n\s*th term|nth term|sum of (the )?first|\bt_?n\b|\bs_?n\b|every year|each year|first year|second year|each month|every month|installment|instalment|increases? by",
    'alg-04': r"gst|tax invoice|share|mutual fund|brokerage|dividend|face value|market value|sip|input tax|cgst|sgst|igst",
    'alg-05': r"p\(a\)|p\(b\)|n\(s\)|n\(a\)|probability|sample space|event|dice|die |coin|cards?|random",
    'alg-06': r"\bmean\b|median|\bmode\b|frequency|pie diagram|class interval|histogram|frequency polygon|statistics|assumed mean|step deviation",
    'geo-01': r"similar|similarity|basic proportionality|bpt|ratio of (the )?areas|angle bisector|proportional",
    'geo-02': r"pythagoras|pythagorean|right angled triangle|hypotenuse|apollonius|triplet|30.?60.?90|45.?45.?90",
    'geo-03': r"circle|tangent|chord|\barc\b|inscribed|cyclic|secant|touching circles|intercepted",
    'geo-04': r"construct|draw a|construction",
    'geo-05': r"co-?ordinate|section formula|slope|distance formula|midpoint|centroid|collinear|x-axis|y-axis|origin",
    'geo-06': r"trigonometr|\bsin|\bcos\b|\bcos\s|\btan\b|\bcot\b|\bsec\b|\bcosec|θ|angle of elevation|angle of depression|height of",
    'geo-07': r"mensuration|volume|surface area|cone|cylinder|sphere|hemisphere|frustum|sector|arc length|segment",
    'sci1-01': r"gravitation|kepler|escape velocity|free fall|weight|acceleration due to gravity|\bg\b|newton'?s universal",
    'sci1-02': r"periodic|mendeleev|dobereiner|newlands|modern periodic|atomic radius|valency|group|period|metallic character",
    'sci1-03': r"chemical reaction|equation|oxidation|reduction|redox|displacement|combination reaction|decomposition|exothermic|endothermic|corrosion|rancidity|balanc",
    'sci1-04': r"electric current|resistance|heating effect|magnetic field|solenoid|electric motor|generator|electromagnetic induction|fleming|joule|galvanometer|alternating current|fuse",
    'sci1-05': r"heat|latent heat|specific heat|regelation|dew point|humidity|anomalous behaviour of water|calorimeter|hope'?s apparatus",
    'sci1-06': r"refraction|refractive index|snell|dispersion|total internal reflection|rainbow|twinkling",
    'sci1-07': r"lens|focal length|convex|concave|power of a lens|human eye|myopia|hypermetropia|presbyopia|magnification|accommodation",
    'sci1-08': r"metallurgy|metal|non-?metal|ore|alloy|reactivity series|roasting|calcination|smelting|gangue|amalgam|electrolytic refining|thermit",
    'sci1-09': r"carbon|hydrocarbon|alkane|alkene|alkyne|functional group|homologous|ethanol|ethanoic|ester|isomer|soap|detergent|catenation|polymer",
    'sci1-10': r"space|satellite|orbit|launch vehicle|isro|chandrayaan|mangalyaan|escape|geostationary|space debris",
    'sci2-01': r"heredity|evolution|dna|rna|protein synthesis|transcription|translation|darwin|lamarck|fossil|homologous organ|analogous|vestigial|speciation|carbon dating",
    'sci2-02': r"respiration|glycolysis|krebs|atp|mitosis|meiosis|cell division|nutrition|energy|aerobic|anaerobic|carbohydrate|protein|fat",
    'sci2-03': r"reproduction|asexual|sexual|pollination|fertili[sz]ation|menstrual|ovary|testis|reproductive health|twins|binary fission|budding|vegetative",
    'sci2-04': r"environment|ecosystem|biodiversity|conservation|pollution|hotspot|endangered|waste management|ecological|sacred grove",
    'sci2-05': r"green energy|power plant|thermal power|hydroelectric|nuclear|solar|wind energy|biogas|renewable|fossil fuel|generator|turbine",
    'sci2-06': r"classification|phylum|porifera|cnidaria|platyhelminthes|aschelminthes|annelida|arthropoda|mollusca|echinodermata|chordata|vertebrata|pisces|amphibia|reptilia|aves|mammalia|coelom|symmetry",
    'sci2-07': r"microb|bacteria|fungi|virus|yeast|fermentation|antibiotic|probiotic|lactobacill|biofuel|bioremediation|pathogen",
    'sci2-08': r"stem cell|biotechnology|organ donation|cloning|transgenic|genetic engineering|vaccine|gene therapy|bt cotton|biotech",
    'sci2-09': r"social health|addiction|stress|alcohol|tobacco|drug|cyber|mental health|smoking",
    'hist-01': r"voltaire|rank[eé]|karl marx|foucault|hegel|dialectic|annales|feminist|herodotus|modern historiography|class (theory|struggle)|archaeology of knowledge",
    'hist-02': r"bakhar|orientalist|nationalis|colonial histor|subaltern|marxist histor|sohagaura|savarkar|kosambi|cunningham|john marshall|rajatarangini|kalhan|tarabai",
    'hist-03': r"applied history|public history|museum|intangible|heritage sites?",
    'hist-04': r"\barts?\b|paint|sculpt|architect|temple|mathura school|warli|hemadpanti|chitrakathi|style",
    'hist-05': r"newspaper|television|radio|akashwani|media|press|darpan|bengal gazette|doordarshan|periodical|journal",
    'hist-06': r"theatre|drama|keertan|bharud|lalit|dashavatar|tamasha|powada|film|cinema|bhajan|puppet|entertainment",
    'hist-07': r"sport|game|olympic|dhyan ?chand|toy|mallakhamb|kabaddi|hockey|chess|cricket",
    'hist-08': r"touris|travel|thomas cook|marco polo|ibn batuta|bhilar|tourist|benjamin|yuan ch?wang|columbus",
    'hist-09': r"librar|archive|encyclop|kosh|dictionar|sources of history|conservation|preserv",
    'civ-01': r"judiciary|social justice|reservation|women|right.?based|right to information|decentrali|democra|constitution|voting age|court",
    'civ-02': r"election|commission|constituenc|code of conduct|vote|voter|midterm|ballot|evm",
    'civ-03': r"part(y|ies)|coalition|regionalis",
    'civ-04': r"movement|tribal|adivasi|farmer|consumer|environment|green revolution|worker",
    'civ-05': r"challenge|corrupt|criminali|terroris|naxal|left extrem|dynast|communalis",
    'geog-01': r"field visit|questionnaire|litter|visit",
    'geog-02': r"location|extent|hemisphere|latitud|longitud|historical background|independence|government|capital|area.?wise|indian ocean",
    'geog-03': r"physiograph|himalaya|highland|escarpment|plain|peninsul|plateau|river|drainage|amazon basin|coast|island|delta|ganga|pantanal|port",
    'geog-04': r"climat|rain|monsoon|temperature|cyclone|snowfall|wind|season|frost|tropic",
    'geog-05': r"vegetation|forest|wildlife|deciduous|evergreen|animal|deforestation|thorny|anaconda|condor",
    'geog-06': r"population|densit|sex ratio|age group|life expectancy|literacy|pyramid|birth rate|death rate",
    'geog-07': r"settlement|urbani[sz]|village|nucleated|dispersed|rural",
    'geog-08': r"econom|occupation|agricultur|mining|fishing|industr|trade|gdp|per capita|national income|coffee|export|primary activit|land availability",
    'geog-09': r"touris|transport|communicat|railway|road|waterway|telecom|internet|time zone|airway|standard time",
    'sci2-10': r"disaster|earthquake|flood|cyclone|landslide|first aid|fire|tsunami|drought|mock drill",
}

# Chapters checked by hand: mostly concept maps, whose only text is in the picture.
CHAPTER_FIX = {
    ('hist', '2020 March', '1.B.3'): 'hist-08', ('hist', '2020 March', '9.B'): 'civ-04',
    ('hist', '2022 April', '2.A.3'): 'hist-03', ('hist', '2022 April', '5.D'): 'hist-08',
    ('hist', '2023 March', '1.A.3'): 'hist-02', ('hist', '2023 July', '1.A.3'): 'hist-09',
    ('hist', '2024 July', '8.B.2'): 'civ-05',
    ('hist', '2025 March', '2.A.2'): 'hist-05', ('hist', '2025 March', '2.A.3'): 'hist-08',
    ('hist', '2025 March', '8.B.1'): 'civ-02', ('hist', '2025 March', '8.B.2'): 'civ-05',
    ('hist', '2025 July', '1. (B) (2)'): 'hist-04', ('hist', '2025 July', '8. (B) (1)'): 'civ-02',
    ('hist', '2026 March', '2. (A) (2)'): 'hist-03', ('hist', '2026 March', '2. (A) (3)'): 'hist-09',
    ('hist', '2026 March', '8. (B) (2)'): 'civ-04', ('hist', '2026 March', '9. (2)'): 'civ-05',
    ('geog', '2023 July', '1.ii'): 'geog-02', ('geog', '2024 March', '5.3'): 'geog-07',
    ('geog', '2024 July', '1.2'): 'geog-08', ('geog', '2024 July', '2.4'): 'geog-09',
    ('geog', '2026 March', '2. (1)'): 'geog-02', ('geog', '2026 March', '3. (1)'): 'geog-01',
    ('geog', '2026 March', '7. (3)'): 'geog-01',
}

DATE_RE = re.compile(r'Date\s*(?:&amp;|&)?\s*Time:\s*(\d{1,2})\w*\s+([A-Za-z]+)\s+(\d{4})', re.I)


def paper_links(subj, delay):
    page = tb.fetch(LIST + SUBJECTS[subj][1], delay)
    out = []
    for m in re.finditer(r'href="(/question-paper-solution/[^"]*-10th-standard-(\d{4})-(\d{4})([^"]*)_(\d+))"', page):
        path, y1, y2, rest, pid = m.groups()
        if 'model' in rest or 'shaalaa' in rest:
            continue  # Shaalaa practice papers, not board papers
        if not (FIRST_YEAR <= int(y2) <= LAST_YEAR):
            continue
        out.append({'url': BASE + path, 'acad': f'{y1}-{y2}', 'pid': int(pid)})
    seen, uniq = set(), []
    for p in sorted(out, key=lambda x: x['pid']):
        if p['url'] not in seen:
            seen.add(p['url'])
            uniq.append(p)
    return uniq


def parse_paper(page):
    """Return (date_label or None, [question dicts])."""
    dm = DATE_RE.search(page)
    label = f'{dm.group(3)} {dm.group(2).capitalize()}' if dm else None
    if not label:
        # Scanned papers have no date line; the page description names the session.
        om = re.search(r'og:description" content="[^"]*?\b(March|July)\s+(\d{4})', page)
        label = f'{om.group(2)} {om.group(1)}' if om else None
    qs, seen = [], set()
    for m in re.finditer(r'<div class="clearfix qbp_item qbp_item_depth_\d+"', page):
        item, _ = tb.balanced(page, m.start())
        qd = item.find('<div class="qp_result_data"')
        if qd < 0:
            continue
        head = re.search(r'<span class="score">\[([\d.]+)\]</span><span class="qn_number">([^<]*)</span>', item)
        block, _ = tb.balanced(item, qd)
        idm = re.search(r'data-id="(\d+)"', block)
        if idm and idm.group(1) in seen:
            continue
        if idm:
            seen.add(idm.group(1))
        htmls = [tb.inner(tb.balanced(block, h.start())[0]) for h in re.finditer(r'<div class="html_text"', block)]
        sm = re.search(r'class="button_link view_solution" href="([^"]+)"', block)
        cm = re.search(r'Concept:\s*(.*?)<br', block, re.S)
        qs.append({
            'qid': idm.group(1) if idm else '',
            'q_num': tb.to_text(head.group(2)) if head else '',
            'marks': float(head.group(1)) if head else 1.0,
            'prompt_inner': htmls[0] if htmls else '',
            'opts_inner': htmls[1] if len(htmls) > 1 else '',
            'solution_url': BASE + tb.html.unescape(sm.group(1)) if sm else '',
            'concept': tb.to_text(cm.group(1)) if cm else '',
        })
    return label, qs


HIST_SECTIONS = {'1A': 'mcq', '1B': 'pair', '2A': 'hmap', '2B': 'hnote', '3': 'sa2', '4': 'la4', '5': 'sa3',
                 '6': 'cmcq', '7': 'ctf', '8A': 'ccon', '8B': 'cmap', '9': 'cans'}
GEOG_SECTIONS = {'1': 'mcq', '2': 'vsa', '3': 'sa2', '4': 'gmap', '5': 'sa3', '6': 'graph', '7': 'la4'}


def sst_question(q_num):
    """('8', 'B') from any of '8.B.1', '8. (B) (1)', '8B'."""
    m = re.match(r'\W*(\d)\W*([AB](?![A-Z]))?', q_num.upper())
    if not m:
        raise ValueError(f'unexpected question number {q_num!r}')
    return m.group(1), m.group(2) or ''


def geog_sub(q_num):
    """Second level of a Geography question number, as '1'-'5': '7.1.ii' -> '1', '4. (B)' -> '2'."""
    m = re.match(r'\W*\d\W*([a-z]+|\d)', q_num.lower())
    sub = m.group(1) if m else ''
    return {'i': '1', 'ii': '2', 'iii': '3', 'iv': '4', 'v': '5', 'a': '1', 'b': '2', 'c': '3', 'd': '4'}.get(sub, sub)


def join_geog_halves(qs):
    """Geography Q.7 is 4M per question, but Shaalaa lists some as (a) + (b). Join those into one."""
    out = []
    for q in qs:
        prev = out[-1] if out else None
        if (prev and q['marks'] < 4 and prev['marks'] < 4 and sst_question(q['q_num'])[0] == '7'
                and sst_question(prev['q_num'])[0] == '7' and geog_sub(prev['q_num']) == geog_sub(q['q_num'])):
            prev['halves'].append(q)
            prev['marks'] += q['marks']
            continue
        q['halves'] = [q.copy()]
        out.append(q)
    for q in out:
        if len(q['halves']) > 1:
            q['q_num'] = '7.' + geog_sub(q['q_num'])
            q['prompt_inner'] = ''.join(f'<div>({c}) {h["prompt_inner"]}</div>' for c, h in zip('abcd', q['halves']))
    return out


def section_for(q_num, stream='', marks=0):
    """Board question number -> section. SSC Maths Q.5 (3M, any one) is its own section 'sa5'."""
    if stream == 'ssc-hist':
        n, part = sst_question(q_num)
        return HIST_SECTIONS.get(n + part) or HIST_SECTIONS[n]
    if stream == 'ssc-geog':
        n, _ = sst_question(q_num)
        if n == '4' and geog_sub(q_num) == '2':
            return 'gmap2'  # Q.4 (B) read the map; Q.4 (A) is marking an outline map
        # Q.3 is five 1M questions (any 4) in 2022 and since 2023 July; three 2M notes (any 2) otherwise.
        return 'one' if n == '3' and marks == 1 else GEOG_SECTIONS[n]
    n = q_num.upper().replace(' ', '')
    if stream == 'ssc-math' and n.startswith('5'):
        return 'sa5'
    if n.startswith('1.A'):
        return 'mcq'
    if n.startswith('1.B') or n.startswith('1.'):
        return 'vsa'
    if n.startswith('2'):
        return 'sa2'
    if n.startswith('3') or n.startswith('5'):
        return 'sa3'
    if n.startswith('4'):
        return 'la4'
    return 'sa2'


def chapter_prefix(subj, q_num):
    """Chapters a question can belong to. In the History paper Q.6-9 are Political Science (Civics)."""
    return 'civ-' if subj == 'hist' and int(sst_question(q_num)[0]) >= 6 else subj + '-'


def norm(s):
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


GENERIC_RE = re.compile(r'^(complete|observe|read|fill|study|identify|find|choose|match|mark|with the help)\b')


def repeat_key(q, stream):
    """Text that marks two board questions as the same one ('' = compare by Shaalaa id only)."""
    text = norm(q['prompt_text'])
    if stream not in SST_STREAMS:
        return text[:160]
    # "Identify the wrong pair" / "Complete the concept map" are worded alike every year:
    # the options or the picture are the real question.
    if q['options']:
        return text + ' | ' + ' '.join(sorted(norm(o) for o in q['options']))
    return '' if GENERIC_RE.match(text) and ('<img' in q['prompt_html'] or len(text) < 60) else text


STOP = set(('the and for are with from that this which what find following given write answer question then '
             'its into than when where how why give state explain name these those there their they have has was '
             'were will can also each other such using use used complete activity correct alternative choose '
             'statement').split())


def tokens(text):
    return [w for w in re.findall(r'[a-z]{3,}', text.lower()) if w not in STOP]


class ChapterIndex:
    """TF-IDF vector per chapter, built from the textbook questions and solutions."""

    def __init__(self, docs):
        df = collections.Counter()
        for _, text in docs:
            df.update(set(tokens(text)))
        self.idf = {w: math.log(len(docs) / (1 + c)) for w, c in df.items()}
        raw = collections.defaultdict(collections.Counter)
        for ch, text in docs:
            raw[ch].update(tokens(text))
        self.vec = {ch: self._norm(tf) for ch, tf in raw.items()}

    def _norm(self, tf):
        v = {w: (1 + math.log(c)) * self.idf.get(w, 0) for w, c in tf.items()}
        n = math.sqrt(sum(x * x for x in v.values())) or 1
        return {w: x / n for w, x in v.items()}

    def predict(self, prefix, text):
        q = self._norm(collections.Counter(tokens(text)))
        low = text.lower()
        best, score = None, -1.0
        for ch, v in self.vec.items():
            if not ch.startswith(prefix):
                continue
            sc = sum(x * v.get(w, 0) for w, x in q.items()) + 0.03 * len(re.findall(KEYWORDS[ch], low))
            if sc > score:
                best, score = ch, sc
        return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--subject', default='all', choices=sorted(SUBJECTS) + sorted(SUBJECT_GROUPS))
    ap.add_argument('--papers', type=int, default=0, help='limit papers per subject (test)')
    ap.add_argument('--no-solutions', action='store_true')
    ap.add_argument('--delay', type=float, default=1.5)
    args = ap.parse_args()
    subjects = SUBJECT_GROUPS.get(args.subject, [args.subject])

    # textbook question id -> chapter, for direct mapping
    tb_chapter, docs = {}, []
    tb_streams = {SUBJECTS[s][0] for s in subjects}
    if tb_streams & {'ssc-math', 'ssc-sci'}:
        tb_streams |= {'ssc-math', 'ssc-sci'}
    for stream in sorted(tb_streams):
        p = os.path.join(ROOT, 'data', f'{stream}-textbook.json')
        if os.path.exists(p):
            for q in json.load(open(p, encoding='utf8'))['questions']:
                tb_chapter[q['uid'].rsplit('-', 1)[1]] = q['chapter_id']
                docs.append((q['chapter_id'], q['prompt_text'] + ' ' + tb.to_text(q['solution_html'])[:800]))
    if not docs:
        sys.exit('Run scripts/scrape-textbook.py --stream ssc (or sst) first (needed for chapter mapping).')
    index = ChapterIndex(docs)

    raw = collections.defaultdict(list)   # subj -> list of (paper, question)
    archive = collections.defaultdict(list)
    for subj in subjects:
        papers = paper_links(subj, args.delay)
        if args.papers:
            papers = papers[-args.papers:]
        print(f'[{subj}] {len(papers)} official papers {FIRST_YEAR}-{LAST_YEAR}')
        seen_labels = set()
        for p in papers:
            page = tb.fetch(p['url'], args.delay)
            label, qs = parse_paper(page)
            if not label:
                label = p['acad'].split('-')[1] + ' March'
            row = {'paper': TITLES[subj] + ' · Board Paper', 'year': label,
                   'format': f'{len(qs)} solved questions' if qs else 'Scanned paper (images only)', 'url': p['url']}
            archive[subj].append(row)
            if not qs:
                print(f'  {label}: images only, skipped')
                continue
            if label in seen_labels:
                print(f'  {label}: duplicate paper, skipped {p["url"]}')
                continue
            seen_labels.add(label)
            if subj == 'geog':
                qs = join_geog_halves(qs)
            p['label'] = label
            p['paper_label'] = p['acad'] + ' Official' + (' (July)' if 'July' in label else '')
            print(f'  {label}: {len(qs)} questions', flush=True)
            for q in qs:
                raw[subj].append((p, q))

    # concept -> chapter learned from direct textbook matches
    concept_ch = collections.defaultdict(collections.Counter)
    for subj, items in raw.items():
        for p, q in items:
            ch = tb_chapter.get(q['qid'])
            if ch and q['concept']:
                concept_ch[q['concept']][ch] += 1

    review = []
    by_stream = collections.defaultdict(lambda: collections.defaultdict(list))
    stats = collections.Counter()
    for subj, items in raw.items():
        stream = SUBJECTS[subj][0]
        for p, q in items:
            if stream == 'ssc-hist' and q['marks'] == 1 and sst_question(q['q_num'])[0] == '7':
                q['marks'] = 2.0  # Shaalaa lists 1M for 2026 March; the paper only totals 40 with 2M each
            prefix = chapter_prefix(subj, q['q_num']) if stream == 'ssc-hist' else subj + '-'
            ch = tb_chapter.get(q['qid'])
            how = 'id'
            if not (ch and ch.startswith(prefix)):
                ch, how = None, 'concept'
                cc = concept_ch.get(q['concept'])
                if cc:
                    cand = [c for c, _ in cc.most_common() if c.startswith(prefix)]
                    ch = cand[0] if cand else None
            sol_html, correct = '', -1
            halves = q.get('halves') or [q]
            for i, h in enumerate(halves):
                if args.no_solutions or not h['solution_url']:
                    continue
                try:
                    part, correct = tb.parse_solution(tb.fetch(h['solution_url'].split('#')[0], args.delay))
                    sol_html += f'<p><strong>({"abcd"[i]})</strong></p>{part}' if len(halves) > 1 else part
                except Exception as e:  # noqa: BLE001
                    print(f'  solution failed {h["qid"]}: {e}', file=sys.stderr)
            if not ch:
                how = 'similarity'
                ch = index.predict(prefix, ' '.join([q['concept'], tb.to_text(q['prompt_inner']), tb.to_text(sol_html)[:800]]))
            fix = CHAPTER_FIX.get((subj, p['label'], q['q_num']))
            if fix:
                ch, how = fix, 'by hand'
            stats[how] += 1
            if how == 'similarity':
                review.append(f'{how}\t{ch}\t{p["label"]}\t{q["q_num"]}\t{q["concept"]}\t{tb.to_text(q["prompt_inner"])[:100]}')
            opts = []
            if q['opts_inner']:
                opts = [o for o in re.findall(r'<p>(.*?)</p>', q['opts_inner'], re.S) if tb.to_text(o)]
            prompt_inner = q['prompt_inner']
            is_mcq = len(opts) >= 2 and 0 <= correct < len(opts)
            if len(opts) >= 2 and not is_mcq:
                # No answer key: keep it as a written question with its options listed.
                prompt_inner += '<ol type="a">' + ''.join(f'<li>{o}</li>' for o in opts) + '</ol>'
            by_stream[stream][subj].append({
                'qid': q['qid'],
                'year': p['label'],
                'paper_label': p['paper_label'],
                'paper_url': p['url'],
                'source_name': 'Shaalaa',
                'q_num': q['q_num'],
                'marks': q['marks'] if q['marks'] % 1 else int(q['marks']),
                'is_mcq': is_mcq,
                'prompt_text': tb.to_text(prompt_inner),
                'prompt_html': '<div class="html_text">' + tb.fix_html(prompt_inner) + '</div>',
                'options': [tb.to_text(o) for o in opts] if is_mcq else [],
                'options_html': [tb.fix_html(o) for o in opts] if is_mcq else [],
                'correct_idx': correct if is_mcq else -1,
                'solution_url': q['solution_url'],
                'solution_html': sol_html,
                'chapter_id': ch,
                'section_id': section_for(q['q_num'], stream, q['marks']),
            })

    # repeats: same Shaalaa question or same normalised text across papers
    for stream, subjs in by_stream.items():
        for subj, qs in subjs.items():
            groups = collections.defaultdict(list)
            for q in qs:
                key = repeat_key(q, stream) or q['qid']
                groups[key].append(q)
                if q['qid']:
                    groups['id:' + q['qid']].append(q)
            for q in qs:
                years = set()
                for key in (repeat_key(q, stream), 'id:' + q['qid']):
                    years.update(x['year'] for x in groups.get(key, []))
                years.discard(q['year'])
                q['repeat_years'] = sorted(years)
                q['repeat_count'] = len(years) + 1

    write_streams(by_stream, archive, subjects)
    os.makedirs(os.path.join(ROOT, '.cache'), exist_ok=True)
    with open(os.path.join(ROOT, '.cache', 'ssc-pyq-mapping.txt'), 'w', encoding='utf8') as f:
        f.write('\n'.join(review))
    print('chapter mapping:', dict(stats), '- review list: .cache/ssc-pyq-mapping.txt')


def write_streams(by_stream, archive, subjects):
    man_path = os.path.join(ROOT, 'data', 'manifest.json')
    man = json.load(open(man_path, encoding='utf8'))
    for stream in sorted({SUBJECTS[s][0] for s in subjects}):
        path = os.path.join(ROOT, 'data', stream + '.json')
        data = json.load(open(path, encoding='utf8'))
        prefix = next(v[2] for v in SUBJECTS.values() if v[0] == stream)
        for subj in data['subjects']:
            if subj in subjects:
                qs = sorted(by_stream[stream].get(subj, []), key=lambda q: (q['year'], q['q_num']))
                data['subjects'][subj]['questions'] = qs
        n = 0
        for subj in data['subjects']:
            for q in data['subjects'][subj]['questions']:
                n += 1
                q['uid'] = f'{prefix}-{n}'
                q.pop('qid', None)
        allq = [q for s in data['subjects'].values() for q in s['questions']]
        papers = {(k, q['year']) for k, s in data['subjects'].items() for q in s['questions']}
        data['papersCount'] = len(papers)
        if allq:
            first = min(q['year'][:4] for q in allq) if stream in SST_STREAMS else FIRST_YEAR
            data['yearRange'] = f'{first}–{LAST_YEAR} Official'
        rows = [r for r in data.get('archiveRows', []) if 'textbook' in r.get('paper', '').lower() or 'Std 10' == r.get('year')]
        for subj in data['subjects']:
            rows += [r for r in archive.get(subj, [])]
        data['archiveRows'] = rows
        with open(path, 'w', encoding='utf8') as f:
            json.dump(data, f, ensure_ascii=False)
        for st in man['streams']:
            if st['id'] == stream:
                st['questionCount'] = len(allq)
                st['mcqCount'] = sum(1 for q in allq if q['is_mcq'])
                st['repeatCount'] = sum(1 for q in allq if q['repeat_count'] > 1)
                st['uids'] = [q['uid'] for q in allq]
                st['mcqUids'] = {q['uid']: q['correct_idx'] for q in allq if q['is_mcq']}
                st['papersCount'] = data['papersCount']
                st['yearRange'] = data['yearRange']
        print(f'[{stream}] wrote data/{stream}.json: {len(allq)} PYQs from {len(papers)} papers')
    with open(man_path, 'w', encoding='utf8') as f:
        f.write(json.dumps(man, ensure_ascii=False))


if __name__ == '__main__':
    main()
