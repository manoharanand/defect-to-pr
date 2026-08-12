---
id: unhandled-deserialization-error
title: Unhandled error deserializing external payload
category: correctness
severity: medium
log_signatures:
  - "(?i)JsonParseException|JsonMappingException|MismatchedInputException"
  - "(?i)Unrecognized field \".*\""
  - "(?i)json\\.decoder\\.JSONDecodeError"
  - "(?i)unexpected token .* in JSON"
symptoms:
  - "failure appears right after an upstream service deploy or schema change"
  - "error only on a subset of messages/requests (the ones with the new/changed shape)"
  - "raw payload is visible in the log right before the stack trace"
root_causes:
  - "the deserializer assumes a strict schema and a producer added, removed, or
    renamed a field without a compatibility window"
  - "no validation/error boundary between 'received bytes' and 'typed object' —
    a malformed payload takes down the whole request instead of being rejected
    cleanly"
canonical_fix: "deserialize defensively: tolerate unknown fields, validate required
  fields explicitly with a clear error, and isolate the parse failure so it doesn't
  crash unrelated processing in the same batch/request"
anti_patterns:
  - "catching the exception and returning null downstream consumers don't check for"
  - "turning off all schema validation instead of scoping tolerance to the fields
    that are genuinely allowed to vary"
validation: "test deserialization against a payload with an added unknown field and
  a payload missing a required field; assert the former succeeds and the latter
  raises a specific, actionable error"
tags: [deserialization, json, schema, jackson, contract]
confidence_hint: 0.75
---

## Diagnosis

Distinguish "the payload is genuinely invalid" from "the payload is valid but
different from what the deserializer expects." Most incidents in this pattern are
the latter — an additive, backward-compatible producer change breaking a strict
consumer.

### Before

```java
ObjectMapper mapper = new ObjectMapper(); // default: fails on unknown properties
Event event = mapper.readValue(payload, Event.class);
```

### After

```java
ObjectMapper mapper = new ObjectMapper()
    .configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);
try {
    Event event = mapper.readValue(payload, Event.class);
} catch (JsonProcessingException e) {
    throw new InvalidEventPayloadException(eventId, redactedPayloadSummary, e);
}
```
