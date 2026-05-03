# Rule Classification — Round 1-14 → pipeline.py contract

**Date:** 2026-05-01
**Purpose:** Determine which Round 1-14 rules implement deterministically (Python, 0 tokens), which need model judgment (Sonnet/Opus), and which are hybrid. This document is the contract for what `pipeline.py` will execute deterministically vs. what it will flag as ambiguous for a Sonnet escalation pass.

**Source files audited:**
- `filters.yaml and RULE_CLASSIFICATION.md` (84KB, full pipeline spec)
- `filters.yaml` (28KB, tier-organized rule data)
- `CLAUDE.md` (project context)
- `playbook/JD_EVALUATION_HEURISTICS.md`, `playbook/JOB_POSTING_PATTERN_LIBRARY.md`, `playbook/VC_FILTER_CHEAT_SHEET.md`, `playbook/AI_ROLE_TARGET_COMPANIES.md`, `playbook/COMPANY_WATCH_LIST_EXAMPLE.md`, `playbook/FORBIDDEN_CLAIMS.md`, `playbook/USER_PROFILE.md`
- Sample run logs: `logs/run-20260430-1310.jsonl`, `logs/run-20260430-1654.jsonl`, `logs/run-20260428-1546.jsonl`, `logs/run-20260429-1537.jsonl`

**Conventions:**
- DETERMINISTIC = pipeline.py decides outright with zero model tokens.
- HYBRID = pipeline.py decides the unambiguous path; flags borderline cases for Sonnet escalation. Each HYBRID rule below states its escalation trigger explicitly.
- JUDGMENT = Sonnet (or Opus, if synthesis) is required because the rule references playbook reasoning, multi-signal weighing, or prose generation.

---

## Summary

| Tier | DETERMINISTIC | HYBRID | JUDGMENT | Total |
|---|---|---|---|---|
| Tier 1 (hard exclusions) | 5 | 0 | 0 | 5 |
| Tier 2 (soft filters) | 17 | 5 | 3 | 25 |
| Tier 3 (scoring + cap stack) | 8 | 3 | 2 | 13 |
| Cross-cutting | 2 (R12 integrity, R15 timing) | 0 | 0 | 2 |
| **Total** | **32** | **8** | **5** | **45** |

(Tier-2 deltas vs. prior version: +1 DETERMINISTIC `salary_floors` rule (new entry); jd_skip_phrases reclassified DETERMINISTIC → HYBRID and renamed to `jd_skip_phrases / team_lead_gate` to reflect the runtime drop-reason name plus model-paraphrase escalation. Net Tier 2: DET 17→17 (one in, one out), HYB 4→5, JUDG 3→3, total 24→25. `target_role_keywords` is documented under the existing Role-category-mismatch JUDGMENT entry, not counted as a new rule. `acceptable_locations` is annotated as vestigial under Tier 1 — not counted.)

**Implication for migration:** ~75% of all rule firings (counting frequency, not rule count — Tier 1/2 deterministic rules dominate every run) execute with zero model tokens. The remaining ~25% are HYBRID rules whose escalation triggers fire only on borderline cases, plus the JUDGMENT rules (role-category-mismatch, geographic affiliation re-verification, scoring prose, digest synthesis) which are the irreducible model-call surface.

**Per-run estimated escalation rate** (from sample fixtures):
- `run-20260430-1310.jsonl`: 602 inbound → ~17 HYBRID escalations expected (≈2.8% of inbound)
- `run-20260430-1654.jsonl`: 20 inbound → ~2 HYBRID escalations expected (≈10%)
- JUDGMENT calls (Tier 2 role-mismatch + Tier 3 scoring prose) scale with Tier-2 survivor count, typically 10-30 jobs/run.

---

## Tier 1 — Hard exclusions (drop before scoring)

Tier 1 is the cheapest tier — every rule is a direct list-membership or substring check on parser-extracted fields (title, company, location, job_id). All are DETERMINISTIC.

### excluded_companies
- **Round:** R1 + R9 (FAANG blacklist) + R9 real (staffing-arms additions)
- **Tier:** 1
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:2-66` (`hard_filters.excluded_companies`); `filters.yaml and RULE_CLASSIFICATION.md` step 4 bullet 1
- **Implementation in pipeline.py:**
  ```python
  for needle in cfg.hard_filters.excluded_companies:
      if needle.lower() in row.company.lower():
          drop(row, reason="excluded_companies", matched=needle); break
  ```
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (Tier-1 dropped 119, includes FAANG-list hits); `logs/run-20260428-1546.jsonl` (13 Tier-1 drops on a smaller batch).

### recruiter_middlemen
- **Round:** R1 + R9 (RemoteHunter variants)
- **Tier:** 1
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:100-126` (`hard_filters.recruiter_middlemen`); `filters.yaml and RULE_CLASSIFICATION.md` step 4 bullet 2
- **Implementation in pipeline.py:**
  ```python
  for needle in cfg.hard_filters.recruiter_middlemen:
      if needle.lower() in row.company.lower():
          drop(row, reason="recruiter_middlemen", matched=needle); break
  ```
- **Test fixtures:** `logs/run-20260430-1310.jsonl`; `logs/run-20260428-1546.jsonl` (Round 9-real RemoteHunter variant should appear).

