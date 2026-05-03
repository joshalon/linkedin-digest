# Architecture Decisions

Key design decisions made during the evolution of the linkedin-digest pipeline.

---

## ADR-001: Deterministic Filters Before LLM Judgment

**Decision:** Apply three tiers of deterministic Python filters before any model invocation.

**Context:** Early prototypes passed all job rows directly to a consensus LLM layer.
This produced high volume / low precision output — the model couldn't reliably apply
hard user-specific filters (salary floors, title exclusions, company blocklists) because
they required exact rule enforcement, not fuzzy judgment.

**Consequence:** ~75% of rule firings (by frequency) execute with zero model tokens.
Model invocations are reserved for the ~25% of cases that genuinely require judgment.

---

## ADR-002: Three-Layer Pipeline (Pipeline → Sonnet → Opus)

**Decision:** Separate concerns across three distinct stages with typed handoffs.

- **pipeline.py** (Tier 1/2/3): Deterministic filtering and scoring. Outputs `pipeline-<run_id>.json` + `pipeline-<run_id>-jds.json`.
- **sonnet_resolver.py**: Per-ambiguity-reason investigation using specialized prompt templates. One model call per ambiguous row. Outputs `sonnet-<run_id>.json`.
- **opus_synthesizer.py**: Full digest assembly, VC re-verification, final surfacing decision. One model call per run. Outputs `digest-<run_id>.md`.

**Context:** A single large prompt attempting all three stages produced inconsistent
results — the model would drift between scoring and prose generation. Separating stages
produces auditable intermediate artifacts and allows targeted prompt optimization per stage.

**Consequence:** Each stage produces a standalone JSON file that can be inspected,
replayed in isolation, and tested with fixtures independently of the other stages.

---

## ADR-003: JD Body Fetch in Pipeline Layer (Pattern B)

**Decision:** Fetch job description body text during the pipeline stage, not during
the Sonnet resolver stage.

**Context:** Early versions fetched JD bodies on-demand during Sonnet resolution.
This meant network latency appeared in the Sonnet timing metrics and a JD fetch failure
would cause a Sonnet invocation to fail with incomplete context.

**Consequence:** JD bodies are stored in `pipeline-<run_id>-jds.json` as a separate
file. The Sonnet resolver reads from this cache. A JD fetch failure at pipeline time
records an empty string; the Sonnet resolver degrades gracefully (evaluates on metadata
only and notes the missing JD body in its reasoning).

---

## ADR-004: Per-Reason Prompt Templates in Sonnet Resolver

**Decision:** Maintain separate prompt templates for each `ambiguity_reason` value
rather than a single generic "evaluate this job" prompt.

**Context:** A generic prompt produced shallow analysis — the model would give the
same structural answer regardless of WHY the row was escalated. A row escalated for
geographic affiliation concerns needs completely different investigation instructions
than a row escalated for AI-native signal ambiguity.

**Consequence:** 12 prompt templates in `sonnet_prompts.py`, each with specific
investigation instructions, context excerpts from relevant playbook sections, and
structured output requirements. Dispatch is a simple dict lookup on `ambiguity_reason`.

---

## ADR-005: Geographic Affiliation Confidence Demotion Gate

**Decision:** When Sonnet evaluates a `always_escalate_geographic_affiliation_exclusion`
row and returns `verdict="fit"`, demote to `ambiguous_unresolved` if `confidence < 7`.

**Context:** Sonnet's training data about specific VCs and their geographic footprints
has a cutoff and may be stale. Low-confidence "fit" verdicts on geographic affiliation
rows were empirically found to have an 84% false-positive rate when the threshold was
`confidence < 9`. Calibrating to `confidence < 7` reduced false positives while
preserving high-confidence clearances.

**Consequence:** Rows demoted by this gate receive `fallback_applied="geo_affiliation_low_confidence_demoted"`
and `original_sonnet_confidence=<n>` for audit. They are passed to Opus for final
re-verification with full playbook context rather than being cleared unilaterally by Sonnet.

---

## ADR-006: Round 12 Digest Integrity Contract

**Decision:** Write digest to disk first, compute md5 after write, send to Telegram
via `--file` mode (binary-safe), verify md5 externally in `run.sh`.

**Context:** In Round 11, the model wrote a correct ranked digest to the disk archive
but sent a different payload (working notes from the rejection pass) to Telegram in a
separate invocation. The mismatch was not caught until a manual review.

**Consequence:** The integrity contract makes it impossible for the model to send
Telegram content that differs from the archived file — the md5 check in `run.sh` exits
non-zero if there is any mismatch, triggering an alert before the next run.

---

## ADR-007: launchd Instead of cron on macOS

**Decision:** Use launchd LaunchAgents instead of cron for sleep-aware scheduling.

**Context:** cron fires at a specific wall-clock time. On a laptop that is closed or
sleeping at fire time, cron silently drops the scheduled run. launchd queues missed
slots and fires on the next wake, ensuring no run is skipped.

**Consequence:** Two `.plist` files in `~/Library/LaunchAgents/`. See `docs/SETUP.md`
for installation instructions. The `cron.example` file is retained for reference and
for CI/CD environments where cron is appropriate.

---

## ADR-008: LinkedIn Guest API URL Transform for JD Fetch

**Decision:** Transform tracking-laden LinkedIn alert URLs to the Guest API endpoint
(`/jobs-guest/jobs/api/jobPosting/<id>`) for JD body fetch.

**Context:** LinkedIn alert emails contain URLs with tracking tokens that redirect
to authentication-gated pages. The Guest API endpoint returns structured JD content
without authentication and without triggering CORS/redirect loops.

**Consequence:** `scripts/web_fetch.py` implements `linkedin_url_to_api_url()` which
extracts the numeric job ID via regex and constructs the canonical Guest API URL.
The function raises `ValueError` for URLs with no extractable job ID.
