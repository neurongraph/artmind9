---
name: artmind-search
description: Answer a question from the artmind vaults on this machine while working in a project folder, outside any vault. Lists the vaults, asks each one read-only (one sub-agent per vault where the agent can start them), and answers side by side with (vault, document) citations. Use for questions the user's notes, documents or past work answer, such as "what did we promise Client A's suppliers last quarter?" or "find the deck we built for their procurement team".
audience: project
---

# artmind Search

You are working in a project folder, not in an artmind vault. The user's knowledge lives in
the artmind vaults on this machine. Use this skill when a question is about what those notes
and documents say: earlier promises, decisions, decks, meeting notes, people.

**You write nothing.** You only read the vaults, and you answer with citations. Never ingest,
update, curate or sync anything, and never change files in a vault.

This skill reaches a project folder through `artmind skills install` (it copies the skills
marked `audience: project`); that is not this skill's concern.

## 1. List the vaults

```bash
artmind vault list --compact
```

It works from any folder. Its `vaults` rows name each vault (`name`), its path (`vault`) and
`federation` (false means the user left it out of questions like this one). Use the rows with
`federation: true`. None → tell the user there is no vault to search, and stop.

A row whose `health` is `missing-dir` is not on this machine: name it in the answer, and do not
ask it.

## 2. Ask each vault

**Where you can start sub-agents** (Claude Code, opencode): start one per vault, all in
parallel, with the contract in the artmind-query skill's `references/federated-subagent.md`,
filled with that row's `name`, `vault` path and the question. On opencode, launch the
`artmind-vault-reader` subagent with the vault's name, path and the question instead.

**Where you cannot**, ask each vault yourself, one at a time. Start every command with the
vault's path:

```bash
ARTMIND_VAULT=<path> artmind query orient --compact
ARTMIND_VAULT=<path> artmind query survey "<the question's terms>" --domain <d> --shape brief --compact
```

Keep to `--shape brief` until one vault's result is worth opening further, and open that vault
only. Run `artmind query ...` commands only. Never `cd` into a vault: the prefix selects it.

## 3. Answer

- One section per vault, side by side. Never one blended list.
- Every claim cites (vault, document id, title). Document ids and names can repeat across
  vaults, so the vault is part of every citation.
- Where two vaults disagree, say so and show both.
- A vault that found nothing gets one line saying so. When no vault found anything, say that
  plainly; do not answer from general knowledge.
- To go deeper, run the command yourself with the same prefix:
  `ARTMIND_VAULT=<path> artmind query <command> ... --compact`.
