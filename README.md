# Examnix-Boarddeck — HSC Class 12 PYQ & Mock Exam Workspace

**Live app:** [boardeck.vercel.app](https://boardeck.vercel.app)

Examnix-Boarddeck is a static, offline-first revision workspace built for Maharashtra State Board (MSBSHSE) Class 12 Science students. Compulsory Science papers (`Physics`, `Chemistry`, `Mathematics`, `Biology`, `English`) and Bifocal electives (`Computer Science D-9`, `Electronics C-2`) stay strictly isolated with their own chapter trees, weightage tables, past papers, review queues, and timed mock exams.

![Examnix-Boarddeck Home & Subject Switcher](assets/home.png)

## Why I built this

Preparing for Maharashtra HSC Class 12 boards usually means juggling scattered PDFs, broken textbook-back links, and solutions that spoil the answer before you even attempt the question. I built Examnix-Boarddeck for myself and my classmates so every chapter-mapped PYQ, repeat frequency flag, and 3-hour mock paper lives in one fast workspace that works on both laptop and phone without losing progress.

## Covered Subjects (3,400 Questions · 1,060 Repeat Flags)

| Group | Subject | Code | Coverage | Count |
| --- | --- | --- | --- | --- |
| Core | Physics | `54` | 2022–2026 Revised Syllabus · 8 papers | 442 Qs |
| Core | Chemistry | `55` | 2022–2026 Revised Syllabus · 8 papers | 581 Qs |
| Core | Mathematics & Statistics | `40` | 2022–2026 Revised Syllabus · 8 papers | 357 Qs |
| Core | Biology | `56` | 2022–2026 Revised Syllabus · 8 papers | 534 Qs |
| Core | English | `01` | Prose, Poetry, Writing Skills (`Q.4`), Novel | 267 Qs |
| Bifocal | Computer Science | `D-9` | 2015–2026 structured + scan links | 963 Qs |
| Bifocal | Electronics | `C-2` | Applied & Digital Electronics · SVG circuits | 256 Qs |

**Textbook Solutions (separate from PYQ counts):** Physics, Chemistry, Biology and Maths (Part 1 + 2) each have a dedicated *Textbook Solutions* tab with Balbharati Std 12 back-exercise and intext questions plus step-by-step solutions, chapter-mapped to the same units as the PYQs. More subjects can be added with the same scraper.

**SSC Class 10 (Maharashtra State Board):** a separate *SSC · Class 10* tab on the home page covers **Mathematics** (Algebra Part 1 + Geometry Part 2) and **Science & Technology** (Part 1 + Part 2). Each has **board PYQs from the official 2020–2026 MSBSHSE papers** (March and July; there was no 2021 exam), with chapter drills, repeat flags and timed 40-mark mocks for every paper, plus the Balbharati Std 10 textbook exercises. Every question has a step-by-step solution (source: Shaalaa, linked on every question). The Paper Generator uses the 40-mark SSC pattern (Q.1 A/B, Q.2–Q.5; Std X, 2 hours). Data: `data/ssc-math.json`, `data/ssc-sci.json` (chapters and paper sections) and `data/ssc-math-textbook.json`, `data/ssc-sci-textbook.json` (questions).

## Key Features

- **Hidden answers by default:** Attempt MCQs first for immediate verification or press `R` to reveal full step-by-step solutions.
- **Paper-slot strategy:** Maps chapter marks and exam shortcuts (such as CS1 `Q.5` HTML vs C++ pairing and English `Q.4` writing templates).
- **Paper and DPP generators:** Available for HSC, SSC, MHT CET and NEET subjects; generate chapter-filtered practice sets, use NEET subject-specific paper patterns, then download question papers, answer keys or worked solutions as print-ready PDF/HTML.
- **Textbook back-exercise solutions:** A separate *Textbook Solutions* tab per subject (Physics, Chemistry, Biology, Maths) shows chapter-wise Balbharati exercise questions grouped by exercise, with MCQ checking, hidden solutions, mastery, notes and review queue support. It never mixes into PYQ counts, papers or mock exams.
- **Timed mock exams:** Sorts each past paper in original paper order with a 3-hour countdown and separate mock state.
- **Keyboard navigation:** `J` / `K` move across cards, `1–4` answer MCQs, `R` toggles answers, `M` marks mastered, `F` queues review, and `Ctrl+K` opens quick chapter jump.
- **Cloud Sync + Offline Guest mode:** Persists locally in `localStorage` out of the box and syncs across devices via Google Sign-In (Supabase Auth + Postgres Row Level Security).

## Design Decisions

- **Static shell + lazy-loaded JSON per subject:** Instead of bundling all 2,866 questions (~5 MB) upfront or paying for a backend API, `data/manifest.json` (~40 KB) boots the landing screen immediately and fetches `data/<stream>.json` only when a student opens that subject.
- **Offline-first `localStorage` with timestamped merge sync:** Studying on a bus or in a classroom shouldn't require a login or internet connection. Every attempt writes to `localStorage` immediately; when signed in via Supabase, client and cloud states merge by per-question/per-subject timestamps instead of blindly overwriting.
- **Desktop-only WebGL header refractor (`liquidGL.js`):** The liquid glass header effect loads lazily only on desktop viewports so mobile devices incur zero WebGL/shader overhead.
- **MathJax 3 formula & code isolation:** Configured with `input/tex`, `input/asciimath`, and `mhchem` while explicitly skipping `<pre>` and `<code>` tags so C++, HTML, and 8085 Assembly snippets render untouched alongside integrals and chemical equations.

## Previews

| Overview & Slot Strategy | Chapter Drill (MathJax & Solutions) |
| --- | --- |
| ![Overview](assets/overview.png) | ![Chapter Drill](assets/chapter-drill.png) |

## Sources & Disclaimer

- **Official Question Papers:** All Maharashtra HSC Class 12 past board question papers and syllabi belong to the **Maharashtra State Board of Secondary and Higher Secondary Education (MSBSHSE)**.
- **Paper & Solution References:** Structured questions, solutions, and scan links are compiled from public MSBSHSE past paper archives and [Shaalaa](https://www.shaalaa.com/) for non-commercial student revision. If you spot an error in any question, chapter tag, or solution, please [open an issue](https://github.com/siddongare/boarddeck/issues/new).

## Known Limitations

- **Client-side dataset search:** Search and filtering run in-memory per active subject rather than globally across all 2,866 questions at once.
- **External diagram & scan links:** Some Physics, Electronics, and older CS scan references link to external image/archive URLs that require an active connection.
- **No automated browser E2E in CI yet:** GitHub Actions validates every `data/*.json` schema and JS syntax on push; UI flows are currently verified manually/via Playwright locally.

## Roadmap

- [ ] Add global cross-subject search in `Ctrl+K`
- [ ] Bundle critical circuit/optics diagrams locally to remove external image dependencies
- [ ] Add automated two-account Supabase RLS integration check & mobile Lighthouse budget

## Running Locally & Validation

Because `data/*.json` files load over `fetch()`, run a local static server from the repo root:

```bash
python -m http.server 8000
```

Then visit `http://localhost:8000/`.

To validate all 2,866 questions across `data/*.json` (required fields, duplicate UIDs, chapter/section references, MCQ indices) and check JS syntax:

```bash
node scripts/validate-data.mjs
node --check assets/app.js
node --check assets/sync.js
```

### Refreshing textbook solutions

`scripts/scrape-textbook.py` (Python 3, standard library only) pulls Shaalaa's Balbharati textbook solutions into `data/<stream>-textbook.json` and sets `textbookUrl` / `textbookCount` on that stream in `data/manifest.json`. Pages are cached in `.cache/shaalaa/` (git-ignored) with a delay between live requests, so re-runs are quick:

```bash
python3 scripts/scrape-textbook.py --stream all                              # phy, chem, bio, math
python3 scripts/scrape-textbook.py --stream ssc                              # ssc-math, ssc-sci (Class 10)
python3 scripts/scrape-ssc-pyq.py                                            # SSC 10 board papers 2020–2026 (run after the textbook scrape)
python3 scripts/scrape-textbook.py --stream phy                              # one subject
python3 scripts/scrape-textbook.py --stream phy --chapters 1 --no-solutions  # quick test
```

Progress is saved after every chapter. Maths uses two books: Part 1 maps to `math-01..07` and Part 2 to `math-08..15` (`ch_offset` 7). SSC books set their own chapter prefix (`subj`): `alg-`, `geo-`, `sci1-`, `sci2-`. SSC board questions are mapped to chapters by matching Shaalaa question ids with textbook questions, then by concept, then by keywords; keyword-mapped questions are listed in `.cache/ssc-pyq-mapping.txt` for review. To add another subject, add its Shaalaa book URL(s) to `BOOKS` in the script and rerun with `--stream <id>`.

### Refreshing NEET PYQs

The separate NEET card is registered when the importer writes its dataset and manifest entry. The importer covers every NEET/AIPMT paper currently listed by ExamSIDE; run it only when you have permission to retain and use that material. Start with a no-write parser check, then import the full archive:

```bash
python -m pip install pypdf
python scripts/scrape-neet.py --check-only --papers neet-2024
python scripts/scrape-neet.py
```

Question pages and PDFs are cached in `.cache/examside/`. The NEET question HTML is sharded under `data/neet/` and lazy-loaded separately from `data/neet.json`; existing stream data and routes are left unchanged. PDF answer keys are mapped only when numbering aligns with the source question list; uncertain keys stay unscored rather than being guessed.

## Cloud Sync & Vercel Setup (Deployment Note)

1. In Supabase, open **SQL Editor** and run [`supabase_schema.sql`](supabase_schema.sql) to create the `boarddeck_profiles` table and Row Level Security policies.
2. In Supabase -> **Authentication -> URL Configuration**, add `https://boardeck.vercel.app/**` to **Redirect URLs** and set **Site URL** to `https://boardeck.vercel.app`.
3. Link Supabase to Vercel via **Supabase -> Settings -> Integrations -> Vercel -> Add new project connection** (or set `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` in Vercel Environment Variables). During build, [`scripts/inject-env.mjs`](scripts/inject-env.mjs) writes those public config values into `assets/supa-env.js` automatically.
4. Enable **Web Analytics** in the Vercel dashboard (`/_vercel/insights/script.js` is already wired in [`index.html`](index.html)).

## Repository Structure

```text
.
├── .github/workflows/
│   └── validate-data.yml  # CI: JSON schema/UID validation & JS syntax check
├── assets/
│   ├── app.js             # Client state, lazy JSON loader, filters, mock engine, sync hooks
│   ├── liquidGL.js        # Lazy-loaded desktop-only WebGL header refractor (0 mobile overhead)
│   ├── styles.css         # Dark/light theme tokens, Acid-Lime accents, mobile bottom nav
│   ├── supa-env.js        # Public Supabase endpoint stub (updated on Vercel build)
│   └── sync.js            # Supabase Auth, timestamped merge, debounced cloud push
├── data/
│   ├── manifest.json      # Lightweight index across HSC, SSC, CET and NEET streams
│   ├── *-textbook.json    # Textbook back-exercise solutions (lazy-loaded, separate from PYQs)
│   └── *.json             # Isolated subject datasets, including the NEET archive
├── scripts/
│   ├── inject-env.mjs     # Vercel build script writing public env vars to assets/supa-env.js
│   ├── scrape-neet.py     # ExamSIDE NEET/AIPMT importer -> data/neet.json and HTML shards
│   ├── scrape-textbook.py # Shaalaa textbook-solutions scraper -> data/<stream>-textbook.json
│   └── validate-data.mjs  # Schema, duplicate-ID & reference validator for data/*.json
├── index.html             # Application shell, MathJax 3 config & Vercel Analytics
├── supabase_schema.sql    # Postgres schema, RLS policies & updated_at trigger
└── vercel.json            # Static routing, clean URLs & build hook
```
