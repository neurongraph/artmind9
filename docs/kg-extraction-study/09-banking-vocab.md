# 09 — Vocabulary proposal pass on the banking corpus

2026-12-09. Experiment only; nothing committed, nothing ingested. The banking corpus is public
(`/Users/surjitdas/artmind_vaults/banking_corpus`), so names appear here.

**Vocabulary:** `/private/tmp/claude-501/s/311251224071/scratchpad/banking_vocab.json` (659 entries,
df ≥ 2, closed-task shape). Beside it: `banking_vocab.<domain>.json` (one per domain, with only the
classes that domain's schema declares), `banking_vocab.all.json` (all 1,228 groups with df),
`banking_vocab_raw/` (the 19 raw answers), and `vocab_eval.json` / `vocab_eval_df1.json` (the lists
behind the numbers below).

## What was run

`scripts/vocab_propose_banking.py`: the brain01 proposal pass (`vocab_propose.py`, note 06) with
paths and settings as arguments, no narrator and no kin groups (emitted as `null` / `[]`). Grouping
is unchanged: union-find over same-class shared forms (3+ characters), df by plain text search over
all 63 documents, keep df ≥ 2. The first-name + surname-initial rule is still there and touched
nothing (banking has no PERSON class).

- **Documents:** the 63 staged documents (`.artmind/data/kg/<domain>/*/document.json` gives the
  domain and the vault source path), all `.md` sources in the vault, read read-only with the
  frontmatter stripped.
- **Per domain, not the union of classes.** Each of the 8 `banking.*` schemas has its own 13–19
  named classes, about 60 in the union, and most classes belong to one domain (POLICY only in
  policy, SYSTEM_APPLICATION only in organization). The closed task links each chunk against its own
  domain's classes, so batches are built within one domain and prompted with that domain's named
  classes; a union prompt would be four times longer and would let the model file things under
  classes the chunk's domain does not have. Grouping and df still run over the whole corpus, so a
  product named in policy and product documents merges. Each entry carries `domains` (ignored by
  `closed_task.py`).
- **Batches:** 45,000 characters (banking documents are 5–36k characters each; the brain01 default of
  8,000 gave 56 calls, one document each). 19 calls, 2–6 documents each, 724k prompt characters.
- **Model:** `claude-haiku-5-5` (`resolve_llm_model(load_env())` under `ARTMIND_VAULT=banking_corpus`,
  provider ibm_ica), temperature dropped after the first refusal. 4 workers, **288 s** wall time.

## Counts

| Stage | Count |
|---|---|
| Things proposed (19 answers) | 1,518 (cases batch: 7; others 32–144) |
| Groups after union-find | 1,228 |
| df ≥ 1 | 1,227 |
| **Kept, df ≥ 2** | **659** |
| Happening types kept (7 occasion classes) | 24 (TRANSACTION 11, INCIDENT_EVENT 4, SAR 3, GOVERNANCE_DECISION 3, others 1) |

Kept per class (56 classes): ROLE_ACTOR 47, TEMPLATE_VARIABLE 32, BUSINESS_RULE 31, PROCESS_STEP 31,
RISK_METRIC 30, METRIC_TARGET 29, CONTROL_MEASURE 29, ORGANIZATIONAL_UNIT 28, RISK_CATEGORY 25,
ROLE_RESPONSIBILITY 21, BANKING_CONCEPT 18, ROLE_PERSON 17, POLICY_PROVISION 17, DECISION_POINT 17,
REGULATORY_REFERENCE 15, SYSTEM_APPLICATION 14, NOTIFICATION_CONTACT 14, DEPARTMENT 14, FRAUD_ALERT 13,
FEE 13, COMMUNICATION_TEMPLATE 10, PRODUCT_FEATURE 10, PRODUCT 9, POLICY 8, … (the rest ≤ 9).
Per-domain files: cases 57, communications 122, organization 191, policy 182, products 108,
reference 105, risk_governance 132, sop_guides 189.

## Quality against the graph staging

No reviewed vocabulary exists, so the reference is today's staged entities (`scripts/vocab_vs_staging.py`,
read-only): 7,073 named-class keys (class + normalised canonical name, across domains; forms = name +
aliases), of which **701 are observed in 2+ documents**. A vocabulary entry matches a graph key when
they share a form.

That reference is weak. **202 of the 701** recur only inside one version family (a policy and its
`_v2`/`_v3`, the three interest-rate schedules), and many are descriptive names the pipeline coined
("Complaint Receipt via Email", "Polite Decline of Compensation"; 134 of 135 recurring
POLICY_PROVISION keys). So a second reference keeps only the **485 text-grounded** keys, those with a
form that occurs in the text of 2+ documents.

