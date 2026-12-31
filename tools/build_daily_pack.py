#!/usr/bin/env python3
"""
Builds validated daily Current Affairs delta packs for GitHub Pages.

Usage:
  python3 tools/build_daily_pack.py

Reads any YYYY-MM-DD.md files inside content-feed/inbox/, validates MCQs
and optional articles, checks for duplicates against existing bundle + packs,
writes content-feed/packs/YYYY-MM-DD.json.gz, and updates content-feed/manifest.json.
"""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FEED_DIR = ROOT / "content-feed"
INBOX_DIR = FEED_DIR / "inbox"
PACKS_DIR = FEED_DIR / "packs"
PROCESSED_DIR = INBOX_DIR / "processed"
MANIFEST_PATH = FEED_DIR / "manifest.json"
BASE_BUNDLE_GZ = ROOT / "android-app" / "app" / "src" / "main" / "assets" / "gktoday_bundle.json.gz"

MCQ_RE = re.compile(
    r"^\*\*Q(\d+)\.\*\*\s+(.+?)\n\n"
    r"- \*\*A\.\*\*\s+(.+?)\n"
    r"- \*\*B\.\*\*\s+(.+?)\n"
    r"- \*\*C\.\*\*\s+(.+?)\n"
    r"- \*\*D\.\*\*\s+(.+?)\n\n"
    r"\*\*Answer:\*\*\s+([ABCD])\s*—\s*(.+?)"
    r"(?:\n\n\*\*Explanation:\*\*\s*\n\n(.+?))?"
    r"(?=\n\n---|\n\n## |\n\n\*\*Q\d+\.\*\*|\Z)",
    re.M | re.S,
)


def norm_text(s: str) -> str:
    s = re.sub(r"[’‘']", "'", s.lower())
    s = re.sub(r"\s+", " ", s)
    return re.sub(r"[^a-z0-9 ]", "", s).strip()


def content_hash(stem: str, opts: list[str]) -> str:
    raw = "|".join([norm_text(stem)] + [norm_text(o) for o in opts])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def stable_id(prefix: str, raw: str, length: int = 12) -> str:
    return f"{prefix}_{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:length]}"


def estimate_difficulty(stem: str, opts: list[str]) -> str:
    sl = stem.lower()
    if any(k in sl for k in ("consider the following", "statements", "match list", "only 1")) or len(stem) > 190:
        return "HARD"
    if len(stem) < 88 and all(len(o) < 35 for o in opts):
        return "EASY"
    return "MEDIUM"


def load_known_hashes() -> set[str]:
    known: set[str] = set()
    if BASE_BUNDLE_GZ.exists():
        with gzip.open(BASE_BUNDLE_GZ, "rt", encoding="utf-8") as f:
            base = json.load(f)
            for q in base.get("questions", []):
                known.add(q["contentHash"])
    if PACKS_DIR.exists():
        for gz_file in sorted(PACKS_DIR.glob("*.json.gz")):
            with gzip.open(gz_file, "rt", encoding="utf-8") as f:
                pack = json.load(f)
                for q in pack.get("questions", []):
                    known.add(q["contentHash"])
    return known


def format_date_display(date_iso: str) -> str:
    d = dt.date.fromisoformat(date_iso)
    return d.strftime("%B %d, %Y").replace(" 0", " ")


