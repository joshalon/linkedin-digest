# VC_FILTER_CHEAT_SHEET.md

**Purpose:** Pre-verified investor lookups for the geographic affiliation filter. Speeds up
filter checks — no need to re-search per session. Customize this file with your own filter
criteria and research results.

**See:** `filters.yaml` → `geo_affiliation_exclusion` for the filter configuration.

---

## The Rule

**Geographic Affiliation Exclusion Filter:**
Skip any company, startup, VC firm, or investor with direct affiliation to your configured
excluded region(s). Includes:
- Companies founded in the excluded region
- Companies with VC backing from an excluded-region-affiliated firm
- VCs with ANY office in the excluded region (even if primarily US-headquartered)
- Government-connected investment programs from the excluded region

Apply BEFORE presenting. Flag and discard without asking.

Configure your excluded regions in `filters.yaml` → `geo_affiliation_exclusion`.

---

## KNOWN TRIPPED — Skip any portfolio company

Add VCs here as you verify them during research sessions.

### EXAMPLE_EXCLUDED_VC ⚠️ TRIPS FILTER
- **Why:** Has office in excluded region. Confirmed [date].
- **Portfolio examples encountered:**
  - ExamplePortfolioCo (industry type, confirmed excluded-VC-backed) — skipped

---

## WATCH LIST — Verify per company before presenting

These VCs are primarily US-headquartered but may have offices or portfolios in excluded
regions. Do a fresh check before clearing the filter.

### EXAMPLE_WATCHLIST_VC ⚠️ WATCH
- Has historical fund in excluded region. Verify if current portfolio company has
  excluded-region-fund participation vs. US fund.
- **Action:** Search "[VC name] [excluded region]" for current status before presenting
  backed companies

---

## CLEAN-VERIFIED — Confirmed no excluded-region exposure

Add VCs here after you verify them. Safe to present portfolio companies without re-verifying
unless you have reason to suspect changes.

### EXAMPLE_CLEAN_VC ✅ CLEAN
- US private equity, no excluded-region office
- **Portfolio examples:** ExampleCleanPortfolioCo

---

## Sovereign Wealth Funds — Default Rule

Unless your filter specifically covers them, most sovereign wealth funds are NOT triggered
by the geographic affiliation filter. The filter targets direct corporate/VC affiliation,
not passive national-fund investment.

Configure your sovereign-fund policy in `filters.yaml` → `geo_affiliation_exclusion`.

---

## How to Check a New VC

When you encounter a VC you haven't verified:

1. **Quick search:** `"[VC name] [excluded region] office"` and `"[VC name] [excluded region] portfolio"`
2. **Crunchbase:** Check their office locations on the About page
3. **Wikipedia:** Office locations usually listed
4. **Their own website:** Look for "Offices" or "Contact" page

**Default if uncertain:** Skip. It's better to miss a clean opportunity than to surface
a potentially excluded one and rely on the Sonnet resolver to catch it.

---

## Update Protocol

When verifying a new VC during a session:
- If clean, add to CLEAN-VERIFIED section with portfolio examples
- If tripped, add to KNOWN TRIPPED section with reason
- If ambiguous, add to WATCH LIST with action item

Do not remove entries — this file is append-mostly. The purpose is persistent memory
across sessions.

---

## Note on Acquisition Cases

Companies sometimes acquire excluded-region-founded firms via fire-sale or bankruptcy. If
the acquisition is years-removed from current operations and the current company has no
office, investor, or government presence in the excluded region, this does NOT trigger the
filter under strict reading. Document the research conclusion when you make this judgment.
