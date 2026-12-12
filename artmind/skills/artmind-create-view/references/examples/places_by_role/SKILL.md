---
name: places_by_role
description: Use for "where did X go" questions on a domain whose schema declares roles. Reads the where role, not one named predicate.
---

# places_by_role

## When to use / when not to

Use when the user asks which places a person's trips or visits reached. Not for dates
(use `query happenings`).

## Output

One row per place: `_id`, `place`, `trips` (distinct trips of the person there).

## Presenting the answer

Pass `rendered` through. Say "the documents state" for these rows; inferred facts are left out.

## Known limits

Reads relationships by role (`who`, `where`), so every predicate that carries the role counts.
