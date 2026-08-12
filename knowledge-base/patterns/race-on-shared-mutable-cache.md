---
id: race-on-shared-mutable-cache
title: Race condition on a shared mutable in-process cache
category: concurrency
severity: high
log_signatures:
  - "(?i)ConcurrentModificationException"
  - "(?i)stale (value|entry) (returned|served) from cache"
  - "(?i)cache (corruption|inconsistency) detected"
symptoms:
  - "intermittent wrong data returned under concurrent load, not reproducible
    single-threaded"
  - "occasional ConcurrentModificationException or crash under load testing but not
    in dev"
  - "cached value doesn't reflect a very recent write (stale read) under contention"
root_causes:
  - "a plain HashMap/dict used as a cache is read and written from multiple threads
    without synchronization"
  - "check-then-act on the cache (get, compute if absent, put) is not atomic,
    so two threads both compute and one write clobbers the other or duplicates work"
  - "an iterator over the cache is invalidated by a concurrent write"
canonical_fix: "use a concurrency-safe cache structure (e.g. ConcurrentHashMap with
  computeIfAbsent, or a proper caching library) so check-then-act is atomic, instead
  of a plain map plus ad hoc external locking that's easy to get wrong or forget"
anti_patterns:
  - "synchronizing only the read or only the write, not the check-then-act sequence"
  - "adding a global lock around the whole cache that serializes all access and
    reintroduces the throughput problem the cache existed to solve"
validation: "a concurrency test that hammers get-or-compute from many threads and
  asserts the computation ran exactly once per key and no exception was thrown"
tags: [concurrency, race-condition, cache, thread-safety]
confidence_hint: 0.75
---

## Diagnosis

Confirm this is check-then-act, not just an unsynchronized single operation — the
usual shape is "look up key, if absent compute and store it," which needs atomicity
across both the lookup and the store, not just around each individually.

### Before

```java
private final Map<String, Rate> rateCache = new HashMap<>();

public Rate getRate(String key) {
    Rate rate = rateCache.get(key);
    if (rate == null) {
        rate = fetchRateFromUpstream(key); // expensive, and can run twice
        rateCache.put(key, rate);
    }
    return rate;
}
```

### After

```java
private final ConcurrentMap<String, Rate> rateCache = new ConcurrentHashMap<>();

public Rate getRate(String key) {
    return rateCache.computeIfAbsent(key, this::fetchRateFromUpstream);
}
```
