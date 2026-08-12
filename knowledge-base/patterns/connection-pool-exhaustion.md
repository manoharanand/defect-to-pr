---
id: connection-pool-exhaustion
title: Database/HTTP connection pool exhaustion
category: reliability
severity: high
log_signatures:
  - "(?i)timeout waiting for (idle )?connection"
  - "(?i)connection pool.*exhausted"
  - "HikariPool-\\d+ - Connection is not available, request timed out"
  - "(?i)could not get a resource from the pool"
symptoms:
  - "latency climbs gradually then requests start timing out in bursts"
  - "errors cluster around peak traffic or after a slow downstream dependency"
  - "restarting the service temporarily clears the errors"
root_causes:
  - "connections are checked out but never returned/closed on an exception path"
  - "pool max size is undersized relative to concurrent request volume"
  - "a slow query or slow downstream call holds a connection far longer than typical"
canonical_fix: "ensure connections are released in a finally/try-with-resources on
  every code path, and size the pool against measured concurrency, not guesswork"
anti_patterns:
  - "bumping pool size without finding the leak first (masks the bug, delays the outage)"
  - "adding a global catch that closes the connection but re-throws, missing other leak sites"
validation: "a test that forces the exception path and asserts the connection is
  returned to the pool (pool active count returns to baseline)"
tags: [connection-pool, database, hikari, resource-leak, timeout]
confidence_hint: 0.8
---

## Diagnosis

Pool exhaustion is a symptom, not a root cause — the real question is why
connections aren't coming back. Check every acquisition site for a code path
(exception, early return) that skips the release.

### Before

```java
Connection conn = dataSource.getConnection();
PreparedStatement stmt = conn.prepareStatement(sql);
ResultSet rs = stmt.executeQuery();
processResults(rs); // throws on malformed row -> conn never closed
conn.close();
```

### After

```java
try (Connection conn = dataSource.getConnection();
     PreparedStatement stmt = conn.prepareStatement(sql);
     ResultSet rs = stmt.executeQuery()) {
    processResults(rs);
}
```
