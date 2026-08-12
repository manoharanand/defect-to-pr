# Root cause analysis playbook

Used in Stage 5 of the defect-resolver pipeline. This is a method, not a
template to fill in mechanically -- apply the steps in order, and stop
early if a step can't be completed with real evidence.

## 1. Build a timeline

Lay out what happened, in order, using only things you can point to:
- Ticket-reported symptom and when it was first observed (ticket fields).
- The incident window from Stage 3's log correlation.
- Each relevant log event, in order, with its line number.
- Any deploy/config-change context the ticket or comments mention.

A timeline entry without a source (log line, ticket field, comment) doesn't
belong in the timeline -- it belongs in "hypotheses" (see step 6).

## 2. Separate symptom from cause

The symptom is what the user/reporter observed (a 500 error, a wrong total,
a hung request). The cause is why the code produced that observable
behavior. Write both down separately and explicitly -- conflating them is
the most common way an RCA ends up shallow ("it throws a NullPointerException"
is a symptom restated, not a cause; "the code dereferences a field that's
null for orders predating a feature launch, with no guard" is a cause).

## 3. Trace the failing frame to the owning code path

Using the exception cluster's frames from Stage 3 (top of stack = where the
failure surfaced, not necessarily where the defect lives), walk up the call
chain to find where the actual decision was made that led to the failure.
Cross-reference against `tools/repo_mapper.py`'s output from Stage 7 to
confirm you're pointing at code the mapped repo actually owns -- if the
frame you're focused on lands in the `unmapped` bucket (a third-party or
framework frame), keep walking until you reach a frame inside a registered
prefix.

## 4. Check whether the KB pattern's preconditions actually hold

If Stage 4 returned a grounding pattern, don't assume it applies just
because the log signature matched -- matching a signature means "worth
checking," not "confirmed." Re-read the pattern's `root_causes` and check
each one against what you actually see in the code and logs for this
specific defect. A pattern match with unconfirmed preconditions is grounds
for a `hypothesis`, not a `root_cause`.

If Stage 4 returned nothing, this step is skipped -- say so in the RCA, and
cap confidence accordingly (see step 7).

## 5. Identify blast radius

Answer concretely:
- Which callers/code paths hit the failing function?
- Is this data-dependent (only certain records/inputs trigger it) or
  universal?
- Does the fix's `change_type` (fix/guard/test/config/revert) affect
  behavior for cases that were *not* failing? If a guard changes behavior
  for already-working inputs, that's a risk to flag explicitly, not a
  free side effect.

## 6. Enumerate what evidence would falsify the hypothesis

For every claim not backed by a log line, ticket field, or confirmed KB
precondition, state what additional evidence (a specific log query, a repro
attempt, a code read) would prove or disprove it. This is what keeps a
`hypothesis` honestly labeled as one instead of quietly becoming a
`root_cause` because it sounds plausible. If a hypothesis can't be
falsified with anything realistically obtainable, say that plainly too --
it's still a hypothesis, and the remediation plan (Stage 6) should reflect
lower confidence and higher risk for anything built on it.

## 7. Confidence

Score `rca.json`'s `confidence` (0-1) down from 1.0 for each of:
- No KB pattern matched (Stage 4 came up empty): cap at 0.6.
- Root cause is a `hypothesis`, not corroborated: cap at 0.5.
- Frame trace didn't reach inside a mapped repo (still ambiguous which
  repo/team owns the fix): cap at 0.4.
- Ticket sufficiency score (Stage 2) was `needs_context` rather than a
  clean `sufficient`: subtract 0.1.

These caps compound (take the minimum, don't just subtract everything) --
the point is that confidence should read as genuinely calibrated, not as a
number chosen to look thorough.
