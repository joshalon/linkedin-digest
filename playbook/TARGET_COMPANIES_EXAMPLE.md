# TARGET_COMPANIES_EXAMPLE.md

> **Purpose:** Example structure for your own target company list. The ATS watcher
> (`scripts/ats_watcher.py`) scrapes career pages from companies in this list.
> Add companies whose open roles you want to monitor directly (bypassing LinkedIn).
>
> Replace all entries with real companies you're interested in.
> See `filters.yaml` → `target_ats_companies` for the machine-readable version.

---

## AI-Native / Developer Tools

| Company | ATS Type | Why It's a Target |
|---------|----------|-------------------|
| ExampleAICo | Greenhouse | AI coding tools, Claude-first workflows |
| AnotherDevToolsCo | Lever | Agentic engineering, MCP integrations |

---

## B2B SaaS — Implementation / Solutions Engineering

| Company | ATS Type | Why It's a Target |
|---------|----------|-------------------|
| ExampleSaas1 | Ashby | Strong AI PM track |
| ExampleSaas2 | Greenhouse | Implementation Engineers with AI tooling |

---

## Healthcare / HealthTech

| Company | ATS Type | Why It's a Target |
|---------|----------|-------------------|
| ExampleHealthTech | Greenhouse | AI-native clinical platform |

---

## FinTech / InsurTech

| Company | ATS Type | Why It's a Target |
|---------|----------|-------------------|
| ExampleFintech | Lever | Technical CE role, AI tooling mentioned |

---

## Setup Instructions

1. Add company entries to `filters.yaml` → `target_ats_companies`
2. For each company, specify:
   - `name`: display name
   - `ats_type`: `greenhouse` | `lever` | `ashby` | `workday`
   - `ats_id`: the company slug in the ATS URL (e.g., `mycompany` in `greenhouse.io/mycompany`)
   - `tags`: list of keyword tags for scoring hints

3. Run `python scripts/ats_watcher.py --dry-run` to verify the scraper can reach each URL
   before adding it to your production schedule