def parse_pack(md_path: Path, date_iso: str, known_hashes: set[str]) -> dict:
    text = md_path.read_text(encoding="utf-8")
    src_match = re.search(r"\*\*Source:\*\*\s*\[[^\]]+\]\((https?://[^)]+)\)", text)
    default_src = src_match.group(1) if src_match else ""
    date_display = format_date_display(date_iso)

    topic_id = f"ca_daily_{date_iso}_feed"
    questions = []
    expected_q = len(re.findall(r"^\*\*Q\d+\.\*\*", text, re.M))

    for m in MCQ_RE.finditer(text):
        qnum = int(m.group(1))
        stem = m.group(2).strip()
        opt_a, opt_b, opt_c, opt_d = [m.group(i).strip() for i in (3, 4, 5, 6)]
        ans_letter = m.group(7).strip()
        ans_text = m.group(8).strip()
        explanation = re.sub(r"\n+---\s*$", "", (m.group(9) or "").strip()).strip()

        if not all([stem, opt_a, opt_b, opt_c, opt_d]):
            raise ValueError(f"{md_path.name} Q{qnum}: empty stem or option")
        if ans_letter not in ("A", "B", "C", "D"):
            raise ValueError(f"{md_path.name} Q{qnum}: invalid answer {ans_letter}")

        ch = content_hash(stem, [opt_a, opt_b, opt_c, opt_d])
        if ch in known_hashes:
            print(f"  SKIP duplicate Q{qnum} in {md_path.name}: {stem[:60]}")
            continue
        known_hashes.add(ch)

        qid = stable_id("q", f"feed|{date_iso}|{qnum}|{stem[:80]}")
        questions.append({
            "id": qid,
            "contentHash": ch,
            "canonicalId": qid,
            "collection": "CA_DAILY",
            "subjectId": "ca_daily",
            "topicId": topic_id,
            "questionNumber": qnum,
            "stem": stem,
            "optionA": opt_a,
            "optionB": opt_b,
            "optionC": opt_c,
            "optionD": opt_d,
            "correctOption": ans_letter,
            "correctAnswerText": ans_text,
            "explanation": explanation,
            "hasExplanation": bool(explanation),
            "difficulty": estimate_difficulty(stem, [opt_a, opt_b, opt_c, opt_d]),
            "dateIso": date_iso,
            "sourceUrl": default_src,
            "sourceFile": f"content-feed/inbox/{md_path.name}",
        })

    if expected_q > 0 and len(questions) == 0:
        raise ValueError(f"{md_path.name}: found {expected_q} Q markers but 0 new valid questions parsed")

    # Optional Articles section
    articles = []
    fact_cards = []
    art_section_match = re.search(r"^## Articles.*$", text, re.M)
    if art_section_match:
        art_block = text[art_section_match.end():]
        chunks = re.split(r"\n### ", "\n" + art_block)
        for ch_idx, chunk in enumerate(chunks[1:], start=1):
            lines = chunk.splitlines()
            title = lines[0].strip()
            body_raw = "\n".join(lines[1:]).strip()
            if not title or not body_raw:
                continue
            m_sec = re.search(r"\*\*Section:\*\*\s*([^·\n]+)", body_raw)
            sec_name = m_sec.group(1).strip() if m_sec else "Current Affairs"
            m_url = re.search(r"\*\*Source:\*\*\s*\[[^\]]+\]\((https?://[^)]+)\)", body_raw)
            art_url = m_url.group(1).strip() if m_url else default_src
            cat_slug = re.sub(r"[^a-z0-9]+", "-", sec_name.lower()).strip("-") or "current-affairs-today"

            # Strip leading metadata line
            body_lines = [ln for ln in body_raw.splitlines() if not ln.startswith("**Section:**")]
            body = "\n".join(body_lines).strip()

            facts = []
            bq_m = re.search(r"> #### Important Facts for Exams\s*\n((?:>.*\n?)+)", body)
            if bq_m:
                for bl in bq_m.group(1).splitlines():
                    cleaned = re.sub(r"^>\s*", "", bl).strip()
                    if cleaned.startswith("- "):
                        facts.append(cleaned[2:].strip())

            summary = ""
            for pl in body.splitlines():
                ps = pl.strip()
                if ps and not ps.startswith("#") and not ps.startswith(">") and not ps.startswith("|") and not ps.startswith("-"):
                    summary = ps[:280]
                    break

            aid = stable_id("art", f"feed|{date_iso}|{ch_idx}|{title}")
            words = len(re.findall(r"\w+", body))
            articles.append({
                "id": aid,
                "title": title,
                "summary": summary,
                "dateDisplay": date_display,
                "dateIso": date_iso,
                "primaryCategory": cat_slug,
                "primaryCategoryName": sec_name,
                "categories": [cat_slug, "current-affairs-today"] if cat_slug != "current-affairs-today" else [cat_slug],
                "sectionName": sec_name,
                "sourceUrl": art_url,
                "sourceFile": f"content-feed/inbox/{md_path.name}",
                "bodyMarkdown": body,
                "importantFacts": facts,
                "readingMinutes": max(1, round(words / 180)),
            })
            for fi, ft in enumerate(facts):
                fact_cards.append({
                    "id": stable_id("fact", f"{aid}|{fi}"),
                    "category": cat_slug,
                    "categoryName": sec_name,
                    "title": title,
                    "factText": ft,
                    "dateIso": date_iso,
                    "articleId": aid,
                })

    topics = []
    if questions:
        topics.append({
            "id": topic_id,
            "subjectId": "ca_daily",
            "collection": "CA_DAILY",
            "title": date_display,
            "subtitle": f"{len(questions)} daily MCQs",
            "description": f"Daily Current Affairs Quiz for {date_display}",
            "sortOrder": 0,
            "dateIso": date_iso,
            "sourceUrl": default_src,
            "questionCount": len(questions),
            "explainedCount": sum(1 for q in questions if q["hasExplanation"]),
        })

    return {
        "schemaVersion": 2,
        "packId": date_iso,
        "generatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "topics": topics,
        "questions": questions,
        "articles": articles,
        "factCards": fact_cards,
    }


