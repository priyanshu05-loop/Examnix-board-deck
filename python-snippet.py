#!/usr/bin/env python3
"""Import ExamSIDE JEE Main papers into a separate JEE study stream.

Examples:
    python scripts/scrape-jee.py --check-only --papers jee-main-2024
    python scripts/scrape-jee.py --years 2020-2026 --check-only
    python scripts/scrape-jee.py

Pages are cached in .cache/examside/. Requests are serial and rate-limited.
Run only where you have permission to retain and use the source material.
"""
import argparse
import collections
import datetime
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "textbook_scraper", os.path.join(HERE, "scrape-textbook.py")
)
tb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tb)

ROOT = tb.ROOT
tb.CACHE_DIR = os.path.join(ROOT, ".cache", "examside")
tb.UA = "Mozilla/5.0 ExamnixJeeScraper/1.0"

SITE = "https://questions.examside.com"
LIST_URL = SITE + "/past-years/year-wise/engineering/jee-main"
PAPER_ROOT = SITE + "/past-years/year-wise/engineering/jee-main"
CHAPTER_ROOT = SITE + "/past-years/engineering/jee-main"

# ExamSIDE may use a different paper path on its current site. Override with
# --list-url if the listing route changes.
SUBJECTS = {
    "Physics": ("jeep", "Physics", "physics"),
    "Chemistry": ("jeec", "Chemistry", "chemistry"),
    "Mathematics": ("jeem", "Mathematics", "mathematics"),
}
DATA_URL = "data/jee.json"
SHARD_DIR = "data/jee"
SHARD_SIZE = 25


def parse_date(value):
    value = value.strip()
    for fmt in (
        "%a, %b %d, %Y %I:%M %p",
        "%a, %b %d, %Y",
        "%B %d, %Y",
        "%b %d, %Y",
    ):
        try:
            return datetime.datetime.strptime(value, fmt).date()
        except ValueError:
            pass

    year = re.search(r"\b(20\d{2})\b", value)
    if year:
        return datetime.date(int(year.group(1)), 1, 1)
    raise ValueError(f"Unsupported ExamSIDE paper date: {value!r}")


def paper_links(list_url, delay):
    page = tb.fetch(list_url, delay)
    out, seen = [], set()

    # Match the listing pattern used by the existing NEET importer, allowing
    # the paper title and date markup to vary slightly.
    patterns = [
        re.compile(
            r'<h3 class="[^"]*yw-paper-title[^"]*">\s*'
            r'<a href="([^"]+)"[^>]*>(.*?)</a>\s*</h3>\s*'
            r'<div class="[^"]*yw-paper-date[^"]*">([^<]*)</div>',
            re.S,
        ),
        re.compile(
            r'<a[^>]+href="(/past-years/[^"]*jee[^"]*)"[^>]*>'
            r'(.*?)</a>',
            re.I | re.S,
        ),
    ]

    for match in patterns[0].finditer(page):
        href, title_html, date_text = match.groups()
        slug = href.rstrip("/").split("/")[-1]
        if slug in seen:
            continue
        seen.add(slug)
        date = parse_date(date_text)
        url = href if href.startswith("http") else SITE + href
        out.append({
            "slug": slug,
            "label": tb.to_text(title_html).strip(),
            "date": date.isoformat(),
            "year": date.year,
            "url": url,
            "pdf": "",
        })

    # Fallback: discover links containing JEE paper slugs, using their visible
    # title to infer a year when the listing has no date block.
    if not out:
        for match in patterns[1].finditer(page):
            href, title_html = match.groups()
            label = tb.to_text(title_html).strip()
            slug = href.rstrip("/").split("/")[-1]
            date = parse_date(label)
            if slug in seen:
                continue
            seen.add(slug)
            url = href if href.startswith("http") else SITE + href
            out.append({
                "slug": slug,
                "label": label or slug,
                "date": date.isoformat(),
                "year": date.year,
                "url": url,
                "pdf": "",
            })

    if not out:
        raise RuntimeError(
            "No JEE Main papers found. ExamSIDE may have changed its listing "
            "route or markup. Check the listing URL and page structure before "
            "running a full import."
        )
    return out


