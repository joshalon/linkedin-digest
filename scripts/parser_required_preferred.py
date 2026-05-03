"""
Structural Required-vs-Preferred section parser for JD bodies.

Spec: daily_prompt.md:380-386. Conservative fallback per :386 — sections whose
header doesn't match either canonical list (or when no header has been seen yet)
are classified as "ambiguous"; downstream consumers treat ambiguous as preferred.

Consumers (Phase 2B/2C): five_plus_years, six_plus_years, four_plus_years cap,
required_cert_signals, ai_native anti_signal_phrases, pm_architect_signals,
eligibility_gate Gate A/B/C.

Pure-stdlib; no external dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


# Canonical header keyword lists (case-insensitive substring against header line).
# Order matters within each list ONLY for tests/debug; classification just checks
# membership. Both lists are checked; if a header matches REQUIRED first, it wins.
REQUIRED_HEADER_KEYWORDS = [
    "Required Qualifications",
    "Required Skills",
    "Required Experience",
    "What You Bring",
    "Must Have",
    "Must Haves",
    "You Have",
    "Required",       # bare "Required" / "Required:" header — common in inline form
    "Qualifications",
    # NOTE: "Qualifications" is intentionally LAST in the required list because
    # "Preferred Qualifications" must be matched as PREFERRED first. Header
    # detection runs PREFERRED before REQUIRED for that reason (see _classify_header).
]

PREFERRED_HEADER_KEYWORDS = [
    "Preferred Qualifications",
    "Preferred Skills",
    "Preferred",
    "Nice to Have",
    "Nice-to-Have",
    "Bonus Points",
    "Bonus",
    "Strong Plus",
    "Plus",
    "We'd Love",
    "We Would Love",
]


# Bullet detection — recognises -, *, •, and numbered (1., 2., 10.).
# Captures the leading whitespace, the marker, and the rest of the line.
_BULLET_RE = re.compile(
    r"""
    ^                                # start of line
    (?P<indent>[ \t]*)               # leading indent
    (?P<marker>
        [-*•]                   # -, *, • (U+2022)
        |
        \d+[.)]                      # 1.  10)  etc.
    )
    [ \t]+                           # at least one space after the marker
    (?P<text>.*\S)                   # bullet content (no trailing whitespace)
    \s*$
    """,
    re.VERBOSE,
)

# A non-bullet line that is "indented" (continuation of the previous bullet).
# Heuristic: lines that begin with whitespace AND don't match a bullet marker AND
# aren't a header line are treated as continuation text for the prior bullet.
_INDENT_RE = re.compile(r"^[ \t]+\S")


@dataclass
class Bullet:
    """A single classified bullet from a JD body."""

    text: str             # full bullet text (joined across continuation lines)
    section: str          # "required" | "preferred" | "ambiguous"
    multi_line: bool      # True iff this bullet spans 2+ source lines


def _normalize_header(line: str) -> str:
    """Strip bullet markers, trailing colons, surrounding whitespace, and
    lowercased version for case-insensitive comparison.
    """
    s = line.strip()
    # remove trailing colon(s) and whitespace
    s = s.rstrip(":").strip()
    # strip a leading bold/italic Markdown wrapper if present, e.g. **Required Qualifications**
    s = re.sub(r"^\*+|\*+$", "", s).strip()
    s = re.sub(r"^_+|_+$", "", s).strip()
    s = re.sub(r"^#+\s*", "", s).strip()  # strip leading # markers
    return s


def _classify_header(line: str) -> str | None:
    """Return 'required' or 'preferred' if `line` looks like one of those
    canonical headers (case-insensitive match on a normalized line).
    Return None otherwise.

    PREFERRED is checked FIRST so 'Preferred Qualifications' wins over the
    bare 'Qualifications' in the REQUIRED list.

    Single-word keywords ("Required", "Preferred", "Qualifications", "Bonus",
    "Plus") only match an EXACT normalized header (after stripping colons /
    bold markers / etc.) to avoid false-firing on free-text sentences like
    "Required experience includes:". Multi-word keywords match as substring.
    """
    norm = _normalize_header(line).lower()
    if not norm:
        return None
    # Reject obvious non-header lines: anything with too many words is unlikely
    # to be a header. Headers are typically <=6 words.
    if len(norm.split()) > 8:
        return None

    for kw in PREFERRED_HEADER_KEYWORDS:
        kw_lc = kw.lower()
        if " " in kw_lc:
            # multi-word — substring OK
            if kw_lc in norm:
                return "preferred"
        else:
            # single-word — require exact match against the normalized line
            if norm == kw_lc:
                return "preferred"
    for kw in REQUIRED_HEADER_KEYWORDS:
        kw_lc = kw.lower()
        if " " in kw_lc:
            if kw_lc in norm:
                return "required"
        else:
            if norm == kw_lc:
                return "required"
    return None


def _split_inline_header(line: str) -> tuple[str, str] | None:
    """If `line` is a header followed by an inline bullet/sentence on the same
    line (e.g. 'Required: 5+ years of experience'), return (header_part, rest).

    We split on the first ':' (after a header keyword) and check that the part
    BEFORE the colon classifies as a header. Returns None if no inline split
    applies.
    """
    if ":" not in line:
        return None
    head, _, rest = line.partition(":")
    rest = rest.strip()
    if not rest:
        return None
    if _classify_header(head) is None:
        return None
    return head.strip(), rest


def parse_required_preferred(jd_text: str) -> list[Bullet]:
    """Tokenize JD text into section-classified bullets.

    Algorithm:
      1. Iterate lines. Track current section ("ambiguous" until a header is hit).
      2. If a line classifies as a header, update current section and move on.
      3. If a line matches the bullet regex, start a new Bullet under the current
         section. Subsequent indented non-bullet lines join the prior Bullet
         (multi_line=True).
      4. Lines that are neither headers, bullets, nor continuations are ignored
         (free-text intro paragraphs).

    Conservative fallback per daily_prompt.md:386 — bullets in unclassified
    sections (or before any header is seen) are emitted with section="ambiguous".
    """
    bullets: list[Bullet] = []
    current_section = "ambiguous"
    current_bullet: Bullet | None = None

    for raw_line in jd_text.splitlines():
        # Strip trailing whitespace but preserve leading whitespace for indent detection.
        line = raw_line.rstrip()
        if not line.strip():
            # Blank line ends any in-progress bullet.
            current_bullet = None
            continue

        # Inline header + content on the same line ("Required: <text>").
        # MUST run before the whole-line header classifier, otherwise lines like
        # "Required: 5+ years experience" get consumed as a header and the
        # content after the colon is dropped.
        inline = _split_inline_header(line)
        if inline is not None:
            head_part, rest = inline
            head_section = _classify_header(head_part)
            if head_section is not None:
                current_section = head_section
                # Treat the rest-of-line as a synthetic single-line bullet.
                bullets.append(Bullet(text=rest, section=current_section, multi_line=False))
                current_bullet = bullets[-1]
                continue

        # Header detection (whole-line classifier).
        # Run header check on the trimmed line.
        section_hit = _classify_header(line)
        if section_hit is not None and not _BULLET_RE.match(line):
            current_section = section_hit
            current_bullet = None
            continue

        # Bullet detection.
        m = _BULLET_RE.match(line)
        if m:
            text = m.group("text").strip()
            current_bullet = Bullet(text=text, section=current_section, multi_line=False)
            bullets.append(current_bullet)
            continue

        # Continuation line (indented, no bullet marker) — append to prior bullet.
        if current_bullet is not None and _INDENT_RE.match(line):
            current_bullet.text = current_bullet.text + " " + line.strip()
            current_bullet.multi_line = True
            continue

        # Otherwise: free-text paragraph; ends in-progress bullet.
        current_bullet = None

    return bullets


# ---------------------------------------------------------------------------
# Self-tests — run with: `python scripts/parser_required_preferred.py`
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    passed = 0
    failed = 0

    def _assert(cond: bool, label: str):
        global passed, failed
        if cond:
            passed += 1
            print(f"  PASS: {label}")
        else:
            failed += 1
            print(f"  FAIL: {label}")

    # Test 1: Plain Required / Preferred headers + simple bullets
    jd1 = """About the role