def main():
    PACKS_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    inbox_files = sorted(
        p for p in INBOX_DIR.glob("*.md")
        if re.match(r"^\d{4}-\d{2}-\d{2}\.md$", p.name)
    )
    if not inbox_files:
        print("No new YYYY-MM-DD.md files in content-feed/inbox/. Manifest unchanged.")
        return 0

    manifest = {"schemaVersion": 2, "latestVersion": "2026-12-31", "updatedAt": "", "packs": []}
    if MANIFEST_PATH.exists():
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    existing_ids = {p["id"] for p in manifest.get("packs", [])}
    known_hashes = load_known_hashes()
    built = 0

    for md_path in inbox_files:
        date_iso = md_path.stem
        pack = parse_pack(md_path, date_iso, known_hashes)
        if not pack["questions"] and not pack["articles"]:
            print(f"SKIP empty pack: {md_path.name}")
            continue

        out_gz = PACKS_DIR / f"{date_iso}.json.gz"
        raw = json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        gz_bytes = gzip.compress(raw, compresslevel=9)
        out_gz.write_bytes(gz_bytes)
        sha = hashlib.sha256(gz_bytes).hexdigest()

        entry = {
            "id": date_iso,
            "url": f"packs/{date_iso}.json.gz",
            "sha256": sha,
            "sizeBytes": len(gz_bytes),
            "questionCount": len(pack["questions"]),
            "articleCount": len(pack["articles"]),
            "factCardCount": len(pack["factCards"]),
        }
        if date_iso in existing_ids:
            manifest["packs"] = [entry if p["id"] == date_iso else p for p in manifest["packs"]]
        else:
            manifest["packs"].append(entry)
            existing_ids.add(date_iso)

        # Archive processed file so future runs stay clean
        md_path.rename(PROCESSED_DIR / md_path.name)
        print(f"BUILT {out_gz.name}: {entry['questionCount']} Q, {entry['articleCount']} art, {entry['sizeBytes']} B, sha256={sha[:12]}…")
        built += 1

    if built > 0:
        manifest["packs"].sort(key=lambda p: p["id"])
        manifest["latestVersion"] = manifest["packs"][-1]["id"]
        manifest["updatedAt"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"Updated manifest.json -> latestVersion={manifest['latestVersion']} ({len(manifest['packs'])} packs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
