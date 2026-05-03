# linkedin-digest

A 3-layer Claude-powered job search pipeline that turns LinkedIn email alerts and ATS scrapes
into a concise daily digest of high-fit roles, delivered to Telegram twice daily.

---

## Overview

**The problem:** LinkedIn sends dozens of "job alert" emails per day. Most are noise. Manually
evaluating each one is time-consuming and inconsistent.

**The solution:** A tiered pipeline that applies deterministic Python rules first (cheap and fast),
escalates only ambiguous cases to a Sonnet model call (one call per ambiguous row), and
finally produces a synthesized digest via an Opus call (one call per run).

**The result:** ~0–5 high-fit roles surfaced per run from 50–3,000+ inbound jobs. ~75% of
rule firings execute with zero model tokens. The pipeline is auditable, testable, and
produces structured intermediate artifacts at each stage.

---

## Architecture

```
Gmail (LinkedIn alerts)           ATS career pages
        │                               │
        └──────────────┬────────────────┘
                       ▼
              parse_linkedin.py         ats_watcher.py
              (extract job rows)        (Greenhouse/Lever/Ashby/Workday)
                       │
                       ▼
              ┌────────────────────────────┐
              │      pipeline.py           │
              │                            │
              │  Tier 1: Hard exclusions   │  ← deterministic, 0 tokens
              │  Tier 2: Soft filters      │  ← deterministic + hybrid
              │  Tier 3: Scoring           │  ← AI-native boost, caps
              │                            │
              │  Output:                   │
              │   pipeline-<run>.json      │
              │   pipeline-<run>-jds.json  │
              └────────────────────────────┘
                       │
                       ▼ (ambiguous rows only)
              ┌────────────────────────────┐
              │    sonnet_resolver.py      │
              │                            │
              │  Per-row model call        │  ← 1 Sonnet call per ambiguous row
              │  12 prompt templates       │
              │  Geo-affiliation demotion  │
              │                            │
              │  Output: sonnet-<run>.json │
              └────────────────────────────┘
                       │
                       ▼
              ┌────────────────────────────┐
              │    opus_synthesizer.py     │
              │                            │
              │  VC re-verification        │  ← 1 Opus call per run
              │  Digest assembly           │
              │  Integrity contract (md5)  │
              │                            │
              │  Output: digest-<run>.md   │
              └────────────────────────────┘
                       │
                       ▼
              Telegram delivery
```

---

## Why Three Layers?

| Layer | Purpose | Why not combined? |
|-------|---------|-------------------|
| **pipeline.py** | Eliminate obvious mismatches cheaply | Deterministic rules don't need a model; running them through a model adds latency and cost without improving accuracy |
| **sonnet_resolver.py** | Investigate ambiguous cases with role-specific prompts | One focused investigation per row is more accurate than a single "evaluate all" mega-prompt |
| **opus_synthesizer.py** | Synthesize the full picture, verify VC affiliations, generate readable prose | Requires reasoning across all survivors simultaneously; different cognitive task than per-row investigation |

---

## Key Components

| File | Purpose |
|------|---------|
| `scripts/pipeline.py` | Orchestrates Tier 1→2→3, outputs pipeline JSON + JDs JSON |
| `scripts/tier_1_filters.py` | Company/title/location blocklist checks |
| `scripts/tier_2_filters.py` | Rule-based playbook drops (salary, experience, cattle-call, etc.) |
| `scripts/tier_3_scoring.py` | AI-native signal scoring with boost/cap stack |
| `scripts/sonnet_resolver.py` | Per-row Sonnet investigation for ambiguous cases |
| `scripts/sonnet_prompts.py` | 12 prompt templates, one per `ambiguity_reason` value |
| `scripts/opus_synthesizer.py` | Digest assembly, VC re-verification, Telegram delivery |
| `scripts/parse_linkedin.py` | HTML parser for LinkedIn alert emails |
| `scripts/ats_watcher.py` | ATS scraper (Greenhouse, Lever, Ashby, Workday) |
| `scripts/web_fetch.py` | JD body fetcher (LinkedIn Guest API) |
| `filters.example.yaml` | Template config — copy to `filters.yaml` and customize |
| `playbook/` | Scoring heuristics, target company lists, filter cheat sheets |
| `docs/RULE_CLASSIFICATION.md` | Full rule inventory with DETERMINISTIC/HYBRID/JUDGMENT classification |
| `docs/architecture-decisions.md` | Key design decision records |
| `run.sh` | Entry point: pipeline → Sonnet → Opus → Telegram + integrity check |
| `cron.example` | Cron reference (macOS users: use launchd instead — see below) |

