# COMPANY_WATCH_LIST_EXAMPLE.md

> **Purpose:** Tracks companies you have been in contact with or applied to.
> Used by the digest to suppress re-surfacing of companies already in your active pipeline.
>
> Add your own entries. The format is:
> `Company: <Status> — <Notes>`

---

## Active Pipeline

- **ExampleCo1**: First-round screen scheduled — Implementation Engineer role
- **ExampleCo2**: Applied April 28, 2026 — awaiting response

---

## Closed — Applied

- **ExampleCo3**: Applied April 15 — no response after 3 weeks; archived
- **ExampleCo4**: Applied, auto-rejected by ATS — likely years-of-experience filter

---

## Closed — Not Applying

- **ExampleCo5**: Skipped — geographic affiliation exclusion triggered
- **ExampleCo6**: Skipped — role required 5+ years PM experience (hard gate)

---

## Add to `filters.yaml`

When a company moves to "Closed — Applied" or "Closed — Not Applying", add it to the
`seen_companies` list in `filters.yaml` so the pipeline suppresses future matches:

```yaml
seen_companies:
  - ExampleCo3
  - ExampleCo4
  - ExampleCo5
  - ExampleCo6
```
