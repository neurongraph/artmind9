# Baseline note format

A baseline note is plain markdown under the project's `_baseline/` folder. The harvest
(`artmind index-lite run`) reads two frontmatter keys and nothing else.

## The two stamps

| Key | Required | What it is |
|---|---|---|
| `_baseline_for` | yes | The note's path in the vault, relative to the vault root, e.g. `Research/clienta-q1/Supplier notes.md`. `.md` is added when missing. |
| `_baseline_project` | yes | The project's slug, e.g. `clienta-q1`. Provenance only. |

Any other `_baseline_*` key is ignored with a warning. Other keys (`client`, `period`, `tags`)
are ordinary note frontmatter: the harvest copies them with the note and does not read them.

A `_baseline_for` that is absolute, starts with `~`, holds `..`, or names `_Inbox/`,
`.artmind/` or `.git/` is refused: that note is not harvested, and the run says why.

## Example

```markdown
---
_baseline_for: Research/clienta-q1/Supplier notes.md
_baseline_project: clienta-q1
client: Client A
period: 2026-Q4
---

# Supplier notes

- Client A onboards about 40 new suppliers a quarter; each takes three weeks today.
- Their procurement lead wants the risk check before the contract, not after.
- The pilot uses the onboarding questionnaire as its first agent task (slide 12).

Source: the 2026-11-14 workshop with the procurement team.
```

## What each run does with it

The harvest records each note's content hash. A note it has already copied, unchanged since,
is left alone.

| The vault has | The harvest |
|---|---|
| no copy yet | copies it to `_Inbox/<note name>.md` |
| a copy (at its target or still in `_Inbox/`) not edited since the last harvest | replaces that copy in place |
| a copy the user edited | writes `_Inbox/<note name> (regenerated).md` beside it, marked `_regenerated_for`, and adds a `_regenerated` pointer to the edited copy; the candidate is never ingested, even if named, until the user merges it and deletes it |

So editing a note here after it was harvested is safe: the user's edits in the vault are never
overwritten.

## Privacy

A harvested note becomes a vault note: when the vault ingests it, its text goes to the
configured LLM provider like every other note. Do not put anything in a baseline note that
should not be in the vault. The project files you read reach whatever model runs you, the
coding agent: artmind does not choose it. To keep them local, run the agent on a local model.
