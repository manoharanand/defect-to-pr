---
id: missing-timeout-on-downstream-call
title: Missing timeout on a downstream network call
category: reliability
severity: high
log_signatures:
  - "(?i)thread(s)? (blocked|stuck) (in|on) .*\\.(read|connect)"
  - "(?i)request queue (full|backed up)"
  - "(?i)health check timed out"
symptoms:
  - "a single slow/hanging downstream dependency causes total request queue backup
    upstream, not just slower responses"
  - "thread dump shows many threads blocked in a socket read against the same host"
  - "incident resolves the moment the downstream service recovers, with no deploy"
root_causes:
  - "an HTTP/RPC client is constructed with no read/connect timeout, so a hung
    downstream call blocks the calling thread indefinitely"
  - "default client timeout is effectively 'infinite' for the library in use, and
    nobody overrode it"
canonical_fix: "set an explicit, bounded timeout (connect and read separately) on
  every downstream client, sized to the dependency's real p99, and fail fast with a
  typed error the caller can handle instead of blocking"
anti_patterns:
  - "setting a very long timeout 'to be safe' — this delays failure without
    preventing the queue backup, it just makes the incident last longer"
  - "adding a timeout to only the new call site while other call sites to the same
    client remain unbounded"
validation: "a test using a deliberately slow/hanging stub server asserting the
  call fails with a timeout error within the configured bound, not indefinitely"
tags: [timeout, resilience, http-client, cascading-failure]
confidence_hint: 0.8
---

## Diagnosis

A single unbounded call site is enough to take down an otherwise healthy service
under load: threads pile up waiting on the hung dependency until the thread pool
is exhausted and unrelated requests can't get a thread at all. Look for the client
construction site, not just the call site.

### Before

```java
HttpClient client = HttpClient.newHttpClient(); // no connect/read timeout
HttpResponse<String> response = client.send(request, BodyHandlers.ofString());
```

### After

```java
HttpClient client = HttpClient.newBuilder()
    .connectTimeout(Duration.ofSeconds(2))
    .build();
HttpRequest request = baseRequest.timeout(Duration.ofSeconds(5)).build();
HttpResponse<String> response = client.send(request, BodyHandlers.ofString());
```
