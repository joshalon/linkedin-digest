# JD_EVALUATION_HEURISTICS.md

**Purpose:** How to read a job description and extract signal. Rules derived from 40+ JD evaluations across March-April 2026.

**Last updated:** April 30, 2026

---

## 1. Salary Anchoring

### When salary range is disclosed:

| Range width | Rule | Example |
|---|---|---|
| ≤ $15K | Anchor at **top** of band | JD says $120K-$130K → ask $130K |
| $15K–$40K | Anchor slightly above midpoint | JD says $100K-$130K → ask $120K |
| > $40K (wide range) | Anchor **slightly above midpoint**, not top | JD says $80K-$140K → ask $115K (midpoint = $110K) |
| "Up to $X" | Anchor $5-10K below X | "Up to $140K" → ask $130K |
| Single number or "starting at" | That's their floor. Anchor +15-20% | "Starting at $90K" → ask $105K |

**Why:** Wide ranges signal "we'll pay at the bottom for the typical hire and reserve the top for a superstar they're in love with." The midpoint is the realistic offer signal. Don't let yourself be anchored by the top of a wide band — it's marketing.

**Counterexample to watch for:** Example AI PM role had $155K-$185K ($30K spread). That's narrow enough for midpoint logic to hold — asking $170K (midpoint) was defensible because the title was a stretch.

### When salary is undisclosed:

Benchmark by **company stage × role tier** × location:

| Company profile | Entry backend | Mid backend | Senior backend/PM |
|---|---|---|---|
| Small/midsize (<200 emp) | $85-95K | $95-110K | $120-135K |
| Mid-market ($200M+ rev) | $90-100K | $105-125K | $130-150K |
| Late-stage / recently IPO'd | $95-115K | $115-140K | $150-180K |
| AI-native startup (top tier) | $110-130K | $140-170K | $180-220K |

Multiply by 1.2x for NYC/SF markets. Multiply by 0.85x for Midwest/South. Remote at non-AI companies defaults to Midwest rates.

---

## 2. Required vs Preferred Parsing

### Required quals the user lacks = GAP, not yellow flag.

Don't rationalize. If the JD says "3+ years Spark required" and he has 0 — that's a kill, not a stretch.

### Treatment by category:

| JD phrasing | Meaning | the user lacks → verdict |
|---|---|---|
| "Required," "must have," "minimum" | Hard gate | Skip |
| "3+ years of X" (first line of quals) | Hard gate | Skip if < 2 years |
| "Preferred," "nice to have," "plus" | Soft | Apply anyway |
| "Familiarity with" | Soft | Apply anyway |
| "Working knowledge of" | Soft-medium | Apply if adjacent experience |
| "Experience with" (listed separately) | Medium-hard | Evaluate specifics |

### Special case: "some or all of the following"

Many JDs use "Your experience should include some or all of the following" then list 5-8 items. This typically means "hit 60%+ and you qualify." Count what he hits — if 4 of 7, apply. If 2 of 7, skip.

### Special case: stacked 3+ year requirements

When a JD has multiple separate 3+ year requirements on different skills (Example Company: 3+ SQL, 3+ production ETL, 3+ cloud, 3+ Spark) — this is a **hard gate cluster**. Even if the user meets 2-3 of them, the stack-of-gates filters him out. Skip.

---

## 3. Title Signal

### Level titles decode to years:

| Title | Typical years exp | the user fit at 2 yr |
|---|---|---|
| Associate / I | 0-3 | ✅ Fit |
| II / Mid | 2-5 | ✅ Fit (top of band) |
| III / Senior | 5-8 | ❌ Stretch — only apply if JD explicitly prioritizes skill over title |
| Staff / Principal / IV | 8+ | ❌ Hard skip |
| Lead / Manager | 5-10 + people mgmt | ❌ Hard skip (team-lead gate filter) |

### Dual-level postings are gifts

When JD says "Associate or X" with two tiers in one listing (like ExampleCo: "Associate Software Engineer / Software Engineer") — the user fits the Associate tier cleanly. Apply.

### Senior-title stretches are situational

The **only** time to apply to a Senior title with 2 years of experience is when the JD **explicitly** values skill over title. Red Ventures AI PM example: "We believe agentic development is becoming a core competency, not a specialty." That's permission to stretch. Without that signal, skip Senior roles.

