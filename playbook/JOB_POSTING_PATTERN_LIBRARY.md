# JOB_POSTING_PATTERN_LIBRARY.md

**Purpose:** Trap patterns the agent has encountered. Each entry: what it looks like, why it's a skip, example companies that triggered it.

**Last updated:** April 21, 2026

---

## PATTERN 1: Staffing Middleman Shell Postings

### Tells:
- "Our client," "a leading company," "Fortune 500 client" — employer unnamed
- "Up to $XX/hr" headline (maximum, not typical)
- Contract or contract-to-hire structure
- No real benefits listed (or vague "comprehensive benefits through agency")
- Vague role ownership — you'd work "alongside" or "embedded with" the end team
- Company name is a staffing agency: Insight Global, Robert Half, TEKsystems, Hyra, ECCO Select, Kforce, Aston Carter

### Why it's a skip:
- End client is unknown until interview (often ethics-filter trip risk)
- Agency takes 20-40% of the bill rate — actual comp is lower than posted
- No benefits, no equity, no tenure, high layoff risk
- "Contract-to-hire" is often contract-to-never
- The user's profile doesn't benefit from contract stints on resume

### Examples this session:
- **Insight Global** (contract, Product Analyst, end client unnamed)
- **ECCO Select** (staffing agency, defense-adjacent federal contracts)
- **Hyra** (RLHF gig disguised as SWE role)

### Decision rule:
Auto-skip. Do not present to the user unless the end client is named AND the end client independently passes filters AND the total comp clears his floors.

---

## PATTERN 2: RLHF / AI Annotation Gig Postings

### Tells:
- Company name: Alignerr, Hyra, Handshake AI, Scale AI, Surge AI, DataAnnotation.tech, Invisible Technologies, Mercor, Prolific
- Title includes "AI Trainer," "Reinforcement Learning from Human Feedback," "AI Evaluation Specialist," "Prompt Engineer (Contract)"
- Required experience: 4+ years in a specific domain (healthcare, legal, finance)
- "Flexible hours," "work when you want," "independent contractor"
- Pay: $30-80/hr with no benefits
- F-1/OPT friendly language (tells you the target audience is international students, not US professionals)

### Why it's a skip:
- These are gig-worker platforms dressed as SWE roles
- No resume value — "AI training annotator" is not an engineering progression
- Pay below floor once accounting for lack of benefits, 1099 taxes, no equity
- The user's profile is senior to this target demographic

### Examples this session:
- **Hyra** (RLHF annotation, 4+ years required)
- **Handshake AI** (RLHF gig, F-1/OPT target)

### Decision rule:
Auto-skip. All companies in the list above, any role that fits the tells.

---

## PATTERN 3: Regional Legacy-Industry Analyst (title-based refinement)

### Tells:
- Employer: LegacyCorpA, LegacyCorpB, LegacyCorpC, LegacyCorpD, LegacyCorpE, LegacyCorpF, LegacyCorpG, LegacyCorpH, LegacyCorpI, LegacyCorpJ, LegacyCorpK, LegacyCorpL
- Location: <TownA>, <TownB>, <TownC>, <TownD> in <EXAMPLE_REGION>
- Hybrid requirement (typically 1-3 days/week)
- Title: "Data Analyst III," "Senior Business Analyst," "Population Health Data Analyst," "Claims Analyst," "Underwriting Analyst," "Risk Analyst"
- Required stack: SAS, Tableau, Power BI, Microsoft Excel (advanced), SQL, Access
- Preferred stack: Medicaid / Medicare claims, risk adjustment, population health, actuarial exposure
- Salary undisclosed OR range $70-95K

### Why it's a skip:
- Legacy analyst track, zero AI/modern-stack trajectory
- Domain-specific (healthcare claims / insurance underwriting) — not transferable
- The user's fit pattern is national-remote modern-stack, not regional legacy-analyst

### Decision rule (title-based):
The earlier blanket rule "auto-skip unless ≥$100K + modern stack" was over-rejecting integration/SWE roles at the same employers (e.g., a legacy-employer Interface Application Developer would have been incorrectly dropped). Replaced with a title-based decision:

1. **Detect regional-industry employer** from the list above (case-insensitive substring against company name). Authoritative source: `filters.example.yaml` `regional_industry_avoidance.employers`.
2. **Check the JOB TITLE** against two lists in `filters.example.yaml` (bare-token, case-insensitive):
   - `regional_industry_avoidance.skip_titles` (legacy analyst trap): Data Analyst, Reporting Analyst, Business Analyst, Process Improvement Analyst, Population Health Analyst, Population Health Data Analyst, Claims Analyst, Underwriting Analyst, Risk Analyst, Financial Analyst, Healthcare Data Analyst → **DROP** with reason `regional_industry_legacy_analyst`.
   - `regional_industry_avoidance.evaluate_normally_titles` (real software/integration): Software Engineer, Software Developer, Application Developer, Application Engineer, Interface Developer, Integration Engineer, Integration Developer, Solutions Engineer, Implementation Engineer, Implementation Consultant, Business Systems Analyst, Senior Operations Analyst, DevOps Engineer, Cloud Engineer, Platform Engineer, Data Engineer, Backend Engineer, Full Stack Engineer → **bypass this rule entirely**, let other Tier 2/3 rules decide.
   - **Special case:** "Business Analyst" is in skip_titles, but "Business Systems Analyst" is in evaluate_normally — test evaluate_normally FIRST so the systems variant wins.