| Measure | df ≥ 2 (659) | df ≥ 1 (1,227) |
|---|---|---|
| Recall, 701 recurring graph keys, any class | 0.548 | 0.558 |
| Recall, same class | 0.418 | 0.427 |
| **Recall, 485 text-grounded keys, any class** | **0.777** | 0.788 |
| Recall, text-grounded, same class | 0.596 | 0.604 |
| Precision: entry matches some graph key | 0.892 | 0.720 |
| Precision: matches a graph key of its class | 0.731 | 0.606 |
| **Precision on reading** (60 random entries, seed 9) | **47/60 = 0.78** | — |

df ≥ 1 buys one point of recall for twice the entries: keep df ≥ 2.

Text-grounded recall by class is high for the named things (REGULATORY_REFERENCE 10/10, AML_SCREENING
10/10, ROLE_PERSON 9/9, POLICY 13/14, PROCESS 13/14, DEPARTMENT 15/16, ORGANIZATIONAL_UNIT 31/39,
PRODUCT 16/20, SYSTEM_APPLICATION 9/13) and low for the classes whose instances are described rather
than named: CONTROL_MEASURE 8/25, RISK_CATEGORY 17/32, POLICY_PROVISION 1/8, COMMUNICATION_TEMPLATE 0/4.
The 13 wrong entries in the reading sample: 6 generic nouns, 3 wrong aliases, 3 forced or wrong
classes, 1 split.

The 108 missed text-grounded keys are mostly generic nouns the prompt told the model to leave out
("All Staff", "Management", "Complaint", "Savings Account", "Identity Document", "High-Risk Customer").
The real misses:

- **The bank itself.** "FirstUK Bank" (in 56 of 63 documents) is never its own entry, only part of
  other names ("FirstUK Bank Mobile App"). It is the banking equivalent of the journal's author.
- Named things missed: Open Banking API, Mortgage Underwriting, Business Account, Access Control
  Policy, Company Secretary, Biometric Authentication, the Call Centre Script Guide and Email Template
  Suite.
- The cases batch (4 short case documents, one call) proposed only 7 things.

## Error kinds

**Over-merges from union-find over a shared form.** Every one of these came from one bad form:

- *Deictic forms.* Two POLICY proposals in one answer each listed "this policy", so the **Anti-Money
  Laundering Policy** absorbed the **Complaint Handling Policy** (aliases now include `COM-POL-006`
  and "Complaint Handling Policy").
- *Values as forms.* 122 aliases in 56 entries are amounts, rates or ranges ("4.50%", "£0–£10,000",
  "£15 (first card free)"). "4.50%" and "Tier 1" merged **Residential Mortgage Fixed 2-Year Rate
  (<60% LTV)** with the **SmartSaver Tier 1** rate.
- *A container listed as a form.* One DEPARTMENT proposal gave "Board Risk Committee" as a form of
  **Board of Directors**, so the two merged. One DEPARTMENT proposal gave "Head of Compliance" as a
  form of **Compliance**, so the department carries its head's title.
- *Regulator and its rulebook:* Prudential Regulation Authority ← "PRA Rulebook"; Financial Conduct
  Authority ← "FCA Handbook".
- *Generic template forms:* TEMPLATE_VARIABLE **Payment Amount** ← "Amount", which matches 15 graph
  keys.

**Cross-class duplicates.** 172 forms sit under two or more classes. 111 of these are **only across
schemas**: the same thing under each domain's own class (DEPARTMENT in risk_governance vs
ORGANIZATIONAL_UNIT in organization, ROLE_PERSON vs EMPLOYEE, INTEREST_RATE_TIER vs RATE_ENTRY,
POLICY vs BUSINESS_RULE, 9 times). This is a schema fact, not a proposal error, and the per-domain
files keep them apart. **61 are within one schema**, which is the brain01 college problem again:

- Head of Compliance under ROLE_PERSON, ROLE_RESPONSIBILITY, ROLE_ACTOR and EMPLOYEE, and inside
  DEPARTMENT Compliance.
- Fraud Detection Engine under SYSTEM_APPLICATION, CONTROL_MEASURE, FRAUD_ALERT and ROLE_ACTOR.
- Current Account / SmartSaver under PRODUCT, ACCOUNT and BANKING_CONCEPT; Debit Card under CARD and PRODUCT.
- Online Banking under PRODUCT, PRODUCT_FEATURE and SYSTEM_APPLICATION (as an IBP alias).
- Sanctions lists (OFAC, HMT, EU, UN) under REGULATORY_REFERENCE and as aliases of AML_SCREENING
  "AML Screening".
- Enhanced Due Diligence under KYC_VERIFICATION, COMPLIANCE_CHECKPOINT and CONTROL_MEASURE.
- Account Takeover under FRAUD_ALERT, RISK_CATEGORY and WARNING_SIGN.

