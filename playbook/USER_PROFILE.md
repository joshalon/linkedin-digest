# USER_PROFILE.md

> **Purpose:** Distilled user profile used by the Claude Code agent to personalize filter logic
> and digest generation. Replace all `<PLACEHOLDER>` fields with your own details before use.

---

## 1. Identity & Location

- **Home city/region:** `<HOME_LOCATION>` (used for commute radius filter)
- **Home zip:** `<HOME_ZIP>`
- **Experience level:** `<YEARS_OF_EXPERIENCE>` years (used for seniority gate)
- **Current state:** `<BRIEF_SITUATION>` (e.g., "active job search following recent layoff")

---

## 2. Target Role Strategy

### Primary targets (highest fit)
List 3–5 role types that best match your background and skills:
- `<TARGET_ROLE_1>` (e.g., Solutions Engineer, AI-focused)
- `<TARGET_ROLE_2>` (e.g., Implementation Consultant)
- `<TARGET_ROLE_3>` (e.g., Technical Product Manager)

### Acceptable targets
Secondary roles you would consider:
- `<ACCEPTABLE_ROLE_1>`
- `<ACCEPTABLE_ROLE_2>`

### Avoid
Roles that consistently fail (interview mismatch, ATS rejection, etc.):
- `<AVOID_ROLE_1>`
- `<AVOID_ROLE_2>`

---

## 3. Hard Filters — All Non-Negotiable

### Geographic Affiliation Filter
See `VC_FILTER_CHEAT_SHEET.md` for the rule definition and pre-verified investor lookups.

### Ethics / Weapons Filter (example — customize)
Skip any role at companies whose primary business involves weapons systems, defense contracting,
or products with significant civilian harm potential. Customize this list for your own ethics.

### Excluded Companies
List companies you have already decided to never apply to regardless of the role:
- `<EXCLUDED_COMPANY_1>`
- `<EXCLUDED_COMPANY_2>`

### Location Hard Rules
- Remote: preferred
- Hybrid: max `<MAX_HYBRID_DAYS>` days/week, within `<MAX_COMMUTE_MILES>` miles of home
- In-office: `<IN_OFFICE_RULE>`

### Salary Floors
- Remote minimum: `<REMOTE_FLOOR>`
- Hybrid minimum: `<HYBRID_FLOOR>`
- Absolute floor: `<HARD_FLOOR>` (no exceptions)

---

## 4. Defensible Tech Stack

Populate this section with skills you can defend under technical interview questioning.
Separate into two tiers:

### Freely claimable
- Languages: `<LANGUAGE_1>`, `<LANGUAGE_2>`, ...
- Cloud/infra: `<CLOUD_STACK>`
- Databases: `<DB_STACK>`
- Tools: `<TOOL_STACK>`

### Do NOT claim on resume
List skills you have surface-level exposure to but cannot defend under technical drill:
- `<NON_DEFENSIBLE_1>`
- `<NON_DEFENSIBLE_2>`

---

## 5. Verified Metrics Library

Only use metrics you can verify from source (git history, product analytics, etc.).
Never fabricate numbers. This table is the source of truth for resume bullets.

| Metric | Context | Safe to use as |
|--------|---------|----------------|
| `<METRIC>` | `<CONTEXT>` | Full claim / Business outcome only |

---

## 6. Communication Style (for AI agent persona)

- Tone: direct, casual, no corporate speak
- Response format: short, action-oriented; use bullets for scannable output
- Push-back culture: engage substance, don't hedge; acknowledge when you're wrong