3. **Ambiguous (neither list)** → lean toward evaluate (better to surface low-score than silently drop).

The structural rule lives in `filters.example.yaml` (`regional_industry_avoidance` section). Logging fields are described in docs/RULE_CLASSIFICATION.md.

### Examples (illustrative):
- **LegacyCorpA Population Health Data Analyst** (TownA, SAS-native) → drop (Population Health Data Analyst in skip_titles)
- **LegacyCorpB Data Analyst** (TownB hybrid, under floor) → drop (Data Analyst in skip_titles)
- **LegacyCorpC Business Analyst** (TownC contract) → drop (Business Analyst in skip_titles)
- **LegacyCorpD Software Engineer** (TownD, Azure stack) → evaluate normally (Software Engineer in evaluate_normally_titles)
- **LegacyCorpE Interface Application Developer** (any location) → evaluate normally (Application Developer in evaluate_normally_titles)
- **LegacyCorpF Software Engineer** (TownC hybrid) → evaluate normally
- **LegacyCorpF Data Analyst** → drop (Data Analyst in skip_titles)

---

## PATTERN 4: "AI Consultant" as Hyperion/SAP Implementer

### Tells:
- Title: "AI Consultant," "Senior AI Consultant," "AI Strategist"
- Required experience: 3+ years software implementation consulting
- Required familiarity: OneStream, Hyperion Financial Management, SAP, Oracle Fusion, Workday Adaptive
- Tool stack: SQL, Excel (advanced), Power BI / Tableau / Qlik
- "Corporate, enterprise, or financial planning, consolidation, and management systems" language
- Travel requirement (even "minimal")

### Why it's a skip:
- These are enterprise software implementation roles with AI *features*, not AI engineering roles
- 3+ years of consulting implementation experience is a hard gate the user doesn't meet
- Domain (financial consolidation systems) is non-transferable from the user's prior employer
- The user would fail the "tell me about a client rollout you led" interview question

### Examples this session:
- **OneStream Senior AI Consultant** ($115-150K, Birmingham MI-based, 3yr consulting implementation required)
- **ExampleBigCo AI DE Consultant** (example of a consulting-heavy role that exposed a depth gap)

### Decision rule:
Auto-skip if required quals include "X years software implementation consulting experience" AND the user has 0 consulting years.

---

## PATTERN 5: Data Engineer with Spark/Databricks 3+ Year Gate

### Tells:
- Title: "Data Engineer," "Senior Data Engineer," "Analytics Engineer"
- Required stack: Spark, SparkSQL, Databricks, dbt, Airflow
- Required years: 3+ on multiple separate requirements
- "Experience maintaining production data pipelines"
- "Dimensional modeling" or "data warehousing" preferred

### Why it's a skip:
- Spark/Databricks is a specialty tool stack that takes years to build fluency in
- Interview will drill on partition strategies, broadcast joins, UDFs, caching, skew handling
- The user's GCP Pub/Sub work doesn't translate to Spark batch/streaming
- Stacked 3+ year requirements filter him out

### Examples this session:
- **Red Ventures Data Engineer / The Points Guy** ($80-140K remote, 4x 3+ year requirements)

### Decision rule:
Auto-skip. Equivalent message-queue experience doesn't equal Spark fluency.

---

## PATTERN 6: K8s / Infra Specialty Screeners

### Tells:
- Title: "Platform Engineer," "Site Reliability Engineer," "Infrastructure Engineer," "DevOps Engineer"
- Required: Kubernetes cluster provisioning, Helm charts, Terraform modules, Ansible playbooks
- Preferred: Specific tools like Tanka, Istio, ArgoCD, Crossplane
- "On-call rotation" emphasized

### Why it's a skip:
- The user has *exposure* to K8s/Terraform (Docker, Cloud Run) but not *production ownership*
- These roles interview on YAML depth, network policy debugging, cluster bootstrap — all gaps
- Even Grafana Labs Platform Productivity (which would have been amazing branding) was a specialty mismatch

### Examples this session:
- **Grafana Labs Platform Productivity** (Tanka specialty, K8s provisioning)

### Decision rule:
Skip unless the user specifically wants to target SRE/Platform. "Exposure to Kubernetes" is acceptable to list; "built production K8s infra" is not defensible without production ownership.

---

## PATTERN 7: Offshore Arbitrage Pattern

### Tells:
- Company name: Concentrate AI, Turing, Andela, Toptal partners, Upwork Enterprise
- Posted as "Remote US" but bonus section or application flow mentions India / Philippines / Eastern Europe
- "Our global delivery model," "follow-the-sun support"
- Pay listed in USD but well below US market rate ($40-70K for senior SWE work)
- "Must have experience working with distributed teams"

