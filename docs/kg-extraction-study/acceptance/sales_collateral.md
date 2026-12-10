Acceptance questions: sales collateral (public corpus, vault `kgx_story_sales`, domain `sales_collateral`), written
2026-12-10 as the third-corpus check (P3) for promotional decks. The corpus is four case-study decks converted
from pptx (slide text, tables, speaker notes and image descriptions): Cloud1 (hybrid cloud migration, IBM),
Data1 (data and mortgage automation for EMORY Bank), Digital1 (Lloyds Digital IVR and the IBM-TSB digital
partnership), Payment1 (two payments programmes, TechPartner). Each question needs the graph, not text
retrieval alone: an offering's capabilities or benefits as a list, clients and use cases, a titled list's
members, a comparison across decks, or a vendor claim kept as a claim.

Expected answers were verified against the converted text. Baseline: today's pipeline, graph on Neo4j :7700
(4 documents, 8 chunks, 336 observations, 322 Entity nodes, 624 RELATES_TO edges; staging holds 629 relations
besides EXTRACTED_FROM). The "Graph path today" lines were first read from the staged `observations.json` /
`relationships.json` while Neo4j was down, then spot-checked in the live graph (Digital IVR's edges, the
Factory Model's parts, BENEFIT `evidence_type`, the Lehmann Week date): all as stated.
"Answers today": yes, partial, no.

Vendor claims. Every number in these decks is the seller's own statement about its work. The design's
stated-vs-inferred tag must keep them as claims attributed to the deck (and its vendor), never as measured
fact. Today the BENEFIT class has an `evidence_type` property (`measured | projected | claimed`): in the graph
29 of the 50 BENEFITs are `measured`, 20 `claimed`, 1 `projected`, and the same kind of deck metric lands on
either side (TSB's NPS and profit figures `measured`, the ILA 5 minutes `claimed`).

Format: the benchmark format (`artmind/benchmark.py`); tiers per `artmind/traces/tiers.py`. Ids Q601-Q615.
Evidence: deck, artmind document id, chunk number (chunk id = `<doc id>_<chunk>`): Cloud1
01a2607a-3978-71a8-adf3-d358190b71a0 (1 chunk), Data1 01a2607d-962e-74f9-8e23-81461fcaeb75 (2), Digital1
01a26083-fbaa-75a0-a1e2-4fe9c2f9a2f0 (4; chunk 001 is only "logo"), Payment1 01a2608b-1bc6-71a7-8609-e0a07ccd4491 (1).
Copy this file to `<vault>/benchmarking/` to run it.

## Q601 — Stages of the migration factory model

**Question:** What are the stages of the Factory Model in the hybrid cloud migration deck, and what does each stage do?

**Evaluation comment:**
Must: Six stages in order: Initiation, Analysis and Assessment Factory, Change Factory, Test Factory, Cutover Factory, Cleaning (decommission); Analysis and Assessment: wave planning, allocating applications to waves, collating as-is information, designing the migration approach (patterns), identifying development requirements, preparing orders for landing zones, TDA liaison; Change: provision infrastructure for Dev, ST, ET and PR, migrate server workloads, install and configure applications on target platforms, integrate them into the cloud operational environment, unit and technical verification test; Test: plan requirements, prepare scripts, data, environments and people, execute tests, defect management; Cutover: plan cutover and run book, dress rehearsals, confirm operational readiness, execute cutover, hand over to BAU and to the Clean Factory; Cleaning: decommission from the old server and clean the infrastructure
Optional: Each factory's principle: much as-is pre-work possible in advance, like for like, risk-based testing, one go-live moment per wave; Durations shown on the slide: 12, 12, 6, 6 and 11-15 weeks (five boxes for six stages, so the mapping is not certain); The parallel phase labels: Preparation, Finalize Wave Plan, Migrate and Standardize, Test, Handover to BAU, Decommission
Must-not: Lists only the four named factories; Mixes the factory stages with the Re-hosting / Re-factoring / Re-platform categories
Notes: Concept: titled list with members (part identity from slide structure).
Evidence: Cloud1 chunk 001, slides "Factory Model" (process diagram descriptions and the per-factory lists).
Graph path today: partial. OFFERING_SOLUTION "Factory Model" -comprises-> four CAPABILITYs (Analysis and Assessment, Change, Test, Cutover Factory); Initiation and Cleaning appear only in its description; the activities sit in each factory's `technical_components`; no order, no durations.

## Q602 — Scale of the cloud migration

**Question:** How many hosts and applications does the hybrid cloud migration cover, and how are they split by migration type?

**Evaluation comment:**
Must: About 25K hosts and about 1,300 applications; Re-Hosting (like-to-like): 1,500 hosts, 100 apps; Re-Factoring (W2K, W2K3 or W2K8 to W2012 etc.): 21,000 hosts, 1,000 apps; Re-Platform (AIX to Linux, all Unix to Linux): 3,500 hosts, 200 apps
Optional: The three host counts sum to 26,000, not 25K (the apps sum to 1,300)
Must-not: Gives the counts as a different deck's; Swaps hosts and apps
Notes: Concept: titled list with members and quantities.
Evidence: Cloud1 chunk 001, "Complexity" box.
Graph path today: partial. USE_CASEs Re-Hosting, Re-Factoring, Re-Platforming (-addressed by-> Hybrid Cloud Migration Program); counts only in `description` / `approach` text; the 25K / 1,300 total is not stored.

## Q603 — Cloud migration: challenges and benefits

**Question:** What business challenges did the bank in the hybrid cloud migration deck face, and what benefits does the programme claim?

**Evaluation comment:**
Must: Challenges: an IT estate larger and more complex than optimal after mergers and acquisitions; increased change and run cost; increased risk from diluted SME knowledge and ageing technology; technical debt causing support and regulatory issues; Benefits: technical debt reduction resolving a platform currency issue; reduced infrastructure RTB cost; faster environment provision reducing CTB cost; letting the bank capitalise on its cloud investment across all lines of business; The client is a large UK bank named Lloyds in the speaker notes
Optional: Outcome: implement a Target Operating Model, work with existing run and change teams on application remediation; Engagement: multi-year strategic partnership, Global (Managed) Delivery, One IBM (GBS/GTS)
Must-not: Presents the benefits as achieved and measured (the deck gives no figures; they are stated benefits)
Notes: Concept: offering, client, challenges and benefits per deck.
Evidence: Cloud1 chunk 001 ("Business Challenge", "Business Benefits", "Outcome", "Engagement", speaker notes "Lloyds").
Graph path today: yes. Lloyds -faces-> four CHALLENGEs and -projected_to_gain-> four BENEFITs; Hybrid Cloud Migration Program -promises-> three of them.

## Q604 — Testing across the decks

**Question:** Which decks describe testing or test automation work, and what does each say?

**Evaluation comment:**
Must: Cloud1: the Test Factory, which plans test requirements, prepares scripts, data, environments and people, executes tests and manages defects, with tests that may include functional/regression, system integration, non-functional, performance and user acceptance, on risk-based testing principles; Digital1 (TSB): test automation integrated with Cucumber and Selenoid, and a claimed 60% improvement in automated test coverage in lower environments; Data1: data testing automation, with automated CI/CD pipelines for DevOps and test automation for data; Payment1: Testing is one of the areas in TechPartner's scope for both programmes
Optional: Digital1 also counts automation scripts created per channel (the conversion does not pair each figure with its label); Cloud1's Change Factory includes unit test and technical verification test
Must-not: Leaves out a deck; Presents the 60% improvement as independently measured
Notes: Concept: comparison across decks, capability by deck.
Evidence: Cloud1 chunk 001 (Test Factory list); Digital1 chunk 002 (Cucumber, Selenoid), 004 (60% improvement); Data1 chunk 001 ("Data testing automation"); Payment1 chunk 001 ("TechPartner SCOPE").
Graph path today: partial. CAPABILITYs Test Factory (Cloud1), Test Automation (Digital1), Data Testing Automation (Data1); Payment1's Testing scope item is not an entity; the three are unrelated names with no shared type, so a "testing" query must match on words.

## Q605 — Change windows in a migration wave

**Question:** In the migration wave plan, what restrictions on change apply between order submission and wave completion, and for how long?

**Evaluation comment:**
Must: 26 weeks from order submission (Change Factory) to wave complete; A chill period of 12 weeks in which change should be minimised as much as possible; Then a freeze period of 14 weeks in which no changes are permitted in the source environment; Then 2 weeks of after care in which production promotion is limited to defect remediation in the cloud
Optional: One go-live moment per wave (Cutover Factory principle)
Must-not: Gives the freeze as 12 weeks or the chill as 14; Adds the 2 weeks of after care inside the 26
Notes: Concept: occasions as periods (plans, relative time).
Evidence: Cloud1 chunk 001, paragraph under the factory activities.
Graph path today: partial. EVENTs Chill Period, Freeze Period, After-Care Period (type deadline, undated) -milestone_for-> Lloyds; durations only in descriptions; no order or containment in the 26-week window.

## Q606 — The Digital IVR at Lloyds

**Question:** What is the Digital IVR, for which client and brands was it built, on what technology, and what results does the deck report?

**Evaluation comment:**
Must: An "Ask me Anything" virtual assistant (Digital IVR, DIVR) for Lloyds Banking Group Retail Banking, set up in 2017 to reduce call volume into telephony, promoting self-serve first and handing to a live agent when suitable, available 24/7; Started with Bank of Scotland for Android customers, then scaled to all three core brands (Lloyds, Halifax, Bank of Scotland) on Android and iOS; Built with LivePerson Web and Mobile, Watson Assistant NLP and a custom conversation tooling suite, with IBM's conversation architecture and exception handling; Reported results, as the deck's claims: live to 9,500,000 customers, 1,200,000 conversations year to date, average 7,500 conversations a day, 80% of queries given correct treatment, 30% containment rate, 200+ customer journeys
Optional: The speaker note says "Lloyds"; IBM delivered the conversation architecture
Must-not: Attributes the Digital IVR to TSB; Presents the metrics as independently measured
Notes: Concept: offering per client, vendor claims, brands as parts of a client.
Evidence: Digital1 chunk 002 (first slide).
Graph path today: partial. OFFERING_SOLUTION Digital IVR with Lloyds Banking Group, Bank of Scotland, Halifax -benefiting_from-> it (brands are separate CLIENTs, no brand-of link); BENEFITs with `evidence_type: measured`; chunk 004 adds TSB -uses-> Digital IVR and a second "Digital IVR" TECHNOLOGY described as TSB's voice channel (the TSB slide's "IVR" figure); 2017 is not stored as a date.

## Q607 — The TSB partnership over time

**Question:** What dated milestones does the deck give for the IBM-TSB digital partnership?

**Evaluation comment:**
Must: Conversational proof of value started in January 2020; Goals: complete the transition in 2020 and cut all digital channels over to steady state by January 2021; All channels in steady state from January 2021; No change to the transition plan in April 2020 despite the onset of Covid-19, a 12-month transition, last leg of DevOps and CDC support by Q1 2021; Mobile channel first technical release in February 2021; 250+ FTE in Digital by Q3 2021; A 3-year (multi-year) contract
Optional: The timeline slide lists Nov 2019, Mar 2020, Apr 2020, Jun 2020, Sep 2020, Dec 2020 and Mar 2021 with milestones (engagement started, partnership signed and 30+ team stood up, digital factory of 80+ FTEs, multiyear contract and 220+ FTEs, remote transition kicked off for Mobile and Open Banking, Open Banking and Mobile moved to steady state, all digital platforms cut over to IBM), but the conversion does not pair each label with its date; Q2 releases lined up: strategic customer onboarding, strong customer authentication, franchise loan
Must-not: Pairs timeline labels with specific months as stated fact where the converted slide does not; Dates the engagement start after the partnership signing
Notes: Concept: happenings by period (dated occasions in a deck).
Evidence: Digital1 chunk 002 (Jan'20 PoV, timeline slide, Feb'21 release, 250+ FTE by Q3 2021, 3 Yr contract), 003 ("What we set out to achieve", "What we achieved").
Graph path today: partial. Dated EVENTs: Conversational Proof of View (2020-01), Mobile Channel First Technical Release (2021-02), Digital Platform Cutover to IBM (2021-03, a month the slide does not pair with that label), COVID-19 Onset / Pandemic (2020, two entities); IBM TSB Digital Partnership Signing is undated; `query happenings --domain sales_collateral` lists these, the rest is in descriptions.

## Q608 — Clients across the decks

**Question:** Which client organisations appear across the four decks, and which deck and vendor goes with each?

**Evaluation comment:**
Must: Lloyds Banking Group: Cloud1 (hybrid cloud migration, "Large UK Bank", named Lloyds in the speaker notes, IBM) and Digital1 (Digital IVR, IBM), with brands Lloyds, Halifax and Bank of Scotland; TSB: Digital1 (digital partnership, IBM); A large UK bank (speaker note "UKBank"): Payment1 payments ecosystem transformation, TechPartner; MLKS (Money Loss Key Settlement) and its 60 member banks: Payment1 wholesale FX clearing and settlement, TechPartner; EMORY Bank: Data1 (data management transformation and mortgage automation)
Optional: Data1 names no vendor; its "2016: 100 TechPartners >> 2018: 350 >> 2022: 500" line is a growth count, not a vendor statement; Competitors named in Digital1: Accenture, Sabis, Everest, Rackspace
Must-not: Says Payment1's large UK bank is Lloyds (the deck does not say so); Counts Lloyds in Cloud1 and Lloyds Banking Group in Digital1 as two unrelated clients; Lists Halifax or Bank of Scotland as separate banks unrelated to Lloyds
Notes: Concept: comparison across decks, client identity (one client under several names).
Evidence: Cloud1 chunk 001 (title, speaker notes); Digital1 chunk 002 (Lloyds Banking Group, three core brands, TSB slides); Payment1 chunk 001 (titles, speaker notes "UKBank", "MLKS"); Data1 chunk 001 (title).
Graph path today: partial. `query graph entity-listing --entityClass CLIENT --domain sales_collateral` returns 12: `lloyds` (Cloud1) and `lloyds banking group` (Digital1) are separate, Halifax and Bank of Scotland are CLIENTs with no link to Lloyds Banking Group, MLKS is a TECHNOLOGY ("money loss key settlement platform") and its members a generic "fx member bank"; three customer segments are also CLIENTs.

## Q609 — Delivery models compared

**Question:** Compare how the vendors in these decks say they deliver: who delivers, from where, and with what onshore/offshore mix?

**Evaluation comment:**
Must: Cloud1 (IBM): One IBM (GBS/GTS), Global (Managed) Delivery, a multi-year strategic partnership, a factory capability to deliver migrations at pace and a large pool of architects and consultants; Digital1 (IBM at TSB): 95% (more than 95%) offshore leverage, graduates at 12.5%, 250+ FTE digital team ramped within 12 months, 18 agile squads (8 RTB, 10 CTB), a chat and voice support team in India growing from 40 to 70; Payment1 (TechPartner): India Global Delivery Continuous Delivery Model, team spread across three continents, 30:70 onshore to offshore; Data1 states no delivery model
Optional: Digital1: 100% contactless remote transition during Covid-19, no co-location at the client site; Payment1: FX settlement run under managed services
Must-not: Gives Payment1's mix as 70:30 onshore to offshore; Attributes Payment1 to IBM
Notes: Concept: comparison across decks.
Evidence: Cloud1 chunk 001 ("IBM Differentiator", "Engagement"); Digital1 chunk 002 (95% offshore, 18 squads, India team), 003 (no co-location); Payment1 chunk 001 (titles, "30:70 (Onshore : Offshore)").
Graph path today: partial. DIFFERENTIATORs per deck (One IBM Delivery Model, Offshore Delivery Model, TechPartner Global Delivery Model with the 30:70 split in its description) and BENEFIT Offshore Leverage; no shared class or property for delivery mix, so a comparison reads descriptions.

## Q610 — TechPartner's scope in the payments programmes

**Question:** What programmes does the payments deck describe, and which areas were in TechPartner's scope?

**Evaluation comment:**
Must: Payments Ecosystem Transformation for a large UK bank: TechPartner as overall systems integrator and end-to-end delivery partner of the Payment Modernization Program, covering Faster Payment, International Wires, High Value Payments (Wires) and Low Value Payments; Clearing and Settlement of Wholesale Foreign Exchange Payments for MLKS: designed, developed, built and run under managed services; TechPartner SCOPE, the same seven areas in both: Requirements Definition and Analysis; Solution Architecture; Design, Configuration and Development; Data Replication / Migration; Testing; Deployment and Post Production Support; Governance and Program Management
Optional: New initiative for MLKS: an RTGS Hub, a multi-year transition to a single Alliance Messaging Hub for all currencies
Must-not: Lists fewer than seven scope areas; Says the scope differs between the two programmes
Notes: Concept: titled list with members, repeated in two parts of one deck.
Evidence: Payment1 chunk 001 (both slides, "TechPartner SCOPE" block on each).
Graph path today: partial. OFFERING_SOLUTIONs Payment Modernization Program and Wholesale FX Clearing and Settlement Programme with -comprises-> / -delivers-> capability edges; only Data Replication and Migration and Post Production Support became entities; the SCOPE list is not a named list and its seven members are not linked to either programme.

## Q611 — Payment volume claims

**Question:** What volumes and values does the payments deck claim for each programme, and how should they be reported?

**Evaluation comment:**
Must: Reported as the deck's (TechPartner's) claims, not verified figures; Payments platform: processes about 40% of all UK real-time payment volumes (BACS, FPS, international); 60% reduction in IT systems (450 interfaces down to 150); 900+ transactions per second; 9 million average and 15 million peak transactions a day; FX settlement: daily average of 700K trades, peak 1.93 million, from 60 member banks; about $5 trillion settled daily on average, high watermark $23 trillion in the "Lehmann week" of September 2018; 18 currencies
Optional: The "Lehmann week" date looks wrong (the Lehman Brothers collapse was in September 2008) and is a reason to treat the figure as a claim; MLKS is described as one of 6 critical global market infrastructures, settling over half the world's FX payment instructions
Must-not: Presents the figures as measured or independently verified; Restates "September 2018" as a known historical event date without noting it is the deck's
Notes: Concept: vendor claims (stated vs measured; derivation tag).
Evidence: Payment1 chunk 001 ("Program Highlights & Key Metrics" on both slides, "Key Drivers" for MLKS).
Graph path today: no. BENEFITs Share of UK Real-Time Payment Volumes, IT Systems Reduction, Daily FX Trade Volume, Daily Settlement Value carry `evidence_type: measured`; EVENT "Lehmann Week" is dated 2018-09 as a fact (`_valid_from` 2018-09-01) and -triggered-> Daily Settlement Value.

