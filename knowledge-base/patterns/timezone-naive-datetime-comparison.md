---
id: timezone-naive-datetime-comparison
title: Timezone-naive datetime compared against timezone-aware value
category: correctness
severity: medium
log_signatures:
  - "(?i)can't compare offset-naive and offset-aware datetimes"
  - "(?i)TypeError.*datetime.*offset"
  - "(?i)off by (one|1) hour"
  - "(?i)off by (one|1) day"
symptoms:
  - "crash with a naive/aware comparison TypeError, or worse: no crash but wrong
    results near midnight or a DST boundary"
  - "bug reports cluster around a specific timezone's users or around DST
    transition dates"
  - "values look correct in a test environment set to UTC but wrong in production
    with a local timezone default"
root_causes:
  - "one code path parses a timestamp with no timezone info (naive) while another
    path attaches UTC or local tz (aware), and they're later compared or subtracted"
  - "a datetime is stored/compared using server-local time instead of UTC, so
    behavior depends on the deploy environment's TZ setting"
canonical_fix: "standardize on timezone-aware UTC datetimes everywhere internally;
  convert to a specific timezone only at the display/formatting boundary, never for
  storage or comparison"
anti_patterns:
  - "stripping timezone info to make the comparison 'work' — this fixes the crash
    and reintroduces the silent wrong-answer bug"
  - "fixing the comparison at one call site while the underlying naive datetime is
    still produced and consumed elsewhere"
validation: "a test that compares timestamps across a DST transition and across two
  different server TZ settings, asserting identical results in both"
tags: [datetime, timezone, dst, utc]
confidence_hint: 0.7
---

## Diagnosis

Find where the naive datetime originates (usually `datetime.now()` or a parse
without an explicit offset) and make it aware at the source, not at the comparison
site. Internal representation should always be UTC-aware.

### Before

```python
def is_expired(expires_at: datetime) -> bool:
    now = datetime.now()  # naive, uses server-local timezone
    return now > expires_at  # expires_at is UTC-aware -> TypeError or wrong result
```

### After

```python
def is_expired(expires_at: datetime) -> bool:
    now = datetime.now(timezone.utc)
    return now > expires_at
```