def paper_questions(paper, delay):
    """Return ordered subject -> [(question number, qid, preview HTML)]."""
    page = tb.fetch(paper["url"], delay)
    result = collections.OrderedDict()

    groups = re.finditer(
        r'<section class="yp-group[^"]*"[^>]*>\s*'
        r'<h2 class="section-title">([^<]+)',
        page,
    )
    for match in groups:
        raw_subject = match.group(1).strip().casefold()
        subject = next(
            (
                name for name in SUBJECTS
                if name.casefold() in raw_subject
                or raw_subject in name.casefold()
            ),
            None,
        )
        if not subject:
            continue

        section, _ = tb.balanced(page, match.start(), "section")
        rows = []
        for row in re.finditer(
            r'<a class="preview-row" href="([^"]+)"',
            section,
        ):
            href = row.group(1)
            qid = href.rstrip("/").split("/")[-1]
            link, _ = tb.balanced(section, row.start(), "a")
            number = re.search(
                r'<span class="preview-index">(\d+)</span>', link
            )
            body_match = re.search(r'<div class="preview-body\b[^"]*"', link)
            if not number or not body_match:
                continue
            body, _ = tb.balanced(link, body_match.start(), "div")
            rows.append((int(number.group(1)), qid, tb.inner(body)))

        if rows:
            result[subject] = rows

    if not result:
        raise RuntimeError(
            f'{paper["slug"]}: no subject question groups found. '
            "The JEE page may use different markup than the NEET importer."
        )
    return result


def html_blocks(card):
    return [
        (match.start(), match.group(1))
        for match in re.finditer(
            r"<!-- HTML_TAG_START -->(.*?)<!-- HTML_TAG_END -->",
            card,
            re.S,
        )
    ]


def block_after(blocks, offset):
    for start, content in blocks:
        if start >= offset:
            return content.strip()
    return ""


def parse_question_cards(page):
    """Parse question cards from a question page."""
    cards = {}
    pattern = re.compile(
        r'<div class="question-component card"[^>]*'
        r'data-qid="([\w-]+)"[^>]*data-type="([\w-]+)"'
    )
    for match in pattern.finditer(page):
        card, _ = tb.balanced(page, match.start(), "div")
        blocks = html_blocks(card)
        body = card.find('class="q-body"')
        prompt = block_after(blocks, body) if body >= 0 else ""

        options = []
        for option in re.finditer(r'data-option="(\d+)"', card):
            options.append((int(option.group(1)), block_after(blocks, option.end())))
        options = [content for _, content in sorted(options)]

        heading = re.search(r">Explanation</h2>", card)
        solution = block_after(blocks, heading.end()) if heading else ""

        marks = re.search(
            r'class="[^"]*marks-plus[^"]*">\s*\+([\d.]+)', card
        )
        if not prompt:
            raise RuntimeError(f"{match.group(1)}: question prompt not found.")

        cards[match.group(1)] = {
            "type": match.group(2),
            "marks": float(marks.group(1)) if marks else 4.0,
            "prompt": prompt,
            "options": options,
            "solution": solution,
        }
    return cards