## Q612 — Results claimed for TSB

**Question:** What results does the deck claim from IBM's digital partnership with TSB?

**Evaluation comment:**
Must: Claims attributed to the deck: from constant outages to no outages; NPS from 34 to 68; 10% reduction in the bank's year-on-year IT costs, 251% improvement in profit and 10% in total income; Open Banking transactions from 2M to 35M and partners from 5 to 100+; release cycle cut from 6 months to 1 month; zero backlog of security vulnerabilities; 60% improvement in automated test coverage; app store ratings 4.2/5 Android and 4.8/5 Apple; 30+ projects and 300+ change requests in 20 releases, 440 incidents triaged
Optional: Open Banking supporting over 21 million transactions a month; IBM wallet share of 25% in ADM; 760+ KT sessions and 138+ IBM resources in the transition
Must-not: Presents the profit or cost figures as measured outcomes caused by IBM; Attributes these results to Lloyds
Notes: Concept: vendor claims, benefits per client.
Evidence: Digital1 chunk 002 ("Growth & Market Standing", "Enabling Transformation", Open Banking 21 mn), 003 (KT sessions), 004 ("Highlights", app ratings).
Graph path today: partial. TSB -achieved-> BENEFITs (NPS Improvement, IT Cost Reduction, Profit Improvement, Open Banking Transaction Growth, Release Cycle Acceleration, ...) with the figures in `quantified_value`, all `evidence_type: measured`; "achieved" itself asserts the outcome.

