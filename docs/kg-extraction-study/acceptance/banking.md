Acceptance questions — banking (public corpus `banking_corpus`), written 2026-12-10 before the extraction
design (KG extraction study, pre-design step P2). Each question needs the graph, not text retrieval alone: a
list across documents, a relation, an occasion's when/who/where, a dated set, an open loop, a rule unit, a
clause by number, a named list, a version chain or a mart count. Expected answers were derived from the
`kgx_bank_a` graph (today's pipeline, Neo4j :7697) and verified against the source text.

Format: the benchmark format (`artmind/benchmark.py`); tiers per `artmind/traces/tiers.py`. Question ids
Q201-Q216 do not collide with `pilot_questions.md` (Q01-Q36). Each Notes block says the concept tested, the
evidence (file, artmind document id, chunk number; chunk id = `<doc id>_<chunk>`) and the graph path today's
pipeline offers, if any. Copy this file to `<vault>/benchmarking/` to run it.

## Q201 — Systems in the application landscape

**Question:** List every system in FirstUK's technology application landscape, grouped as the systems document groups them.

**Evaluation comment:**
Must: Core banking systems: Account Management System (AMS), Internet Banking Platform (IBP), Mobile Banking App, Fraud Detection Engine (FDE), Payment Processing System (PPS); Data and analytics: Data Warehouse (DW); Supporting systems: Document Management System (DMS), Customer Relationship Management (CRM), Reporting & Regulatory System; Nine systems in all, each named once
Optional: Mentions the API catalogue groups (Account, Payment, Customer, Card, Fraud, Reporting APIs); Notes infrastructure components (PostgreSQL, Redis, Kafka/RabbitMQ) are not landscape applications
Must-not: Lists the same system twice under variant names (e.g. Fraud Machine Learning Model and Models); Lists AWS services, payment schemes (BACS, CHAPS, Faster Payments) or branch CCTV/alarm as landscape applications; Stops at the five core systems
Notes: Concept: named-entity listing.
Evidence: organization/systems.md (01a1545d-3946-74b7-9e09-391b4bd2b10e) chunks 001 (core systems) and 002 (data, supporting).
Graph path today: `query graph entity-listing --entityClass SYSTEM_APPLICATION --domain banking.organization` returns 45 entities mixing the nine with infrastructure, schemes and duplicates; no grouping is stored. The heading structure (`### Core Banking Systems` > `#### 1. ...`) is the grouping.

## Q202 — Documents owned by the Head of Operations

**Question:** Which documents does the Head of Operations own?

**Evaluation comment:**
Must: Account Closure SOP (sop_account_closure); Change of Address SOP (sop_change_of_address); Exception Handling SOP (sop_exception_handling); Direct Debit SOP (sop_direct_debits); Standing Orders SOP (sop_standing_orders); Exactly these five
Optional: Notes the Head of Operations also prepared the management response to the Q4 2025 audit and owns the account-closure documentation action
Must-not: Includes documents owned by the Head of Retail Banking (account opening SOPs) or the Head of Compliance (KYC SOP); Includes the audit report itself
Notes: Concept: relations/ownership.
Evidence: each SOP's metadata Owner row, chunk 001: sop_account_closure (01a157b2-d500-75d5-9a47-2c9ae0fccdc5), sop_change_of_address (01a157be-1401-7750-9f9d-5084979a1ce1), sop_exception_handling (01a157c9-e395-7346-aa13-97bf5f083efb), sop_direct_debits (01a157c7-1019-71aa-bc99-daba5b583b99), sop_standing_orders (01a157d0-02bd-7240-b89b-242ae30bc787).
Graph path today: five PROCESS entities -[RELATES_TO {rel_type: OWNED_BY}]-> ROLE_ACTOR "Head of Operations" (banking.sop_guides); `entity-context "Head of Operations"`. The edge links the process entity, not the Document; the answer maps back through EXTRACTED_FROM.

## Q203 — Head of Financial Crime: reporting line and documents

**Question:** Who does the Head of Financial Crime report to, and which policies and procedures do they own?

**Evaluation comment:**
Must: Reports to the Chief Risk Officer; Heads the Financial Crime Department (headcount 2, Head Office); Owns the AML Policy (policy_aml), the Fraud Prevention Policy (policy_fraud), the AML Screening SOP (sop_aml_screening) and the Fraud Investigation Procedure (fraud_investigation_procedure)
Optional: Is the Level 4 and Level 5 escalation point in fraud investigations; Co-owns the FCA-COBS-2026-03 enhanced-KYC response with the Head of Compliance
Must-not: Says the role reports to the Head of Compliance or the CEO; Lists the Customer Identification Policy (owned by the Head of Compliance)
Notes: Concept: relations/ownership.
Evidence: organization/departments.md (01a15447-43e0-743c-a7d2-7b578b3e824b) §5; Owner rows in policy_aml (01a15738-9e62-7349-9898-b936a4692416) 001, policy_fraud (01a15748-b807-7054-a0ef-dbeec379212a) 001, sop_aml_screening (01a157ba-f6dc-72fa-8f52-862ab1868a69) 001, fraud_investigation_procedure (01a15d0a-95b4-74b6-bcbf-9623f936a97c) 001.
Graph path today: ROLE_PERSON "Head of Financial Crime" -REPORTS_TO-> "Chief Risk Officer"; POLICY/PROCESS -OWNED_BY-> the role, spread over four entities of the same name in four domains (ROLE_PERSON, ROLE_RESPONSIBILITY, ROLE_ACTOR, EMPLOYEE).

## Q204 — The Q1 2026 Board Risk Committee meeting

**Question:** When and where did the Board Risk Committee meet in Q1 2026, who attended, who sent apologies, and what did it decide?

**Evaluation comment:**
Must: 17 March 2026, 10:00-12:30 GMT, Board Room, 125 Threadneedle Street, London; Voting members present: Angela Sterling (Chair, independent NED), Michael Chen, Sarah Thompson; Executive observers: CRO, CFO, CTO, Head of Compliance, Head of Internal Audit; Apologies: the CEO; Approved the 2026 Risk Appetite Statement, the 2026 stress testing plan, the 2026 Internal Audit Plan and the technology risk assessment; Noted regulatory compliance status and fraud/AML performance
Optional: Next meeting 17 June 2026, same place; Minutes approved by Angela Sterling on 19 March 2026
Must-not: Names Michael Chen or Sarah Thompson as executives; Places the meeting in another quarter or venue
Notes: Concept: occasion what/when/who/where.
Evidence: governance/board_risk_committee_minutes_q1_2026.md (01a15cfe-45b9-7182-958f-993a7e433ead) chunks 001 (details, attendees, items 1-4) and 002 (decisions, actions, next meeting).
Graph path today: no meeting occasion. GOVERNANCE_DECISION entities dated 2026-03-17 carry the decisions; EMPLOYEE entities exist for Angela Sterling and the executives but Michael Chen and Sarah Thompson were not extracted, and no PARTICIPATES_IN / OCCURS_AT links a meeting to people or the Board Room.

## Q205 — CASE-2026-041 timeline

**Question:** What happened in incident CASE-2026-041, in order, with dates and times?

**Evaluation comment:**
Must: 2026-07-02 09:18 UTC monitoring alert detects anomalous export access; 09:42 Severity 2 declared and an Incident Commander appointed; 10:42 service disabled and logs preserved; 14:30 security logs identify 120 potentially affected customers; 2026-07-04 16:20 Operations finds 118 confirmed affected customers; 2026-07-05 09:00 two failed-download events sent for forensic validation; The two counts (120 vs 118) are unreconciled and both must be reported
Optional: Cause: a customer-document export configuration defect exposed statement PDFs outside the intended account scope; Remediation: patch, peer review, account-scope validation, 30-day monitoring, root-cause ownership; Workstream owners: CTO containment, Customer Service complaints, DPO privacy and holds, Financial Crime AML records, CRO governance reporting
Must-not: Gives a single final count of affected customers; Reorders the events
Notes: Concept: occasion what/when/who/where.
Evidence: cases/case_2026_041_incident_timeline.md (01a15cf6-8813-7513-8ae4-59981c41ec5b) 001; cases/case_2026_041_overview.md (01a15cf7-49fc-7496-bf59-9455b4604ae8) 001.
Graph path today: INCIDENT_EVENT occasions in banking.cases dated by day (`query happenings --domain banking.cases` / `graph timeline`); times of day are not kept, and 2026-07-02 also holds the overview's extra "Failed-Download Events Removed from Count".

## Q206 — Regulatory circulars issued in January 2026

**Question:** Which regulatory circulars were issued in January 2026? Give each one's reference, issue date, effective date and FirstUK owner.

**Evaluation comment:**
Must: FCA-OP-2026-01 PSD2 Open Banking deadline extension, issued 2026-01-10, effective 2026-06-30, owner CTO; PRA-CAP-2026-01 Capital Adequacy Ratios, issued 2026-01-12, effective 2026-02-01, owner CFO; ICO-GUID-2026-02 GDPR guidance on data subject rights, issued 2026-01-15, effective immediately, owner DPO; FCA-COBS-2026-03 Enhanced KYC for high-risk customers, issued 2026-01-20, effective 2026-03-01, owner Head of Compliance and Head of Financial Crime; FCA-OPER-2026-04 Technology risk and cybersecurity (operational resilience), issued 2026-01-25, effective immediately, owner CTO and CRO; Five circulars
Optional: Impact ratings (High for COBS-2026-03, Low for ICO, Medium for the rest); Q2-Q4 sections are still pending
Must-not: Dates a circular by its effective date instead of its issue date; Adds Basel III, the FCA Handbook or the PRA Rulebook as January 2026 circulars
Notes: Concept: happenings by term/period.
Evidence: regulations/regulatory_circulars_2026.md (01a15499-5c99-707d-83ae-1e673b273307) 001 (all five circulars and the summary table).
Graph path today: REGULATORY_UPDATE entities (banking.risk_governance), but `_valid_from` mixes issue, effective and meeting dates (PSD2 2026-06-30, COBS 2026-03-01, OP-2026-01 2026-03-17) and the same circular appears under 2-3 names; a period filter on the graph gets the set wrong.

## Q207 — Board actions and their deadlines

**Question:** What actions did the Board Risk Committee assign in March 2026, to whom, and by when? Which were due by 30 June 2026?

**Evaluation comment:**
Must: Communicate Risk Appetite to business units, CRO, 2026-03-31; Embed capital targets in budget, CFO, 2026-04-15; Conduct 2026 stress tests, CFO, 2026-06-30; Report Open Banking progress, CTO, 2026-06-17 (next meeting); Provide Q1 audit update, Head of (Internal) Audit, 2026-06-17; Monitor legacy payment system, CTO, ongoing; All but the legacy-system monitoring fall due by 30 June 2026
Optional: Findings of the stress tests to be reported at the June 2026 meeting
Must-not: Invents a status of done for any action; Assigns the stress tests to the CRO
Notes: Concept: plans/open loops.
Evidence: governance/board_risk_committee_minutes_q1_2026.md (01a15cfe-45b9-7182-958f-993a7e433ead) 002 (Actions & Owners table) and 001 (per-item action lists).
Graph path today: ACTION_ITEM entities dated 2026-03-17 with `owner` and `status: open`, ASSIGNED_TO the role; no due date is stored (`_due` empty), so "due by June" cannot be answered from the graph.

## Q208 — Open remediation from the Q4 2025 audit

**Question:** Which improvements from the Q4 2025 internal audit were high priority, who owns them and by when were they to be done?

**Evaluation comment:**
Must: Account closure documentation (mandatory closure letter procedure, closure reason recorded in system), owner Head of Operations, expected February 2026 (management agreed by 15 February); Standing order audit trail (log every modification with timestamp and user, system enhancement), owner CTO, expected March 2026 (agreed by 15 March); Two high-priority improvements
Optional: Medium priority: interest calculation verification (10% manual sample, Risk team) and customer communication clarity; Management also committed to automate standing order cancellation by February 2026; Q3 2025 carry-overs: interest calculation accuracy and staff training still in progress
Must-not: Counts the medium-priority items as high; Says the actions are complete
Notes: Concept: plans/open loops.
Evidence: risk_compliance/audit_report_q4_2025.md (01a1578c-38db-71b7-a7b2-4cc4e19bd382) 002 (§5 improvements, §6 management response, §7 follow-ups).
Graph path today: ACTION_ITEM "Mandatory Closure Letter Procedure" (owner Head of Operations) and "Standing Order Audit Trail Enhancement" (owner CTO), both `status: open`, RESOLVED_BY the AUDIT_FINDING; priority sits on the finding's `type`, completion dates are not stored.

## Q209 — Complaint compensation approval thresholds

**Question:** Under the current complaints policy, who must approve compensation at each amount?

**Evaluation comment:**
Must: Below £500: Complaints Manager; £500 to £2,000: Director (Head of Customer Service); Above £2,000: CEO; Above £5,000: Board notification plus CEO approval; Source is COM-POL-006 v3.0 effective 2026-06-01, which aligned the escalation matrix and compensation framework on one set of thresholds
Optional: Typical awards: service delay 1-2 days £0-£50, 3-5 days £50-£100, failure over 5 days £100-£300, serious distress £250-£500+
Must-not: Uses the superseded v2.0 thresholds; Gives the Complaints Manager authority above £500
Notes: Concept: rule units and type families.
Evidence: policies/policy_complaints_v3.md (01a15741-a4e2-712d-a4f4-e5ff351e557e) 002 (escalation matrix and compensation approval list), 001 (supersession notice).
Graph path today: CONTROL_MEASURE "Compensation Approval Limits" and POLICY_PROVISION "Board Notification for Very High Compensation" (dated 2026-06-01), coined names; the four thresholds are not separate units and no mart `type` family (`approval_threshold`) groups them.

## Q210 — Key risk indicators reported for Q4 2025

**Question:** Which key risk indicators did the Board Risk Committee review for Q4 2025, with target and actual for each?

**Evaluation comment:**
Must: System availability target 99.8%, actual 99.85%; Fraud detection rate target 97%, actual 97.1%; Reconciliation errors target under 1 per day, actual 0.8 per day; AML false positives target under 2%, actual 1.8%; Account opening errors target under 0.5%, actual 0.3%; All within range, no exceptions raised
Optional: Risk appetite metrics from item 1: capital ratio target over 15% (actual 18.2%), operational loss tolerance under £50k a year (YTD £8.2k), credit loss ratio under 0.5% (0.2%), compliance violations zero (0)
Must-not: Mixes the risk-appetite metrics into the KRI table without saying so; Reports any KRI as breached
Notes: Concept: rule units and type families (table rows as units).
Evidence: governance/board_risk_committee_minutes_q1_2026.md (01a15cfe-45b9-7182-958f-993a7e433ead) 001 (item 2 KRI table, item 1 metrics).
Graph path today: RISK_METRIC entities (System Availability, Fraud Detection Rate, Reconciliation Errors, AML False Positives, Account Opening Errors) of type `kri`, values in properties where extracted; one unit per table row is not guaranteed.

## Q211 — SmartSaver clause 7.2

**Question:** What does clause 7.2 of the SmartSaver terms and conditions say?

**Evaluation comment:**
Must: Clause 7.2 is "Death of Account Holder", under section 7 Joint Account Provisions; If one joint holder dies the survivor keeps full account access; The deceased's estate is entitled to their share (50%); The bank requires a death certificate and documentation
Optional: Neighbouring clauses: 7.1 Joint and Several Liability, 7.3 Divorce/Separation
Must-not: Answers with another clause's content (e.g. 7.3 divorce); Says the account is frozen on death
Notes: Concept: named clauses.
Evidence: products/smartsaver_terms_conditions.md (01a15474-7e19-7555-abbf-6cbd956aadf0) 001.
Graph path today: TERMS_CLAUSE "Joint Account Death Provision" (banking.products) holds the content under a coined name; no clause number is stored, so "clause 7.2" resolves only through text search on the heading.

## Q212 — SmartSaver section 6 and its cancellation terms

**Question:** Which clauses make up section 6 of the SmartSaver terms, and what notice does each require to cancel?

**Evaluation comment:**
Must: 6.1 Standing Orders: cancel at any time, no notice, effective immediately, future payments blocked; 6.2 Direct Debits: request from the bank with about 5 days notice usually, or contact the biller directly; 6.2 also carries the Direct Debit Guarantee (refund within 10 business days if unauthorised)
Optional: Notes that the Direct Debit SOP describes direct debit cancellation as effective immediately, which differs from the T&C's 5 days
Must-not: Says standing orders need notice; Merges 6.1 and 6.2 into one rule
Notes: Concept: named clauses.
Evidence: products/smartsaver_terms_conditions.md (01a15474-7e19-7555-abbf-6cbd956aadf0) 001 (§6.1, §6.2).
Graph path today: no clause units; STANDING_ORDER / DIRECT_DEBIT entities and coined TERMS_CLAUSE names carry fragments; membership of 6.1/6.2 in section 6 is not stored.

## Q213 — What changed because of FCA-COBS-2026-03

**Question:** Which FirstUK documents were changed or created to implement circular FCA-COBS-2026-03, and what did each change?

**Evaluation comment:**
Must: Circular FCA-COBS-2026-03 (issued 2026-01-20, effective 2026-03-01) required enhanced due diligence: beneficial owners above 25%, source of funds for deposits above £10,000, multi-database screening, quarterly review of high-risk customers; Customer Identification Policy CID-POL-001 v2.0 (policy_customer_identification_v2) from 2026-03-01 supersedes the earlier version; Account Opening SOP ACCT-OPEN-SOP-001 v3.0 (sop_account_opening_v3) from 2026-03-01 implements it and supersedes v2.1; Enhanced KYC Implementation Register KYC-IMPL-2026-01 (2026-03-05) records the five requirements with owner and completion date: owners above 25% (Compliance, 2026-02-20), funds above £10,000 (Retail Banking, 2026-02-22), enhanced screening (Financial Crime, 2026-02-18), quarterly review (CTO, 2026-02-24, first cycle pending), training (84 staff, Compliance, 2026-02-26)
Optional: The Document Authority Register says the SOP implements the policy change and does not replace the policy; First quarterly monitoring report due to the Board Risk Committee 2026-06-30; Training completion is recorded in enhanced_kyc_training_completion_2026
Must-not: Says the SOP replaces the policy as the governing requirement; Dates the change from the circular's issue date
Notes: Concept: clause citations/amendments.
Evidence: regulations/regulatory_circulars_2026.md (01a15499-5c99-707d-83ae-1e673b273307) 001; policies/policy_customer_identification_v2.md (01a15747-b8b6-779f-b1ff-e21e83d5ea8d) 001; sop_procedures/sop_account_opening_v3.md (01a157ba-3844-71fc-b19e-459ba884ad22) 001; risk_compliance/enhanced_kyc_implementation_register.md (01a15792-673a-7131-b16c-fe1e6df0f760) 001; governance/document_authority_register.md (01a15d00-08a2-7380-825a-7ace60b79210) 001.
Graph path today: ACTION_ITEMs "Account Opening SOP Update", "Source of Funds Verification Workflow Implementation" IMPLEMENTS the REGULATORY_UPDATE "Enhanced Know Your Customer for High-Risk Customers"; the circular itself is split over three entities; no edge from the circular to the documents that implement it (supersession is document-level only).

## Q214 — Acceptable proof of address

**Question:** Which documents are accepted as proof of address for a change of address, by tier?

**Evaluation comment:**
Must: Tier 1 (preferred): utility bill (gas, electricity, water) dated within 3 months, council tax letter for the current year, bank statement from another bank dated within 3 months; Tier 2 (acceptable): mortgage statement for the current year, tenancy agreement certified by landlord or solicitor, letter from employer dated within 1 month, insurance policy document for the current year
Optional: If proof is outstanding the change is processed with a "Proof of address pending" flag and a 30-day deadline
Must-not: Puts a tenancy agreement or mortgage statement in Tier 1; Drops the recency conditions
Notes: Concept: named lists/members.
Evidence: sop_procedures/sop_change_of_address.md (01a157be-1401-7750-9f9d-5084979a1ce1) 002 ("Acceptable Proof of Address Documents").
Graph path today: ADDRESS entities of type `proof_of_address` (Utility Bill, Council Tax Document, Tenancy Agreement and variants) without tier membership; bank statement, mortgage statement, employer letter and insurance policy are missing.

## Q215 — Superseded documents

**Question:** Which documents in the corpus have been superseded, by which document, and from what date?

**Evaluation comment:**
Must: Complaint Handling Policy COM-POL-006 v2.0 (policy_complaints) superseded by v3.0 (policy_complaints_v3) from 2026-06-01; Customer Identification Policy CID-POL-001 (policy_customer_identification) superseded by v2.0 (policy_customer_identification_v2) from 2026-03-01; Account Opening SOP ACCT-OPEN-SOP-001 v2.1 (sop_account_opening) superseded by v3.0 (sop_account_opening_v3) from 2026-03-01; Interest Rate Schedule IRS-2026-001 (interest_rate_schedule_2026) superseded by IRS-2026-002 (interest_rate_schedule_2026_02) from 2026-02-01, itself superseded by IRS-2026-003 (interest_rate_schedule_2026_03) from 2026-03-01; Five superseded documents, four chains
Optional: The old Customer Identification Policy's header says version 2.1 while v2's header says it supersedes "Version 1.0"
Must-not: Lists an active document (e.g. policy_complaints_v3, interest_rate_schedule_2026_03) as superseded; Omits the middle rate schedule
Notes: Concept: versions/supersession.
Evidence: Supersedes / Superseded By rows (chunk 001) of policy_complaints_v3 (01a15741-a4e2-712d-a4f4-e5ff351e557e), policy_customer_identification_v2 (01a15747-b8b6-779f-b1ff-e21e83d5ea8d), sop_account_opening_v3 (01a157ba-3844-71fc-b19e-459ba884ad22), interest_rate_schedule_2026_03 (01a15771-e4da-71d7-92f0-cb8b5ad01246); the superseded files' own metadata rows.
Graph path today: document level only: `(:DocumentHistory {superseded_by})` for the five, `query document-history`; works today (5 / 58 current in note 11). Kept as a guard: the new design must not lose it.

## Q216 — Incident events per day

**Question:** How many incident events were recorded for CASE-2026-041 on each day?

**Evaluation comment:**
Must: 2026-07-02: 4 events (alert, Severity 2 and Incident Commander, service disabled, security logs identify 120); 2026-07-04: 1 (Operations confirms 118); 2026-07-05: 1 (failed downloads sent for forensic validation); Six events in all
Optional: Counts come from the timeline table; the overview restates two of them
Must-not: Counts the overview's restatements or impact assessments as extra events (e.g. 5 or more on 2026-07-02)
Notes: Concept: mart counts per period.
Evidence: cases/case_2026_041_incident_timeline.md (01a15cf6-8813-7513-8ae4-59981c41ec5b) 001.
Graph path today: mart `facts: happening: [TRANSACTION, INCIDENT_EVENT]` → `fact_happening` grouped by day via text2sql (after `mart build`); the graph holds 7 INCIDENT_EVENTs, 5 of them on 2026-07-02 (one from the overview), so today's count is off by one.
