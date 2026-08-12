---
id: off-by-one-pagination
title: Off-by-one error in pagination boundaries
category: correctness
severity: medium
log_signatures:
  - "(?i)duplicate (key|row|record) .* page"
  - "(?i)IndexOutOfBoundsException.*page"
  - "(?i)missing (record|row)s? (on|between) page"
symptoms:
  - "the last item of page N is the same as the first item of page N+1 (duplicates)"
  - "or: one record is silently skipped between pages (gap)"
  - "total count from paginated iteration doesn't match the known total row count"
root_causes:
  - "offset computed as page * pageSize instead of (page - 1) * pageSize, or vice
    versa, mismatched with a 0- vs 1-indexed page parameter"
  - "boundary condition uses < instead of <= (or the reverse) when comparing offset
    to total count"
  - "limit/offset window recomputed inconsistently between the count query and the
    fetch query"
canonical_fix: "make the page-index convention explicit (document 0- vs 1-indexed),
  compute offset in exactly one place, and add a boundary test asserting the full
  ordered set reconstructed from all pages equals the unpaginated set with no
  duplicates and no gaps"
anti_patterns:
  - "papering over duplicates by de-duplicating on the client instead of fixing the
    offset math"
  - "fixing the boundary for one caller's page-index convention while leaving
    another caller passing the opposite convention"
validation: "iterate all pages against a fixture with a known record count and
  assert the reconstructed set has exactly that many unique, ordered records"
tags: [pagination, off-by-one, offset, limit]
confidence_hint: 0.7
---

## Diagnosis

Reconstruct the full paginated walk against a known-size fixture. If you see
duplicates at page boundaries, the offset advances by too little; if you see gaps,
by too much. Check both the page-index convention (0- vs 1-indexed) and where the
offset is computed relative to the total-count query.

### Before

```python
def get_page(page: int, page_size: int):
    # page is 1-indexed, but offset math assumes 0-indexed -> duplicates row 0
    offset = page * page_size
    return db.query(sql, limit=page_size, offset=offset - page_size)
```

### After

```python
def get_page(page: int, page_size: int):
    if page < 1:
        raise ValueError("page is 1-indexed; got %r" % page)
    offset = (page - 1) * page_size
    return db.query(sql, limit=page_size, offset=offset)
```