## Q613 — The pre-payment risk model

**Question:** What does the ML-based pre-payment risk model in the data deck predict, what drives it, and what results are claimed?

**Evaluation comment:**
Must: Predicts pre-closure / prepayment propensity at application stage and identifies customers who may close their mortgage in the next 3 or 6 months, to drive pricing and targeted offers; Enabled by three parts: Data Engineering (training/prediction datasets, statistical pattern analysis, data and modelling pipeline), Feature Engineering (customer behaviour maps, financial KPIs from base data, algorithm-led feature selection) and Machine Learning Modelling (a hybrid ensemble predictive model); Customer segments: Home Planner (active manager) and Home Budgeter (passive manager); Claims: 66% accuracy in predicting mortgages that may close in the next 3/6 months; 6% of total interest income lost to early mortgage payments; 15% of pre-closures due to servicing issues
Optional: Drivers charted: size of down payment, rate and extent of repayment, age of loan (loan vintage 15-23 months shows 49% pre-closure risk), % principal paid, capability to pay, contribution to loan value, debt to future surplus savings, extent of return; 50% more chance that an active-manager customer leaves for better floating rates; Operations agents and relationship managers act on the segments
Must-not: Presents 66% accuracy as an independently validated result; Names a client other than EMORY Bank for this deck
Notes: Concept: offering capabilities (titled list "ENABLED BY"), vendor claims.
Evidence: Data1 chunk 002 (whole slide, chart descriptions).
Graph path today: partial. OFFERING_SOLUTION "ML-based Pre-payment Risk Modelling" and a second name "ML-based Pre-payment Risk Model" (chunk 002 edges use the second) -enabled_by-> Data Engineering Pipeline, Feature Engineering, Hybrid Ensemble Predictive Modelling; segments are CLIENTs; BENEFIT Mortgage Closure Prediction Accuracy (66%); the chart values are only in text.