---

## Setup

### 1. Clone and configure

```bash
git clone https://github.com/youruser/linkedin-digest.git ~/dev/linkedin-digest
cd ~/dev/linkedin-digest
cp filters.example.yaml filters.yaml
# Edit filters.yaml — fill in your profile, target companies, salary floors, etc.
```

### 2. Install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Configure secrets

```bash
cp .env.example secrets/.env
# Edit secrets/.env:
#   GMAIL_CREDENTIALS_PATH=...
#   TELEGRAM_BOT_TOKEN=...
#   TELEGRAM_CHAT_ID=...
#   CLAUDE_CODE_OAUTH_TOKEN=...   # from Claude Code login
```

### 4. Configure Gmail

Follow the Gmail API quickstart to obtain OAuth2 credentials, then place them at the
path specified in `secrets/.env`.

### 5. Schedule (macOS — recommended)

For sleep-aware scheduling on macOS, use launchd LaunchAgents instead of cron.
See `docs/SETUP.md` for `.plist` examples that queue missed runs on wake.

For Linux/CI environments, `cron.example` has ready-to-paste crontab entries.

---

## Running

```bash
# Full pipeline (pipeline → Sonnet → Opus → Telegram)
./run.sh

# Skip ATS scrape (faster; use for evening runs when ATS pages haven't updated)
./run.sh --skip-ats

# Dry run (pipeline only, no Sonnet/Opus/Telegram)
./run.sh --dry-run
```

---

## Tests

```bash
# All tests
python -m pytest tests/ -v

# Specific test suites
python -m pytest tests/test_sonnet_low_confidence_demotion.py -v
python -m pytest tests/test_opus_synthesizer_dryrun.py -v
python -m pytest tests/regression_pipeline_test.py -v
```

The test suite covers:
- **Sonnet geo-affiliation demotion gate** (7 test cases; no real model calls)
- **Opus synthesizer dry-run** (full pipeline with mock response; no real Opus call)
- **LinkedIn HTML parser** (old + new format + edge cases; no network)
- **Pipeline `load_seen_ids()`** (schema variants + edge cases)
- **Web fetch URL transform** (unit + integration)
- **Regression pipeline test** (per-rule replay against historical fixture data)

---

## Configuration Reference

See `filters.example.yaml` for the full schema with inline documentation.
Key sections:

| Section | Purpose |
|---------|---------|
| `user_profile` | Home location, salary floors, experience level |
| `hard_filters` | Company/title/location blocklists, recruiter middlemen |
| `tier_2_rules` | Salary gates, experience filters, cattle-call threshold |
| `tier_3_scoring` | AI-native boost values, score caps |
| `geo_affiliation_exclusion` | Configure your geographic affiliation filter |
| `target_ats_companies` | Companies to scrape directly via ATS watcher |

---

## Integrity Contract

Every digest is verified before delivery:

1. Opus writes the digest to `output/digest-<run_id>.md`
2. `run.sh` recomputes the md5 of the file on disk
3. Compares against the md5 logged by Opus in `logs/run-<run_id>.jsonl`
4. Exits non-zero if mismatch — prevents a model from logging a different hash
   than what was actually written

This guarantees that what you read in Telegram is byte-for-byte the same as
what was archived to disk.

---

## License

MIT
