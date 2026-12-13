/* Examnix-Boarddeck · Board Paper Generator
 * Build a board-pattern question paper from the existing PYQ + textbook datasets,
 * brand it for an institute, and export Question Paper / Answer Key / Solutions
 * as print-ready pages (browser "Save as PDF").
 * Self-contained: reads data through window.BoardDeckApp, never mutates app state.
 */
(function () {
  'use strict';

  const PAPERS_KEY = 'boarddeck_papers_v1';
  const PROFILE_KEY = 'boarddeck_paper_profile_v1';
  const DRAFT_KEY = 'boarddeck_paper_draft_v1';
  const MAX_QS = 150;
  const PAGE_SIZE = 25;
  const MARK_CHOICES = [0.5, 1, 1.5, 2, 3, 4, 5, 6, 7, 8, 10, 12];
  const GROUPED_SECTIONS = { mcq: 'Select and write the correct answer:', vsa: 'Answer the following:', mcq_g: 'Do as directed:' };
  const MATHJAX_SRC = 'https://cdn.jsdelivr.net/npm/mathjax@3/es5/startup.js';

  const DEFAULT_INSTRUCTIONS = [
    'All questions are compulsory.',
    'Figures to the right indicate full marks.',
    'Draw neat, labelled diagrams wherever necessary.',
    'For each MCQ, write the correct option letter along with the answer.',
    'Use of log table / calculator is allowed wherever permitted.'
  ].join('\n');
  const SSC_INSTRUCTIONS = [
    'All questions are compulsory.',
    'Use of calculator is not allowed.',
    'Figures to the right indicate full marks.',
    'Draw neat, labelled diagrams wherever necessary.',
    'For each MCQ, write the correct option letter along with the answer.'
  ].join('\n');

  const CET_INSTRUCTIONS = [
    'All questions are compulsory. Each question has exactly one correct option.',
    'Physics and Chemistry carry 1 mark per question; Mathematics carries 2 marks per question.',
    'There is no negative marking.',
    'Mark the correct option clearly. Rough work may be done on the question paper.',
    'Use of calculator or log table is not allowed.'
  ].join('\n');

  const app = () => window.BoardDeckApp;
  const esc = (s) => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const toast = (m, k) => app() && app().showToast(m, k);

  /* ───────────── persistence ───────────── */
  function readJSON(key, fallback) {
    try { const v = JSON.parse(localStorage.getItem(key) || 'null'); return v == null ? fallback : v; } catch (_) { return fallback; }
  }
  function writeJSON(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); return true; } catch (_) {
      toast('Browser storage is full. Try a smaller header/logo image.', 'err');
      return false;
    }
  }

  const PROFILE_FIELDS = ['instituteName', 'headerImg', 'logoImg', 'watermark', 'watermarkText', 'border', 'optStyle', 'wishText'];
  let profile = Object.assign({
    instituteName: '',
    headerImg: '',
    logoImg: '',
    watermark: 'none',
    watermarkText: '',
    border: true,
    optStyle: 'alpha',
    wishText: 'Wish you all the best'
  }, readJSON(PROFILE_KEY, {}));

  function todayISO() {
    const d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }
  function fmtDate(iso) {
    const m = String(iso || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    return m ? m[3] + '/' + m[2] + '/' + m[1] : String(iso || '');
  }

  // SSC Class 10 streams are textbook-only, 40-mark, 2-hour papers.
  function isSsc() { const st = app() && app().stream; return !!(st && st.group === 'ssc'); }
  // SSC stream with no board papers yet: textbook is the only question source.
  function tbOnly() { return isSsc() && !app().stream.papersCount; }
  // MHT CET streams: MCQ-only, shift-wise papers with sharded HTML.
  function isCet() { const st = app() && app().stream; return !!(st && st.group === 'mhtcet'); }
  function cetDuration() {
    const mins = (app().stream && app().stream.examMinutes) || 90;
    return mins + ' Minutes';
  }

  function newPaperSettings(subjTitle) {
    const ssc = isSsc();
    const cet = isCet();
    return {
      testName: '',
      std: cet ? '' : ssc ? 'X' : 'XII',
      subjectLabel: subjTitle || '',
      date: todayISO(),
      duration: cet ? cetDuration() : ssc ? '2 Hours' : '3 Hours',
      hideDateTime: false,
      numStart: 1,
      paperSet: 1,
      shuffleOpts: false,
      groupSections: !cet,
      twoCol: false,
      hideMarks: false,
      remark: '',
      instructions: cet ? CET_INSTRUCTIONS : ssc ? SSC_INSTRUCTIONS : DEFAULT_INSTRUCTIONS,
      secNotes: {},
      saveOnDownload: true
    };
  }

  // One in-memory draft per stream, mirrored to localStorage so a reload keeps the selection.
  const DRAFTS = readJSON(DRAFT_KEY, {});
  let S = null; // active draft
  let draftTimer = null;
  function persistDraft() {
    clearTimeout(draftTimer);
    draftTimer = setTimeout(() => {
      const out = {};
      for (const k of Object.keys(DRAFTS)) {
        const d = DRAFTS[k];
        out[k] = { subj: d.subj, source: d.source, items: d.items, paper: d.paper, editingId: d.editingId };
      }
      writeJSON(DRAFT_KEY, out);
    }, 250);
  }

  function ensureDraft(sid) {
    const st = app().stream;
    let d = DRAFTS[sid];
    if (!d || !d.ui) {
      const saved = d || {};
      const subj = saved.subj && st.subjects[saved.subj] ? saved.subj : app().subj in st.subjects ? app().subj : st.defaultSubj;
      d = DRAFTS[sid] = {
        sid,
        subj,
        source: saved.source || (st.group === 'ssc' ? (st.papersCount ? 'both' : 'tb') : 'pyq'),
        items: Array.isArray(saved.items) ? saved.items : [],
        paper: Object.assign(newPaperSettings(subjectTitle(st, subj)), saved.paper || {}),
        editingId: saved.editingId || null,
        ui: { step: 'select', openCh: null, shown: PAGE_SIZE, randomOpen: false, filters: { section: 'all', year: 'all', mcqOnly: false, search: '', showSol: false } }
      };
    }
    if (st.group === 'ssc' && !st.papersCount) d.source = 'tb';
    else if (!app().streamHasTextbook(sid) && d.source !== 'pyq') d.source = 'pyq';
    return d;
  }

  /* ───────────── data helpers ───────────── */
  function subjectTitle(st, subj) {
    const s = st && st.subjects[subj];
    if (!s) return '';
    return String(s.title || s.navTitle || '').replace(/\s*\(.*?\)\s*/g, ' ').trim();
  }
  function sections() { return (app().stream && app().stream.sections) || []; }
  function hasSec(id) { return sections().some(s => s[0] === id); }
  function secTitle(id) { const s = sections().find(x => x[0] === id); return s ? s[1] : id; }
  function secInfo(id) {
    const t = secTitle(id);
    const lm = t.match(/^(Section\s+[A-Z]+(?:\/[A-Z]+)?)\s*:/i);
    const letter = lm ? lm[1].replace(/^section\s+/i, '').toUpperCase() : '';
    let name = t.replace(/^Section\s+[^:]+:\s*/i, '').replace(/\s*\([^)]*\)\s*/g, ' ').replace(/\s+/g, ' ').trim();
    if (!name) name = t;
    return { letter, name };
  }
  function attemptHint(id) {
    const s = sections().find(x => x[0] === id);
    const m = s && String(s[2] || '').match(/Attempt any \d+(?: of \d+)?/i);
    return m ? m[0].replace(/ of \d+/i, '') : '';
  }

  let INDEX = { sid: null, tbCount: -1, map: new Map() };
  function index() {
    const sid = app().streamId;
    const tb = app().getTextbookQs(sid);
    if (INDEX.sid !== sid || INDEX.tbCount !== tb.length) {
      const map = new Map();
      for (const q of app().getStreamAllQs(app().stream)) map.set(q.uid, { q, src: 'pyq' });
      for (const q of tb) map.set(q.uid, { q, src: 'tb' });
      INDEX = { sid, tbCount: tb.length, map };
    }
    return INDEX.map;
  }
  function lookup(uid) { return index().get(uid) || null; }
  function tbLoaded() { const sid = app().streamId; return !app().streamHasTextbook(sid) || app().textbookReady(sid); }

  function textLen(html) { return String(html || '').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim().length; }
  let mcqMarksCache = { sid: null, v: 1 };
  function streamMcqMarks() {
    const sid = app().streamId;
    if (mcqMarksCache.sid === sid) return mcqMarksCache.v;
    const cnt = {};
    for (const q of app().getStreamAllQs(app().stream)) if (q.section_id === 'mcq' && q.marks > 0) cnt[q.marks] = (cnt[q.marks] || 0) + 1;
    let best = 1, bn = 0;
    for (const k of Object.keys(cnt)) if (cnt[k] > bn) { bn = cnt[k]; best = Number(k); }
    mcqMarksCache = { sid, v: best };
    return best;
  }
  function defaultMarks(q, src) {
    if (src === 'pyq') return q.marks > 0 ? q.marks : 1;
    if (q.is_mcq && q.options && q.options.length) return streamMcqMarks();
    const n = textLen(q.solution_html);
    if (n < 220) return 1;
    if (n < 800) return 2;
    if (n < 1600) return 3;
    return 4;
  }
  function secFor(q, src, marks) {
    if (src === 'pyq') return q.section_id;
    if (q.is_mcq && q.options && q.options.length && hasSec('mcq')) return 'mcq';
    const want = marks <= 1 ? 'vsa' : marks <= 2 ? 'sa2' : marks <= 3 ? 'sa3' : 'la4';
    if (hasSec(want)) return want;
    const secs = sections();
    return secs.length ? secs[secs.length - 1][0] : 'other';
  }
  // A stream may fix the marks of a section for textbook questions (e.g. SSC Science Q.4 = 5M).
  function tbItem(q) {
    let marks = defaultMarks(q, 'tb');
    const sec = secFor(q, 'tb', marks);
    const fixed = app().stream && app().stream.tbSectionMarks;
    if (fixed && fixed[sec] > 0) marks = fixed[sec];
    return { marks, sec };
  }
  function makeItem(q, src) {
    if (src === 'tb') { const t = tbItem(q); return { uid: q.uid, src, marks: t.marks, sec: t.sec }; }
    const marks = defaultMarks(q, src);
    return { uid: q.uid, src, marks, sec: secFor(q, src, marks) };
  }
  function totals(items) {
    let m = 0;
    for (const it of items) m += Number(it.marks) || 0;
    return { count: items.length, marks: Math.round(m * 10) / 10 };
  }
  function fmtM(n) { return Number.isInteger(n) ? String(n) : String(n); }

  function yearKey(y) {
    const m = String(y || '').match(/\d{4}/);
    return (m ? parseInt(m[0], 10) : 0) * 10 + (String(y).includes('July') ? 1 : 2);
  }
  // Newest first; shift-wise papers (paper_date) by date, evening after morning.
  function qDateKey(q) { return (q.paper_date || '') + (/evening/i.test(q.year || '') ? 'b' : 'a'); }
  function cmpNewest(a, b) {
    return (yearKey(b.year) - yearKey(a.year)) || (qDateKey(b) < qDateKey(a) ? -1 : qDateKey(b) > qDateKey(a) ? 1 : 0);
  }

  function chapterPool(chId) {
    const d = S;
    const st = app().stream;
    const out = [];
    if (d.source !== 'tb') {
      const qs = (st.subjects[d.subj] ? st.subjects[d.subj].questions : []).filter(q => q.chapter_id === chId);
      qs.sort((a, b) => cmpNewest(a, b) || (app().extractQSortKey(a.q_num) < app().extractQSortKey(b.q_num) ? -1 : 1));
      for (const q of qs) { const marks = defaultMarks(q, 'pyq'); out.push({ q, src: 'pyq', marks, sec: secFor(q, 'pyq', marks) }); }
    }
    if (d.source !== 'pyq') {
      for (const q of app().getTextbookQs(app().streamId).filter(x => x.chapter_id === chId)) {
        const t = tbItem(q);
        out.push({ q, src: 'tb', marks: t.marks, sec: t.sec });
      }
    }
    // Group by paper section (MCQ → VSA → SA → LA) so PYQs and textbook questions mix per type.
    const order = sections().map(s => s[0]);
    const rank = (k) => { const i = order.indexOf(k); return i < 0 ? order.length : i; };
    return out.map((e, i) => ({ e, i })).sort((a, b) => (rank(a.e.sec) - rank(b.e.sec)) || (a.i - b.i)).map(x => x.e);
  }

  function filteredPool(chId) {
    const f = S.ui.filters;
    let list = chapterPool(chId);
    if (f.section !== 'all') list = list.filter(e => e.sec === f.section);
    if (f.year !== 'all') list = list.filter(e => e.src === 'pyq' && e.q.year === f.year);
    if (f.mcqOnly) list = list.filter(e => e.q.is_mcq && e.q.options && e.q.options.length);
    const s = f.search.trim().toLowerCase();
    if (s) {
      list = list.filter(e => (e.q.prompt_text || '').toLowerCase().includes(s) ||
        (e.q.year || '').toLowerCase().includes(s) || (e.q.exercise || '').toLowerCase().includes(s) ||
        (e.q.options || []).some(o => String(o).toLowerCase().includes(s)));
    }
    return list;
  }

  function isSelected(uid) { return S.items.some(it => it.uid === uid); }

  /* ───────────── seeded shuffle (paper sets) ───────────── */
  function rng(seed) {
    let a = seed >>> 0;
    return function () {
      a = (a + 0x6D2B79F5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function shuffled(arr, rand) {
    const a = arr.slice();
    for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(rand() * (i + 1)); const t = a[i]; a[i] = a[j]; a[j] = t; }
    return a;
  }
  function strHash(s) { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; }

  function toRoman(n) {
    const t = [[10, 'x'], [9, 'ix'], [5, 'v'], [4, 'iv'], [1, 'i']];
    let out = '';
    if (n >= 40) return String(n);
    for (const [v, r] of t) while (n >= v) { out += r; n -= v; }
    return out;
  }
  function optLabel(i, style) { return style === 'num' ? '(' + (i + 1) + ')' : '(' + String.fromCharCode(65 + i) + ')'; }

  /* Resolve items → ordered blocks with numbering, shuffles and answer mapping. */
  function resolvePaper(items, paper) {
    const secOrder = sections().map(s => s[0]);
    const set = Math.max(1, Math.min(4, parseInt(paper.paperSet, 10) || 1));
    const rand = rng(strHash(items.map(i => i.uid).join('|')) + set * 7919);
    const entries = [];
    let missing = 0;
    for (const it of items) {
      const hit = lookup(it.uid);
      if (!hit) { missing++; continue; }
      const q = hit.q;
      const hasOpts = !!(q.is_mcq && q.options && q.options.length);
      let perm = hasOpts ? q.options.map((_, i) => i) : [];
      if (hasOpts && set > 1 && paper.shuffleOpts) perm = shuffled(perm, rand);
      entries.push({ q, it, hasOpts, perm, correct: hasOpts && q.correct_idx >= 0 ? perm.indexOf(q.correct_idx) : -1 });
    }
    const bySec = new Map();
    for (const e of entries) {
      const k = secOrder.includes(e.it.sec) ? e.it.sec : '__other';
      if (!bySec.has(k)) bySec.set(k, []);
      bySec.get(k).push(e);
    }
    const order = secOrder.filter(k => bySec.has(k));
    if (bySec.has('__other')) order.push('__other');

    const blocks = [];
    let qno = Math.max(1, parseInt(paper.numStart, 10) || 1);
    if (paper.groupSections && !isCet()) {
      for (const k of order) {
        let list = bySec.get(k);
        if (set > 1) list = shuffled(list, rand);
        const info = k === '__other' ? { letter: '', name: 'Other Questions' } : secInfo(k);
        const grouped = !!GROUPED_SECTIONS[k];
        const block = { sec: k, letter: info.letter, name: info.name, grouped, note: (paper.secNotes && paper.secNotes[k]) || '', entries: [] };
        if (grouped) {
          block.qno = qno++;
          block.instr = GROUPED_SECTIONS[k];
          list.forEach((e, i) => block.entries.push(Object.assign({}, e, { label: '(' + toRoman(i + 1) + ')', ref: 'Q.' + block.qno + ' (' + toRoman(i + 1) + ')' })));
        } else {
          list.forEach(e => { const n = qno++; block.entries.push(Object.assign({}, e, { label: 'Q.' + n, ref: 'Q.' + n })); });
        }
        const ms = block.entries.map(e => Number(e.it.marks) || 0);
        block.total = Math.round(ms.reduce((a, b) => a + b, 0) * 10) / 10;
        block.uniform = ms.every(m => m === ms[0]) ? ms[0] : null;
        blocks.push(block);
      }
    } else {
      let list = [];
      for (const k of order) list = list.concat(bySec.get(k));
      if (set > 1) list = shuffled(list, rand);
      const block = { sec: 'all', letter: '', name: '', grouped: false, note: '', entries: [] };
      list.forEach(e => { const n = qno++; block.entries.push(Object.assign({}, e, { label: n + '.', ref: 'Q.' + n })); });
      blocks.push(block);
    }
    const t = totals(entries.map(e => e.it));
    return { blocks, count: t.count, marks: t.marks, missing, set };
  }

  /* ───────────── printable document ───────────── */
  function cleanHtml(html) {
    return String(html || '')
      .replace(/\sloading=("|')lazy\1/gi, ' loading="eager"')
      .replace(/<script[\s\S]*?<\/script>/gi, '');
  }
  function promptHtml(q) { return cleanHtml(q.prompt_html) || '<p>' + esc(q.prompt_text) + '</p>'; }
  function optionBody(q, i) { return (q.options_html && q.options_html[i]) ? cleanHtml(q.options_html[i]) : esc(q.options[i]); }

  function optionsHtml(e, style, markCorrect) {
    if (!e.hasOpts) return '';
    const q = e.q;
    const lens = e.perm.map(i => textLen(q.options_html && q.options_html[i] ? q.options_html[i] : q.options[i]));
    const maxLen = Math.max.apply(null, lens.concat([0]));
    const cols = maxLen <= 18 ? 4 : maxLen <= 48 ? 2 : 1;
    return '<div class="opts c' + cols + '">' + e.perm.map((orig, j) =>
      '<div class="opt' + (markCorrect && j === e.correct ? ' ok' : '') + '"><b>' + optLabel(j, style) + '</b> <span>' + optionBody(q, orig) + '</span></div>'
    ).join('') + '</div>';
  }

  function marksTag(m, hide) { return hide ? '' : '<div class="qm">[' + esc(fmtM(Number(m) || 0)) + ']</div>'; }

  function headerHtml(ctx, kindLabel) {
    const p = ctx.paper, pr = ctx.profile, r = ctx.resolved;
    const left = [
      !isCet() && p.std ? '<div><b>Std :</b> ' + esc(p.std) + '</div>' : '',
      '<div><b>Subject :</b> ' + esc(p.subjectLabel || ctx.subject) + '</div>',
      (ctx.kind === 'qp' && p.hideMarks) ? '' : '<div><b>Total Marks :</b> ' + esc(fmtM(r.marks)) + '</div>'
    ].join('');
    const right = p.hideDateTime ? '' : [
      p.date ? '<div><b>Date :</b> ' + esc(fmtDate(p.date)) + '</div>' : '',
      p.duration ? '<div><b>Time :</b> ' + esc(p.duration) + '</div>' : ''
    ].join('');
    const setTag = r.set > 1 || ctx.paper.paperSet > 1 ? '<div class="set">Paper Set : ' + String.fromCharCode(64 + r.set) + '</div>' : '';
    return (pr.headerImg ? '<div class="hdr-img"><img src="' + pr.headerImg + '" alt=""></div>' : '') +
      (pr.instituteName ? '<div class="inst">' + esc(pr.instituteName) + '</div>' : '') +
      '<div class="meta"><div class="l">' + left + '</div><div class="c"><div class="tname">' + esc(p.testName || 'Test') + '</div>' +
      (kindLabel ? '<div class="kind">' + esc(kindLabel) + '</div>' : '') + setTag + '</div><div class="r">' + right + '</div></div><hr class="rule">';
  }

  function qpBody(ctx) {
    const p = ctx.paper, style = ctx.profile.optStyle, r = ctx.resolved;
    let html = '';
    const ins = String(p.instructions || '').split('\n').map(s => s.trim()).filter(Boolean);
    if (ins.length) html += '<div class="instr"><b>General Instructions:</b><ol>' + ins.map(s => '<li>' + esc(s) + '</li>').join('') + '</ol></div>';
    if (p.remark && p.remark.trim()) html += '<div class="remark">' + esc(p.remark.trim()).replace(/\n/g, '<br>') + '</div>';
    html += '<div class="qwrap' + (p.twoCol ? ' two' : '') + '">';
    let lastLetter = null;
    for (const b of r.blocks) {
      if (b.letter && b.letter !== lastLetter) { html += '<div class="sec-h">SECTION – ' + esc(b.letter) + '</div>'; lastLetter = b.letter; }
      if (b.grouped) {
        const mk = p.hideMarks ? '' : (b.uniform != null ? '[' + b.entries.length + ' × ' + fmtM(b.uniform) + ' = ' + fmtM(b.total) + ']' : '[' + fmtM(b.total) + ']');
        html += '<div class="grp-h"><span class="gq">Q.' + b.qno + '</span><span class="gt">' + esc(b.instr) + (b.note ? ' <i>(' + esc(b.note) + ')</i>' : '') + '</span><span class="gm">' + mk + '</span></div>';
        for (const e of b.entries) {
          html += '<div class="q sub"><div class="qn">' + e.label + '</div><div class="qb">' + promptHtml(e.q) + optionsHtml(e, style, false) + '</div>' + marksTag(e.it.marks, true) + '</div>';
        }
      } else {
        if (b.name) html += '<div class="grp-h plain"><span class="gt">' + esc(b.name) + (b.note ? ' <i>(' + esc(b.note) + ')</i>' : '') + '</span>' + (p.hideMarks ? '' : '<span class="gm">[' + fmtM(b.total) + ']</span>') + '</div>';
        for (const e of b.entries) {
          html += '<div class="q"><div class="qn">' + e.label + '</div><div class="qb">' + promptHtml(e.q) + optionsHtml(e, style, false) + '</div>' + marksTag(e.it.marks, p.hideMarks) + '</div>';
        }
      }
    }
    html += '</div>';
    if (ctx.profile.wishText && ctx.profile.wishText.trim()) html += '<div class="wish">*** ' + esc(ctx.profile.wishText.trim()) + ' ***</div>';
    return html;
  }

  function keyBody(ctx) {
    const style = ctx.profile.optStyle;
    const rows = [];
    for (const b of ctx.resolved.blocks) for (const e of b.entries) rows.push(e);
    const mcq = rows.filter(e => e.hasOpts);
    const desc = rows.filter(e => !e.hasOpts);
    let html = '';
    if (mcq.length) {
      html += '<div class="grp-h plain"><span class="gt">Objective Answers</span></div><table class="key"><thead><tr><th>Q. No.</th><th>Answer</th><th>Q. No.</th><th>Answer</th></tr></thead><tbody>';
      const cell = (e) => {
        if (!e) return '<td></td><td></td>';
        const ans = e.correct >= 0 ? '<b>' + optLabel(e.correct, style) + '</b> ' + optionBody(e.q, e.perm[e.correct]) : '<i>Refer solution</i>';
        return '<td class="kq">' + esc(e.ref) + '</td><td>' + ans + '</td>';
      };
      for (let i = 0; i < mcq.length; i += 2) html += '<tr>' + cell(mcq[i]) + cell(mcq[i + 1]) + '</tr>';
      html += '</tbody></table>';
    }
    if (desc.length) {
      html += '<div class="grp-h plain"><span class="gt">Descriptive Questions</span></div><table class="key"><thead><tr><th>Q. No.</th><th>Marks</th><th>Hint</th></tr></thead><tbody>';
      for (const e of desc) {
        const hint = textLen(e.q.solution_html) ? 'See full solution set' : 'Refer textbook / source';
        html += '<tr><td class="kq">' + esc(e.ref) + '</td><td>' + esc(fmtM(Number(e.it.marks) || 0)) + '</td><td>' + hint + '</td></tr>';
      }
      html += '</tbody></table>';
    }
    return html;
  }

  function solBody(ctx) {
    const style = ctx.profile.optStyle;
    let html = '';
    let lastLetter = null;
    for (const b of ctx.resolved.blocks) {
      if (b.letter && b.letter !== lastLetter) { html += '<div class="sec-h">SECTION – ' + esc(b.letter) + '</div>'; lastLetter = b.letter; }
      if (b.name) html += '<div class="grp-h plain"><span class="gt">' + esc(b.grouped ? 'Q.' + b.qno + ' ' + b.name : b.name) + '</span></div>';
      for (const e of b.entries) {
        const ans = e.hasOpts && e.correct >= 0
          ? '<div class="ans"><b>Answer:</b> ' + optLabel(e.correct, style) + ' ' + optionBody(e.q, e.perm[e.correct]) + '</div>' : '';
        const sol = e.q.solution_html ? cleanHtml(e.q.solution_html) : '<p><i>No worked solution available for this question.</i></p>';
        html += '<div class="q sol"><div class="qn">' + esc(b.grouped ? e.label : e.label) + '</div><div class="qb">' + promptHtml(e.q) + optionsHtml(e, style, true) + ans +
          '<div class="solbox"><div class="sl">Solution</div>' + sol + '</div></div>' + marksTag(e.it.marks, false) + '</div>';
      }
    }
    return html;
  }

  const DOC_CSS = `
@page { size: A4; margin: 10mm; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #dfe3ea; }
body { font-family: "Times New Roman", Times, "Noto Serif", Georgia, serif; color: #000; font-size: 11.5pt; line-height: 1.42; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.bar { position: sticky; top: 0; z-index: 5; display: flex; gap: 10px; align-items: center; justify-content: space-between; flex-wrap: wrap; padding: 10px 14px; background: #12141a; color: #f3f5f8; font: 500 13px/1.3 system-ui, sans-serif; }
.bar button { font: 600 13px system-ui, sans-serif; border: 0; border-radius: 999px; padding: 9px 16px; cursor: pointer; background: #d4ff00; color: #07080a; }
.bar button.ghost { background: transparent; color: #f3f5f8; border: 1px solid rgba(255,255,255,.25); }
.bar .tip { color: #a8b0bf; font-size: 12px; }
.sheet { position: relative; background: #fff; width: 100%; max-width: 200mm; margin: 14px auto; padding: 7mm 8mm; box-shadow: 0 6px 30px rgba(0,0,0,.18); }
.sheet.bordered { border: 1.3px solid #000; -webkit-box-decoration-break: clone; box-decoration-break: clone; }
.wm { position: fixed; inset: 0; display: flex; align-items: center; justify-content: center; pointer-events: none; z-index: 0; opacity: .08; }
.wm img { max-width: 62%; max-height: 62%; }
.wm span { font: 700 64pt/1 Arial, sans-serif; transform: rotate(-32deg); white-space: nowrap; color: #000; }
.content { position: relative; z-index: 1; }
.hdr-img { text-align: center; margin-bottom: 2mm; }
.hdr-img img { max-width: 100%; max-height: 42mm; object-fit: contain; }
.inst { text-align: center; font-size: 19pt; font-weight: 700; letter-spacing: .2px; margin: 1mm 0 2mm; }
.meta { display: grid; grid-template-columns: 1fr auto 1fr; gap: 4mm; align-items: end; font-size: 10.5pt; }
.meta .c { text-align: center; }
.meta .r { text-align: right; }
.tname { font-size: 13pt; font-weight: 700; }
.kind { font-size: 11pt; font-weight: 700; text-transform: uppercase; letter-spacing: .6px; margin-top: 1mm; }
.set { font-size: 10pt; margin-top: .5mm; }
hr.rule { border: 0; border-top: 1.4px solid #000; margin: 2.5mm 0 3mm; }
.instr { font-size: 10.5pt; margin-bottom: 3mm; }
.instr ol { margin: 1mm 0 0; padding-left: 7mm; }
.remark { border: 1px dashed #555; padding: 2mm 3mm; font-size: 10.5pt; margin-bottom: 3mm; }
.qwrap.two { column-count: 2; column-gap: 7mm; column-rule: .6px solid #777; }
.sec-h { text-align: center; font-weight: 700; font-size: 12pt; letter-spacing: .5px; margin: 4mm 0 2mm; break-after: avoid; page-break-after: avoid; column-span: all; }
.grp-h { display: grid; grid-template-columns: auto 1fr auto; gap: 2mm; font-weight: 700; margin: 3mm 0 1.5mm; break-after: avoid; page-break-after: avoid; }
.grp-h.plain { grid-template-columns: 1fr auto; text-decoration: none; }
.grp-h.plain .gt { text-decoration: underline; }
.grp-h i { font-weight: 400; }
.gm, .qm { white-space: nowrap; font-weight: 700; }
.q { display: grid; grid-template-columns: 11mm 1fr auto; gap: 1.5mm; margin: 0 0 2.6mm; break-inside: avoid; page-break-inside: avoid; }
.q.sub { grid-template-columns: 9mm 1fr; padding-left: 4mm; }
.q.sol { break-inside: auto; page-break-inside: auto; border-bottom: .6px solid #bbb; padding-bottom: 2.5mm; margin-bottom: 3mm; }
.qn { font-weight: 700; }
.qb { min-width: 0; overflow-wrap: anywhere; }
.qb p { margin: 0 0 1mm; }
.qb img { max-width: 100%; height: auto; vertical-align: middle; }
.qb table { border-collapse: collapse; margin: 1mm 0; max-width: 100%; }
.qb th, .qb td { border: .7px solid #444; padding: 1mm 2mm; vertical-align: top; }
.qb pre { white-space: pre-wrap; font: 9.5pt/1.35 "Courier New", monospace; margin: 1mm 0; }
.opts { display: grid; gap: .6mm 4mm; margin-top: 1mm; }
.opts.c4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.opts.c2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.opts.c1 { grid-template-columns: 1fr; }
.qwrap.two .opts.c4 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.opt { display: flex; gap: 1.5mm; min-width: 0; }
.opt span { min-width: 0; }
.opt span p { display: inline; margin: 0; }
.opt.ok b { text-decoration: underline; }
.ans { margin-top: 1.5mm; }
.solbox { margin-top: 1.5mm; padding: 1.5mm 3mm; border-left: 2px solid #000; background: #f6f6f6; font-size: 10.5pt; }
.solbox .sl { font-weight: 700; font-size: 9.5pt; text-transform: uppercase; letter-spacing: .5px; margin-bottom: .5mm; }
table.key { width: 100%; border-collapse: collapse; font-size: 10.5pt; margin-bottom: 4mm; }
table.key th, table.key td { border: .7px solid #444; padding: 1.2mm 2mm; text-align: left; vertical-align: top; }
table.key th { background: #eee; }
table.key td p { display: inline; margin: 0; }
.kq { white-space: nowrap; font-weight: 700; }
.wish { text-align: center; font-style: italic; font-weight: 700; margin-top: 6mm; }
mjx-container { max-width: 100%; overflow-x: auto; overflow-y: hidden; }
mjx-container svg { fill: currentColor; stroke: currentColor; stroke-width: 0; }
mjx-container[display="true"] { display: block; text-align: center; margin: 1mm 0; }
body.preview { background: #fff; }
body.preview .sheet { margin: 0 auto; box-shadow: none; }
@media print {
  html, body { background: #fff; }
  .bar { display: none !important; }
  .sheet { margin: 0; max-width: none; width: auto; box-shadow: none; }
  mjx-container { overflow: visible; }
}`;

  function buildDoc(kind, ctx, opts) {
    const o = opts || {};
    const pr = ctx.profile;
    const label = kind === 'key' ? 'Answer Key' : kind === 'sol' ? 'Solutions' : '';
    const body = kind === 'key' ? keyBody(ctx) : kind === 'sol' ? solBody(ctx) : qpBody(ctx);
    const title = fileTitle(ctx, kind);
    let wm = '';
    if (pr.watermark === 'logo' && pr.logoImg) wm = '<div class="wm"><img src="' + pr.logoImg + '" alt=""></div>';
    else if (pr.watermark === 'text' && (pr.watermarkText || pr.instituteName)) wm = '<div class="wm"><span>' + esc(pr.watermarkText || pr.instituteName) + '</span></div>';
    const math = !!ctx.math;
    const mjConfig = math ? `<script>window.MathJax={loader:{load:['input/tex','input/asciimath','[tex]/mhchem','output/svg']},tex:{packages:{'[+]':['mhchem']},inlineMath:[['$','$'],['\\\\(','\\\\)']],displayMath:[['$$','$$'],['\\\\[','\\\\]']]},asciimath:{delimiters:[['\`','\`']]},svg:{fontCache:'global'},options:{ignoreHtmlClass:'tex2jax_ignore',processHtmlClass:'tex2jax_process',skipHtmlTags:['script','noscript','style','textarea','pre','code']}};<\/script><script src="${MATHJAX_SRC}" async><\/script>` : '';
    const bar = o.preview ? '' : `<div class="bar"><div><b>${esc(title)}</b><div class="tip" id="st">Rendering questions…</div></div><div style="display:flex;gap:8px;align-items:center;"><span class="tip">In the print dialog choose <b>Save as PDF</b> · turn off “Headers and footers”</span><button onclick="window.print()">Print / Save PDF</button><button class="ghost" onclick="window.close()">Close</button></div></div>`;
    const ready = `<script>(function(){var AUTO=${o.autoprint ? 'true' : 'false'},MJ=${math ? 'true' : 'false'};
function imgs(){var l=[].slice.call(document.images);return Promise.all(l.map(function(i){i.loading='eager';return i.complete?1:new Promise(function(r){i.onload=i.onerror=r;});}));}
function mj(){if(!MJ)return Promise.resolve();return new Promise(function(res){var t=0;(function w(){if(window.MathJax&&MathJax.startup&&MathJax.startup.promise){MathJax.startup.promise.then(res,res);}else if(t++<150){setTimeout(w,100);}else{res();}})();});}
function done(){var s=document.getElementById('st');if(s)s.textContent='Ready — tap Print / Save PDF';document.body.classList.add('ready');if(AUTO)setTimeout(function(){window.print();},350);}
var fired=false;function go(){if(fired)return;fired=true;Promise.race([Promise.all([imgs(),mj()]),new Promise(function(r){setTimeout(r,15000);})]).then(done);}
if(document.readyState==='complete')go();else window.addEventListener('load',go);})();<\/script>`;
    return `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(title)}</title><style>${DOC_CSS}</style>${mjConfig}</head>` +
      `<body class="${o.preview ? 'preview' : ''}">${glyphDefs(body)}${bar}<div class="sheet${pr.border ? ' bordered' : ''}">${wm}<div class="content ${math ? 'tex2jax_process' : 'tex2jax_ignore'}">${headerHtml(Object.assign({}, ctx, { kind }), label)}${body}</div></div>${ready}</body></html>`;
  }

  function fileTitle(ctx, kind) {
    const base = [ctx.profile.instituteName, ctx.paper.testName || 'Test'].filter(Boolean).join(' - ');
    const suf = kind === 'key' ? 'Answer Key' : kind === 'sol' ? 'Solutions' : 'Question Paper';
    const set = ctx.resolved.set > 1 ? ' (Set ' + String.fromCharCode(64 + ctx.resolved.set) + ')' : '';
    return (base + ' - ' + suf + set).replace(/[\\/:*?"<>|]+/g, ' ').replace(/\s+/g, ' ').trim();
  }

  function makeCtx(items, paper) {
    const st = app().stream;
    return {
      paper,
      profile,
      resolved: resolvePaper(items, paper),
      subject: subjectTitle(st, S ? S.subj : st.defaultSubj),
      math: app().streamAllowsMathJax(app().streamId)
    };
  }

  async function withTextbook(items) {
    if (items.some(i => i.src === 'tb') && !tbLoaded()) await app().ensureTextbookLoaded(app().streamId);
    // MHT CET keeps question HTML in shards; load it before the paper is built.
    if (app().ensureQuestionHtml) await app().ensureQuestionHtml(items.map(i => (lookup(i.uid) || {}).q).filter(Boolean));
  }

  // Cards drawn in the generator whose HTML is not loaded yet; fetched after render, then redrawn.
  let htmlWanted = [];
  let htmlLoading = false;
  function wantHtml(q) {
    const A = app();
    if (A.questionNeedsHtml && A.questionNeedsHtml(q)) { htmlWanted.push(q); return true; }
    return false;
  }
  function loadWantedHtml() {
    if (!htmlWanted.length || htmlLoading) { htmlWanted = []; return; }
    const list = htmlWanted;
    htmlWanted = [];
    htmlLoading = true;
    const sid = app().streamId;
    app().ensureQuestionHtml(list).then(() => {
      htmlLoading = false;
      if (app().streamId === sid) rerender();
    });
  }
  const SKEL = '<div class="skel-block" style="width:90%;height:14px;margin-bottom:8px;"></div><div class="skel-block" style="width:60%;height:14px;"></div>';

  // Pre-rendered SVG math references glyph paths kept once in the app page; copy the used ones.
  function glyphDefs(html) {
    const holder = document.querySelector('.mjx-glyphs');
    if (!holder || html.indexOf('#MJX-') < 0) return '';
    const ids = new Set();
    html.replace(/href="#(MJX-[^"]+)"/g, (_, id) => { ids.add(id); return _; });
    let paths = '';
    for (const id of ids) {
      const el = holder.querySelector('[id="' + id.replace(/"/g, '') + '"]');
      if (el) paths += el.outerHTML;
    }
    return paths ? '<svg xmlns="http://www.w3.org/2000/svg" style="position:absolute;width:0;height:0" aria-hidden="true"><defs>' + paths + '</defs></svg>' : '';
  }

  async function exportDoc(kind, mode, items, paper) {
    const its = items || S.items;
    const pp = paper || S.paper;
    if (!its.length) { toast('Select at least one question first.', 'err'); return; }
    // Open the window synchronously (inside the click) so pop-up blockers allow it.
    const w = mode === 'html' ? null : window.open('', '_blank');
    if (w) { try { w.document.write('<p style="font:14px system-ui;padding:20px">Preparing paper…</p>'); } catch (_) {} }
    await withTextbook(its);
    const ctx = makeCtx(its, pp);
    if (ctx.resolved.missing) toast(ctx.resolved.missing + ' question(s) no longer exist in the dataset and were skipped.', 'err');
    if (!items && pp.saveOnDownload) savePaper(true);
    if (mode === 'html' || !w) {
      const html = buildDoc(kind, ctx, { autoprint: false });
      const blob = new Blob([html], { type: 'text/html' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = fileTitle(ctx, kind) + '.html';
      document.body.appendChild(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
      if (!w && mode !== 'html') toast('Pop-up blocked — downloaded as HTML instead. Open it and print to PDF.', 'err');
      else toast('Downloaded. Open the file and use Print → Save as PDF.', 'ok');
      return;
    }
    w.document.open();
    w.document.write(buildDoc(kind, ctx, { autoprint: true }));
    w.document.close();
  }

  /* ───────────── saved papers ───────────── */
  function loadPapers() { const p = readJSON(PAPERS_KEY, []); return Array.isArray(p) ? p : []; }
  function savePaper(silent) {
    if (!S.items.length) { if (!silent) toast('Nothing to save yet.', 'err'); return; }
    const papers = loadPapers();
    const t = totals(S.items);
    const rec = {
      id: S.editingId || ('p' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6)),
      stream: S.sid,
      streamName: app().stream.name,
      subj: S.subj,
      title: S.paper.testName || 'Untitled test',
      updatedAt: Date.now(),
      count: t.count,
      marks: t.marks,
      items: S.items.map(i => ({ uid: i.uid, src: i.src, marks: i.marks, sec: i.sec })),
      paper: Object.assign({}, S.paper)
    };
    const ix = papers.findIndex(p => p.id === rec.id);
    if (ix >= 0) { rec.createdAt = papers[ix].createdAt; papers[ix] = rec; } else { rec.createdAt = Date.now(); papers.unshift(rec); }
    if (writeJSON(PAPERS_KEY, papers)) {
      S.editingId = rec.id;
      persistDraft();
      if (!silent) { toast('Saved to My Papers.', 'ok'); rerender(); }
    }
  }

  let pendingOpen = null; // { id, mode } when a saved paper from another stream is opened

  function loadIntoDraft(rec, duplicate) {
    S.items = rec.items.map(i => Object.assign({}, i));
    S.paper = Object.assign(newPaperSettings(subjectTitle(app().stream, rec.subj)), rec.paper || {});
    if (rec.subj && app().stream.subjects[rec.subj]) S.subj = rec.subj;
    S.editingId = duplicate ? null : rec.id;
    if (duplicate) S.paper.testName = (S.paper.testName || 'Test') + ' (copy)';
    if (rec.items.some(i => i.src === 'tb') && S.source === 'pyq') S.source = 'both';
    persistDraft();
  }

  /* ───────────── image upload ───────────── */
  function resizeImage(file, maxW) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onerror = reject;
      fr.onload = () => {
        const img = new Image();
        img.onerror = reject;
        img.onload = () => {
          const scale = Math.min(1, maxW / img.width);
          const c = document.createElement('canvas');
          c.width = Math.round(img.width * scale);
          c.height = Math.round(img.height * scale);
          const g = c.getContext('2d');
          const png = /png|gif|webp|svg/i.test(file.type);
          if (!png) { g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); }
          g.drawImage(img, 0, 0, c.width, c.height);
          resolve(png ? c.toDataURL('image/png') : c.toDataURL('image/jpeg', 0.86));
        };
        img.src = fr.result;
      };
      fr.readAsDataURL(file);
    });
  }

  /* ───────────── UI rendering ───────────── */
  let mainEl = null;
  function rerender() { if (mainEl && app().view === 'paper') render(mainEl); }

  function stepBar() {
    const steps = [['select', '1', 'Select Questions', 'Select'], ['settings', '2', 'Paper Settings', 'Settings'], ['download', '3', 'Download', 'Download']];
    return '<div class="pg-steps" role="tablist">' + steps.map(([k, n, l, sl]) =>
      `<button class="pg-step ${S.ui.step === k ? 'active' : ''}" role="tab" aria-selected="${S.ui.step === k}" onclick="PaperGen.go('${k}')"><span class="pg-step-n">${n}</span><span class="pg-step-l">${l}</span><span class="pg-step-s">${sl}</span></button>`
    ).join('') + '</div>';
  }

  function footerBar() {
    const t = totals(S.items);
    const back = S.ui.step === 'settings' ? `<button class="btn sm" onclick="PaperGen.go('select')">Back</button>`
      : S.ui.step === 'download' ? `<button class="btn sm" onclick="PaperGen.go('settings')">Back</button>` : '';
    const next = S.ui.step === 'select' ? `<button class="btn sm primary" onclick="PaperGen.go('settings')" ${t.count ? '' : 'disabled'}>Next ${app().ICONS.arrow}</button>`
      : S.ui.step === 'settings' ? `<button class="btn sm primary" onclick="PaperGen.go('download')" ${t.count ? '' : 'disabled'}>Next ${app().ICONS.arrow}</button>` : '';
    return `<div class="pg-footer">
      <button class="pg-total" onclick="PaperGen.openSelected()" title="Review selected questions">
        <span><b id="pgCount">${t.count}</b> Questions</span><span class="pg-dot"></span><span><b id="pgMarks">${fmtM(t.marks)}</b> Marks</span>
      </button>
      <div class="pg-footer-actions">
        ${S.ui.step === 'select' && t.count ? `<button class="btn sm" onclick="PaperGen.clearAll()">Clear</button>` : ''}
        ${back}${next}
      </div>
    </div>`;
  }

  function render(main) {
    mainEl = main;
    const A = app();
    if (!A || !A.stream) return;
    S = ensureDraft(A.streamId);

    if (pendingOpen) {
      const rec = loadPapers().find(p => p.id === pendingOpen.id && p.stream === A.streamId);
      if (rec) { loadIntoDraft(rec, pendingOpen.mode === 'dup'); S.ui.step = pendingOpen.mode === 'edit' || pendingOpen.mode === 'dup' ? 'select' : 'download'; }
      pendingOpen = null;
    }

    // Textbook data loads lazily; re-render once it arrives.
    if (S.source !== 'pyq' && !tbLoaded()) {
      const sid = A.streamId;
      A.ensureTextbookLoaded(sid).then(() => { if (A.streamId === sid) rerender(); });
    } else if (S.items.some(i => i.src === 'tb') && !tbLoaded()) {
      const sid = A.streamId;
      A.ensureTextbookLoaded(sid).then(() => { if (A.streamId === sid) rerender(); });
    }

    let body = '';
    if (S.ui.step === 'select') body = renderSelect();
    else if (S.ui.step === 'settings') body = renderSettings();
    else body = renderDownload();

    main.innerHTML = `
      <div class="view-enter pg-view">
        <div class="topbar">
          <div style="display:flex;align-items:center;gap:10px;">
            <button class="btn sm sidebar-expand-btn" onclick="toggleSidebarCollapse()" title="Expand sidebar">${A.ICONS.sidebar}</button>
            <div>
              <h1 class="page-title">Paper Generator</h1>
              <div class="page-meta">Create a board-pattern question paper for your institute · ${esc(A.stream.name)}${S.editingId ? ' · <span style="color:var(--accent)">editing saved paper</span>' : ''}</div>
            </div>
          </div>
        </div>
        ${stepBar()}
        ${body}
        ${footerBar()}
      </div>`;
    if (S.ui.step === 'settings') schedulePreview(true);
    A.scheduleMathJax();
    loadWantedHtml();
  }

  /* Step 1 — select */
  function renderSelect() {
    const A = app();
    const st = A.stream;
    const hasTb = A.streamHasTextbook(A.streamId);
    const subjKeys = Object.keys(st.subjects);
    const subjSeg = subjKeys.length > 1 ? `<div class="pg-seg">${subjKeys.map(k =>
      `<button class="${S.subj === k ? 'active' : ''}" onclick="PaperGen.setSubj('${esc(k)}')">${esc(st.subjects[k].code || st.subjects[k].navTitle || k)}</button>`).join('')}</div>` : '';
    const srcSeg = hasTb && !tbOnly() ? `<div class="pg-seg">${[['pyq', 'Board PYQs'], ['tb', 'Textbook'], ['both', 'Both']].map(([k, l]) =>
      `<button class="${S.source === k ? 'active' : ''}" onclick="PaperGen.setSource('${k}')">${l}</button>`).join('')}</div>` : '';

    const banner = `<div class="pg-banner">
      <div class="pg-banner-ic">${A.ICONS.mock}</div>
      <div class="pg-banner-txt">Pick questions chapter-wise from ${tbOnly() ? 'the <b>Balbharati textbook exercises</b>' : `<b>${st.papersCount || ''} board papers</b>${hasTb ? ' and the <b>textbook exercises</b>' : ''}`}, or let us build a <b>random board-pattern paper</b> in one tap.</div>
      <button class="btn sm primary" onclick="PaperGen.toggleRandom()">${S.ui.randomOpen ? 'Close Random' : 'Random Paper'}</button>
    </div>`;

    const top = `<div class="pg-toolbar">${subjSeg}${srcSeg}</div>`;
    const loadingTb = S.source !== 'pyq' && !tbLoaded() ? `<div class="panel pg-note">Loading textbook questions…</div>` : '';

    let content;
    if (S.ui.openCh === '__sel') content = renderSelectedList();
    else if (S.ui.openCh) content = renderChapterQs(S.ui.openCh);
    else content = renderChapterList();
    return banner + (S.ui.randomOpen ? renderRandomPanel() : '') + top + loadingTb + content;
  }

  function renderChapterList() {
    const st = app().stream;
    const sub = st.subjects[S.subj];
    const selByCh = {};
    for (const it of S.items) { const h = lookup(it.uid); if (h) selByCh[h.q.chapter_id] = (selByCh[h.q.chapter_id] || 0) + 1; }
    const rows = sub.meta.map(ch => {
      const pool = chapterPool(ch.id);
      const n = selByCh[ch.id] || 0;
      return `<button class="pg-ch" onclick="PaperGen.openCh('${esc(ch.id)}')">
        <span class="pg-ch-title">${esc(ch.title)}<span class="pg-ch-sub">${pool.length} questions available${ch.marks ? ' · weightage ' + esc(ch.marks) : ''}</span></span>
        ${n ? `<span class="pg-badge">${n}</span>` : ''}
        <span class="pg-chev">›</span>
      </button>`;
    }).join('');
    return `<div class="pg-chlist">${rows}</div>`;
  }

  function qCard(e, opts) {
    const A = app();
    const q = e.q;
    const sel = isSelected(q.uid);
    const showSol = S.ui.filters.showSol;
    const tagSrc = e.src === 'pyq' ? esc(q.year || q.paper_label || 'PYQ') + ' · ' + esc(q.q_num || '') : 'Textbook' + (q.page ? ' · ' + esc(q.page) : '') + (q.exercise ? ' · ' + esc(String(q.exercise).replace(/^Exercises?\s*·\s*/i, '')) : '');
    const sec = secInfo(e.sec);
    const pending = wantHtml(q);
    const optsHtml = q.is_mcq && q.options && q.options.length ? `<div class="pg-opts">${q.options.map((o, i) =>
      `<div class="pg-opt ${showSol && i === q.correct_idx ? 'ok' : ''}"><b>${optLabel(i, profile.optStyle)}</b> <span>${pending ? '…' : (q.options_html && q.options_html[i]) || esc(o)}</span></div>`).join('')}</div>` : '';
    const sol = showSol ? `<div class="sol-box"><div class="sol-label">Solution</div>${pending ? '<p>Loading…</p>' : q.solution_html || '<p>No inline solution cached.</p>'}</div>` : '';
    const mathCls = A.streamAllowsMathJax(A.streamId) ? 'tex2jax_process' : 'tex2jax_ignore';
    const marks = opts && opts.marks != null ? opts.marks : e.marks;
    return `<article class="pg-q ${sel ? 'is-sel' : ''} ${mathCls}" data-uid="${esc(q.uid)}" data-src="${e.src}" onclick="PaperGen.toggle(event,this)">
      <div class="pg-q-head">
        <span class="pg-check" aria-hidden="true"></span>
        <span class="tag">${tagSrc}</span>
        <span class="tag">${esc(sec.name)}</span>
        <span class="tag marks">${fmtM(marks)}M${e.src === 'tb' ? '*' : ''}</span>
        ${(q.repeat_count || 1) >= 2 ? `<span class="tag repeat">Asked ${q.repeat_count}x</span>` : ''}
      </div>
      <div class="q-prompt">${pending ? SKEL : q.prompt_html || '<p>' + esc(q.prompt_text) + '</p>'}</div>
      ${optsHtml}${sol}
    </article>`;
  }

  function renderChapterQs(chId) {
    const st = app().stream;
    const sub = st.subjects[S.subj];
    const ch = sub.meta.find(c => c.id === chId) || sub.meta[0];
    const f = S.ui.filters;
    const list = filteredPool(ch.id);
    const shown = list.slice(0, S.ui.shown);
    const yq = new Map();
    if (S.source !== 'tb') for (const q of sub.questions) if (q.chapter_id === ch.id && !yq.has(q.year)) yq.set(q.year, q);
    const years = Array.from(yq.keys()).sort((a, b) => cmpNewest(yq.get(a), yq.get(b)));
    const secOpts = sections().map(s => `<option value="${esc(s[0])}" ${f.section === s[0] ? 'selected' : ''}>${esc(secInfo(s[0]).name)}</option>`).join('');
    const yearOpts = years.map(y => `<option value="${esc(y)}" ${f.year === y ? 'selected' : ''}>${esc(y)}</option>`).join('');
    const allSel = shown.length && shown.every(e => isSelected(e.q.uid));
    return `
      <div class="pg-chhead">
        <button class="btn sm" onclick="PaperGen.openCh(null)">‹ Chapters</button>
        <div class="pg-chhead-t">${esc(ch.title)}<span>${list.length} matching</span></div>
      </div>
      <div class="toolbar pg-filters">
        <input type="search" placeholder="Search question text…" value="${esc(f.search)}" oninput="PaperGen.filter('search',this.value)">
        <select onchange="PaperGen.filter('section',this.value)"><option value="all">All types</option>${secOpts}</select>
        ${years.length ? `<select onchange="PaperGen.filter('year',this.value)"><option value="all">All years</option>${yearOpts}</select>` : ''}
        <button class="btn sm ${f.mcqOnly ? 'active-filter' : ''}" onclick="PaperGen.filter('mcqOnly',${!f.mcqOnly})">MCQ only</button>
        <button class="btn sm ${f.showSol ? 'active-filter' : ''}" onclick="PaperGen.filter('showSol',${!f.showSol})">Show answers</button>
        <button class="btn sm" onclick="PaperGen.selectVisible(${allSel ? 'false' : 'true'})">${allSel ? 'Unselect shown' : 'Select shown'}</button>
      </div>
      ${S.source !== 'pyq' ? '<div class="pg-hint">* Textbook questions have no official marks — marks are estimated from answer length. Change them in “Selected”.</div>' : ''}
      <div class="pg-qlist">${shown.map(e => qCard(e)).join('') || '<div class="panel pg-note">No questions match these filters.</div>'}</div>
      ${list.length > shown.length ? `<div style="text-align:center;margin:14px 0;"><button class="btn" onclick="PaperGen.more()">Show more (${list.length - shown.length} left)</button></div>` : ''}`;
  }

  function renderSelectedList() {
    const marksSel = (it, i) => `<select class="pg-marks" onclick="event.stopPropagation()" onchange="PaperGen.setMarks(${i},this.value)">${MARK_CHOICES.concat(MARK_CHOICES.includes(Number(it.marks)) ? [] : [Number(it.marks)]).sort((a, b) => a - b).map(m =>
      `<option value="${m}" ${Number(it.marks) === m ? 'selected' : ''}>${fmtM(m)} M</option>`).join('')}</select>`;
    const groups = new Map();
    S.items.forEach((it, i) => { const k = it.sec; if (!groups.has(k)) groups.set(k, []); groups.get(k).push({ it, i }); });
    const order = sections().map(s => s[0]).filter(k => groups.has(k)).concat(Array.from(groups.keys()).filter(k => !hasSec(k)));
    const mathCls = app().streamAllowsMathJax(app().streamId) ? 'tex2jax_process' : 'tex2jax_ignore';
    let html = `<div class="pg-chhead"><button class="btn sm" onclick="PaperGen.openCh(null)">‹ Chapters</button><div class="pg-chhead-t">Selected questions<span>Set marks, reorder or remove · grouped by paper section</span></div></div>`;
    if (!S.items.length) return html + '<div class="panel pg-note">No questions selected yet. Open a chapter and tap questions to add them.</div>';
    for (const k of order) {
      const list = groups.get(k);
      const t = totals(list.map(x => x.it));
      html += `<div class="sec-head pg-sechead"><span>${esc(secInfo(k).name)}</span><span class="mono">${t.count} Q · ${fmtM(t.marks)}M</span></div>`;
      for (const { it, i } of list) {
        const h = lookup(it.uid);
        if (!h) { html += `<div class="panel pg-note">Missing question ${esc(it.uid)} <button class="btn sm" onclick="PaperGen.remove(${i})">Remove</button></div>`; continue; }
        const q = h.q;
        const src = it.src === 'pyq' ? esc(q.year || 'PYQ') : 'Textbook';
        html += `<div class="pg-sel ${mathCls}">
          <div class="pg-sel-body"><div class="pg-sel-meta"><span class="tag">${src}</span><span class="tag">${esc(chapterName(q.chapter_id))}</span></div>
          <div class="q-prompt">${wantHtml(q) ? SKEL : q.prompt_html || '<p>' + esc(q.prompt_text) + '</p>'}</div></div>
          <div class="pg-sel-act">${marksSel(it, i)}
            <div class="pg-sel-btns"><button class="btn sm" title="Move up" onclick="PaperGen.move(${i},-1)">↑</button><button class="btn sm" title="Move down" onclick="PaperGen.move(${i},1)">↓</button><button class="btn sm pg-del" title="Remove" onclick="PaperGen.remove(${i})">✕</button></div>
          </div>
        </div>`;
      }
    }
    return html;
  }

  function chapterName(chId) {
    const st = app().stream;
    for (const k of Object.keys(st.subjects)) { const m = st.subjects[k].meta.find(c => c.id === chId); if (m) return m.title; }
    return chId;
  }

  /* Random generator */
  let randomCfg = null;
  function boardBlueprint() {
    const out = {};
    for (const s of sections()) {
      const hint = String(s[2] || '');
      let n = (hint.match(/of\s+(\d+)/i) || [])[1] || (hint.match(/^(\d+)/) || [])[1] || (hint.match(/(\d+)\s*(?:Compulsory|×)/i) || [])[1];
      out[s[0]] = Math.min(isCet() ? MAX_QS : 20, parseInt(n, 10) || 4);
    }
    return out;
  }
  function chapterTestBlueprint() {
    const out = {};
    const def = { mcq: isCet() ? 25 : 5, vsa: 5, sa2: 5, sa3: 3, la4: 2, mcq_g: 5, coding: 1, ext: 1, app: 1, ws: 2, novel: 3 };
    for (const s of sections()) out[s[0]] = def[s[0]] != null ? def[s[0]] : 3;
    return out;
  }
  function ensureRandomCfg() {
    if (!randomCfg || randomCfg.sid !== S.sid || randomCfg.subj !== S.subj) {
      const cet = isCet();
      randomCfg = { sid: S.sid, subj: S.subj, chapters: new Set(app().stream.subjects[S.subj].meta.map(m => m.id)), counts: cet ? boardBlueprint() : chapterTestBlueprint(), preset: cet ? 'board' : 'chapter' };
    }
    return randomCfg;
  }
  function renderRandomPanel() {
    const cfg = ensureRandomCfg();
    const sub = app().stream.subjects[S.subj];
    const avail = {};
    for (const chId of cfg.chapters) for (const e of chapterPool(chId)) avail[e.sec] = (avail[e.sec] || 0) + 1;
    const secRows = sections().map(s => {
      const k = s[0];
      return `<label class="pg-rnd-sec"><span>${esc(secInfo(k).name)}<small>${avail[k] || 0} available</small></span>
        <input type="number" min="0" max="60" value="${cfg.counts[k] || 0}" oninput="PaperGen.rndCount('${esc(k)}',this.value)"></label>`;
    }).join('');
    const chRows = sub.meta.map(ch => `<label class="pg-rnd-ch"><input type="checkbox" ${cfg.chapters.has(ch.id) ? 'checked' : ''} onchange="PaperGen.rndCh('${esc(ch.id)}',this.checked)"> <span>${esc(ch.title)}</span></label>`).join('');
    const est = sections().reduce((a, s) => a + (cfg.counts[s[0]] || 0), 0);
    return `<div class="panel pg-random">
      <div class="pg-random-head"><h3>Random board-pattern paper</h3>
        <div class="pg-seg"><button class="${cfg.preset === 'chapter' ? 'active' : ''}" onclick="PaperGen.rndPreset('chapter')">Unit test</button><button class="${cfg.preset === 'board' ? 'active' : ''}" onclick="PaperGen.rndPreset('board')">Full board pattern</button></div>
      </div>
      <div class="pg-random-grid">
        <div><div class="pg-lbl">Questions per section</div>${secRows}</div>
        <div><div class="pg-lbl">Chapters <button class="pg-link" onclick="PaperGen.rndAll(true)">All</button> · <button class="pg-link" onclick="PaperGen.rndAll(false)">None</button></div><div class="pg-rnd-chs">${chRows}</div></div>
      </div>
      <div class="pg-random-foot"><span class="pg-hint">Source: ${S.source === 'pyq' ? 'Board PYQs' : S.source === 'tb' ? 'Textbook' : 'PYQs + Textbook'} · ${est} questions requested · replaces current selection</span>
        <button class="btn primary" onclick="PaperGen.generateRandom()">Generate Paper</button></div>
    </div>`;
  }

  /* Step 2 — settings */
  function field(label, inner, cls) { return `<div class="pg-field ${cls || ''}"><label>${label}</label><div class="pg-field-in">${inner}</div></div>`; }
  function radio(name, val, cur, label) { return `<label class="pg-radio"><input type="radio" name="${name}" ${cur === val ? 'checked' : ''} onchange="PaperGen.set('${name}','${val}')"> <span>${label}</span></label>`; }
  function check(key, cur, label) { return `<label class="pg-check-l"><input type="checkbox" ${cur ? 'checked' : ''} onchange="PaperGen.set('${key}',this.checked)"> <span>${label}</span></label>`; }

  function renderSettings() {
    const p = S.paper;
    const usedSecs = sections().map(s => s[0]).filter(k => S.items.some(i => i.sec === k));
    const secNotes = p.groupSections && usedSecs.length ? usedSecs.map(k =>
      field(esc(secInfo(k).name), `<input type="text" placeholder="e.g. ${esc(attemptHint(k) || 'Attempt any 3')}" value="${esc((p.secNotes || {})[k] || '')}" oninput="PaperGen.setSecNote('${esc(k)}',this.value)">`)).join('') : '';
    const imgBox = (key, label, hint) => {
      const v = profile[key];
      return v ? `<div class="pg-img"><img src="${v}" alt=""><button class="btn sm" onclick="PaperGen.clearImg('${key}')">Remove</button></div>`
        : `<label class="pg-upload"><input type="file" accept="image/*" onchange="PaperGen.upload('${key}',this)"><span class="pg-plus">+</span><span>${label}<small>${hint}</small></span></label>`;
    };
    const t = totals(S.items);
    return `<div class="pg-settings">
      <div class="pg-form">
        <div class="pg-group"><div class="pg-group-t">Institute <small>saved on this device for every paper</small></div>
          ${field('Institute Header', imgBox('headerImg', 'Upload header / letterhead', 'Wide banner, approx. 190 × 30 mm'))}
          ${field('Institute Name', `<input type="text" placeholder="e.g. Gyandeep Classes" value="${esc(profile.instituteName)}" oninput="PaperGen.set('instituteName',this.value)">`)}
          ${field('Water Mark', radio('watermark', 'none', profile.watermark, 'None') + radio('watermark', 'logo', profile.watermark, 'Logo') + radio('watermark', 'text', profile.watermark, 'Text'))}
          ${profile.watermark === 'logo' ? field('Logo', imgBox('logoImg', 'Upload logo', 'PNG with transparent background works best')) : ''}
          ${profile.watermark === 'text' ? field('Watermark Text', `<input type="text" placeholder="${esc(profile.instituteName || 'Institute name')}" value="${esc(profile.watermarkText)}" oninput="PaperGen.set('watermarkText',this.value)">`) : ''}
          ${field('Border', radio('border', 'yes', profile.border ? 'yes' : 'no', 'With Border') + radio('border', 'no', profile.border ? 'yes' : 'no', 'Without Border'))}
          ${field('Option display', radio('optStyle', 'alpha', profile.optStyle, '(A) (B) (C) (D)') + radio('optStyle', 'num', profile.optStyle, '(1) (2) (3) (4)'))}
        </div>
        <div class="pg-group"><div class="pg-group-t">Test details</div>
          ${field('Test Name', `<input type="text" placeholder="e.g. Unit Test 1 — Rotational Dynamics" value="${esc(p.testName)}" oninput="PaperGen.set('testName',this.value)">`)}
          ${isCet() ? '' : field('Standard', `<select onchange="PaperGen.set('std',this.value)">${['XII', 'XI', 'X', 'IX', ''].map(s => `<option value="${s}" ${p.std === s ? 'selected' : ''}>${s || '— hide —'}</option>`).join('')}</select>`)}
          ${field('Subject', `<input type="text" value="${esc(p.subjectLabel)}" oninput="PaperGen.set('subjectLabel',this.value)">`)}
          ${field('Date', `<input type="date" value="${esc(p.date)}" onchange="PaperGen.set('date',this.value)">`)}
          ${field('Time', `<input type="text" placeholder="3 Hours" value="${esc(p.duration)}" oninput="PaperGen.set('duration',this.value)">`)}
          ${field('', check('hideDateTime', p.hideDateTime, 'Hide Date &amp; Time'))}
          ${field('Total Marks', `<div class="pg-static">${fmtM(t.marks)} <small>(${t.count} questions — change marks in “Selected”)</small></div>`)}
        </div>
        <div class="pg-group"><div class="pg-group-t">Layout</div>
          ${field('Number Start', `<select onchange="PaperGen.set('numStart',this.value)">${Array.from({ length: 30 }, (_, i) => i + 1).map(n => `<option ${Number(p.numStart) === n ? 'selected' : ''}>${n}</option>`).join('')}</select>`)}
          ${field('Paper Set', `<div class="pg-sets">${[1, 2, 3, 4].map(n => `<button class="pg-set ${Number(p.paperSet) === n ? 'active' : ''}" onclick="PaperGen.set('paperSet',${n})">${String.fromCharCode(64 + n)}</button>`).join('')}</div><div class="pg-hint">Set A keeps your order. Sets B–D shuffle questions inside each section${p.shuffleOpts ? ' and MCQ options' : ''}.</div>`)}
          <div class="pg-checks">
            ${isCet() ? '' : check('groupSections', p.groupSections, 'Board sections (A/B/C/D)')}
            ${check('twoCol', p.twoCol, '2 Column')}
            ${check('hideMarks', p.hideMarks, 'Hide marks')}
            ${check('shuffleOpts', p.shuffleOpts, 'Shuffle MCQ options (Sets B–D)')}
          </div>
          ${secNotes ? `<div class="pg-sub-t">Section instructions</div>${secNotes}` : ''}
          ${field('General Instructions', `<textarea rows="5" oninput="PaperGen.set('instructions',this.value)">${esc(p.instructions)}</textarea><div class="pg-hint">One instruction per line. Leave empty to hide.</div>`)}
          ${field('Remark', `<textarea rows="2" placeholder="Optional note printed below the instructions" oninput="PaperGen.set('remark',this.value)">${esc(p.remark)}</textarea>`)}
          ${field('Wishing Text', `<input type="text" placeholder="Wish you all the best" value="${esc(profile.wishText)}" oninput="PaperGen.set('wishText',this.value)">`)}
        </div>
      </div>
      <div class="pg-preview-col">
        <div class="pg-preview-head"><span>Live preview · Question Paper</span><button class="btn sm" onclick="PaperGen.exportDoc('qp','preview')" title="Open full preview">⤢ Full preview</button></div>
        <div class="pg-preview" id="pgPreview"><iframe id="pgPreviewFrame" title="Paper preview" sandbox="allow-scripts allow-same-origin"></iframe></div>
      </div>
    </div>`;
  }

  let previewTimer = null;
  function schedulePreview(now) {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(updatePreview, now ? 30 : 450);
  }
  async function updatePreview() {
    const frame = document.getElementById('pgPreviewFrame');
    if (!frame || !S) return;
    await withTextbook(S.items);
    const ctx = makeCtx(S.items, S.paper);
    frame.srcdoc = buildDoc('qp', ctx, { preview: true });
    fitPreview();
  }
  function fitPreview() {
    const wrap = document.getElementById('pgPreview');
    const frame = document.getElementById('pgPreviewFrame');
    if (!wrap || !frame) return;
    const W = 800;
    const scale = Math.min(1, wrap.clientWidth / W);
    frame.style.width = W + 'px';
    frame.style.height = Math.ceil(wrap.clientHeight / scale) + 'px';
    frame.style.transform = 'scale(' + scale + ')';
  }
  window.addEventListener('resize', () => { if (document.getElementById('pgPreviewFrame')) fitPreview(); });

  /* Step 3 — download */
  function renderDownload() {
    const t = totals(S.items);
    const p = S.paper;
    const card = (kind, title, sub, icon) => `<div class="pg-dl">
      <div class="pg-dl-ic">${icon}</div>
      <div class="pg-dl-txt"><b>${title}</b><span>${sub}</span></div>
      <div class="pg-dl-act"><button class="btn sm primary" onclick="PaperGen.exportDoc('${kind}','pdf')">${app().ICONS.download} PDF</button><button class="btn sm" onclick="PaperGen.exportDoc('${kind}','html')" title="Download printable HTML file">HTML</button></div>
    </div>`;
    const icQ = '<svg class="icon-svg" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>';
    const icK = '<svg class="icon-svg" viewBox="0 0 24 24"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>';
    const icS = app().ICONS.book;
    return `
      <div class="panel pg-summary">
        <div><div class="pg-sum-t">${esc(p.testName || 'Untitled test')}</div>
        <div class="pg-sum-m">${esc(profile.instituteName || 'No institute name set')} · ${esc(p.subjectLabel)} · ${t.count} questions · ${fmtM(t.marks)} marks · Set ${String.fromCharCode(64 + (Number(p.paperSet) || 1))}${p.hideDateTime ? '' : ' · ' + esc(fmtDate(p.date))}</div></div>
        <button class="btn sm" onclick="PaperGen.go('settings')">Edit details</button>
      </div>
      <div class="pg-dls">
        ${card('qp', 'Question Paper', 'Board-style paper with your header, logo &amp; instructions', icQ)}
        ${card('key', 'Answer Key', 'MCQ answers table + question/marks list for checking', icK)}
        ${card('sol', 'Full Solutions', 'Every question with its worked solution, for teachers', icS)}
      </div>
      <div class="pg-dl-foot">
        ${check('saveOnDownload', p.saveOnDownload, 'Save to My Papers when downloading')}
        <button class="btn sm" onclick="PaperGen.save()">${S.editingId ? 'Update saved paper' : 'Save now'}</button>
        <button class="btn sm" onclick="PaperGen.newPaper()">Start new paper</button>
      </div>
      <div class="pg-tip">PDF opens a print-ready page. Choose <b>Save as PDF</b> as the printer. On mobile use <b>Share → Print → Save as PDF</b> if the dialog doesn’t appear.</div>
      ${renderMyPapers()}`;
  }

  function renderMyPapers() {
    const papers = loadPapers();
    if (!papers.length) return `<div class="sec-head pg-sechead"><span>My Papers</span></div><div class="panel pg-note">Saved papers appear here so you can re-download or edit them later.</div>`;
    const rows = papers.map(rec => {
      const here = rec.stream === S.sid;
      const d = new Date(rec.updatedAt || rec.createdAt);
      const when = d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
      const acts = here
        ? `<button class="btn sm" onclick="PaperGen.paperAct('${rec.id}','qp')">Paper</button><button class="btn sm" onclick="PaperGen.paperAct('${rec.id}','key')">Key</button><button class="btn sm" onclick="PaperGen.paperAct('${rec.id}','sol')">Solutions</button><button class="btn sm" onclick="PaperGen.paperAct('${rec.id}','edit')">Edit</button><button class="btn sm" onclick="PaperGen.paperAct('${rec.id}','dup')">Duplicate</button>`
        : `<button class="btn sm" onclick="PaperGen.paperAct('${rec.id}','open')">Open in ${esc(rec.streamName || rec.stream)}</button>`;
      return `<div class="pg-paper ${S.editingId === rec.id ? 'is-cur' : ''}">
        <div class="pg-paper-main"><div class="pg-paper-t">${esc(rec.title)}</div>
          <div class="pg-paper-m"><span>${esc(rec.streamName || rec.stream)}</span><span>${when}</span><span class="tag marks">${fmtM(rec.marks)} Marks</span><span>${rec.count} Qs</span></div></div>
        <div class="pg-paper-act">${acts}<button class="btn sm pg-del" title="Delete" onclick="PaperGen.paperAct('${rec.id}','del')">✕</button></div>
      </div>`;
    }).join('');
    return `<div class="sec-head pg-sechead"><span>My Papers</span><span class="mono">${papers.length}</span></div><div class="pg-papers">${rows}</div>`;
  }

  /* ───────────── actions ───────────── */
  function updateCounters() {
    const t = totals(S.items);
    const c = document.getElementById('pgCount'), m = document.getElementById('pgMarks');
    if (c) c.textContent = t.count;
    if (m) m.textContent = fmtM(t.marks);
    const foot = document.querySelector('.pg-footer');
    if (foot) foot.outerHTML = footerBar();
  }

  function addItem(q, src) {
    if (S.items.length >= MAX_QS) { toast('A paper can have at most ' + MAX_QS + ' questions.', 'err'); return false; }
    S.items.push(makeItem(q, src));
    return true;
  }

  const PaperGen = {
    render,
    refresh() { rerender(); },
    go(step) {
      if (step !== 'select' && !S.items.length) { toast('Select at least one question first.', 'err'); return; }
      if (step === 'settings' && !S.paper.testName) {
        const st = app().stream;
        const chs = new Set(S.items.map(i => (lookup(i.uid) || {}).q).filter(Boolean).map(q => q.chapter_id));
        S.paper.testName = isCet() ? 'MHT CET Practice Paper — ' + (st.name || subjectTitle(st, S.subj))
          : chs.size === 1 ? chapterName(Array.from(chs)[0]).replace(/^\d+\.\s*/, '') + ' — Test'
            : subjectTitle(st, S.subj) + ' Test';
      }
      S.ui.step = step;
      persistDraft();
      rerender();
      window.scrollTo({ top: 0, behavior: 'instant' });
    },
    setSubj(k) {
      S.subj = k; S.ui.openCh = null; S.ui.shown = PAGE_SIZE;
      S.paper.subjectLabel = subjectTitle(app().stream, k);
      persistDraft(); rerender();
    },
    setSource(k) { S.source = k; S.ui.shown = PAGE_SIZE; S.ui.filters.year = 'all'; persistDraft(); rerender(); },
    openCh(id) { S.ui.openCh = id; S.ui.shown = PAGE_SIZE; rerender(); window.scrollTo({ top: 0, behavior: 'instant' }); },
    openSelected() { if (S.ui.step !== 'select') S.ui.step = 'select'; PaperGen.openCh('__sel'); },
    more() { S.ui.shown += PAGE_SIZE; rerender(); },
    filter(k, v) {
      S.ui.filters[k] = v;
      S.ui.shown = PAGE_SIZE;
      if (k === 'search') {
        clearTimeout(PaperGen._st);
        PaperGen._st = setTimeout(() => {
          rerender();
          const inp = document.querySelector('.pg-filters input[type=search]');
          if (inp) { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }
        }, 260);
        return;
      }
      rerender();
    },
    toggle(ev, el) {
      if (ev && ev.target && ev.target.closest('a')) return;
      const uid = el.dataset.uid;
      const ix = S.items.findIndex(i => i.uid === uid);
      if (ix >= 0) { S.items.splice(ix, 1); el.classList.remove('is-sel'); }
      else {
        const h = lookup(uid);
        if (!h || !addItem(h.q, h.src)) return;
        el.classList.add('is-sel');
      }
      persistDraft();
      updateCounters();
    },
    selectVisible(on) {
      const list = filteredPool(S.ui.openCh).slice(0, S.ui.shown);
      if (on) { for (const e of list) if (!isSelected(e.q.uid) && !addItem(e.q, e.src)) break; }
      else { const ids = new Set(list.map(e => e.q.uid)); S.items = S.items.filter(i => !ids.has(i.uid)); }
      persistDraft(); rerender();
    },
    clearAll() {
      if (!confirm('Remove all ' + S.items.length + ' selected questions?')) return;
      S.items = []; persistDraft(); rerender();
    },
    setMarks(i, v) {
      const it = S.items[i]; if (!it) return;
      it.marks = Number(v) || 1;
      if (it.src === 'tb') { const h = lookup(it.uid); if (h) it.sec = secFor(h.q, 'tb', it.marks); }
      persistDraft(); rerender();
    },
    move(i, d) {
      const j = i + d;
      // move within the same section only, so the visible order changes
      const sec = S.items[i] && S.items[i].sec;
      let k = j;
      while (k >= 0 && k < S.items.length && S.items[k].sec !== sec) k += d;
      if (k < 0 || k >= S.items.length) return;
      const t = S.items[i]; S.items[i] = S.items[k]; S.items[k] = t;
      persistDraft(); rerender();
    },
    remove(i) { S.items.splice(i, 1); persistDraft(); rerender(); },

    toggleRandom() { S.ui.randomOpen = !S.ui.randomOpen; rerender(); },
    rndCount(k, v) { ensureRandomCfg().counts[k] = Math.max(0, Math.min(isCet() ? MAX_QS : 60, parseInt(v, 10) || 0)); },
    rndCh(id, on) { const c = ensureRandomCfg(); if (on) c.chapters.add(id); else c.chapters.delete(id); },
    rndAll(on) { const c = ensureRandomCfg(); c.chapters = new Set(on ? app().stream.subjects[S.subj].meta.map(m => m.id) : []); rerender(); },
    rndPreset(p) { const c = ensureRandomCfg(); c.preset = p; c.counts = p === 'board' ? boardBlueprint() : chapterTestBlueprint(); rerender(); },
    generateRandom() {
      const c = ensureRandomCfg();
      if (!c.chapters.size) { toast('Pick at least one chapter.', 'err'); return; }
      if (S.source !== 'pyq' && !tbLoaded()) { toast('Textbook questions are still loading…', 'err'); return; }
      const pool = [];
      for (const chId of c.chapters) pool.push(...chapterPool(chId));
      const items = [];
      const seenText = new Set();
      let short = 0;
      for (const s of sections()) {
        const want = c.counts[s[0]] || 0;
        if (!want) continue;
        const cand = shuffled(pool.filter(e => e.sec === s[0]), Math.random);
        let got = 0;
        for (const e of cand) {
          if (got >= want || items.length >= MAX_QS) break;
          // Math-only stems all read "[math]" as text, so dedupe those by id instead.
          const txt = String(e.q.prompt_text || '');
          const key = !txt || txt.includes('[math]') ? 'uid:' + e.q.uid : txt.toLowerCase().replace(/\s+/g, ' ').slice(0, 160);
          if (seenText.has(key)) continue;
          seenText.add(key);
          items.push({ uid: e.q.uid, src: e.src, marks: e.marks, sec: e.sec });
          got++;
        }
        short += Math.max(0, want - got);
      }
      if (!items.length) { toast('No questions found for that selection.', 'err'); return; }
      S.items = items;
      if (c.preset === 'board') {
        S.paper.secNotes = {};
        for (const s of sections()) { const h = attemptHint(s[0]); if (h) S.paper.secNotes[s[0]] = h; }
      }
      S.ui.randomOpen = false;
      S.ui.openCh = '__sel';
      persistDraft(); rerender();
      toast('Generated ' + items.length + ' questions' + (short ? ' (' + short + ' short — not enough in the chosen chapters)' : '') + '.', short ? 'err' : 'ok');
    },

    set(key, val) {
      if (PROFILE_FIELDS.includes(key)) {
        if (key === 'border') val = val === 'yes' || val === true;
        profile[key] = val;
        writeJSON(PROFILE_KEY, profile);
      } else {
        S.paper[key] = val;
        persistDraft();
      }
      const structural = ['watermark', 'paperSet', 'groupSections', 'shuffleOpts', 'saveOnDownload'];
      if (structural.includes(key) && S.ui.step === 'settings') { rerender(); return; }
      if (S.ui.step === 'settings') schedulePreview();
    },
    setSecNote(k, v) { S.paper.secNotes = Object.assign({}, S.paper.secNotes, { [k]: v }); persistDraft(); schedulePreview(); },
    async upload(key, input) {
      const file = input.files && input.files[0];
      if (!file) return;
      if (!/^image\//.test(file.type)) { toast('Please choose an image file.', 'err'); return; }
      try {
        const data = await resizeImage(file, key === 'headerImg' ? 1600 : 700);
        if (data.length > 1400000) { toast('Image is too large even after resizing. Try a smaller file.', 'err'); return; }
        profile[key] = data;
        if (key === 'logoImg' && profile.watermark === 'none') profile.watermark = 'logo';
        if (writeJSON(PROFILE_KEY, profile)) toast('Image added.', 'ok');
      } catch (_) { toast('Could not read that image.', 'err'); }
      rerender();
    },
    clearImg(key) { profile[key] = ''; writeJSON(PROFILE_KEY, profile); rerender(); },

    exportDoc(kind, mode) {
      if (mode === 'preview') {
        const w = window.open('', '_blank');
        if (!w) { toast('Allow pop-ups to open the full preview.', 'err'); return; }
        withTextbook(S.items).then(() => { w.document.open(); w.document.write(buildDoc(kind, makeCtx(S.items, S.paper), { autoprint: false })); w.document.close(); });
        return;
      }
      exportDoc(kind, mode).then(() => { if (S.ui.step === 'download' && S.paper.saveOnDownload) rerender(); });
    },
    save() { savePaper(false); },
    newPaper() {
      if (S.items.length && !confirm('Start a new paper? Your current selection will be cleared (saved papers are kept).')) return;
      S.items = []; S.editingId = null;
      S.paper = newPaperSettings(subjectTitle(app().stream, S.subj));
      S.ui.step = 'select'; S.ui.openCh = null;
      persistDraft(); rerender();
    },
    paperAct(id, act) {
      const papers = loadPapers();
      const rec = papers.find(p => p.id === id);
      if (!rec) return;
      if (act === 'del') {
        if (!confirm('Delete “' + rec.title + '”?')) return;
        writeJSON(PAPERS_KEY, papers.filter(p => p.id !== id));
        if (S.editingId === id) { S.editingId = null; persistDraft(); }
        rerender();
        return;
      }
      if (act === 'open') { pendingOpen = { id, mode: 'download' }; window.openStream(rec.stream, 'paper'); return; }
      if (act === 'edit' || act === 'dup') {
        loadIntoDraft(rec, act === 'dup');
        S.ui.step = 'select'; S.ui.openCh = '__sel';
        rerender();
        toast(act === 'dup' ? 'Duplicated — edit and save as a new paper.' : 'Loaded for editing.', 'ok');
        return;
      }
      const paper = Object.assign(newPaperSettings(subjectTitle(app().stream, rec.subj)), rec.paper || {});
      exportDoc(act, 'pdf', rec.items, paper);
    }
  };

  window.PaperGen = PaperGen;
})();