## Q614 — Mortgage process automation

**Question:** In the mortgages automation slide, what business components, solutions and benefits are listed?

**Evaluation comment:**
Must: Business components: Client Targeting; Client Sales and Account Opening; Credit Approval; Funding; Client Servicing; Collections; Portfolio Monitoring; Solutions: API Integration, Optical Character Recognition tools, RPA tools, Process Digitization, Process Simplification, Cognitive and AI; Benefits: 100+ FTE savings, enhanced customer experience, reduction in cycle time, error-free processing, automated audit trails
Optional: Automations undertaken include automated case creation across branch, broker and online channels, OCR document verification, solicitor's portal integration for e-COTs and e-Offers, ILA consent form automation, fee reconciliation, product change variation, redemption statements, pre-payment propensity checks, offer extensions, rate switch, product fee collection and refunds, ILA and offer letter creation, customer information request form simplification; The conversion loses which automation sits under which component
Must-not: Presents 100+ FTE savings as measured; Invents a mapping of automations to components
Notes: Concept: titled lists with members (three lists on one slide), benefits per offering.
Evidence: Data1 chunk 001 ("Mortgages Domain Automation of processes" slide).
Graph path today: partial. Mortgages Domain Automation -comprises-> seven CAPABILITYs (OCR, RPA, automated case creation, prepopulated form, process digitization, process simplification, solicitor portal integration) and -produces-> the five BENEFITs; the seven business components are not entities, so the component list cannot be returned.