**Forced classes.** When a domain's schema lacks the right class, the model files the thing under
the nearest one rather than leaving it out. The organization domain has no POLICY class, so the
Operational Risk, Privacy and Fraud policies became BUSINESS_RULE. The FCA became ORGANIZATIONAL_UNIT,
the Card Replacement Fee became METRIC_TARGET, and the Account Management System became ROLE_ACTOR.

**Splits** (34 flagged; about half are artefacts of broad graph aliases). The real ones:

- Fraud Policy (`policy_fraud`) vs Fraud Prevention Policy (`FRAUD-POL-007`): one document.
- Board Risk Committee vs Risk Committee: 145 vs ~20 mentions, the short form of the same committee.
- Fixed Rate Bonds vs Fixed-Rate Bond: the hyphen survives `norm`, and the plural differs.
- Exception Handling SOP vs Exception Handling Guide.

**Acronym expansions.** There were few wrong expansions; most suspects are wrong merges. The 14
flagged:

- Merges: AML Screening ← HMT, OFAC, PEP; Bank Transfer ← BACS, FPS; Data Encryption ← HTTPS.
- Account Management System ← PPS: PPS is the Payment Processing System.
- Combined aliases: "CRO/CFO/CEO" on Chief Risk Officer, "CTO/CRO" on CTO.
- Real expansions are good: IBP, MBA, AMS, FDE, PPS, DMS, CRM, RRS, POCA, EDD, DDIC, NCA, each with
  its code (`IBP-001`, `AML-POL-002`, `SAV-001`).

**Generic nouns kept.** These are mostly df-inflated through a generic form: Account (df 55,
"accounts", `public.accounts`), Customer (57), Product (36), template variables Rate (36), Days (46)
and Amount, SEVERITY_LEVEL Medium (16), PROCESS_STEP Payment Processing (14). Only three names are
fully lower case ("patch", "peer review", "#operations-channel").

**Other noise:**

- Wiki-link aliases (`[[policy_aml]]`, 15). They are harmless as forms, but they are document links,
  not names.
- Section headings as names ("SCENARIO 3: Failed Transaction", "Step 7: Cancel Standing Order").
- Test-data people: James Wilson appears as both a CUSTOMER and an EMPLOYEE ("Head of Risk" and
  "Head of Internal Audit", as the corpus itself says).

## What a reviewer would need to fix

1. **Grouping guards** (code, before review): drop deictic forms ("this policy", "the bank"), value
   forms (amounts, rates, ranges, bare tier labels) and wiki-links from union-find keys, and make the
   hyphen/plural part of normalisation. This removes the worst over-merges without reading.
2. **Add the institution** as one entry (FirstUK Bank, ORGANIZATIONAL_UNIT), as the journal adds the
   narrator.
3. **Resolve the 61 within-schema cross-class duplicates.** Pick one class each: roles under
   ROLE_PERSON/ROLE_ACTOR, systems under SYSTEM_APPLICATION, products under PRODUCT. A rule-based
   first pass is possible: per schema, a class-precedence list for the overlapping pairs.
4. **Split the few over-merges:** AML vs Complaint policy, Board vs Board Risk Committee, Compliance vs
   Head of Compliance, PRA vs PRA Rulebook, FCA vs FCA Handbook, sanctions lists vs AML Screening, and
   the mortgage rate vs the SmartSaver tier.
5. **Merge the splits:** Fraud Policy = Fraud Prevention Policy, Risk Committee = Board Risk Committee,
   Fixed Rate Bond(s), Exception Handling SOP = Guide.
6. **Delete generic entries:** Account, Customer, Product, Rate, Days, Amount, Medium.
7. **Decide on described classes.** POLICY_PROVISION, CONTROL_MEASURE, RISK_CATEGORY, PROCESS_STEP and
   TEMPLATE_VARIABLE hold things that are described rather than named. Should the vocabulary carry
   them at all, or should the closed task leave them to NEW? Recall there is low, and the graph's own
   keys for them are mostly coined names that recur only across document versions.

A reviewer's pass over 659 entries is roughly an hour. Items 1 and 2 are code, and item 3 is mostly
mechanical.

## For the banking pilot

- **Load per domain.** `closed_task.py` does not filter candidates by the chunk's schema, so use
  `banking_vocab.<domain>.json`, not the union file, or a policy chunk will be offered
  ORGANIZATIONAL_UNIT and DEPARTMENT entries its schema does not declare.
- **Same proposal, two arms.** The closed-task arm with this vocabulary would run on the unreviewed
  proposal, as arm C does on brain01. Fixes 1–2 above could be applied by a re-run of the grouping
  step alone: answers are cached in `banking_vocab_raw/`, so no LLM calls are needed.
