# Job Search Playbook — Targeting Pattern & Resume Strategy

> **Purpose:** Documents the two-signal targeting pattern that drives the AI-native scoring
> boost in Tier 3 scoring. Replace all `<PLACEHOLDER>` sections with your own strategy
> before deploying the system.
>
> **Core insight:** LinkedIn alerts ARE the right source — high-volume filtered correctly
> produces high-quality digest. The tiered filter architecture solves the signal/noise
> problem without requiring expensive per-role LLM evaluation at Tier 1/2.

---

## SECTION 1: THE TWO-SIGNAL TARGETING PATTERN

The scoring system applies two orthogonal signals when evaluating roles:

### Signal 1 — Geographic + Role-Fit Hard Filters (Tier 1 / Tier 2)

All roles must pass these gates before scoring:
- Within commute radius OR fully remote
- Title in target list (defined in `filters.yaml`)
- Salary above floor
- Years-of-experience requirement within range
- All hard filters (geographic affiliation, ethics, company blocklist, etc.)

### Signal 2 — AI-Native JD Language Signal (Tier 3 Boost)

Roles that explicitly name modern AI tooling and agentic patterns signal companies that
value AI-tool fluency as a differentiator — and are more likely to match the user's profile.

**HIGH-SIGNAL — boost score, prioritize:**
- Claude Code / Cursor / Codex / GitHub Copilot
- MCP server / Model Context Protocol
- Agentic AI / agentic patterns / agentic workflows
- LLM tooling / "AI-assisted development" / "AI-native"
- "Forward Deployed Engineer"

**MEDIUM-SIGNAL — neutral:**
- LangChain / LangGraph (acceptable in JD body; risk only if REQUIRED)
- RAG / vector search (acceptable in JD body; drilling risk only if REQUIRED)
- LLM integration / generative AI

**LOW-SIGNAL — don't deprioritize:**
- Generic "AI experience preferred"
- "Familiarity with ML concepts"

**ANTI-SIGNAL — the role wants someone who is not you; skip:**
- "Train and fine-tune LLMs"
- "Implement RAG pipelines from scratch"
- "Build agent frameworks"
- "Vector database engineering"

---

## SECTION 2: RESUME STRATEGIES THAT BEAT ATS

1. Mirror exact JD phrases verbatim — ATS matches exact language, not synonyms
2. Use standardized job titles in your resume header
3. Quantify everything — use only metrics from your verified library
4. Lead summary with a ~15-word punchy hook then expand
5. Skills section near top — recruiters look at skills first
6. Mention AI/GenAI competency on every resume — with honest framing you can defend
7. Single-column, modern font, no graphics, PDF output
8. Apply before 10 AM, within first week of posting
9. Never send the same resume twice — tailor per role

### Resume Framing by Role Type

**For AI PM / Solutions Engineer / Implementation Consultant:**
- Lead with AI projects framed as ARCHITECTED systems
- Use: "architected," "directed," "orchestrated," "integrated," "leveraged"
- AVOID: "built from scratch," "hand-coded," "engineered from the ground up"

**For Operations/Analyst roles:**
- Lead with ops management experience
- Frame technical work as "translated business needs into technical specs"
- Emphasize: process optimization, KPI monitoring, cross-functional collaboration

---

## SECTION 3: COVER LETTER STRUCTURE

1. **Opening:** State the role, express interest, strongest defensible credential in one sentence
2. **Paragraph 2:** Most relevant professional experience mapped to their specific requirements
3. **Paragraph 3:** Your AI work mapped to role requirements — use architect/user framing
4. **Paragraph 4:** Secondary differentiator
5. **Closing:** One sentence expressing interest

**Critical:** Framing must match what you can defend in an interview. Getting a callback you
can't convert is worse than fewer callbacks with honest framing.

---

## SECTION 4: INTERVIEW PREP

### Technical Interview — The Honest Framing Approach

If asked about AI projects you built with AI-assisted development tools, the defensible answer is:

> "I architected the system and made the design decisions. I used [AI tools] as my primary
> development partner. I can walk you through the architecture and why we made specific
> choices, but I want to be upfront that I direct AI-assisted development rather than
> hand-coding internals — which is how much of the industry is moving."

This is honest AND defensible. It also tests the interviewer's attitude toward AI-assisted
development as a modern skill.

### Behavioral Interview Prep
- STAR format: Situation → Task → Action → Result
- Every answer should have at least one number from your verified metrics library
- 90 seconds max per answer

---

## SECTION 5: SYSTEM IMPLICATIONS

- **LinkedIn alerts are the right input source** — filtering is the problem to solve, not the source
- **Tier 3 scoring weights Signal 2 heavily** for identifying AI-native employers
- **Regional legacy-industry avoidance rule:** legacy-analyst-trap stays blocked;
  software/integration/dev roles at those same employers evaluate normally against Signal 2