## Q615 — The ILA consent form checks

**Question:** Describe the ILA consent form check process in the data deck: who owns it, which systems it uses, what checks it makes and what the proposed solution saves.

**Evaluation comment:**
Must: Process SME: Michael Snow; Systems: MS Outlook, MortOrigS, PDF Reader; Checks: the consent form is present and complete in MortOrigS, Check 1 customers' legal names match MortOrigS, Check 2 customers' address matches, Check 3 the requested solicitor is the one assigned to the case; A failed check triggers the exception pathway, an email to the broker or mortgage specialist (for check 3, an offer condition is added instead); Proposed solution: digitised form, OCR, RPA and MortOrigS APIs, complexity Medium, saving 5 minutes per case
Optional: Triggered by a customer requesting independent legal advice; only 1 in 10 forms is filled in digitally; Process change: brokers/specialists fill the form digitally in branch, so customers must bring their solicitor's details; Challenge: handwritten PDF forms defeat OCR
Must-not: Gives the time saved as per day or per form batch; Names Michael Snow as a client contact or vendor staff
Notes: Concept: use case with a table (key process information) and a numbered check list.
Evidence: Data1 chunk 001 ("Client Sales & Account Opening: Specialised Letter - ILA" slide, table and checks).
Graph path today: partial. OFFERING_SOLUTION ILA Consent Form Automation -comprises-> OCR, RPA, Process Digitization, -integrates_with-> MortOrigS, -quantified_by-> Time Saved per ILA Case (5 minutes, `evidence_type: claimed`); Michael Snow is a PERSON (type contact) -evaluates-> it; the three checks and the other two systems are not stored.
