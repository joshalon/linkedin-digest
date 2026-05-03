# LINKEDIN_DIGEST_PROJECT.md

**Status:** Active production system. Sleep-aware launchd scheduling fires twice daily.
Multiple rounds of filter tuning shipped.

**Path on disk:** `~/dev/linkedin-digest`

---

## What It Does

Multi-source job pipeline for a targeted job search:

- Ingests LinkedIn alerts (Gmail label, 24h `is:unread` filter) + scrapes ATS career pages
  (Greenhouse, Lever, Ashby, Workday) across target companies
- Runs Claude Code CLI sessions as the runtime layer — no Anthropic API HTTP costs; uses
  a Pro/Max subscription via `CLAUDE_CODE_OAUTH_TOKEN`
- Applies tiered filters covering: geographic radius, role-fit, AI-native JD signal,
  experience eligibility floor, cattle-call applicant volume, customer-facing detection,
  sales/RevOps title skip, defense/weapons exclusion, geographic affiliation investor filter,
  blocklist companies, recruiter middlemen, required certifications, single-state remote
  restrictions
- Surfaces a ranked digest to Telegram twice daily
- Produces 0–5 high-fit roles per cycle from 50–3,000+ inbound

---

## Why Deterministic Filters Before LLM Judgment

Many "AI job search" systems pass everything to an LLM and ask it to rank. This produces
high-volume / low-precision output because the model cannot apply user-specific hard filters
reliably.

LinkedIn Digest's structural improvement: **tiered deterministic filters BEFORE LLM judgment**.

- **Tier 1:** Deterministic match against company/title/location blocklists. No model needed.
- **Tier 2:** Rule-based playbook drops with explicit drop reasons logged.
- **Tier 3:** Claude Code session for scoring ambiguous cases with structured context.
- **Sonnet resolver:** Per-rule prompt templates for rule-specific investigation of ambiguous rows.
- **Opus synthesizer:** Full digest assembly, VC re-verification, final surfacing decision.

---

## Round 12 Integrity Contract

The digest delivery pipeline enforces a strict integrity contract:

1. Digest written to disk first (never streamed directly to Telegram)
2. MD5 computed AFTER write (not before, not from in-memory content)
3. Digest sent to Telegram via `--file` mode (binary-safe)
4. `run.sh` performs post-hoc external verification: recomputes md5 from disk, compares
   against the model's logged value, exits non-zero if mismatch

This prevents the failure mode where a model writes correct content to disk but sends
different content to Telegram.

---

## Failure Modes Encountered + Fixed

Each item is a real bug caught during iterative tuning — useful for demonstrating how
production AI pipelines improve under real-load feedback:

- **Cattle-call rule with no data:** LinkedIn JD pages don't expose applicant counts to
  anonymous scrape. Fixed by harvesting from email alert cards instead.
- **Dedup state corruption:** Smoke-test populated thousands of jobs into seen_jobs.json
  without ever evaluating them, causing the next production run to drop almost everything.
  Fixed by resetting state files separately from pipeline state.
- **AI-native boost over-ride:** Scoring boost overrode hard experience requirements.
  Roles surfaced at 9–10/10 despite hard-gate language in Required quals. Fixed by adding
  an eligibility gate that fires before the boost.
- **Sleep-aware scheduling:** Cron fails silently when the host machine is asleep at fire
  time. Fixed by migrating to launchd LaunchAgent, which queues missed slots and fires on
  wake.
- **Telegram payload integrity:** Model wrote a correct ranked digest to disk archive but
  sent rejection-table working notes to Telegram in a different invocation. Fixed by the
  Round 12 strict archive-first contract + md5 integrity gate.
- **Geographic affiliation demotion:** Sonnet returned "fit" verdicts with low confidence
  on geo-affiliation rows. Threshold tuning (calibrated from production data) demotes
  low-confidence fits to `ambiguous_unresolved` for Opus re-verification.

---

## When to Promote to Resume

Replace your prior AI project as the primary artifact when ALL of these are true:

- 1+ month of continuous production usage
- Quantified outcomes (surfacing precision, false-positive rate, hours/week saved)
- 2–3 documented failure modes the system surfaced and you corrected
- Public GitHub repo with README walking through architecture
- At least one callback or interview attributable to a system-surfaced role
