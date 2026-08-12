---
id: null-dereference-on-optional-field
title: Null dereference on an optional/nullable field
category: correctness
severity: high
log_signatures:
  - "NullPointerException"
  - "Cannot invoke \".*\" because .* is null"
  - "Cannot read propert(y|ies) of (null|undefined)"
symptoms:
  - "crash or 500 immediately after reading a field that is sometimes absent"
  - "failure only reproduces for a subset of records (the ones missing the field)"
  - "stack trace bottoms out in a getter or a chained method call"
root_causes:
  - "a field populated by an upstream system, a partial DB migration, or an optional
    API response is dereferenced without a null check"
  - "an Optional/nullable type was unwrapped with .get() or non-null access instead
    of a guarded read"
canonical_fix: "guard the access with a null/Optional check and either supply a
  default, short-circuit, or raise a domain-specific error with context, instead of
  letting the NPE/TypeError propagate"
anti_patterns:
  - "wrapping the whole method in a blanket try/catch that swallows the NPE"
  - "adding a null check but silently continuing with wrong business behavior"
validation: "add a unit test that constructs the object with the field unset and
  asserts the guarded code path (default value or explicit error), not a crash"
tags: [npe, null-safety, optional, java, javascript]
confidence_hint: 0.85
---

## Diagnosis

The failing frame dereferences a field that is legitimately optional somewhere
upstream (a partial payload, a not-yet-migrated row, a feature flag gating whether
the field is populated). The fix is never "catch the exception" — it's to make the
absence of the field an explicit, handled case.

### Before

```java
public BigDecimal applyDiscount(Order order) {
    // order.getPromotion() is null for orders placed before promotions existed
    return order.getPromotion().getDiscountAmount();
}
```

### After

```java
public BigDecimal applyDiscount(Order order) {
    Promotion promotion = order.getPromotion();
    if (promotion == null) {
        return BigDecimal.ZERO;
    }
    return promotion.getDiscountAmount();
}
```
