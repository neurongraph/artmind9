Acceptance questions: fiction (public corpus, vault `kgx_story_sales`, domain `fiction`), written 2026-12-10 as
the third-corpus check (P3) for narrative prose. The corpus is one story, "The Adventure of the Copper Beeches"
(public domain), converted from PDF. Each question needs the graph, not text retrieval alone: who is related to
whom, an occasion's what / when / who / where, who went where, why something happened, a character's false
claim, a described person named later, a plan, or a named place or object.

Expected answers were verified against the converted text. Baseline: today's pipeline, graph on Neo4j :7700
(1 document, 8 chunks, 195 observations, 129 Entity nodes, 312 RELATES_TO edges; staging holds 370 relations
besides EXTRACTED_FROM, merged to 312 at projection). The "Graph path today" lines were first read from the
staged `observations.json` / `relationships.json` while Neo4j was down, then spot-checked in the live graph
(Alice's edges, Miss Stoper's edges, the three watcher entities, the ladder, Lord Southerton): all as stated.
"Answers today" means: yes (the obvious graph command returns the answer), partial (some of it, or with errors),
no.

Format: the benchmark format (`artmind/benchmark.py`); tiers per `artmind/traces/tiers.py`. Ids Q501-Q515.
Evidence: document `The Adventure of the Copper Beeches` (artmind id 01a26072-1edd-7299-acc9-342d518fb132),
chunk number (chunk id = `<doc id>_<chunk>`). Copy this file to `<vault>/benchmarking/` to run it.

## Q501 — The Rucastle household

**Question:** Who lives at the Copper Beeches, and how is each person related to Jephro Rucastle?

**Evaluation comment:**
Must: Jephro Rucastle, the master, about 45, a widower who remarried about seven years ago; Mrs. Rucastle, his second wife, not more than 30; Alice Rucastle, his daughter by his first wife, so Mrs. Rucastle is her stepmother; Edward, the six-year-old son of Jephro and Mrs. Rucastle; Toller, the groom, and Mrs. Toller, his wife, the two servants; Violet Hunter, the governess, while employed there
Optional: Carlo, the mastiff, which only Toller can handle; Alice was kept a prisoner in the house, not away in America
Must-not: Calls Mrs. Rucastle Alice's mother; Calls Alice Rucastle's stepdaughter; Treats "Miss Rucastle" as the child in Violet's care; Counts Alice and "Miss Rucastle" as two people
Notes: Concept: characters and relations (identity by name, family relations).
Evidence: chunk 002 (child of six), 004 (ages, married about seven years, widower, daughter by the first wife, Toller and his wife), 005 (Carlo, Toller the groom), 008 (Mrs. Toller on Alice and her father).
Graph path today: partial. `entity-context "Mr. Rucastle"` gives married_to Mrs. Rucastle and parent_of edges, but Alice is split into `alice rucastle` and `miss rucastle`; the chunk 006 `miss rucastle` observation describes the child in Violet's charge; chunk 006 adds Mrs. Rucastle -parent_of-> Miss Rucastle and chunk 008 calls Alice his stepdaughter. Edward is one entity (canonical name Edward, from "Rucastle Child", "Rucastle's Son").

## Q502 — Violet Hunter's employers and career

**Question:** Who has employed Violet Hunter, on what terms, and what did she do after the Copper Beeches?