def answer_index(solution):
    text = tb.to_text(solution)
    patterns = (
        r"\bcorrect\s+answer\s+(?:is|:)\s*(?:option\s*)?[\[(]?([A-D1-4])[\])]?",
        r"\bcorrect\s+option\s+(?:is|:)?\s*[\[(]?([A-D1-4])[\])]?",
        r"\banswer\s*:\s*(?:option\s*)?[\[(]?([A-D1-4])[\])]?",
        r"\boption\s*[\[(]?([A-D1-4])[\])]?\s+is\s+correct\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            value = match.group(1).upper()
            return "ABCD".index(value) if value in "ABCD" else int(value) - 1
    return -1


def clean_html(value):
    value = value.replace("<!-- HTML_TAG_START -->", "")
    value = value.replace("<!-- HTML_TAG_END -->", "")
    value = tb.fix_html(value)
    return re.sub(r"\s*\n\s*", "\n", value).strip()


def preview_key(value):
    return re.sub(r"[^a-z0-9]+", "", tb.to_text(value).lower())


def question_signature(subject_key, prompt):
    value = f"{subject_key}:{preview_key(prompt)}"
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def chapter_lists(delay):
    chapters = {}
    for _, _, subject_slug in SUBJECTS.values():
        url = f"{CHAPTER_ROOT}/{subject_slug}"
        try:
            page = tb.fetch(url, delay)
        except Exception as error:
            print(f"Chapter listing unavailable for {subject_slug}: {error}", file=sys.stderr)
            chapters[subject_slug] = []
            continue

        found, seen = [], set()
        pattern = re.compile(
            rf'<a [^>]*href="/past-years/engineering/jee-main/'
            rf'{re.escape(subject_slug)}/([\w-]+)"[^>]*>(.*?)</a>',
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
        url = f"{CHAPTER_ROOT}/{subject_slug}/{slug}"
        page = tb.fetch(url, delay)
        for row in re.finditer(r'<div class="preview-body\b[^"]*"', page):
            body, _ = tb.balanced(page, row.start(), "div")
            key = preview_key(tb.inner(body))
            if key:
                index.setdefault(key, slug)
    return index


def build_stream(rows, chapters, no_chapters, delay):
    questions_by_subject = {}
    archive = []
    paper_counts = collections.Counter()
    all_questions = []

    for subject_name, items in rows.items():
        subject_key, subject_title, subject_slug = SUBJECTS[subject_name]
        chapter_list = chapters.get(subject_slug, [])
        chapter_map = (
            {} if no_chapters or not chapter_list
            else chapter_index(subject_slug, chapter_list, delay)
        )
        chapter_titles = dict(chapter_list)
        subject_questions = []

        for paper, number, qid, preview, card in items:
            chapter_slug = chapter_map.get(preview_key(preview), "general")
            chapter_id = f"{subject_key}-{chapter_slug}"
            uid = f"{subject_key}-{paper['slug']}-{qid}"
            opts = card["options"]
            is_mcq = card["type"].lower().startswith("mcq") and len(opts) >= 2
            solution = clean_html(card["solution"])

            question = {
                "uid": uid,
                "year": f"{paper['year']} · {paper['label']}",
                "paper_date": paper["date"],
                "paper_label": paper["label"],
                "paper_url": f"{paper['url'].rstrip('/')}/{qid}",
                "source_name": "ExamSIDE",
                "q_num": f"Q{number}",
                "marks": card["marks"],
                "is_mcq": is_mcq,
                "prompt_text": tb.to_text(card["prompt"]),
                "options": [tb.to_text(option) for option in opts] if is_mcq else [],
                "correct_idx": answer_index(solution) if is_mcq else -1,
                "chapter_id": chapter_id,
                "section_id": "mcq",
                "repeat_years": [],
                "repeat_count": 1,
                "_sig": question_signature(subject_key, card["prompt"]),
                "_chapter_title": chapter_titles.get(
                    chapter_slug,
                    "General" if chapter_slug == "general" else "Unmapped",
                ),
                "_html": {
                    "prompt_html": clean_html(card["prompt"]),
                    "options_html": [clean_html(option) for option in opts] if is_mcq else [],
                    "solution_html": solution,
                },
            }

            if not question["prompt_text"]:
                raise RuntimeError(f"{uid}: empty prompt.")
            subject_questions.append(question)
            all_questions.append(question)
            paper_counts[paper["slug"]] += 1

        questions_by_subject[subject_key] = {
            "title": subject_title,
            "subject_slug": subject_slug,
            "chapters": chapter_list,
            "questions": subject_questions,
        }

    signatures = collections.defaultdict(set)
    for question in all_questions:
        signatures[question["_sig"]].add(question["year"])
    for question in all_questions:
        other_years = signatures[question["_sig"]] - {question["year"]}
        question["repeat_years"] = sorted(other_years)
        question["repeat_count"] = len(other_years) + 1

    all_papers = {}
    for subject_rows in rows.values():
        for paper, _, _, _, _ in subject_rows:
            all_papers[paper["slug"]] = paper

    for paper in sorted(all_papers.values(), key=lambda row: row["date"], reverse=True):
        archive.append({
            "paper": paper["label"],
            "year": str(paper["year"]),
            "paper_date": paper["date"],
            "format": f'{paper_counts[paper["slug"]]} questions · ExamSIDE',
            "url": paper["url"],
            "pdf": paper.get("pdf", ""),
        })

    shard_stage = os.path.join(ROOT, "data", ".jee-shards.tmp")
    if os.path.isdir(shard_stage):
        shutil.rmtree(shard_stage)
    os.makedirs(shard_stage)

    shard_count = 0
    for subject_key, subject in questions_by_subject.items():
        chapters_used = collections.defaultdict(list)
        for question in subject["questions"]:
            chapters_used[question["chapter_id"]].append(question)

        chapter_meta = []
        chapter_order = {
            f"{subject_key}-{slug}": index
            for index, (slug, _) in enumerate(subject["chapters"])
        }
        ordered_ids = sorted(
            chapters_used,
            key=lambda cid: (
                cid.endswith("-general"),
                chapter_order.get(cid, len(chapter_order)),
                cid,
            ),
        )

        for index, chapter_id in enumerate(ordered_ids, 1):
            chapter_questions = chapters_used[chapter_id]
            title = chapter_questions[0]["_chapter_title"]
            chapter_meta.append({
                "id": chapter_id,
                "title": f"{index}. {title}",
                "marks": f"{len(chapter_questions)} questions",
                "roi": f"{len(chapter_questions)} PYQs",
            })

            chapter_questions.sort(
                key=lambda q: (q["paper_date"], q["paper_label"], q["q_num"]),
                reverse=True,
            )
            for offset in range(0, len(chapter_questions), SHARD_SIZE):
                relative = (
                    f"{SHARD_DIR}/{subject_key}/"
                    f"{chapter_id}-{offset // SHARD_SIZE + 1}.json"
                )
                target = os.path.join(
                    shard_stage,
                    subject_key,
                    f"{chapter_id}-{offset // SHARD_SIZE + 1}.json",
                )
                os.makedirs(os.path.dirname(target), exist_ok=True)
                chunk = {}
                for question in chapter_questions[offset:offset + SHARD_SIZE]:
                    question["html_shard"] = relative
                    chunk[question["uid"]] = question.pop("_html")
                with open(target, "w", encoding="utf-8") as file:
                    json.dump(chunk, file, ensure_ascii=False, separators=(",", ":"))
                shard_count += 1

        for question in subject["questions"]:
            question.pop("_sig", None)
            question.pop("_chapter_title", None)
        subject["questions"].sort(
            key=lambda q: (q["paper_date"], q["paper_label"], q["q_num"]),
            reverse=True,
        )
        subject["meta"] = chapter_meta
        subject["stream"] = "jee"
        subject["code"] = f"JEE {subject['title'][:3].upper()}"
        subject["navTitle"] = f"{subject['title']} · JEE Main"

    question_count = sum(
        len(subject["questions"]) for subject in questions_by_subject.values()
    )
    years = sorted(paper["year"] for paper in all_papers.values())
    year_range = f"{years[0]}–{years[-1]}" if years else ""

    data = {
        "id": "jee",
        "group": "jee",
        "name": "JEE Main",
        "code": "JEE",
        "short": "JEE Main",
        "papersCount": len(all_papers),
        "yearRange": year_range,
        "tagline": (
            f"JEE Main past questions from {year_range}, across Physics, "
            "Chemistry and Mathematics."
        ),
        "defaultSubj": "jeep",
        "defaultCh": "",
        "sections": [["mcq", "Questions", "Paper questions"]],
        "archiveTitle": "JEE Main · Paper Archive",
        "archiveSub": f"{len(all_papers)} JEE Main papers from ExamSIDE.",
        "archiveRows": archive,
        "slotStrategy": [
            {"slot": "Physics", "dist": "Practice by paper and chapter",
             "tip": "Attempt the question before revealing its explanation."},
            {"slot": "Chemistry", "dist": "Practice by paper and chapter",
             "tip": "Use source explanations where available; unknown keys remain unscored."},
            {"slot": "Mathematics", "dist": "Practice by paper and chapter",
             "tip": "Check the source page for numerical-answer question formats."},
        ],
        "examMinutes": 180,
        "htmlShards": True,
        "subjects": {},
    }

    for key, subject in questions_by_subject.items():
        if not subject["meta"]:
            # Keep a valid chapter reference even if ExamSIDE chapter pages
            # are unavailable or --no-chapters was selected.
            general_id = f"{key}-general"
            subject["meta"] = [{
                "id": general_id,
                "title": "1. General",
                "marks": f'{len(subject["questions"])} questions',
                "roi": f'{len(subject["questions"])} PYQs',
            }]
            for question in subject["questions"]:
                question["chapter_id"] = general_id
        data["subjects"][key] = {
            k: v for k, v in subject.items()
            if k not in ("subject_slug", "chapters")
        }

    if not question_count:
        raise RuntimeError("No JEE questions parsed; refusing to write an empty stream.")
    first_subject = data["subjects"].get("jeep")
    if first_subject and first_subject["meta"]:
        data["defaultCh"] = first_subject["meta"][0]["id"]

    return data, shard_stage, shard_count


def validate_stream(data):
    seen = set()
    section_ids = {row[0] for row in data["sections"]}
    for subject_key, subject in data["subjects"].items():
        chapter_ids = {chapter["id"] for chapter in subject["meta"]}
        if not chapter_ids:
            raise RuntimeError(f"{subject_key}: no chapter metadata generated.")
        for question in subject["questions"]:
            uid = question.get("uid")
            if not uid or uid in seen:
                raise RuntimeError(f"{subject_key}: missing or duplicate uid {uid!r}.")
            seen.add(uid)
            if (
                not question.get("prompt_text")
                or question["chapter_id"] not in chapter_ids
            ):
                raise RuntimeError(f"{uid}: prompt or chapter mapping invalid.")
            if question["section_id"] not in section_ids:
                raise RuntimeError(f"{uid}: unknown section.")
            if question["is_mcq"] and (
                len(question["options"]) < 2
                or not -1 <= question["correct_idx"] < len(question["options"])
            ):
                raise RuntimeError(f"{uid}: options or answer index invalid.")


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
    data_dir = os.path.join(ROOT, "data")
    target_shards = os.path.join(ROOT, SHARD_DIR)
    backup_shards = os.path.join(data_dir, ".jee-shards.bak")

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
    temp_data_path = data_path + ".tmp"
    with open(temp_data_path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
    os.replace(temp_data_path, data_path)

    manifest_path = os.path.join(data_dir, "manifest.json")
    with open(manifest_path, encoding="utf-8") as file:
        manifest = json.load(file)

    entry = {
        key: data[key]
        for key in (
            "id", "group", "name", "code", "short", "papersCount",
            "yearRange", "tagline", "defaultSubj", "defaultCh",
        )
    }
    questions = [
        q for subject in data["subjects"].values()
        for q in subject["questions"]
    ]
    entry.update({
        "questionCount": len(questions),
        "repeatCount": sum(q["repeat_count"] > 1 for q in questions),
        "mcqCount": sum(q["is_mcq"] for q in questions),
        "subLabels": [subject["title"] for subject in data["subjects"].values()],
        "dataUrl": DATA_URL,
        "uids": [q["uid"] for q in questions],
        "mcqUids": {
            q["uid"]: q["correct_idx"] for q in questions if q["is_mcq"]
        },
    })

    manifest["streams"] = [
        stream for stream in manifest["streams"] if stream["id"] != "jee"
    ]
    manifest["streams"].append(entry)

    temp_manifest_path = manifest_path + ".tmp"
    with open(temp_manifest_path, "w", encoding="utf-8") as file:
        json.dump(manifest, file, ensure_ascii=False, separators=(",", ":"))
    os.replace(temp_manifest_path, manifest_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--years", default="all",
        help="all, one year, or a range such as 2020-2026",
    )
    parser.add_argument(
        "--papers", default="",
        help="comma-separated paper slugs for a quick test",
    )
    parser.add_argument(
        "--delay", type=float, default=1.0,
        help="minimum seconds between uncached requests",
    )
    parser.add_argument(
        "--no-chapters", action="store_true",
        help="place questions in a general chapter per subject",
    )
    parser.add_argument(
        "--check-only", action="store_true",
        help="parse and report without changing app data",
    )
    parser.add_argument(
        "--list-url", default=LIST_URL,
        help="ExamSIDE JEE Main paper listing URL",
    )
    args = parser.parse_args()

    if args.delay < 0:
        parser.error("--delay cannot be negative")

    papers = paper_links(args.list_url, args.delay)
    if args.years != "all":
        try:
            values = [int(value) for value in args.years.split("-")]
        except ValueError:
            parser.error("--years must be 'all', a year, or a range like 2020-2026")
        first, last = min(values), max(values)
        papers = [paper for paper in papers if first <= paper["year"] <= last]

    if args.papers:
        wanted = {slug.strip() for slug in args.papers.split(",") if slug.strip()}
        papers = [paper for paper in papers if paper["slug"] in wanted]
        missing = wanted - {paper["slug"] for paper in papers}
        if missing:
            parser.error("unknown paper slug(s): " + ", ".join(sorted(missing)))

    if not papers:
        raise RuntimeError("No papers match the requested year range.")
    papers.sort(key=lambda paper: (paper["date"], paper["slug"]))
    print(
        f'{len(papers)} papers: {papers[0]["year"]}–{papers[-1]["year"]}',
        flush=True,
    )

    rows = collections.defaultdict(list)
    missing_cards = []

    for paper_index, paper in enumerate(papers, 1):
        subject_questions = paper_questions(paper, args.delay)
        cards_cache = {}

        for subject_name, questions in subject_questions.items():
            for number, qid, preview in questions:
                if qid not in cards_cache:
                    page_url = f'{paper["url"].rstrip("/")}/{qid}'
                    page = tb.fetch(page_url, args.delay)
                    cards_cache.update(parse_question_cards(page))
                card = cards_cache.get(qid)
                if not card:
                    missing_cards.append(f'{paper["slug"]}/{qid}')
                    continue
                rows[subject_name].append(
                    (paper, number, qid, preview, dict(card))
                )

        print(
            f'[{paper_index}/{len(papers)}] {paper["label"]}: '
            + ", ".join(
                f"{subject}: {len(questions)}"
                for subject, questions in subject_questions.items()
            ),
            flush=True,
        )

    if missing_cards:
        raise RuntimeError(
            f"{len(missing_cards)} question cards were not parsed: "
            + ", ".join(missing_cards[:8])
        )

    if not rows:
        raise RuntimeError("No JEE question cards were parsed.")

    chapters = {} if args.no_chapters else chapter_lists(args.delay)
    data, shard_stage, shard_count = build_stream(
        rows, chapters, args.no_chapters, args.delay
    )
    validate_stream(data)

    questions = [
        q for subject in data["subjects"].values()
        for q in subject["questions"]
    ]
    unknown_keys = sum(
        q["is_mcq"] and q["correct_idx"] < 0 for q in questions
    )
    print(
        f'Parsed {len(questions)} questions across {data["papersCount"]} papers; '
        f'{unknown_keys} MCQ answer keys unrecognized; '
        f'{shard_count} HTML shards.',
        flush=True,
    )

    if args.check_only:
        shutil.rmtree(shard_stage, ignore_errors=True)
        return

    write_outputs(data, shard_stage)
    print(f"Wrote {DATA_URL}, {SHARD_DIR}/ and JEE manifest card.")


if __name__ == "__main__":
    main()