Some intro paragraph.

Required Qualifications:
- 3+ years of experience
- Strong Python skills

Preferred Qualifications:
- AWS experience
- Nice writing skills
"""
    b1 = parse_required_preferred(jd1)
    _assert(len(b1) == 4, f"test1: 4 bullets parsed (got {len(b1)})")
    _assert(b1[0].section == "required" and "3+ years" in b1[0].text, "test1: first bullet required")
    _assert(b1[1].section == "required", "test1: second bullet required")
    _assert(b1[2].section == "preferred", "test1: third bullet preferred")
    _assert(b1[3].section == "preferred", "test1: fourth bullet preferred")

    # Test 2: "Nice to Have" → preferred
    jd2 = """What You Bring:
- Python experience

Nice to Have:
- Rust experience
"""
    b2 = parse_required_preferred(jd2)
    _assert(len(b2) == 2, f"test2: 2 bullets parsed (got {len(b2)})")
    _assert(b2[0].section == "required", "test2: 'What You Bring' classified required")
    _assert(b2[1].section == "preferred", "test2: 'Nice to Have' classified preferred")

    # Test 3: Multi-line bullets (indented continuation) → multi_line=True
    jd3 = """Required Qualifications:
- 5+ years of experience in product management,
  including roadmap ownership and stakeholder
  management across cross-functional teams