**Evaluation comment:**
Must: Governess for five years in the family of Colonel Spence Munro, at £4 a month, until he took an appointment at Halifax, Nova Scotia two months earlier; Looked for work through Westaway's agency in the West End, managed by Miss Stoper; Hired by Jephro Rucastle as governess to his son, first offered £100 a year, then £120 a year (£30 a quarter) by letter, with half the salary in advance; Afterwards became head of a private school at Walsall
Optional: She had no parents or relations to ask for advice; Westaway was the agency's founder
Must-not: Says she worked for Miss Stoper or for Westaway's; Says she lives in Winchester; Gives £100 as the salary she accepted
Notes: Concept: relations (employment), person over time.
Evidence: chunk 001 (Munro, five years, Westaway's, Miss Stoper), 002 (£4 a month, £100, the advance), 003 (letter: £30 a quarter or £120 a year), 008 (Walsall).
Graph path today: partial. employed_by Colonel Spence Munro, Mr. Rucastle -employs-> Violet Hunter, Violet Hunter -works_at-> Walsall exist; salaries sit in descriptions only; chunk 008 adds Violet Hunter -resides_at-> Winchester; chunk 006 adds Miss Stoper -employed_by-> Mr. Rucastle (Violet's role given to Miss Stoper).

## Q503 — The interview at Westaway's

**Question:** Describe Violet Hunter's interview with Mr. Rucastle: when and where it took place, who was present, what was offered and how it ended.

**Evaluation comment:**
Must: At Westaway's agency, in Miss Stoper's little office, about a week before Violet called at Baker Street ("last week"); Present: Violet Hunter, Jephro Rucastle and Miss Stoper; Rucastle offered £100 a year with half in advance, asking her to wear a dress they supplied, sit where asked and cut her hair short; She refused to cut her hair, so he ended the interview and asked to see other candidates; Miss Stoper was annoyed and dismissed her
Optional: He described the child of six killing cockroaches with a slipper; The house: the Copper Beeches, five miles beyond Winchester, Hampshire
Must-not: Places the interview at the Copper Beeches or at Baker Street; Says she accepted at the interview
Notes: Concept: occasion what/when/who/where (relative time).
Evidence: chunk 002 (whole scene), 001 (Westaway's office).
Graph path today: partial. Three EVENTs: "Interview with Mr. Rucastle" (participants Violet, Rucastle), "Refusal to Cut Hair", "Miss Stoper's Dismissal of the Governess" (Miss Stoper, Violet); none has occurs_at Westaway's and none carries a time; the one occasion is split in three.

## Q504 — The sessions in the drawing-room window

**Question:** How many times was Violet Hunter made to sit in the drawing-room window in the blue dress, what happened each time, and who was there?

**Evaluation comment:**
Must: Three times; First, on her third day at the Copper Beeches: she wore the electric-blue dress and sat in a chair with its back to the central window while Mr. Rucastle told funny stories for about an hour, Mrs. Rucastle present and unsmiling; Second, two days later: the same, then he had her read aloud from a yellow-backed novel for about ten minutes; Third: with a piece of broken mirror in her handkerchief she saw a small bearded man in a grey suit in the Southampton Road looking up at the house, Mrs. Rucastle noticed, Mr. Rucastle had her wave him away and Mrs. Rucastle drew the blind; After that (a week before she met Holmes in Winchester) she did not sit in the window again
Optional: The dress was beige-like material, worn before, and fitted her exactly; They kept her face turned away from the window
Must-not: Gives one session; Places the third session in the road
Notes: Concept: occasion what/when/who/where, repeated occasions.
Evidence: chunk 004 (third day, dress laid out), 005 (first session, "two days later", mirror, man in the road, blind drawn, "That was a week ago").
Graph path today: partial. One EVENT "Rucastle Storytelling Sessions" (occurs_at Drawing-room, 3 participants) and one "Glimpse of the Man in the Road" (occurs_at Southampton Road, the watcher's place, not hers); no count, no day order.

## Q505 — Holmes and Watson's journey

**Question:** Where did Holmes and Watson go after Violet Hunter's telegram, and when did they arrive at each place?

**Evaluation comment:**
Must: From Baker Street by the 9:30 train, due at Winchester at 11:30; To the Black Swan Hotel in the High Street, Winchester, at midday, where Violet Hunter met them in a sitting-room with lunch; To the Copper Beeches at seven o'clock that evening, after putting up their trap at a wayside public-house; Afterwards they escorted Violet Hunter back to Winchester
Optional: The telegram came late at night, about a fortnight after her visit; They passed the Hampshire border and the hills around Aldershot on the way
Must-not: Has them meet Violet at the Copper Beeches at midday; Has them stay at the Copper Beeches overnight
Notes: Concept: presence (who went where, when).
Evidence: chunk 003 (telegram, Bradshaw, train times), 004 (Black Swan, High Street), 007 (seven o'clock, wayside public-house), 008 (escort back to Winchester).
Graph path today: partial. Holmes -visits-> Black Swan Hotel and -visits-> Black Swan (two entities), -visits-> Copper Beeches, "Journey to Winchester" EVENT; no times of day or order; the return to Winchester is not stored.

## Q506 — Where everyone ended up

**Question:** Where did Alice Rucastle, Mr. Fowler, the Rucastles and Violet Hunter go or end up after the night at the Copper Beeches?

**Evaluation comment:**
Must: Alice Rucastle and Mr. Fowler fled and were married by special licence in Southampton the day after their flight; Mr. Fowler then held a government appointment in Mauritius; Mr. Rucastle survived as a broken man, cared for by his wife, and they still live with their old servants; Violet Hunter became head of a private school at Walsall
Optional: Holmes and Watson took Violet back to Winchester that night; Holmes took no further interest in her
Must-not: Says Alice went to Philadelphia or America; Says the wedding took place in Winchester or Mauritius
Notes: Concept: presence, occasion where (wedding).
Evidence: chunk 008 (closing paragraph).
Graph path today: partial. Alice Rucastle -married_to-> Mr. Fowler, Mr. Fowler -works_at-> Mauritius, Violet Hunter -works_at-> Walsall exist; the wedding is not an occasion (no where/when), Southampton is only in "Alice's flight" `immediate_consequence`; Alice -visits-> America (chunk 007) and -resides_at-> Philadelphia (chunk 003) are stored as facts.

## Q507 — Rucastle's story about his daughter

**Question:** Where was Alice Rucastle during Violet Hunter's stay, and why had she left home?

**Evaluation comment:**
Must: Mr. Rucastle claimed she was in Philadelphia and had left because of an aversion to her stepmother, and that claim was false; She was held prisoner at the Copper Beeches, in the barricaded room of the locked, uninhabited wing; Her father kept her there because she would not sign a paper giving him the use of her money
Optional: Holmes said she "was said to have gone to America"; She escaped through the skylight by a ladder Mr. Fowler had arranged
Must-not: States as fact that Alice lived in Philadelphia or America; Says she was held in the cellar (that was Mrs. Toller)
Notes: Concept: stated vs claimed (a character's false claim), derivation tag.
Evidence: chunk 003 (letter: "my dear daughter Alice (now in Philadelphia)"), 004 (aversion to her stepmother, told in private), 006 (barricaded door, shuttered window), 007 (Holmes: the prisoner is the daughter), 008 (Mrs. Toller's account).
Graph path today: no. Alice Rucastle -resides_at-> Philadelphia (chunk 003) and -visits-> America (chunk 007) are plain facts with no claimant; -imprisoned_at-> Cellar (chunk 008) is wrong; -imprisoned_at-> Prisoner's Chamber (chunk 007) is right; nothing marks Rucastle's statements as his claims.

## Q508 — The man watching the house

**Question:** Who was the man Violet Hunter saw watching the house from the road, and what did he do?

**Evaluation comment:**
Must: A small bearded man in a grey suit, leaning on the railings by the Southampton Road and looking up at the window; He was Alice Rucastle's suitor, Mr. Fowler, a seaman: Holmes guessed a friend or fiancé of Alice and Mrs. Toller's account confirms Mr. Fowler watched the house; He blockaded the house, won Mrs. Toller over with money, kept Toller supplied with drink, and had a ladder ready when Rucastle went out; He married Alice afterwards
Optional: The identification is an inference from Holmes's deduction and Mrs. Toller's account, the text never says "the man in the road was Fowler" in one sentence; Rucastle had Violet wave him away so he would think Alice no longer wanted him
Must-not: Treats the watcher and Mr. Fowler as different people; Says the watcher was a stranger never identified
Notes: Concept: described person identified later (unnamed then named).
Evidence: chunk 005 (small bearded man, grey suit, railings), 007 (Holmes: "some friend of hers-possibly her fiancé"), 008 (Mr. Fowler blockaded the house, ladder, Mrs. Toller).
Graph path today: no. Three PERSON entities: `small bearded man` (chunk 005), `the man in the road` (chunk 007, knows Alice), `mr. fowler` (chunk 008); no SAME_AS or alias links them.

## Q509 — Why Violet Hunter was hired

**Question:** Why did Mr. Rucastle pay Violet Hunter £120 a year and make her cut her hair, wear the blue dress and sit in the window?

**Evaluation comment:**
Must: To make her pass for his daughter Alice, whom she resembled in height, figure and hair colour; Alice's hair had been cut off during brain-fever, so Violet's had to be cut too, and the dress was Alice's; Seen from the road laughing in Alice's dress, and waving him away, she would convince Mr. Fowler that Alice was happy and no longer wanted him; Behind it: Alice had money of her own by will, and Rucastle wanted her to sign a paper letting him use it whether or not she married
Optional: Holmes had told Violet the pay was too good, when they could have their pick for £40; Alice was at death's door for six weeks with brain-fever after he kept worrying her
Must-not: Says Mrs. Rucastle was mad and her fancies were humoured (Violet's early guess, refuted in chunk 004); Says the dress and hair were Mrs. Rucastle's whim
Notes: Concept: why (motive, cause chain).
Evidence: chunk 003 (£120, £40, lunatic-wife guess), 004 ("Mrs. Rucastle is not mad"), 007 (Holmes's deduction), 008 (Mrs. Toller: will, paper, brain-fever, hair).
Graph path today: partial. CONCEPTs "Motive for High Salary", "Rucastle's Motive for Imprisonment" (-triggers-> Alice's imprisonment), "Lunatic Wife Hypothesis" (type deduction, not marked refuted); "Alice's imprisonment" has `cause` text. The chain hire → impersonation → deceive Fowler → keep the money is not stored as linked facts.

## Q510 — How Rucastle came to be mauled

**Question:** Why was Mr. Rucastle attacked by his own dog, and what came of it?

**Evaluation comment:**
Must: Returning home, he let Mrs. Toller out of the cellar, found the prisoner gone and Holmes and Watson in the room, and ran down to loose the mastiff on them; Toller had not fed the dog for two days, and it seized Rucastle by the throat; Watson shot the dog; Rucastle survived, horribly mangled, and was a broken man afterwards, kept alive by his wife's care
Optional: Toller, sobered, cried that someone had loosed the dog; Violet Hunter cried "He's gone for the dog!"; That Rucastle loosed the dog is inferred from Violet's cry and the outcome, not narrated
Must-not: Says Toller or Holmes set the dog loose; Says Rucastle died
Notes: Concept: why (cause), occasion who.
Evidence: chunk 007 (confrontation, dog unfed two days, Watson shoots it, Mrs. Toller let out by Rucastle), 008 (broken man).
Graph path today: partial. EVENT "Dog Attack on Rucastle" (participants Rucastle, Holmes, Watson, Toller), STATE_CHANGEs "Rucastle Mauled by Dog" -triggered_by-> the attack and "Rucastle Becomes a Broken Man" -triggered_by-> "Solving of the copper beeches mystery" (wrong cause); nothing links the attack to his loosing the dog; Watson -uses-> Rucastle's Hound.

## Q511 — Plans made at the Black Swan

**Question:** What plans did Holmes and Violet Hunter make at the Black Swan, and did they work?

**Evaluation comment:**
Must: Violet was to be back at the house before three to look after the child while the Rucastles were out for the evening; Holmes and Watson would be at the Copper Beeches by seven o'clock; Violet would send Mrs. Toller into the wine-cellar on an errand and lock her in, with Toller expected to be drunk; Carried out: Mrs. Toller was locked in, Toller was asleep on the kitchen rug and Violet had his duplicate keys; But the prisoner was already gone, and Rucastle had let Mrs. Toller out on his return
Optional: Holmes had earlier promised that a telegram would bring him down "at any time"; Violet's earlier plan: write to Rucastle, cut her hair that night, start for Winchester next day
Must-not: Says Holmes or Watson locked Mrs. Toller in; Says they rescued Alice
Notes: Concept: plans (intention, due time, outcome).
Evidence: chunk 006 (back before three, Rucastles away for the evening), 007 (cellar plan, seven o'clock, outcome), 003 (Violet's plan to go to Winchester).
Graph path today: partial. EVENT "Cellar Lure Plan" (type conversation) -occurs_at-> Wine-cellar with Mrs. Toller as a participant; STATE_CHANGE "Mrs. Toller Released" -triggered_by-> the plan (wrong); no plan status, no due time (seven o'clock, before three).

## Q512 — Entering the locked wing

**Question:** Who went into the locked wing of the Copper Beeches the day before Holmes arrived, how did they get in, and what did they find?

**Evaluation comment:**
Must: Violet Hunter, in the evening, while Mr. and Mrs. Rucastle and the child were downstairs; Toller, very drunk, had left the key in the door; A bare passage, two empty dusty rooms, and a centre door barred with an iron bed bar padlocked to the wall and tied with cord, locked, with light under it from a skylight; She heard steps and saw a shadow inside, fled, and ran into Mr. Rucastle, who threatened to throw her to the mastiff if she crossed the threshold again
Optional: She had earlier seen Rucastle come out of that door in a rage, and he told her the rooms were his photography dark room; She then wired Holmes from the office half a mile away
Must-not: Says Miss Stoper went into the wing; Places the scene on the night Holmes arrived
Notes: Concept: occasion what/when/who/where, participant attribution.
Evidence: chunk 006 (whole scene, "It was only yesterday", photography, the telegram).
Graph path today: no. The chunk 006 extraction names Miss Stoper as the narrator: Miss Stoper -participates_in-> Passage Through the Forbidden Door, Rucastle's Threat of the Mastiff, Flight to the Telegraph Office; Miss Stoper -visits-> Telegraph Office and Winchester, -resides_at-> The Copper Beeches, -surveils-> Deserted Wing. A graph answer today names the wrong person.

## Q513 — Order of events at the Copper Beeches

**Question:** In what order did the strange events of Violet Hunter's stay at the Copper Beeches happen, up to Holmes's arrival?

**Evaluation comment:**
Must: Day one: Rucastle shows her the mastiff Carlo in the outhouse and warns her never to cross the threshold at night; Two nights later: at about two in the morning she sees the giant dog on the moonlit lawn; Day three: first window session in the blue dress; Two days later: second session, reading aloud; Next session: she sees the man in the road with her mirror (a week before meeting Holmes); Yesterday evening: she enters the locked wing, and that night sends the telegram; Today: meets Holmes at the Black Swan, and at seven Holmes and Watson come to the house
Optional: She arrived about a fortnight after visiting Baker Street; Two undated episodes, finding the coil of hair in the drawer one evening and meeting Rucastle leaving the wing in a rage, fall somewhere in her stay, before the evening in the wing
Must-not: Puts the window sessions before her arrival or the telegram before entering the wing; Gives calendar dates (the story has none)
Notes: Concept: happenings in order (relative valid time, no calendar dates).
Evidence: chunk 003 (a fortnight, telegram), 004 (third day), 005 (sessions, "a week ago", first day, two nights later, hair), 006 (wing, "only yesterday"), 007 (seven o'clock).
Graph path today: no. The EVENTs carry no `_valid_from` (the story has no dates) and no relative order; `query happenings` / `graph timeline` cannot order them; only "Alice's imprisonment" and "Alice's flight" have a `sequence_number`.

## Q514 — Named places

**Question:** List the named places in the story and what happens at or is said about each one.

**Evaluation comment:**
Must: Baker Street (Holmes and Watson's rooms, Violet's visit); Montague Place (Violet's letter is dated from there); Westaway's agency in the West End (the interview); The Copper Beeches, five miles on the far side of Winchester, Hampshire (the Rucastles' house); The Southampton road, past the house (the watcher); Winchester and its Black Swan Hotel in the High Street (meeting with Holmes); Southampton (Alice and Fowler's wedding); Mauritius (Fowler's government appointment); Walsall (Violet's school); Halifax, Nova Scotia (Colonel Munro's new post); Philadelphia (only in Rucastle's claim about Alice)
Optional: Lord Southerton's preserves (the woods round the house); Aldershot (hills seen from the train); The drawing-room, nursery, locked wing, wine-cellar and outhouse inside the house
Must-not: Says Lord Southerton owns the Copper Beeches (the woods are his preserves, the ground in front belongs to the house); Presents Philadelphia as where Alice was
Notes: Concept: named-entity listing (places).
Evidence: chunk 001 (Baker Street, Montague Place, Westaway's, Halifax), 002 (Copper Beeches, Winchester, Hampshire), 003 (Black Swan, Aldershot, Philadelphia), 004 (High Street, Southampton highroad, Lord Southerton), 008 (Southampton, Mauritius, Walsall).
Graph path today: partial. `query graph entity-listing --entityClass LOCATION --domain fiction` returns 22 LOCATIONs; Black Swan Hotel and Black Swan are separate, the house is LOCATION and also an OBJECT "the copper beeches" / "copper beeches"; Lord Southerton -owns_property-> Copper Beeches (chunk 004) is wrong; Aldershot and Lord Southerton's preserves are missing.

## Q515 — Named objects and their owners

**Question:** Which objects matter in the mystery, whose were they, and what part did each play?

**Evaluation comment:**
Must: The electric-blue dress, Alice's, which Violet wore in the window; The coil of chestnut hair in the locked drawer, Alice's (cut off in her illness), identical to Violet's own hair kept in her trunk; Carlo the mastiff, Rucastle's, handled only by Toller, loose at night to keep Fowler away; The ladder, which Mr. Fowler had ready at the eaves for Alice's escape through the skylight; Toller's keys, duplicates of Rucastle's, which Violet took
Optional: The piece of broken hand-mirror Violet hid in her handkerchief; The iron bed bar barring the centre door; Toller's large black linen bag; The yellow-backed novel; Watson's revolver, used to kill the dog; Rucastle's dog-cart
Must-not: Says the hair in the drawer was Violet's own; Says Rucastle used the ladder to carry Alice off (Holmes's first guess, wrong)
Notes: Concept: named objects, ownership, stated vs a character's mistaken inference.
Evidence: chunk 003 (dress belonging to Alice), 005 (Carlo, mirror, hair in drawer and trunk), 006 (black linen bag, iron bed bar), 007 (ladder guess, duplicate keys, revolver), 008 (Fowler and the ladder).
Graph path today: partial. OBJECTs exist with owners (Alice -owns-> Electric Blue Dress, Toller -owns-> Duplicate Keys, Rucastle -owns-> Carlo / Mastiff / Rucastle's Hound as three entities); Mr. Rucastle -uses-> Ladder (from Holmes's guess, chunk 007) sits beside Mr. Fowler -uses-> Ladder; Miss Hunter -owns-> Coil of Hair; the dress is split into Blue Dress, Electric Blue Dress, Electric-Blue Dress.