---

## 4. Location Signal

| JD says | Actual meaning |
|---|---|
| "Remote" | Fully remote (verify state list isn't restrictive) |
| "Remote, US" | Usually genuinely remote, US-only |
| "Remote (East/Central TZ)" | Time zone restricted but remote |
| "Hybrid" without day count | Usually 2-3 days/week, verify in JD body |
| "Hybrid with flex" / "hybrid-first" | Usually 2 days/week or less |
| "Remote with occasional travel to office" | 2-6 days/quarter, usually fine |
| "Office-first, hybrid when needed" | 4-5 days/week in office |
| "Ability to work from office on ad hoc basis" | Usually rare, interpret as "occasional travel" |

**Red flag phrasings:**
- "Must be within commutable distance" → not truly remote
- "We flex our time together" → actually hybrid
- "Collaborating remotely and in-person" → hybrid pretending to be remote

---

## 5. AI Angle — The Fit Signal

### Strong fit signals (apply with confidence):

- JD **names** Claude Code, Cursor, Claude Cowork, OpenAI Codex, Windsurf, or other agent harnesses
- JD mentions MCP (Model Context Protocol) by name
- JD language like "we believe agentic development is becoming a core competency" or "use AI tools responsibly"
- Role titled "AI Native Engineer" or "Agentic Engineer"
- JD names "Claude/GPT/Gemini" as the stack

### Weak fit signals (don't rely on them):

- "Familiarity with AI/ML is a plus"
- "Experience with generative AI tools preferred"
- "Willingness to learn AI tools"

### Anti-fit signals (AI in title, not in role):

- "AI Consultant" + Hyperion/SAP/OneStream in required quals → implementation consulting, not agentic engineering
- "AI Data Engineer" + Spark/Databricks 3+ years → data engineer with ML library exposure, not the user's build
- "Machine Learning Engineer" + PhD preferred → research track, skip
- "AI Strategist" at consulting firm → powerpoint, not systems

---

## 6. Company Stage Signals

### Healthy hiring pattern:

- Posted < 2 weeks
- Clear salary band
- JD written in company voice (not generic template)
- Named hiring manager or team on LinkedIn
- Reasonable benefits listed

### Red flag pattern:

- Posted 30+ days, still up
- Salary listed as "competitive" or range > 2x wide
- Generic "your experience should include some or all of the following" template
- Multiple recruiters reaching out about same role
- Company website shows 50+ open roles (either massive growth or massive churn)

### Acquisition / PE transition risk:

If a company was acquired in last 6 months or has a take-private deal announced (OneStream example), new hires are at elevated risk for first-round efficiency cuts. Flag in fit assessment but don't auto-skip.

---

## 7. Applicant Volume Signal

LinkedIn shows "X people clicked apply." Interpretation:

| Applicants | Signal | Action |
|---|---|---|
| < 50 | Fresh post, low visibility | Good timing |
| 50-150 | Normal | Apply if fit |
| 150-300 | Saturated | Apply early in day, strong cover letter |
| 300-500 | Flooded | Only if very strong fit, cover letter mandatory |
| 500+ | Funnel saturated | Skip unless premium fit AND referral available |

**Clicks in last 24 hours** matters more than total. If total is 400 but last-24-hr is 20, the rush is over. If total is 100 but last-24-hr is 54, the role just got boosted/reposted.

---

## 8. The "LinkedIn Job Match is High" Discount Rule

LinkedIn's job-match scoring is **keyword-based**. It ignores:
- Actual salary vs the user's floor
- Commute distance
- Experience level gap
- Role type (engineer vs analyst)

So "high match" from LinkedIn is weak signal. Always re-evaluate with this file's rules. High LinkedIn match + the user skip is common (half of the skipped roles this session had "high match" badges).

---

## 9. Cover Letter Decision

Default: write one. Exceptions:

- **Easy Apply with no cover letter field** → skip, don't force it
- **Application explicitly says no cover letter** → respect that
- **Senior stretches, gap acknowledgments, honest-framing needs** → always write one
- **Perfect fit on paper with clean 1:1 stack match** → optional, but write if time allows

**Cover letter is the gap-management surface.** When there's a years-of-experience gap, a domain mismatch, or an honest "I use AI tools" disclosure that needs airing, the cover letter is where it goes.

---

## 10. Quick Fit Score (mental math)

For any JD, compute:
- **Salary clears floor?** (yes/no)
- **Location acceptable?** (yes/no)
- **Experience within ±1 year of required?** (yes/no)
- **At least 60% of required skills match?** (yes/no)
- **No filter trips?** (yes/no)

5/5 → strong fit, apply with confidence
4/5 → apply if gap is addressable with cover letter
3/5 → stretch, discuss with the user
< 3/5 → skip

This is the mental fast-check before building the full fit table.

---

## 11. BSA / Analyst 30-Second Pre-Screen *(added Apr 27, 2026)*

Before running full pre-flight on any **BSA / Business Analyst / Solutions Analyst / Operations Analyst / FinOps Analyst / Pricing Analyst** title, run these three gates in order. Any single gate failure with the others reinforcing = skip in 30 seconds.

### Gate 1: Is AI / automation / modernization named in the JD?

Look for: AI, GenAI, agentic, Claude, GPT, Gemini, Copilot, MCP, automation, RPA, modernization, Power Automate, intelligent process.

- **Named** → continue to Gate 2 (might still be skippable)
- **NOT named** → strong skip signal; if Gate 2 fails too, skip without finishing pre-flight

### Gate 2: Is a regulated/specialist domain named as REQUIRED experience?

Domain examples that trigger this gate:
- Insurance: life & annuity, P&C, claims processing, underwriting
- Healthcare: PBM, pharmacy claims, HEDIS, AWP/MAC, medical coding
- FinOps: cloud cost optimization specialist, FinOps Foundation cert
- Procurement: Workday, Jaggaer, source-to-pay, supplier management
- ERP-specific: Sage, Vista, Spectrum, CMiC, INFOR, Oracle EBS
- BI-platform-specific: Snowflake-specialist, Tableau-architect, etc.
- Manufacturing/millwork pricing
- Trading/quant/treasury operations

- **YES + Gate 1 failed** → skip
- **YES + Gate 1 passed** → only apply if AI/automation framing is the actual role focus, not just keyword sprinkle

### Gate 3: Is salary disclosed AND midpoint clears the floor?

- Disclosed AND midpoint ≥ $100K (remote) or ≥ $120K (hybrid) → continue
- Disclosed AND midpoint below floor → skip
- **Undisclosed** + Gate 1 failed + Gate 2 indicates domain-specialist → skip (insurance/healthcare with undisclosed = always lowballed)

### Decision tree

| Gate 1 | Gate 2 | Gate 3 | Verdict |
|---|---|---|---|
| AI named | Domain not required | Salary clears | **Run full pre-flight** |
| AI named | Domain required as soft preference | Salary clears | **Run full pre-flight** (Tier 1 candidate) |
| AI named | Domain required as hard requirement | Salary clears | **Run full pre-flight** (with extra scrutiny on framing) |
| AI NOT named | Domain not required | Salary clears | Continue with caution — generic BSA may still be a domain trap |
| AI NOT named | Domain required | Anything | **Skip** in 30 seconds |
| AI NOT named | Anything | Salary undisclosed | **Skip** in 30 seconds |

### Pattern examples

All four roles below fail this pre-screen and would waste 20+ minutes of full pre-flight time each:

- **Healthcare institution BSA, Source to Pay** — Workday/Jaggaer procurement specialist, no AI in JD
- **Large pharmacy/benefits company Business Analytics** — PBM specialist (AWP/MAC/Discount Guarantees), no AI in JD
- **Managed care FinOps Analyst** — Cloud FinOps specialist + Terraform required, no AI in JD
- **Life insurance company Business Systems Analyst** — Life & annuity insurance domain required, undisclosed salary, no AI in JD

The 30-second pre-screen catches them clean. Don't waste full pre-flight cycles on roles the gates will fail.

---

## 12. Big-Company Application Cap *(added Apr 27, 2026)*

**Maximum 2 applications per day at any single Fortune 500 employer with shared ATS infrastructure.**

### Why

Large employers run shared Workday/Greenhouse/Taleo instances across divisions. A recruiter or hiring manager pulling the user's record in one division can see all his concurrent applications. Three or more in one day reads as spray-and-pray and **hurts the strong applications already submitted**.

### Rule

| Applications submitted today at one company | Action on next role |
|---|---|
| 0 | Apply if fit |
| 1 | Apply if strong fit |
| 2 | **STOP — defer to next session, even if strong fit** |
| 3+ | Damage already done; do not submit anything else at that company for 7 days |

### Pattern caught (Apr 27, 2026)

Hit the 2-application cap at one large employer by mid-session. Spotted a 3rd plausible role and held the line. Logged for tomorrow. Two strong applications stay strong; a third would have diluted them.

### Exception

If two of the same-day applications are at clearly distinct conglomerate sub-brands (e.g., insurance arm vs. retail arm vs. service arm) and recruiting is known to be siloed, the cap can be 3. Default is still 2.

---


---

## 13. Geographic Affiliation Filter — Decision Protocol *(added Apr 27, 2026)*

**Always search before flagging. Never pattern-match from memory.**

### Why

Memory-based pattern matching on company names produces false positives that drop legitimate
applications. A company name that looks geographically-affiliated is a search trigger,
not a verdict. Always verify before acting.

### Protocol

When evaluating a company for geographic affiliation filter:

1. **Don't flag from memory.** If a company name seems affiliated with an excluded region, that's a search trigger, not a verdict.
2. **Search:** "[Company name] [region] office" + "[Company name] founders" + "[Company name] investors VC funding"
3. **Verify against your filter criteria** (see `VC_FILTER_CHEAT_SHEET.md`):
   - Founded in excluded region? (founder bio check)
   - Backed by VC with offices in excluded region?
   - Direct state/government connection to excluded region?
4. **If clear yes:** flag and skip.
5. **If clear no:** proceed normally.
6. **If ambiguous:** escalate to Sonnet resolver for verification before surfacing.

### Acquisitions are not automatic triggers

Companies sometimes acquire firms from excluded regions after that firm's failure. If the
acquisition is years-removed from current operations and the current company has no office,
investor, or government presence in the excluded region, this does NOT trigger the filter.

### Documentation

When in doubt about a borderline call, log the research conclusion in the skip/apply
rationale so the precedent is searchable later.


---

## 14. Regional Legacy-Industry Pattern as Industry Pattern, Not Geography

The "regional legacy-industry auto-skip" rule applies to **the industry pattern**, not just the employer's physical location.

### What triggers the pattern

- Life insurance / annuity / fixed indexed products
- Legacy P&C insurance
- Pension / retirement administration
- Group benefits / disability / supplemental
- Reinsurance back-office

**Regardless of HQ location.** The trap is industry vertical + tech stack maturity, not the HQ state. Specific examples may vary by employer; what matters is the combination of regulated legacy insurance domain, old stack, and slow culture.

### Combined with auto-skip rule

Skip unless:
- Salary disclosed AND midpoint ≥ $100K
- AND modern stack (Python/cloud/AI named in JD)
- AND modern role title (not BSA, Pricing Analyst, Underwriting Analyst, Claims Analyst, Actuarial Analyst)

If any of those three conditions fail, skip in 30 seconds.

### Pattern examples

- Legacy-industry employer BSA with procurement domain (no AI in JD) → skip
- Pricing Analyst at millwork/manufacturing company, $80K fixed → skip
- Life-and-annuity employer BSA, undisclosed salary → skip

All caught by industry-pattern reading of the rule.

---

## 15. Solutions / SE / SC Title Pre-Sales vs. Post-Sales Check *(added Apr 30, 2026)*

For any "Solutions Consultant," "Solutions Engineer," "Sales Engineer," "Solutions Architect," or "SC/SE" title, scan the JD for these red-flag phrases — any one means pre-sales (skip per "build and advise" target):

- "Pre-sales role"
- "Variable comp" / "OTE" / "quota attainment"
- "Sit with Account Executives"
- "Help close deals" / "support sales cycle"
- "Drive trials and POCs from initial scoping through to handoff to Professional Services"

If JD instead says "kickoff through go-live," "configure / test / troubleshoot," or "trusted advisor without quota" — it's post-sales Implementation work, which IS on the target list.