- Strong written communication
"""
    b3 = parse_required_preferred(jd3)
    _assert(len(b3) == 2, f"test3: 2 bullets parsed (got {len(b3)})")
    _assert(b3[0].multi_line is True, "test3: first bullet multi_line=True")
    _assert("cross-functional teams" in b3[0].text, "test3: continuation merged into first bullet")
    _assert(b3[1].multi_line is False, "test3: second bullet multi_line=False")

    # Test 4: No headers at all → all bullets ambiguous
    jd4 = """- 3+ years of experience
- Python required
- AWS preferred
"""
    b4 = parse_required_preferred(jd4)
    _assert(len(b4) == 3, f"test4: 3 bullets parsed (got {len(b4)})")
    _assert(all(b.section == "ambiguous" for b in b4), "test4: all 3 bullets ambiguous")

    # Test 5: Mixed-case headers
    jd5 = """required qualifications
- 3+ years

REQUIRED SKILLS:
- Python

preferred:
- Rust
"""
    b5 = parse_required_preferred(jd5)
    _assert(len(b5) == 3, f"test5: 3 bullets parsed (got {len(b5)})")
    _assert(b5[0].section == "required", "test5: lowercase header → required")
    _assert(b5[1].section == "required", "test5: uppercase header → required")
    _assert(b5[2].section == "preferred", "test5: lowercase 'preferred' → preferred")

    # Test 6: Markdown bullet variants (-, *, •, numbered)
    jd6 = """Must Have:
- dash bullet
* asterisk bullet
• unicode-bullet
1. numbered bullet
2. another numbered
"""
    b6 = parse_required_preferred(jd6)
    _assert(len(b6) == 5, f"test6: 5 bullets parsed (got {len(b6)})")
    _assert(all(b.section == "required" for b in b6), "test6: all 5 bullets required")
    _assert(b6[0].text == "dash bullet", "test6: dash bullet text")
    _assert(b6[1].text == "asterisk bullet", "test6: asterisk bullet text")
    _assert(b6[2].text == "unicode-bullet", "test6: unicode bullet text")
    _assert(b6[3].text == "numbered bullet", "test6: numbered bullet text")

    # Test 7: Inline header + bullet on same line ("Required: 5+ years experience")
    jd7 = """Required: 5+ years of Python experience required.
Preferred: AWS or GCP experience.
"""
    b7 = parse_required_preferred(jd7)
    _assert(len(b7) == 2, f"test7: 2 bullets parsed (got {len(b7)})")
    _assert(b7[0].section == "required" and "5+ years" in b7[0].text, "test7: inline required")
    _assert(b7[1].section == "preferred" and "AWS" in b7[1].text, "test7: inline preferred")

    # Test 8: Preferred Qualifications wins over Qualifications
    jd8 = """Qualifications:
- Required item

Preferred Qualifications:
- Preferred item
"""
    b8 = parse_required_preferred(jd8)
    _assert(len(b8) == 2, f"test8: 2 bullets parsed (got {len(b8)})")
    _assert(b8[0].section == "required", "test8: 'Qualifications' → required")
    _assert(b8[1].section == "preferred", "test8: 'Preferred Qualifications' → preferred (not required)")

    # Test 9: Bullets BEFORE any header → ambiguous, then required after header
    jd9 = """Some intro paragraph.

- floating bullet pre-header

Required Qualifications:
- post-header bullet
"""
    b9 = parse_required_preferred(jd9)
    _assert(len(b9) == 2, f"test9: 2 bullets parsed (got {len(b9)})")
    _assert(b9[0].section == "ambiguous", "test9: pre-header bullet ambiguous")
    _assert(b9[1].section == "required", "test9: post-header bullet required")

    # Test 10: "Bonus" / "We'd Love" / "Strong Plus" all → preferred
    jd10 = """Required:
- core skill

Bonus:
- bonus skill

We'd Love:
- love skill

Strong Plus:
- strong plus skill
"""
    b10 = parse_required_preferred(jd10)
    _assert(len(b10) == 4, f"test10: 4 bullets parsed (got {len(b10)})")
    _assert(b10[0].section == "required", "test10: bullet1 required")
    _assert(b10[1].section == "preferred", "test10: 'Bonus' → preferred")
    _assert(b10[2].section == "preferred", "test10: 'We'd Love' → preferred")
    _assert(b10[3].section == "preferred", "test10: 'Strong Plus' → preferred")

    # Test 11: Markdown bold-wrapped headers (**Required Qualifications**)
    jd11 = """**Required Qualifications**
- bold-wrapped required

**Preferred Qualifications**
- bold-wrapped preferred
"""
    b11 = parse_required_preferred(jd11)
    _assert(len(b11) == 2, f"test11: 2 bullets parsed (got {len(b11)})")
    _assert(b11[0].section == "required", "test11: bold required header")
    _assert(b11[1].section == "preferred", "test11: bold preferred header")

    print()
    print(f"Total: {passed} passed, {failed} failed")
    if failed:
        raise SystemExit(1)
