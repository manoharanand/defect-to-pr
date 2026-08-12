---
id: retry-storm-without-backoff
title: Retry storm without backoff amplifying an outage
category: reliability
severity: critical
log_signatures:
  - "(?i)retry(ing)? attempt \\d+ of \\d+"
  - "(?i)circuit breaker (open|tripped)"
  - "(?i)429 Too Many Requests"
  - "(?i)request rate exceeded"
symptoms:
  - "traffic to a dependency spikes sharply right after that dependency starts
    erroring, well above normal baseline"
  - "outage duration is much longer than the triggering incident, and recovery is
    slow/flappy even after the root dependency is healthy again"
  - "logs show tight, immediate retry loops with no growing delay between attempts"
root_causes:
  - "a client retries on failure with a fixed, short delay (or no delay) and no cap
    on attempts, so a brief blip multiplies into sustained overload"
  - "retries are not jittered, so many clients retry in lockstep and re-hit the
    dependency at the same instant, defeating any backoff"
  - "no circuit breaker, so retries continue at full volume even once it's clear
    the dependency is down, rather than backing off entirely for a cooldown window"
canonical_fix: "exponential backoff with jitter, a hard cap on attempts, and a
  circuit breaker that stops calling entirely for a cooldown period once failure
  rate crosses a threshold"
anti_patterns:
  - "increasing the retry count 'to be more resilient' without adding backoff —
    this makes storms worse, not better"
  - "adding backoff only at the top-level caller while an inner client the caller
    wraps also retries independently, multiplying total attempts"
validation: "a test that simulates a failing dependency and asserts the client's
  attempt timestamps grow with backoff, stay under a max attempt count, and stop
  entirely once the circuit opens"
tags: [retry, backoff, circuit-breaker, cascading-failure, resilience]
confidence_hint: 0.8
---

## Diagnosis

Look at attempt timestamps, not just attempt counts. Fixed-delay or no-delay
retries are the signature; the fix must add both backoff growth and jitter, plus
an upper bound so the system gives up and degrades gracefully instead of retrying
forever.

### Before

```python
def call_with_retry(fn, max_attempts=10):
    for attempt in range(max_attempts):
        try:
            return fn()
        except TransientError:
            time.sleep(0.1)  # fixed delay, no jitter, no cap on total attempts
    raise
```

### After

```python
def call_with_retry(fn, max_attempts=5, base_delay=0.2, max_delay=5.0):
    for attempt in range(max_attempts):
        try:
            return fn()
        except TransientError:
            if attempt == max_attempts - 1:
                raise
            delay = min(max_delay, base_delay * (2 ** attempt))
            time.sleep(delay + random.uniform(0, delay * 0.1))
    raise
```