### Why it's a skip:
- These roles are US-labeled but priced for offshore delivery
- The user would be competing with $25K/year engineers on the same work
- Pay below his floor

### Examples this session:
- **Concentrate AI** (India-preference language in US posting)

### Decision rule:
Auto-skip.

---

## PATTERN 8: Team-Lead Gate in IC Title

### Tells:
- Title sounds IC: "Member of Technical Staff," "Senior Software Engineer," "Staff Engineer"
- Required experience includes: "experience managing, mentoring, and growing a team" OR "lead and mentor other engineers" OR "geographically distributed team leadership"

### Why it's a skip:
- The user has limited engineering management experience (not cross-functional EM)
- "Mentored engineers" cannot be honestly claimed
- Interview will probe for direct reports, perf reviews, coaching specifics

### Examples this session:
- **Anchorage Digital MTS** (JD led with "demonstrated experience managing, mentoring, and growing a geographically distributed team")

### Decision rule:
Auto-skip. Memory filter #20 captures this.

---

## PATTERN 9: The Generalist / Ops Analyst Fit Pattern (POSITIVE — do apply)

### Tells:
- Title: "Operations Analyst," "Business Analyst," "Implementation Specialist," "Technical PM"
- Description blends domains (ops + technical + cross-functional)
- Required stack includes SQL + one scripting language + "business fluency"
- "Builder mindset," "cross-functional," "0→1"
- Company values AI tooling (Claude Code, Cursor, Copilot named)

### Why it's a fit:
- This is the role type that has produced strong interview callbacks
- The user's combined ops + backend profile is a genuine differentiator here
- No deep technical drill, no LeetCode
- Case study / behavioral interviews — his safe format

### Examples this session (positive fit pattern):
- **Red Ventures Senior AI PM, Agents** (builder-PM framing)
- **Wayfair Analyst Global Business Analytics** (already converted to offer, since declined)

### Decision rule:
Green light. Apply with ops-analyst or AI-PM framing per FRAMING_DECISION_TREE.md.

---

## PATTERN 10: The AI-Native SWE Fit Pattern (POSITIVE — do apply)

### Tells:
- JD **explicitly names** Claude Code, Cursor, MCP, Windsurf, or similar agent harnesses
- Company is AI-native or AI-forward startup (often Series B-D)
- Role title: "AI Engineer," "Agentic Engineer," "AI Native Software Engineer"
- Required stack: Python + JS/TS + at least one LLM API
- "Build agents," "ship with AI tools," "direct orchestration"

### Why it's a fit:
- This is the revised target strategy: AI PM / Implementation / Solutions Engineer
- His honest AI-tools workflow is the differentiator, not the weakness
- Interview typically: case study + behavioral + maybe a pairing session using AI tools

### Examples this session (positive fit pattern):
- **Relevate Health Associate Agentic Engineer** (applied)
- **ConsumerAffairs AI Native SWE** (applied)
- **Bloomreach Pulsar SWE** (applied)
- **Medecision API Engineer II** (MCP mention in JD, applied)

### Decision rule:
Green light. Apply with AI-native framing per FRAMING_DECISION_TREE.md.

---

## PATTERN 11: InsurTech Domain Fit (POSITIVE — do apply)

### Tells:
- Company is insurance software / insurtech (Applied Systems, Root, Guidewire, Hippo, Lemonade, Policygenius, Indio, Coalition)
- Role type: backend engineer or integration engineer
- Required stack: Go / Java / Python / .NET + cloud + API-heavy work

### Why it's a fit:
- the user's TRU insurance platform work at the user's prior employer (66+ endpoints, 90+ repos) is direct domain adjacency
- He can talk policies, claims, carriers, agencies — not as a learning curve but as lived experience
- Less common for AI-first framing, more about domain depth

### Examples this session (positive fit pattern):
- **Applied Systems Associate SWE / SWE** (applied, clean 1:1 Go + microservices + Pub/Sub match + TRU InsurTech framing)

### Decision rule:
Green light. Apply with InsurTech-emphasis framing per FRAMING_DECISION_TREE.md.

---

## PATTERN 12: "Job Match is High" LinkedIn Trap

### Tells:
- LinkedIn banner says "Matches your job preferences"
- JD actually fails on salary (too low) or location (wrong state) or experience (5+ years required)

### Why it's a trap:
- LinkedIn's matcher is keyword-based
- "Backend engineer, remote, US" matches the user's preferences even if the role requires 7 years and pays $60K

### Decision rule:
Always re-evaluate with JD_EVALUATION_HEURISTICS.md rules. LinkedIn match score is informational, not deciding.

---

## How to Add New Patterns

When you encounter a new trap or fit pattern worth saving:
1. Give it a number and name
2. List the tells (5-8 distinctive signals)
3. Explain why it's a skip (or why it's a fit)
4. List example companies from the session
5. Write a one-line decision rule

This file is append-only. Don't edit old patterns, just add new ones or add examples to existing ones.