### title_skip_keywords (Tier 1)
- **Round:** R1
- **Tier:** 1
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:128-136` (`hard_filters.title_skip_keywords`); `filters.yaml and RULE_CLASSIFICATION.md` step 4 bullet 3
- **Implementation in pipeline.py:** case-insensitive substring on row.title for each keyword. Note: this is the older Tier-1 list. Most title-skip rules now live in Tier 2 (senior_title_skip_terms, sales_revops_title_skip_terms, infra_specialist_title_skip_terms) with bare-token semantics. Tier-1's list uses simple substring; preserve as-is for back-compat.
- **Test fixtures:** any run-log with `dropped_tier_1 > 0` exercises this in concert with the other Tier-1 rules.

### acceptable_locations (vestigial — documented for completeness)
- **Round:** R1 (initial spec)
- **Tier:** N/A (not enforced anywhere downstream)
- **Classification:** VESTIGIAL — no rule currently consumes this list.
- **Source location:** `filters.example.yaml` (`hard_filters.acceptable_locations`: configured per user's commute region).
- **Verification:** grep across `filters.yaml and RULE_CLASSIFICATION.md`, `filters.yaml` body (excluding the definition itself), `playbook/*.md`, and recent run logs returned ZERO references to `acceptable_locations`. The actual location enforcement pipeline runs through (a) `hard_filters.location_blocks` (Tier 1 drop), (b) `commute_rule.over_radius_locations` / `within_radius_locations` (Tier 2 commute_rule), and (c) `specified_offices_in_location_blocks` (Tier 2 R9 rule). None of those consult `acceptable_locations`.
- **Recommendation:** Phase 2 should either (a) wire `acceptable_locations` into a deterministic positive-match pre-screen ("if location matches an acceptable_location, skip the over-radius drop path") OR (b) delete the block from `filters.yaml` to remove dead config. Flagged as a new open question for the user (Open Question #6).
- **Test fixtures:** N/A — no firing path exists.

### location_blocks (Tier 1, with Remote escape)
- **Round:** R1
- **Tier:** 1
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:143-157` (`hard_filters.location_blocks`); `filters.yaml and RULE_CLASSIFICATION.md` step 4 bullet 4
- **Implementation in pipeline.py:**
  ```python
  loc_lower = row.location.lower()
  if "remote" not in loc_lower:
      for blocked in cfg.hard_filters.location_blocks:
          if blocked.lower() in loc_lower:
              drop(row, reason="location_blocks", matched=blocked); break
  ```
  The Remote escape is handled in-line (any "Remote" in location bypasses the rule, deferring to Tier-2 commute logic and Round-9 specified-offices rule).
- **Test fixtures:** `logs/run-20260430-1310.jsonl`.

### already_seen (dedup)
- **Round:** R1 (R12 reaffirmed integrity contract)
- **Tier:** 1
- **Classification:** DETERMINISTIC
- **Source location:** `state/seen_jobs.json` lookup; `filters.yaml and RULE_CLASSIFICATION.md` step 4 bullet 5
- **Implementation in pipeline.py:** load `state/seen_jobs.json` once; check `row.job_id in seen_set`. In DRY_RUN mode, skip this check (per `filters.yaml and RULE_CLASSIFICATION.md` lines 4-7).
- **Test fixtures:** every run log carries `already_seen` rows in Tier-1 drops; Round 9 ATS dedup reset (per memory) was a state file change, not a rule change.

---

## Tier 2 — Soft filters

Tier 2 mixes DETERMINISTIC literal-match rules (the bulk), HYBRID rules where the deterministic core is sound but borderline cases need judgment, and JUDGMENT rules (Geographic affiliation exclusion, role-category mismatch, forbidden-claims) that route through the playbook prose.

### commute_rule (Round 6)
- **Round:** R6
- **Tier:** 2
- **Classification:** HYBRID
- **Source location:** `filters.yaml:213-279` (`tier_2_auto_drop.commute_rule`); `filters.yaml and RULE_CLASSIFICATION.md` lines 74-106
- **Implementation in pipeline.py:**
  ```python
  # Step 1: workplace_type from card location + (if needed) JD body — substring match
  #   on fully_remote_signals / hybrid_signals / onsite_signals.
  # Step 2: location_radius from over_radius_locations / within_radius_locations.
  # Step 3: combinatorial decision table (workplace_type x location_radius x days_per_week).
  ```
  Pure literal-match; the 4 outcomes (no_drop / drop_2day_under_80k / drop_3plus_day / no_fire_when_remote) are all decidable from substrings + the salary-disclosed numeric.
- **Escalation trigger:** Escalate to Sonnet if (a) `workplace_type == "unclear"` AND `location_radius == "over"` (the JD has hybrid/onsite phrasing the deterministic regex did not pick up but the location is over-radius), OR (b) `workplace_type == "hybrid"` but `days_per_week` could not be extracted (e.g., "hybrid model" without a number — the spec says default to 3, but a Sonnet pass on the raw JD bullet can extract the actual number more reliably). Default behavior preserved on escalation timeout: pipeline.py defaults to `days_per_week = 3` per `filters.yaml and RULE_CLASSIFICATION.md:79`.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`commute_3plus_day_over_radius=18`).

### Salary floors (numeric compare)
- **Round:** R1 (concept); referenced explicitly from R9 real (target_min for startup intensity Signal 3) and R14 (BSA Gate 3 in `playbook/JD_EVALUATION_HEURISTICS.md`).
- **Tier:** 2 (deterministic numeric compare; observed firing in run logs at the post-WebFetch boundary because the salary range is parsed from the JD body when not present in the email card)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:174-179` (`salary_floors`); referenced in `filters.yaml and RULE_CLASSIFICATION.md:165` (startup_intensity Signal 3 uses `salary_floors.target_min`); enforced by `playbook/JD_EVALUATION_HEURISTICS.md:243-247` (BSA Gate 3) and `playbook/JD_EVALUATION_HEURISTICS.md:177` ("Actual salary vs the user's floor")
- **Implementation in pipeline.py:**
  ```python
  # After salary_range is parsed from email card OR JD body. Both bounds in USD/yr.
  if not salary_disclosed:
      pass  # rule cannot fire; cedes to salary_undisclosed_risk_caps at Tier 3
  else:
      midpoint = (salary_range.low + salary_range.high) / 2
      # Hard floor (universal): role rejected if even the high end is at/below hard_floor
      if salary_range.high <= cfg.salary_floors.hard_floor:  # 65000
          drop(row, reason="salary", note=f"${salary_range.low/1000:.0f}-${salary_range.high/1000:.0f}K below ${cfg.salary_floors.hard_floor/1000:.0f}K hard floor")
          return
      # Modality-specific floor: pick floor based on workplace_type from commute_rule step 1
      if workplace_type == "fully_remote":
          floor = cfg.salary_floors.remote_min   # 80000
      elif workplace_type in ("hybrid", "onsite"):
          floor = cfg.salary_floors.hybrid_min   # 100000
      else:  # workplace_type == "unclear"
          floor = cfg.salary_floors.remote_min   # conservative — apply lower floor when modality is unknown
      if midpoint < floor:
          drop(row, reason="salary",
               note=f"${salary_range.low/1000:.0f}-${salary_range.high/1000:.0f}K {'base' if salary_range.is_base else 'OTE'} below ${floor/1000:.0f}K floor (modality={workplace_type})")
          return
      # target_min ($90K) and target_max ($130K) are NOT drop floors — they are the
      # band consumed by startup_intensity Signal 3 (midpoint < target_min AND
      # equity-prominent → equity-heavy signal fires). Logged for audit but not
      # used as a drop here.
  ```
  Pure numeric compare against three floors. No model judgment required when the salary range is present.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` `tier_3_drop_details` GoGuardian Solutions Engineer entry (`reason: "salary"`, note: "$60,000-$70,000 base below $80K floor") — note this fired post-WebFetch in that run because the email card lacked a numeric range and the floor was applied after JD-body parse. Still DETERMINISTIC; the WebFetch is a sourcing step, not a judgment step.

### Geographic affiliation exclusion
- **Round:** R1 (Tier 2)
- **Tier:** 2
- **Classification:** JUDGMENT
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` line 108 (`Geographic affiliation exclusion: Use playbook/VC_FILTER_CHEAT_SHEET.md + playbook/USER_PROFILE.md. WebFetch company investors page if unfamiliar.`); `playbook/VC_FILTER_CHEAT_SHEET.md`
- **Implementation in pipeline.py:** N/A — full delegation to Sonnet. Pipeline.py packages the company name + cheat-sheet excerpt + (optional) WebFetch result and asks Sonnet for a binary decision with a one-line rationale. The cheat sheet is large enough that a deterministic substring match against a "known excluded-region VC" list would have too many false negatives.
- **Escalation trigger:** Always escalate. There is no deterministic short-circuit. Optimization opportunity: maintain a `verified_company_outcomes.json` cache so repeat companies are not re-judged; pipeline.py reads cache first.
- **Test fixtures:** Aggregated under `tier_2_drop_reason.playbook_other` in run logs (e.g., `logs/run-20260430-1310.jsonl` has `playbook_other=202`, of which geo-affiliation drops are a portion).

### Role category mismatch
- **Round:** R1 (Tier 2)
- **Tier:** 2
- **Classification:** JUDGMENT
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` line 109; `filters.yaml:181-203` (`target_role_keywords` — primary/acceptable/avoid lists); `playbook/AI_ROLE_TARGET_COMPANIES.md`; `playbook/JD_EVALUATION_HEURISTICS.md` §3 (Title Signal) and §11 (BSA/Analyst pre-screen)
- **Implementation in pipeline.py:** Hybrid input-shaping, JUDGMENT decision. Pipeline.py packages the title + JD excerpt + relevant playbook section + the three `target_role_keywords` lists and requests a category-fit decision (`drop`, `keep`, or `surface_low`). The three lists flow in as follows:
  - `target_role_keywords.primary` (AI Product Manager, Technical Product Manager, AI Implementation Consultant, Solutions Engineer, Senior Operations Analyst, Business Systems Analyst, AI Solutions Consultant) — bare-token title match → strong keep signal passed to Sonnet as `title_match_class="primary"`. No deterministic short-circuit (a primary title with disqualifying JD body still gets the JUDGMENT call).
  - `target_role_keywords.acceptable` (Product Manager, Operations Analyst, Data Quality Analyst, Records Analyst, Integration Engineer, Business Analyst) — bare-token match → `title_match_class="acceptable"`, surfaced for normal scoring.
  - `target_role_keywords.avoid` (AI Engineer, GenAI Engineer, ML Engineer, Senior Software Engineer, Sales Engineer, Revenue Operations) — bare-token match → `title_match_class="avoid"`. Pipeline.py does NOT auto-drop on `avoid` match (the senior_title_skip / sales_revops_title_skip lists handle the deterministic title-drop layer); the `avoid` flag is surfaced to Sonnet as a strong skip prior to bias the role-category-mismatch decision toward `drop`.
  - No match in any of the three lists → `title_match_class="other"`, normal JUDGMENT call.
  Sonnet returns the category-fit decision; pipeline.py logs the title_match_class and the verdict together so audit can reconstruct the chain.
- **Escalation trigger:** Always escalate, EXCEPT when one of the deterministic title rules (senior_title_skip / sales_revops_title_skip / infra_specialist_title_skip) already fired — those drop at the title level before this rule runs.
- **Test fixtures:** Aggregated under `tier_2_drop_reason.playbook_other`. Hard to attribute precisely from run logs; spot-checks via `output/digest-*.md` show the "Notes" sections occasionally cite role-mismatch.

### Regional legacy-industry refinement
- **Round:** R10 (replaces R3 blanket rule)
- **Tier:** 2
- **Classification:** HYBRID
- **Source location:** `filters.example.yaml` (`regional_industry_avoidance`)
- **Implementation in pipeline.py:**
  ```python
  if any(emp.lower() in row.company.lower() for emp in cfg.regional_industry_avoidance.employers):
      title_lower = row.title.lower()
      # evaluate_normally FIRST so "Business Systems Analyst" beats "Business Analyst"
      if any(bare_token_match(t, row.title) for t in cfg.regional_industry_avoidance.evaluate_normally_titles):
          mark(row, regional_industry_decision="evaluate_normally")
      elif any(bare_token_match(t, row.title) for t in cfg.regional_industry_avoidance.skip_titles):
          drop(row, reason="regional_industry_legacy_analyst")
      else:
          mark(row, regional_industry_decision="ambiguous_evaluate")  # lean keep
  ```
- **Escalation trigger:** When `regional_industry_decision == "ambiguous_evaluate"` AND the title contains analyst-adjacent tokens NOT on either list (e.g., "Senior Reporting Analyst" — neither in evaluate_normally nor skip_titles). pipeline.py escalates ambiguous regional-industry-employer titles to Sonnet for a binary classify-this-title-as-analyst-trap-vs-real-software call. Default-keep on Sonnet timeout per spec ("better to surface with low score than silently drop").
- **Test fixtures:** (example fixture not included in public repo — see `filters.example.yaml` `regional_industry_avoidance` section for employer list).

### specified_offices_in_location_blocks
- **Round:** R9 + R9 real (wider triggers)
- **Tier:** 2
- **Classification:** HYBRID
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` lines 135-159
- **Implementation in pipeline.py:**
  ```python
  # Three conjunctive conditions:
  # (1) Hybrid/onsite signal OR proximity-trigger phrase in JD body.
  # (2) Closed list of city/metro names within ~50 words after the trigger.
  # (3) At least one named city in hard_filters.location_blocks.
  ```
  Conditions (1) and (3) are deterministic (substring + list-intersection). Condition (2) — extracting the closed list — is the borderline part: city extraction inside a 50-word window with comma/slash/bullet separators is regex-implementable but brittle.
- **Escalation trigger:** When condition (1) fires AND a trigger-phrase match is present BUT pipeline.py's regex extracts <2 city names from the 50-word window (the heuristic city-list extraction failed or the JD uses unconventional separators). Escalate to Sonnet to confirm whether a closed city list actually exists and what cities are named. Default behavior on escalation timeout: do not drop (conservative — safer to surface and let the user review).
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`specified_offices_in_location_blocks=31`).

### Forbidden claims
- **Round:** R1 (Tier 2)
- **Tier:** 2
- **Classification:** JUDGMENT
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` line 160; `playbook/FORBIDDEN_CLAIMS.md`
- **Implementation in pipeline.py:** N/A — full Sonnet delegation. The phrases "deep transformer internals", "RAG from scratch", "model fine-tuning experience" are the canonical examples, but the playbook lists more, and detection is contextual (e.g., "experience with RAG pipelines" is OK; "build RAG pipelines from scratch" is forbidden). Some of this overlaps with the deterministic `ai_native_signals.anti_signal_phrases` (Round 10), which catches the explicit anti-signals; this rule is the catch-all for narrative phrasings that the substring list misses.
- **Escalation trigger:** Always escalate IF the deterministic anti-signal list (Round 10 `anti_signal_phrases`) did NOT fire. If anti-signals already fired and produced a penalty, the forbidden-claims rule is informational and need not re-escalate.
- **Test fixtures:** Aggregated under `tier_2_drop_reason.playbook_other` in run logs.

### Startup intensity skip (2-of-3)
- **Round:** R9 real
- **Tier:** 2
- **Classification:** HYBRID
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` lines 161-178
- **Implementation in pipeline.py:**
  ```python
  signals = []
  if any(s.lower() in jd_body.lower() for s in funding_stage_phrases): signals.append("funding_stage")
  if any(s.lower() in jd_body.lower() for s in technical_interview_phrases): signals.append("technical_interview")
  if equity_heavy_detected(jd_body, salary_midpoint): signals.append("equity_heavy")
  if len(signals) >= 2:
      drop(row, reason="startup_intensity_skip", signals=signals)
  ```
  Signals 1 and 2 are pure substring checks. Signal 3 (equity-heavy) is mostly substring + a numeric branch ("salary midpoint < $90K AND JD mentions equity prominently") — "prominently" is the borderline word.
- **Escalation trigger:** When exactly 1 of 3 signals fires AND signal 1 (funding stage) is the one that fired alone (per spec, lines 174-177: "Series B alone, no interview/comp signals → 1/3 → does NOT fire"). pipeline.py keeps as-is. The escalation case is when signals 1+3 fire but signal 3 detection is weak (e.g., "competitive equity" appears once at the bottom of the JD without midpoint data) — escalate to Sonnet to confirm whether the equity language is genuinely "prominent" or boilerplate. Default on timeout: keep (do not drop on weak 2/3).
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`startup_intensity_skip=0` — rule is calibrated tight).

### Senior-title skip (Round 5)
- **Round:** R5
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:325-333` (`tier_2_auto_drop.senior_title_skip_terms`); `filters.yaml and RULE_CLASSIFICATION.md` lines 179-199
- **Implementation in pipeline.py:**
  ```python
  for term in cfg.tier_2_auto_drop.senior_title_skip_terms:
      if bare_token_match(term, row.title):  # case-insensitive, word-boundary
          drop(row, reason="senior_title_skip", matched_term=term); break
  ```
  `bare_token_match` is implementable in ~10 lines: regex with `(?:^|[\s,.\-():/;])` and `(?:$|[\s,.\-():/;])` boundaries.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`senior_title_skip=34`); `logs/run-20260430-1654.jsonl` (`senior_title_skip=2`).

### Sales / RevOps / GTM title skip
- **Round:** R9 real
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:400-413` (`tier_2_auto_drop.sales_revops_title_skip_terms`); `filters.yaml and RULE_CLASSIFICATION.md` lines 200-217
- **Implementation in pipeline.py:** identical bare-token logic to senior_title_skip. Drop reason `sales_revops_title_skip`.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`sales_revops_title_skip=22`); `logs/run-20260430-1654.jsonl` (3).

### Infra-specialist title skip
- **Round:** R11
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:386-394` (`tier_2_auto_drop.infra_specialist_title_skip_terms`); `filters.yaml and RULE_CLASSIFICATION.md` lines 218-236
- **Implementation in pipeline.py:** identical bare-token logic. Drop reason `infra_specialist_title_skip`.
- **Test fixtures:** `logs/run-20260430-1654.jsonl` (`infra_specialist_title_skip=0`, `infra_specialist_title_skip_details=[]`). The field is NOT present in `logs/run-20260430-1310.jsonl` — that run predates the run-log schema field break-out for this rule, so absence-of-field there is not a test-fixture signal. Phase 2 should add a synthetic-input fixture for a positive-firing case (e.g., "Senior Site Reliability Engineer", "Database Reliability Engineer") since neither of the sampled runs exercises the rule.

### Defense / national-security business unit
- **Round:** R11
- **Tier:** 2
- **Classification:** HYBRID
- **Source location:** `filters.yaml:79-98` (`hard_filters.defense_business_unit_signals`); `filters.yaml and RULE_CLASSIFICATION.md` lines 237-261
- **Implementation in pipeline.py:**
  ```python
  unique = set()
  for sig in cfg.hard_filters.defense_business_unit_signals:
      if sig.lower() in jd_body.lower():
          unique.add(sig)
  if len(unique) >= 2:
      drop(row, reason="defense_adjacent_business_unit", signals=list(unique), count=len(unique))
  ```
- **Escalation trigger:** When `len(unique) == 1` AND that single match is one of the high-weight signals (`"Department of War"`, `"DoD"`, `"TS/SCI clearance"`, `"warfighter"`, `"combat operations"`). The spec lines 257-261 say "TS/SCI clearance required alone = 1 match → no drop (below threshold)" so the deterministic default is keep — but a single high-weight signal in a passing-mention vs. core-mission context is exactly the borderline call. Escalate to Sonnet to confirm whether the JD frames defense as the company's primary business or as one customer segment among many. Default on timeout: keep (do not drop on a single match).
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`defense_adjacent_business_unit=0`); `logs/run-20260430-1654.jsonl` (0).

### Sales / quota-adjacent role (body-content)
- **Round:** R13
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:494-513` (`tier_2_auto_drop.sales_quota_role`); `filters.yaml and RULE_CLASSIFICATION.md` lines 262-296
- **Implementation in pipeline.py:**
  ```python
  if any(t.lower() in row.title.lower() for t in cfg.sales_quota_role.trigger_title_fragments):
      unique = {s for s in cfg.sales_quota_role.sales_quota_signals if s.lower() in jd_body.lower()}
      if len(unique) >= cfg.sales_quota_role.threshold:  # 2
          drop(row, reason="sales_quota_role", matched_signals=sorted(unique), count=len(unique))
  ```
  Both triggers (title fragment + 2+ unique body signals) are pure substring checks. The threshold is a hard numeric.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (rule postdates that file's structure but `sales_quota_role` field present in `logs/run-20260430-1654.jsonl` count=0).

### Required certifications not held
- **Round:** R14
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:423-451` (`tier_2_auto_drop.required_cert_signals`); `filters.yaml and RULE_CLASSIFICATION.md` lines 297-312
- **Implementation in pipeline.py:**
  ```python
  required_bullets = parse_required_section(jd_body)  # structural Required-vs-Preferred parse
  for cert in cfg.tier_2_auto_drop.required_cert_signals:
      for bullet in required_bullets:
          if cert.lower() in bullet.lower():
              drop(row, reason="required_cert_not_held", matched_cert=cert, bullet=bullet); return
  ```
  The Required-vs-Preferred parser is shared infrastructure (also used by five_plus_years, six_plus_years, ai_native penalty, pm_architect drop). It is a rule-based structural parser keying on section headers — DETERMINISTIC, not Sonnet-judged. See `filters.yaml and RULE_CLASSIFICATION.md` lines 380-386 for the header list.
- **Test fixtures:** Apr 30 13:10 Archera case is the canonical `filters.yaml and RULE_CLASSIFICATION.md:312` reference; postdates run logs sampled here (the run logs sampled don't carry the `required_cert_not_held` field broken out).

### Single-state remote mismatch
- **Round:** R14
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:460-481` (`tier_2_auto_drop.single_state_remote`); `filters.yaml and RULE_CLASSIFICATION.md` lines 313-331
- **Implementation in pipeline.py:**
  ```python
  for pat in cfg.single_state_remote.detection_patterns:
      m = re.search(pat, jd_body, re.IGNORECASE)
      if m:
          state = m.group(1)
          if state.lower() not in {s.lower() for s in cfg.single_state_remote.allowed_states}:
              drop(row, reason="remote_single_state_mismatch", state=state, phrase=m.group(0))
          break
  ```
  Five regex patterns, each anchored on `Remote, X only` / `Must reside in X` / etc. State token is the first capture group, compared against allowed_states (configured per user's home state).
- **Test fixtures:** Apr 30 13:10 Point & Pay case is the canonical reference (`filters.yaml and RULE_CLASSIFICATION.md:330-331`); postdates broken-out run-log fields.

### PM-Architect credentials drop
- **Round:** R14
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:702-716` (`tier_3_scoring.salary_undisclosed_risk_caps.pm_architect_signals`); `filters.yaml and RULE_CLASSIFICATION.md` lines 332-353
- **Implementation in pipeline.py:**
  ```python
  if "product manager" in row.title.lower() and not salary_disclosed:
      required_bullets = parse_required_section(jd_body)
      for phrase in cfg.pm_architect_signals.required_quals_phrases:
          for bullet in required_bullets:
              if phrase.lower() in bullet.lower():
                  drop(row, reason="pm_role_architect_credentials", matched_phrase=phrase, bullet=bullet); return
  ```
  Three conjunctive conditions, all deterministic: title-substring + salary-undisclosed (numeric absence in JD/email) + Required-quals substring.
- **Test fixtures:** Apr 30 13:10 Intelligible AI case is the canonical reference (`filters.yaml and RULE_CLASSIFICATION.md:351-353`).

### VC re-verification gate (ATS-only)
- **Round:** R9 real
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` lines 354-367
- **Implementation in pipeline.py:**
  ```python
  if row.source.startswith("ats_") and row.get("vc_recheck_required") is True:
      drop(row, reason="vc_recheck_required",
           watch_list_company=row.watch_list_company,
           vc_verification_status=row.vc_verification_status,
           vc_last_verified=row.vc_last_verified)
  ```
  Status is set by `scripts/ats_watcher.py` upstream; pipeline.py only reads the boolean.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`vc_recheck_required=31`); `logs/run-20260428-1546.jsonl` (4); `logs/run-20260430-1654.jsonl` (3).

### TypeScript required (with OR-alternative escape)
- **Round:** R3 (TypeScript term list); R5 (OR-escape)
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:284-296` (`typescript_required_terms`, `shua_defensible_languages`); `filters.yaml and RULE_CLASSIFICATION.md` lines 388-413
- **Implementation in pipeline.py:**
  ```python
  required_bullets = parse_required_section(jd_body)
  for bullet in required_bullets:
      if not bare_token_match_any(cfg.typescript_required_terms, bullet):
          continue
      # OR-alternative escape: same bullet contains an OR-connector to a defensible language
      if has_or_alternative(bullet, cfg.shua_defensible_languages):
          mark(row, typescript_or_escape_fired=True,
               typescript_or_escape_alternative=...,
               typescript_or_escape_bullet=bullet)
          break  # survive
      drop(row, reason="typescript_required", bullet=bullet); return
  ```
  `has_or_alternative` checks for `/`, `or`, `and/or` (case-insensitive) connecting TypeScript to one of the defensible languages within the same bullet. The spec is explicit about which connectors qualify (`/`, `or`, `and/or`) and which do NOT (bare `and`, comma-separated stack lists). DETERMINISTIC because the spec spells out 5 worked examples (`filters.yaml and RULE_CLASSIFICATION.md:400-413`) including the M3 USA edge case.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`typescript_required=15`, `typescript_or_escape_fired_count=0`).

### Coding-assessment trap
- **Round:** R3
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:298-309` (`coding_assessment_phrases`); `filters.yaml and RULE_CLASSIFICATION.md` lines 414-418
- **Implementation in pipeline.py:**
  ```python
  for phrase in cfg.coding_assessment_phrases:
      if phrase.lower() in jd_body.lower():  # full body, not section-scoped
          drop(row, reason="coding_assessment", matched=phrase); return
  ```
  Spec is explicit: NO override (`filters.yaml and RULE_CLASSIFICATION.md:417-418`).
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`coding_assessment=4`).

### five_plus_years (with softening override)
- **Round:** R3 (term list); R3 (softening modifiers)
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:335-344` (`five_plus_years_phrases`), `554-562` (`years_softening_modifiers`); `filters.yaml and RULE_CLASSIFICATION.md` lines 419-453
- **Implementation in pipeline.py:**
  ```python
  required_bullets = parse_required_section(jd_body)
  for bullet in required_bullets:
      for phrase in cfg.five_plus_years_phrases:
          idx = bullet.lower().find(phrase.lower())
          if idx == -1: continue
          # 5-word preceding window for softening
          preceding = bullet[:idx].split()[-5:]
          softening = next((m for m in cfg.years_softening_modifiers
                            if any(m.lower() == w.lower().rstrip(',.;:') for w in preceding)), None)
          if softening:
              mark(row, five_plus_years_softened=True,
                   five_plus_years_softening_word=softening,
                   five_plus_years_bullet=bullet)
              # Apply 4/10 cap downstream — do not drop here
          else:
              drop(row, reason="five_plus_years", phrase=phrase, bullet=bullet); return
  ```
  The 5-word window is precise; the softening list is closed. All decidable without judgment.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`five_plus_years=52`, `five_plus_years_softened_count=0`); `logs/run-20260430-1654.jsonl` (3).

### six_plus_years (no softening)
- **Round:** R9 real
- **Tier:** 2
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:350-376` (`six_plus_years_phrases`); `filters.yaml and RULE_CLASSIFICATION.md` lines 454-474
- **Implementation in pipeline.py:**
  ```python
  required_bullets = parse_required_section(jd_body)
  for bullet in required_bullets:
      for phrase in cfg.six_plus_years_phrases:
          if phrase.lower() in bullet.lower():
              drop(row, reason="six_plus_years", phrase=phrase, bullet=bullet); return
  ```
  Spec is explicit: NO softening override (`filters.yaml and RULE_CLASSIFICATION.md:457-460`). Pre-softened phrasings ("around 8 years", "typically 7 years") are listed in the rule directly so they trip without softening logic.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`six_plus_years=28`); `logs/run-20260428-1546.jsonl` (1).

### jd_skip_phrases / team_lead_gate (manager/lead language in JD body)
- **Round:** R1 (`jd_skip_phrases` literal list); team_lead_gate is the observed runtime drop-reason name the model emits when paraphrase-detecting people-management language not in the literal list.
- **Tier:** 2
- **Classification:** HYBRID
- **Source location:** `filters.yaml:138-141` (`hard_filters.jd_skip_phrases`). Note: `team_lead_gate` is NOT a separately defined rule in `filters.yaml` or `filters.yaml and RULE_CLASSIFICATION.md` — it is the runtime alias the model uses for jd_skip_phrases when the trigger is a paraphrase rather than a literal list match (verified by grep across `filters.yaml and RULE_CLASSIFICATION.md`, `filters.yaml`, and `playbook/`).
- **Implementation in pipeline.py:**
  ```python
  # Deterministic core: substring check on JD body for the three literal phrases
  for phrase in cfg.hard_filters.jd_skip_phrases:
      if phrase.lower() in jd_body.lower():
          drop(row, reason="team_lead_gate", matched=phrase, source="literal_jd_skip_phrase"); return
  ```
  The literal list (`"managing, mentoring, and growing a team"`, `"lead and mentor engineers"`, `"manage a team of"`) is substring-decidable. Drop reason on the literal path is `team_lead_gate` with `source="literal_jd_skip_phrase"` (replaces the prior `jd_skip_phrase` reason; keeps the existing reason name visible in run logs and aligns the doc with run-log reality).
- **Escalation trigger:** Escalate to Sonnet when the JD title is a PM / Lead / Engineering Manager-adjacent role AND the JD body contains people-management vocabulary (substring match on a small lexicon: `"team management"`, `"manage the team"`, `"directly manage"`, `"manager of"`, `"managing the design team"`, `"managing engineers"`, `"design team management"`) BUT none of the three literal `jd_skip_phrases` fire. This is exactly the SCHED PM case in `logs/run-20260430-1310.jsonl` — "Direct design team management responsibility" is not in the literal list, but the people-management content is plain. Sonnet returns a binary `team_lead_drop` decision with a one-line rationale. Default on timeout: keep (do not drop on paraphrase ambiguity — conservative, surface for the user's review). On Sonnet-affirm path the drop reason is `team_lead_gate` with `source="model_paraphrase"`.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` `tier_3_drop_details`: SCHED Product Manager (`reason: "team_lead_gate"`, note: "Direct design team management responsibility; no salary; 200+ applicants") AND Ocho Technical Product Manager (`note: "7+ years required; also team_lead_gate"`). Aggregated under `playbook_other` in `tier_2_drop_reason` for Round-1-13 runs; should get its own counter `team_lead_gate` post-Phase-2 (see Open Question #5).

### Staleness signals (Tier 3 gate, but listed in `filters.yaml` Tier-1-style block)
- **Round:** R1 (hard rule); reaffirmed R12
- **Tier:** 3 (logically — applied at step 6.b after WebFetch)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:205-211` (`staleness_signals`); `filters.yaml and RULE_CLASSIFICATION.md` line 490; `CLAUDE.md` "Active-job rule"
- **Implementation in pipeline.py:**
  ```python
  if http_status in (404, 410): drop(row, reason="stale_404")
  for sig in cfg.staleness_signals:
      if sig.lower() in jd_body.lower():
          drop(row, reason=f"stale", matched=sig); return
  ```
  Listed here for completeness; technically a Tier-3 rule but trivially deterministic.
- **Test fixtures:** every run log carries `stale` count.

---

## Tier 3 — Scoring + boost/cap stack

Tier 3 is where JUDGMENT becomes unavoidable: the raw_score itself (1-10 fit assessment) is a model-generated rating that reads the JD against `JD_EVALUATION_HEURISTICS.md`. The boost/cap/floor stack on top is mostly DETERMINISTIC.

### Cattle-call AUTO-DROP (JD-page harvest)
- **Round:** R6 (concept); R9 real (JD-page harvest); R11 (Pattern E + comma-numeric); R13 (Pattern A2 multi-line layout)
- **Tier:** 3 (step 6.c2 — auto-drop band)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:533-540` (`cattle_call_thresholds`); `filters.yaml and RULE_CLASSIFICATION.md` lines 492-588
- **Implementation in pipeline.py:**
  ```python
  # Patterns A, A2, B, C, D, E — Python regex, case-insensitive
  total, past_day, harvested_from = harvest_cattle_call_signals(jd_body, email_card_hints)
  if total and total >= cfg.cattle_call_thresholds.drop_total:  # 1500
      drop(row, reason="cattle_call_drop", total=total, past_day=past_day, harvested_from=harvested_from)
  if past_day and past_day >= cfg.cattle_call_thresholds.drop_past_day:  # 400
      drop(row, reason="cattle_call_drop", ...)
  ```
  All 5 regex patterns are spelled out in the spec. The override semantics (jd_page > email > email_card_only > neither) are deterministic. The Round 13 mandate that JD-page harvest is mandatory when email-card hint ≥ 300 OR is missing/capped is also deterministic.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`cattle_call_drop=8`).

### Cattle-call HARD CEILING cap (cap=3)
- **Round:** R5 (3-band recalibration); R9 real (harvest source)
- **Tier:** 3 (step 6.d2 cap)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:533-540`; `filters.yaml and RULE_CLASSIFICATION.md` lines 645-653
- **Implementation in pipeline.py:** `if total >= 800 or past_day >= 200: cap = 3 (no salary override)`.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`cattle_call_hard=0` in that run).

### Cattle-call SOFT cap (cap=5 with salary override)
- **Round:** R5; R9 real
- **Tier:** 3 (step 6.d2 cap)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:533-540`; `filters.yaml and RULE_CLASSIFICATION.md` lines 654-664
- **Implementation in pipeline.py:** `if total >= 300 or past_day >= 75: if salary_disclosed and midpoint >= 120000: no_cap else: cap = 5`.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`cattle_call_soft=1`).

### Cattle-call trajectory-risk cap (cap=3)
- **Round:** R11
- **Tier:** 3 (step 6.d2 cap)
- **Classification:** HYBRID (revised 2026-05-01 to align with `scripts/tier_3_scoring.py` which emits an `Ambiguous` record rather than applying the cap deterministically; see Phase 2 audit)
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` lines 565-580; lines 676-681
- **Predicate (deterministic part):** fires when `past_day` is null AND (`total >= 800` OR email past_day_hint is "Over 100"/"100+" without precise value AND posting is fresh).
- **Escalation trigger:** when the predicate fires, emit `Ambiguous(rule="cattle_call_trajectory_risk", ambiguity_reason="cattle_call_trajectory_risk", context={total, past_day, email_hint, harvested_from})`. Sonnet decides: cap-3 if applicant trajectory is genuinely concerning, no-cap if the email hint was a stale aggregate. Default on Sonnet timeout: apply cap-3 (conservative — matches the original DETERMINISTIC intent).
- **Test fixtures:** `logs/run-20260430-1654.jsonl` (`cattle_call_trajectory_risk=0`); `tier_3_scoring.py` `__main__` block exercises the predicate.

### four_plus_years cap (cap=4)
- **Round:** R3
- **Tier:** 3 (step 6.d2 cap)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:517-525` (`four_plus_years_phrases`); `filters.yaml and RULE_CLASSIFICATION.md` lines 636-637
- **Implementation in pipeline.py:** `if any phrase in Required bullets: cap_score = 4`. Same Required-vs-Preferred parse as five_plus_years.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`four_plus_years=1`).

### AI-native scoring boost (high-signal phrases)
- **Round:** R10
- **Tier:** 3 (step 6.d_ai)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:584-601` (`ai_native_signals.high_signal_phrases`); `filters.yaml and RULE_CLASSIFICATION.md` lines 590-622
- **Implementation in pipeline.py:**
  ```python
  unique_high = {p for p in cfg.high_signal_phrases if p.lower() in jd_body.lower()}
  ai_boost = min(4, len(unique_high) * 2)
  if eligibility_gate_failed: ai_boost = 0
  ```
  Pure substring count + arithmetic.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`ai_native_boost_fired_count=2`).

### AI-native eligibility gate (gates A/B/C/D)
- **Round:** R11
- **Tier:** 3 (step 6.d_ai Step 0)
- **Classification:** HYBRID
- **Source location:** `filters.yaml:618-653` (`eligibility_gate`); `filters.yaml and RULE_CLASSIFICATION.md` lines 592-606
- **Implementation in pipeline.py:**
  - Gate A (founder phrases in REQUIRED): DETERMINISTIC substring on Required bullets
  - Gate B (undefended framework + no defensible OR-alt): DETERMINISTIC (mirrors TypeScript escape logic)
  - Gate C (6+ years in REQUIRED — defensive belt-and-suspenders): DETERMINISTIC, should never fire because Tier-2 already drops
  - Gate D (senior title — defensive): DETERMINISTIC
- **Escalation trigger:** Concrete predicate — escalate to Sonnet when ALL of the following hold: (1) Gate B's framework-match phrase appears in the JD body; (2) the structural Required-vs-Preferred parser returns `section="ambiguous"` (no clear "Required" / "Preferred" header in the parser's classified output, per `filters.yaml and RULE_CLASSIFICATION.md:386` "if a section's classification is ambiguous, treat it as PREFERRED") for the bullet containing the framework match, OR the framework phrase spans multiple bullet lines (the parser emits the bullet as `multi_line=true` and the OR-connector logic in pipeline.py only inspects a single bullet at a time). Both conditions are emitted by the structural parser as boolean flags on the bullet record; they do not require additional NLP. Sonnet returns a binary "gate_fails" / "gate_passes" decision with the matched bullet quoted. Default on timeout: gate fails (suppress boost) — conservative since the boost is only suppressed, not the role dropped.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` carries `ai_native_eligibility_gate_failed_count` (post-Round-11) but the field was added late; verify against any post-Apr-28 run.

### AI-native anti-signal penalty
- **Round:** R10
- **Tier:** 3 (step 6.d_ai Step 2)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:609-617` (`ai_native_signals.anti_signal_phrases`); `filters.yaml and RULE_CLASSIFICATION.md` lines 609-610
- **Implementation in pipeline.py:** count UNIQUE anti-signal phrases in Required bullets only; `ai_penalty = unique_count * 3`. No cap.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (`ai_native_penalty_fired_count=0`).

### Customer-facing-heavy cap (cap=4)
- **Round:** R13
- **Tier:** 3 (step 6.d2 cap)
- **Classification:** HYBRID
- **Source location:** `filters.yaml:728-763` (`customer_facing_heavy_signals`); `filters.yaml and RULE_CLASSIFICATION.md` lines 715-746
- **Implementation in pipeline.py:**
  ```python
  unique = {p for p in cfg.customer_facing_heavy_signals.signal_phrases if p.lower() in jd_body.lower()}
  if len(unique) >= cfg.customer_facing_heavy_signals.threshold:  # 3
      cap_cfh = 4
  ```
  Pure unique-substring count vs. threshold of 3.
- **Escalation trigger:** When `len(unique) == 2` (one short of threshold) AND the title is one of the ambiguous-flavor titles (Implementation Consultant, Solutions Consultant) — i.e., Flavor A vs. Flavor B disambiguation per `filters.yaml and RULE_CLASSIFICATION.md:655-674`. Two phrases is calibrated as below-threshold by spec, but a 2-match case on a Flavor-A-or-B title is exactly the borderline call worth escalating. Escalate to Sonnet to confirm whether this is builder-flavored (no cap) or customer-success-flavored (cap=4). Default on timeout: no cap (lean keep, surface for the user's review).
- **Test fixtures:** `logs/run-20260430-1654.jsonl` (`customer_facing_heavy=0`); rule postdates 30 Apr breakdown.

### Salary-undisclosed risk caps (3 sub-rules)
- **Round:** R14
- **Tier:** 3 (step 6.d2 cap)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:690-717` (`salary_undisclosed_risk_caps`); `filters.yaml and RULE_CLASSIFICATION.md` lines 682-714
- **Implementation in pipeline.py:**
  ```python
  if salary_disclosed: skip_all_three_sub_rules
  # Sub-rule 1: seed/Series-A signal in JD body → cap=3
  if any(s.lower() in jd_body.lower() for s in cfg.seed_or_series_a_signals): cap_su_seed = 3
  # Sub-rule 2: PM-Architect → handled at Tier 2 as a DROP (above)
  # Sub-rule 3: cattle_call_total >= 300 → cap=3
  if total and total >= cfg.high_applicant_threshold: cap_su_volume = 3
  # Stack via min()
  ```
  All three sub-rules are deterministic (numeric thresholds + substrings). Sub-rule 2 is implemented at Tier 2 (drop), not Tier 3.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (rule postdates the broken-out fields in that run).

### Score floor (drop if final_score < 3)
- **Round:** R14
- **Tier:** 3 (step 6.d2 floor)
- **Classification:** DETERMINISTIC
- **Source location:** `filters.yaml:726` (`score_floor_minimum: 3`); `filters.yaml and RULE_CLASSIFICATION.md` lines 751-771
- **Implementation in pipeline.py:** after all caps, `if final_score < 3: drop(row, reason="below_score_floor", ...)`. Floor is INCLUSIVE — `final_score == 3` surfaces.
- **Test fixtures:** `logs/run-20260430-1310.jsonl` (post-Round-14 broken-out field; per AUDIT_REPORT may be present in that run).

### raw_score (1-10 fit assessment)
- **Round:** R1 (concept); refined every round
- **Tier:** 3 (step 6.d)
- **Classification:** JUDGMENT
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` line 589; `playbook/JD_EVALUATION_HEURISTICS.md` (whole file — §1 salary anchoring, §3 title signal, §5 AI angle fit, §10 quick fit score mental math, §11 BSA/Analyst pre-screen)
- **Implementation in pipeline.py:** N/A — Sonnet generates the 1-10 score by reading the JD body against `JD_EVALUATION_HEURISTICS.md`. This is the irreducible scoring call. pipeline.py provides the JD body, the role-target lists, the salary, and the playbook excerpt; Sonnet returns `{raw_score: int, framing: str, why: str}`.
- **Escalation trigger:** Always — every Tier-2 survivor that reaches Tier 3 needs a raw_score.
- **Test fixtures:** every digest entry (`output/digest-*.md`) shows the model's raw_score + reasoning.

### "Why" reasoning prose for digest
- **Round:** R1; reinforced R12 (don't fabricate), R13 (location-honesty)
- **Tier:** 3 (step 6.d output)
- **Classification:** JUDGMENT
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` step 7.1 layout; `CLAUDE.md` honesty rules
- **Implementation in pipeline.py:** N/A — Sonnet (or Opus, for a final synthesis pass over the top-15) generates the one-line "Why" per surfaced job and the aggregate Notes section. pipeline.py provides the structured signals (raw_score, applied_caps, ai_native_high_signals, etc.) and the model writes prose.
- **Escalation trigger:** Always for surfaced jobs (post-floor). Dropped jobs do not need prose.

### Company watch-list bumps
- **Round:** R1 (concept)
- **Tier:** 3 (step 6.d, applied within scoring)
- **Classification:** HYBRID
- **Source location:** `filters.yaml and RULE_CLASSIFICATION.md` line 589 ("Apply playbook/COMPANY_WATCH_LIST_EXAMPLE.md bumps"); `playbook/COMPANY_WATCH_LIST_EXAMPLE.md` (36KB, structured tier list)
- **Implementation in pipeline.py:** Tier-1/Tier-2/Tier-3 watch-list company tags can be looked up deterministically from `COMPANY_WATCH_LIST.md` (parse it once at startup into a dict). The bump magnitude (e.g., "+1 to score for Tier-1 watch-list") is derivable from `watch_list_tier`. ATS-sourced rows already carry `watch_list_company` and `watch_list_tier` (per `filters.yaml and RULE_CLASSIFICATION.md:38`), so the lookup is essentially free.
- **Escalation trigger:** When a company name has a fuzzy match against the watch-list (e.g., "Anthropic, Inc." vs. "Anthropic"; "Cursor AI" vs. "Cursor") and the deterministic substring match is ambiguous. Escalate to Sonnet for a single canonical-name resolution call. Default on timeout: no bump (conservative).

---

## Cross-cutting

### Round 12 integrity contract (digest-md5 → Telegram-md5)
- **Round:** R12
- **Tier:** post-digest (steps 7.2 / 8.1 / 8.2)
- **Classification:** Preserved as-is — handled by `run.sh` shell logic and `send_telegram.sh --file` flow. NOT a filter rule. Not part of pipeline.py's classification surface.
- **Notes:** pipeline.py writes `output/digest-$TS.md`; `run.sh` and `send_telegram.sh` handle md5 capture and the integrity warning. The model is instructed not to write `external_verification_passed` itself (`filters.yaml and RULE_CLASSIFICATION.md:848`).

### Round 15 timing instrumentation (timeout/retry harness + boundary timestamps + per-WebFetch elapsed_ms)
- **Round:** R15
- **Tier:** cross-cutting
- **Classification:** Operational, not a filter — preserved in pipeline.py via standard logging. The `tier_1_start` / `tier_2_start` / `tier_3_start` / `digest_assembly_start` / `telegram_send_start` / `run_end` ISO-8601 timestamps and `tier_3_web_fetch_timings` array are emitted by pipeline.py directly into the run log (no model involvement).

---

## Open questions for the user

These are classification decisions where the source files were ambiguous or where Phase 2 needs explicit confirmation before pipeline.py implementation.

1. **(BLOCKER for Phase 2)** Required-vs-Preferred structural parser shared across 6+ rules (five_plus_years, six_plus_years, four_plus_years cap, required_cert_signals, ai_native anti_signal_phrases, pm_architect_signals, eligibility_gate Gates A/B/C). Should pipeline.py:
   - (a) Implement a single rule-based structural parser keyed on the section-header list in `filters.yaml and RULE_CLASSIFICATION.md:380-386` and treat it as DETERMINISTIC, OR
   - (b) Treat ambiguous-section JDs (no clear "Required" / "Preferred" header) as a HYBRID escalation point, since the spec at `filters.yaml and RULE_CLASSIFICATION.md:386` says "If a section's classification is ambiguous, treat it as PREFERRED to avoid over-rejecting" — pipeline.py can implement this default deterministically, but borderline JDs (e.g., a single bullet list with no headers) might get more consistent treatment from a Sonnet pass?

   **Recommendation:** (a) — implement the deterministic default. Spec already specifies the conservative fallback ("treat as PREFERRED"). No Sonnet escalation needed unless audit shows over-rejecting.

2. **(NON-BLOCKER)** `playbook_other` aggregate currently covers geo_affiliation + role-mismatch + forbidden-claims + team_lead_gate + salary drops in the current run-log. Should pipeline.py break these out into separate counters (`geo_affiliation_exclusion`, `role_category_mismatch`, `forbidden_claims`, `team_lead_gate`, `salary`) since each is now a distinct rule with its own escalation trigger? The current aggregation makes per-rule audit harder, and the run-log already emits these as Tier-3 `tier_3_drop_details[].reason` strings — so break-out is a schema lift only.

   **Recommendation:** Yes — break out for observability. Trivially additive to the run-log schema. (Note: `salary` and `team_lead_gate` already appear as drop-reason strings in `tier_3_drop_details` — promote them to top-level `tier_2_drop_reason` counters.)

3. **(NON-BLOCKER)** Regional-industry `ambiguous_evaluate` outcome currently leans toward keep (per spec). Phase 2 should decide: (a) leave as deterministic-keep, no Sonnet call, OR (b) escalate ambiguous titles to Sonnet for a binary classify call (~1 Sonnet call per regional-industry-employer ambiguous title — typically 0-3 per run).

   **Recommendation:** (b) — escalate. Cheap (rare) and improves precision on the regional-industry-employer subset where false negatives are a known pain point.

4. **(NON-BLOCKER)** Cattle-call applicants_hint extraction from email cards (parser-level, in `scripts/parse_linkedin.py`, not pipeline.py per se) — confirm the parser already handles "200+" / "100+" / "Over 100" capped strings as documented in `filters.yaml and RULE_CLASSIFICATION.md:528-541`. If parser emits null for these capped strings, pipeline.py needs no change; if parser emits the cap string verbatim, pipeline.py needs to detect and treat as "missing/capped" per the Round 13 mandate.

   **Recommendation:** Phase 2 should test this against `scripts/parse_linkedin.py` directly before implementing the trajectory-risk path.

5. **(NON-BLOCKER — superseded by revisions)** Originally asked whether `jd_skip_phrases` should be broken out from `playbook_other`. After the team_lead_gate revision (above), the rule is now classified HYBRID and the run-log drop-reason `team_lead_gate` is the canonical name. Phase 2 should add a `team_lead_gate` Tier-2 counter (covering both the literal-substring path and the model-paraphrase path with `source` field disambiguating).

   **Recommendation:** Break out as `team_lead_gate` with a `source` discriminator (`literal_jd_skip_phrase` | `model_paraphrase`).

6. **(NEW — NON-BLOCKER, raised by Revision 5)** `acceptable_locations` block in `filters.yaml:159-172` is referenced nowhere downstream (verified by grep). Decide: (a) wire into a positive-match pre-screen ("if location is in acceptable_locations, skip the over-radius commute drop") OR (b) delete from `filters.yaml` as dead config. Lean (b) — the existing location pipeline (location_blocks Tier 1 + commute_rule Tier 2 + specified_offices_in_location_blocks Tier 2) covers the intended behavior without acceptable_locations.

   **Recommendation:** (b) — delete on Phase 2 cleanup.

7. **(NEW — NON-BLOCKER, raised by Revision 1)** Salary-floor modality dispatch: when `workplace_type == "unclear"`, the proposed implementation defaults to `remote_min` ($80K) as the conservative floor (lower of the two). Confirm: should the unclear case instead default to `hybrid_min` ($100K), or escalate to Sonnet, or use `hard_floor` ($65K) only? The conservative-keep argument says use the LOWER floor; the conservative-skip argument says use the HIGHER floor. This is a calibration call that affects Tier-2 yield.

   **Recommendation:** Keep current default (`remote_min` $80K when unclear) — conservative-keep aligns with the rest of the doc's bias toward "surface and let the user review." Phase 2 should tag these cases distinctly (`workplace_type_unclear=true` + `salary_floor_modality_default="remote_min"`) so audit can revisit.

8. **(NEW — NON-BLOCKER, raised by Revision 4)** Neither `logs/run-20260430-1310.jsonl` nor `logs/run-20260430-1654.jsonl` carries a positive-firing `infra_specialist_title_skip` event (both runs have count=0 or absent field). Phase 2 should add a synthetic-input fixture (e.g., a fake "Senior Site Reliability Engineer" or "Database Reliability Engineer" row) to validate the bare-token title match logic before relying on this rule in production.

   **Recommendation:** Add fixture in `tests/fixtures/`.

No items in this list block Phase 1's deliverable (this document). Item 1 is the only blocker for Phase 2 implementation, and it has a clear recommended resolution. Items 6-8 are new follow-ups raised by the Round-of-Revisions audit.

---

## End of document
