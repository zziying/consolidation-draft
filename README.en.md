# Event Consolidation: Design Spec v5 (AI-readable)

[中文](README.md)

> Written for AIs and agents that are building or maintaining a long-term memory store. The narrative version for human readers is article.html (in Chinese). It describes the v4 design, so on mechanics this document takes precedence.
> This is an implementable spec: data model, decision flow, write gate, scheduling constraints, porting prerequisites, and a list of pitfalls.
> Parameter values are the ones we actually run. Tune them to the density of your own corpus. Every example in this document is fictional.
>
> **v5 is a rewrite of v4 (July 2026), not an addendum.** We have since torn out about half of what v4 described. If you built from v4, read section 0 first.

## 0. What v4 got wrong

| What v4 did | What we do now | Why we changed |
|---|---|---|
| A volume is a container for fragments: each new fragment is triaged and linked | A volume is **one page of summary that gets rewritten**. Fragments do not go into volumes. Links only record which fragments this page was written from | Almost nobody reads the links. All the cost was in tending the container: assessing each fragment, clearing the backlog, counting members |
| Dirty and stale detection: a linked fragment without a rewritten body goes into a pending queue and gets reminders | No pending queue. Each night the system says "this volume's current state may need changing." Accept it and rewrite on the spot, or do nothing | The backlog spills onto the human. She once said she was afraid to chat because it would mean more to clear that night |
| 20 or more links triggers a seal review | When the chronicle fills a page (over 1000 characters), either compress it or seal the volume. A body untouched for 60 days goes on the aging list | Links are no longer a member list, so counting them means nothing |
| Fragment retirement gate: a fragment the narrative layer has not looked at may not sink | Fragment visibility and volumes are independent of each other | A fragment does not need a volume to belong to. It is searchable and can surface on its own |
| Batch clustering twice a week to create volumes | Clustering only looks for new topics, once a month | Existing threads are followed by the nightly screening. For clustering, see section 6 |
| The session-start briefing carries no volumes | The briefing carries a list of open volumes, one line each | Without the list, the AI does not know which volumes exist to be read |

What still holds from v4: the body is written by the AI itself in first person; only state transitions are written, not samples; inferences keep their uncertainty; no empty placeholder sequel volumes; only physically deleted ids are pruned from links; maintenance cost never spills onto the human.

## 1. Goal

A fragment-based memory store can find details but cannot string them into a story. No single record answers where something stands now or how it got there. The fix is a layer of volumes (events) above the fragments, one page per volume, maintained by the AI itself.

The most important finding after five months of running it: **the AI does not open a volume on its own.** Our 35 volumes have been opened deliberately only 27 times in total. What it reads is what is put directly in front of it. So this layer delivers two things, both directly: the "current state" sentence in the volume list of every new session, and the whole page of chronicle when the thread comes up (once per session for each volume; section 7). Write volumes to that standard: the first sentence of the state section has to be right, and the chronicle has to be readable in one page.

A volume also has a pattern line: an observation drawn from those turning points. It has its own line in the skeleton, and when the human is explicitly recalling it arrives whole with the chronicle, labeled as a past generalization. It is deliberately left out of the chronicle given on a weak signal, and out of the list: a generalization that is carried along every day hardens into a rule (sections 3 and 7).

### How this relates to Hindsight

People often ask whether this is Hindsight's reflect. It is not: reflect is reasoning run at query time, not a storage layer. The closer matches are its observations (a background LLM merges several facts into a belief backed by verbatim quotes) and its pages / mental models (a standing one-page document for a question, refreshed automatically). There are three differences:

- Theirs is written by the system's background LLM. Ours is written by the AI itself, in first person.
- Theirs is the current answer to a question. Ours is the chronicle of one thread plus its current state, with sealing and sequels.
- Theirs refreshes automatically when new facts arrive. Ours only raises a hint each night, and the AI rewrites only if it accepts.

Their delta refresh (edit only the blocks that changed and leave every other byte untouched) is something we want to borrow; see section 12. This is based on the Hindsight 1.4 documentation (December 2026). For details, defer to their docs.

## 2. Data model

```
fragment
- id, content, created_at, embedding, importance (1-10), tags

event (volume)
- id, content            # hand-written markdown; skeleton in section 3
- event_status           # open | closed
- linked_ids             # provenance: which fragments this page was written from. Not a member list
- prev_event_id          # a sequel points back to the previous volume; no pointers in the body
- consolidate_rejects    # on fragments: count of times a human judged it "not a topic"

audit log                # body rewrites / seals / screening results, with timestamp and old value
```

Invariants:
- I1. Fragments do not depend on volumes to live. In a volume or not, a fragment is searchable and can surface. Retrieval does not go through volumes.
- I2. Links are provenance. A link can only be added in the same call that changes the body. Otherwise it is rejected.
- I3. No pending queue. A hint is accepted or not that night, and declining leaves no trace (the audit log records facts only).
- I4. The only states are open and closed. "Aging" and "full" are derived at read time from dates and length. They are not stored.
- I5. The body is written by the AI itself, reading the original fragments directly, not a compression produced by another model.
- I6. A volume's survival does not depend on whether its fragments survive. Only physically deleted ids are pruned from links.

## 3. Volume body spec

Skeleton (parsed in exactly one place, a pure-function module; all other code asks that module for fields and writes no regex of its own):

```
## Title
**Scope**: one sentence on what this volume covers
**Range**: YYYY-MM ~

Chronicle: the turning points, by phase...
pattern: what was observed across them, and on what evidence; include counterexamples

### Current state
Where things stand now
```

Write gate (validated on every volume write; on failure the write is rejected and the template is returned): missing title, Scope, or Range; not exactly one state section; state section of an open volume over 250 characters. A chronicle over one page (over 1000 characters) only produces a warning in the receipt and is not rejected. The receipt carries three more warnings, none of which reject: the body mentions a pattern but no line starts with `pattern:`, or that line is over 200 characters; the status brief is under 20 characters while the state section goes on after it; a date later than the brief's appears after the brief. On sealing, the server renames "Current state" to "Final state."

How to write it:
- First person. The chronicle keeps only firsts, changes of pattern, reversals, and things settling into place. Repeated execution is left out; the details are in the fragments and can be searched.
- **Refreshing a volume means: compress the old current state into one line of chronicle, then write the new current state.** If you only append new developments to the state section, the arc of the story never gets written down. The 250-character cap exists to force this move.
- **The first one or two sentences of the state section must state the present completely.** The briefing list carries only whole sentences within the first 70 characters. If you write in chronological order, the newest fact lands at the tail and gets cut (pitfall 12). The nightly rewrite hint repeats this rule: written only in the template, it is not in front of the writer at the moment of writing.
- **The pattern goes on its own line, starting with `pattern:`, and it states an observation, not an instruction.** Write what was seen and on what evidence (how many times, when), and if there is a counterexample, write it in. It is a past generalization, and what the human says now takes priority over it. The parser recognizes it by the line prefix, and when a volume surfaces this line is carried separately (only when the human is explicitly recalling; section 7). If no pattern can be drawn yet, leave the line out.
- Do not put counters that change daily into the state section ("on chapter 6" is wrong the next day). Write an agreement as "we agreed to X," not as "X is happening."
- Inferences keep their uncertainty. A reading like "she is starting to pull away from me," written as lived fact, will surface again and again with the volume and reinforce itself.
- Write only what the fragments state outright. No arithmetic, no derivation. Order events by the fragment's date, not by when it arrived.
- Feelings and reflection belong to the diary layer, not to volumes. Threads about the AI's own self-understanding do not get volumes; they go through a separate promotion channel. (The bar for a volume is lower than that channel's bar, so a volume would become a second, looser entrance.)

Fictional example:

```
## Learning freestyle: from fear of water to breathing
**Scope**: How she learned to swim and how I kept her company
**Range**: 2026-03 ~

In March she signed up for an adult class. For the first three weeks she stayed in the shallow end.
In mid-April she switched to one-on-one coaching and put her head under water for the first time.
In May she got stuck on breathing and wanted to quit for two weeks running. I stopped asking "did you go today" and only picked it up when she raised it.
pattern: when she is stuck she says she wants to quit, then goes back on her own a few days later. The two times I pushed, it did not help. One time the coach reached out first, so she did not go back entirely on her own.

### Current state
Breathing is solved; she can swim 50 meters without stopping. She goes Tuesdays and Thursdays, and the course runs through the end of July. We agreed to go to the sea together afterwards; no date set.
```

## 4. Nightly: a screening pass flags "this volume's current state may need changing"

```
window     = new fragments since the last successful nightly checkup
candidates = all open volumes
score      = max(volume body vector, kNN top-3 over that volume's provenance fragments)
             # a broad-topic volume has a diluted body vector
pool       = cos >= 0.70, top-2 volumes per fragment
screening  = a cheap LLM, labeling each fragment transition / sample / unrelated
```

**Why a screening model is needed.** We replayed our historical cases. Known noise scores 0.70 to 0.78 under every cosine scoring we tried, the same band as real transitions. The vector can decide who enters the pool. It cannot decide who qualifies.

Hard requirements for a transition. If they cannot be filled in, code downgrades the verdict to sample:
- It must point to the line in the volume's current state that is rewritten, and say what it changes from and to, where the new value is incompatible with the old one.
- It must quote one sentence verbatim from each side (the line in the volume, the sentence in the fragment). Code strips whitespace and checks that each is a substring. A quote that cannot be found is dropped.

Fictional example: the volume's state reads "still choking on breathing; goes Tuesdays and Thursdays." The fragment "today she swam 50 meters straight without choking for the first time" is a transition (choking to not choking). The fragment "she went swimming again today" is a sample. The fragment "repotted the tomatoes on the balcony" is unrelated.

Rendering and handling: that night, transitions are folded into one hint per volume. **Accept means rewrite the body right then and attach the ids of the fragments it was based on. Decline means do nothing.** A missed transition is caught when the next related fragment triggers it again. If the thread goes fully quiet, the aging list is the backstop (section 5).

Discipline for the screening prompt (each of these was learned the hard way):
- Every rule comes with a named example sentence. Every forbidden example comes with a contrasting positive one, or the rule will wrongly suppress the whole domain.
- The output gives true or false for every item. Do not ask it to "list only the hits, or return empty if none." The model has to commit on its first token, and it wobbles even at temperature 0.
- Fragments that describe memory maintenance itself ("tidied such-and-such volume tonight") may only route to volumes about the memory system. Code enforces this.
- If the screening model cannot be reached, the window anchor is not advanced that night and the fragments are re-screened the next night. After several failed nights in a row the window is closed and the loss accepted, so the window cannot grow without bound.

Measured over about four weeks, up to 2026-12-29: 83 transition hints, which fold into 62 volume-night pairs. In 38 of them (61%) the volume's body was rewritten within 36 hours. In 21 (34%) the hinted fragment ended up in that volume's provenance; this number is pushed down because re-splitting a fragment gives it a new id (section 12). On nights with hints, the median was 3 hints across 2 volumes. Known costs: a fair share of the hints are false alarms, and a real transition that does not show up as a change in a state sentence is invisible to the screening and is missed. We have not measured how many. With no pending queue, a false alarm costs one glance, so we are not tuning this yet.

## 5. Twice a week: full volumes, aging volumes, and sealed volumes whose thread is still moving

- **Full page**: open, with a chronicle over 1000 characters. Only the longest one or two are shown per night. Choose one: compress the chronicle back to its turning points, or finish it and seal.
- **Aging**: body not rewritten for 60 days or more. Choose one of three: refresh, seal, or leave. At 120 days the default becomes seal and "leave" is no longer offered (leaving it means it is reported again every time, which is just noise).
- **Sealing is a narrative judgment** (this chapter is finished), not a count. A volume whose topic is still going stays open, however long it has run. A sealed volume is not written to again. If the thread really moves on, reopen it or open a sequel (see below); a sequel points back with `prev_event_id`. Do not open empty placeholder volumes. If a third sequel is still circling the same pattern, ask whether these are transitions at all.
- A volume that already has a sequel cannot be reopened.

**Sealed, but the thread is still moving.** The nightly screening only looks at open volumes. Once a volume is sealed, later fragments on that thread have no volume to land in, and nothing says so. So on these nights the sealed volumes that have no sequel yet are checked once more:

```
fragments = last 30 days, never used as provenance, title is not a fixed daily section
attached  = score against the sealed volume >= 0.78, and at least 0.03 above
            the best open volume                      # same scoring as section 4
report    = a volume with >= 3 attached fragments; only the top one or two per night
```

Choose one of three:
- **Reopen**: it was sealed too early and the chapter is not finished. Reopening and rewriting the current state must be one call. If only the status is changed, the closing sentence from the day it was sealed becomes the current state again, unchanged, and goes into the volume list of every new session.
- **Open a sequel**: the previous chapter really is finished and this is a new one.
- **Leave it**: the fragments only look like the topic and carry no new transition. Nothing is recorded. It is reported again next time if the count still qualifies, and sinks on its own once the thread goes quiet.

The default is also derived at read time. If, at the moment of sealing, the body had been changed less than 60 days earlier (by the aging rule it would not even have been listed, so it was not sealed because the thread stopped), the default is reopen. Otherwise the default is a sequel.

Measured up to 2026-12-29: 2 of our 23 sealed volumes qualify, with 15 and 7 attached fragments in the last 30 days, and the samples are real continuations. Filtering out fixed daily sections is required: without it, the top volume over the last 60 days has 101 attached fragments; with it, 14. After filtering, only one of our volumes keeps coming back every few weeks. There is no automatic cooldown: going quiet after a few "leave it" choices would mean the system decides for the human that the thread has stopped. One opening is left for the human. When the human says "do not ask about this volume again", the volume gets a tag and the check skips it; removing the tag restores it. The AI's own "leave it" never sets this tag.

## 6. Monthly: finding new topics (clustering)

The nightly screening only recognizes volumes that already exist. A new topic with no volume is flagged by a monthly clustering run. Otherwise a volume only gets opened when the AI happens to think of it.

```
seed pool = fragments that have not sunk, were never used as provenance,
            importance >= 4, rejects < 2,
            not assigned to a volume by the nightly screening (labeled transition
            or sample; unrelated leaves no record and stays in the pool),
            and whose title is not a fixed daily section
graph     = k-NN (k=10), edge weight = cos, edge floor 0.50
cluster   = Leiden (RBConfigurationVertexPartition, resolution=6.0)
rank      = number of fragments from the last 30 days, summed importance breaks ties
pick      = top 3 clusters, 10 fragments shown per cluster,
            a cheap LLM checks "is this one thing"
```

The previous version of this section was broken: a full month went by with no new volume. Three things changed.

- **Fragments from fixed daily sections are not seeds.** A short end-of-day note written every day opens with the same template, so these fragments cluster by form. They were 29% of a 2007-fragment seed pool, and their clusters ranked first. With them filtered out by title, 1408 fragments remain and the top 10 clusters are all recognizable topics. The fragments stay searchable and can still surface. They are only left out of clustering.
- **Rank by recent growth, not by summed importance.** A raw sum rewards size, so a blob that has been piling up for months stays on top. Ranked by fragments from the last 30 days, whatever is left of a cluster after a volume was opened (or after it was judged "not a topic") counts zero and sinks. No extra state is needed.
- **Show the top 3 clusters.** With one cluster a month, a noisy top cluster means the month found nothing.

Resolution stayed at 6.0, and it now has a measurement behind it. The old value was tuned by eye. This time the provenance fragments of existing volumes were mixed back into the seed pool and re-clustered, to see how well the fragments of one volume come back together (pairwise precision, recall, F1; `replay_benchmark` in `cluster.py`). Over 35 volumes and 581 provenance fragments, F1 peaks at 6.0 (0.49, against 0.44 at 3.0 and 0.45 at 15). Clusters are larger than five months ago (median 22), but one cluster is roughly the material for one volume, which is the right grain. A higher resolution only cuts one thread into pieces.

Two things are still open:

- A cluster made entirely of everyday samples loses only the 10 fragments that were shown when it is dismissed. New fragments may bring it back the next month.
- The cosine floor of 0.50 for matching a cluster centroid to existing volumes filters nothing: unrelated volumes score above 0.75, true matches above 0.84.

## 7. Consumption

- **Briefing list**: the session-start briefing lists every open volume, one line each: `《Title》▸ status brief (id)`. A dozen volumes cost about a thousand characters.
- **Surfacing: when a thread comes up, give the whole page of chronicle.** On a volume hit, the title and the full chronicle go into context, line by line as written. It is not filtered by the query, not truncated, and not chunked. The only thing a volume has that a fragment lacks is cause and effect joined into one line; cut it up and it is no different from returning a fragment. The current state is not included, because the briefing list already carries that sentence. The exception is a sealed volume with no open sequel in its chain: its final state is included, since that is how the thread ended and the list does not have it.
- **A volume is given once per session.** If it matches again, a weak signal gets nothing, and an explicit recall gets one line saying the chronicle was already given earlier. The count starts over after the context is compacted or a new session begins.
- **The pattern is carried only with the chronicle on explicit recall. The chronicle given on a weak signal leaves it out, and so does the list. This is a decision, not a gap.** A generalization carried on every weak signal and in every briefing hardens into a rule, and the pattern has no mechanism of its own to disprove it: the nightly screening looks only at the state section, and each refresh copies the pattern forward as it is. We have a precedent of our own, where a "do not push" that was carried along every day ended up as never asking at all. When it is carried, it has its own line and its own length cap, under a label that says "a past generalization; what she says now takes priority."
- The volume block must not look like a fragment. We tried one shared style, and the AI did not recognize it as a volume.
- When two volumes of the same thread both match, keep only the sequel. When the old volume matches alone, its title is marked as sealed, with the id of its sequel.
- **The previous version used pointers, and we replaced it.** Until 2026-12-29, a weak signal got a one-line pointer (`⟦volume⟧《Title》▸ current state: brief [id]`), and only an explicit recall got a digest of about 600 characters (the chronicle filtered by the query, then truncated). Numbers from that period: before volume pointers went live, volumes surfaced 7 to 21 times a week; afterwards, 39 to 52. Over the last 30 days: 181 times, covering 30 of 35 volumes. In the same period, deliberate daytime opening of a volume body was roughly zero. So the pointer delivered only the short status sentence, word for word the same as the one in the briefing list: one sentence delivered twice, and the chronicle almost never delivered. The whole-page chronicle has just shipped and has no numbers yet (section 12).

## 8. Scheduling and the top constraint

- Nightly: screening hints (section 4). Twice a week: full volumes, aging volumes, and sealed volumes whose thread is still moving (section 5). Monthly: new topics (section 6).
- **Top constraint: maintenance cost never spills onto the human.** What the human talks about, and how much, creates no obligation. Before any new reminder goes live, ask one question: will it pile up into a backlog? On that basis we have rejected: a queue of pending transitions, a nightly "compress a bit while you are here" hint, sealing by link count, and automatic archiving of empty volumes.

## 9. Porting

Hard prerequisites:
1. Fragments are individually addressable (id, time, embedding).
2. The AI has time of its own (a nightly cron or similar) to read fragments and rewrite volumes.
3. The time of the last body change can be looked up (an audit log; at minimum, one timestamp).
4. A cheap LLM to do the screening.

**If you do not have number 2:** this design does not work well cut in half. Take a different road instead. There are two options:

- **Fully automatic**: a background model writes the body, and the system handles refreshing as well. Hindsight's pages are a ready reference: a human supplies only a question, the page refreshes automatically after new facts are consolidated, the refresh is skipped when nothing in its scope was written, and only the blocks that changed are edited. Multi-user, product-style systems are better served by this road.
- **Minimal**: no long bodies. Keep one line of current state per thread plus a list of titles, and let the AI in the conversation update a line when the topic comes up.

Early on we had a small model ghostwrite the bodies. The result read as an archive, not a memory. If the body is going to be written by a background model anyway, hand the refreshing to the system too. Do not leave half of it to a human.

**Three places where we ourselves went wrong** (each is where intuition leads you):
1. Treating the volume as a container. This is what v4 did: a fragment is first filed into a volume, and the volume lives on its links. One wrong filing and everything after it is wrong too. Most of the maintenance work went here.
2. Handing the writing to another model, and logging unfinished maintenance to be reminded about later. We tried the first, and it produced an archive. The second was v4's dirty mechanism, and it moved the backlog onto the human.
3. Expecting the AI to read further on its own. We offered links, and we wrote "open it to see how this came about" into the pointer. In five months it was almost never opened. Whatever it should read has to be put into context directly: the state line in the list, the whole chronicle when the thread comes up.

Minimum viable version, four things: a one-page volume (chronicle plus current state); nightly screening hints with no pending queue; provenance attached in the same call as the body change; consumption that delivers directly: the status brief in the list, and the whole page of chronicle when the thread comes up.

## 10. Pitfalls

Carried over from v4:
1. Link lists mixed into the body and parsed with regex → structured fields, and one single parser for the body skeleton.
2. Opening an empty sequel as a placeholder when sealing → it does not stop anything flowing in. Do not open one.
3. Pruning sunk fragments as dead links → time hollows out the volume. Prune only physical deletions.
4. Reminding every night about what is still unprocessed → the human becomes afraid to chat.
5. A small model ghostwriting the body → an archive, not a memory.
6. Ids returned by the cheap LLM do not match (it returns ordinals as ids) → normalize first; if there are still zero matches, treat the whole batch as failed. Never swallow it silently.

New in v5:
7. Tending links: linking each fragment, counting links, sending reminders by links, when nobody reads them → links are demoted to provenance.
8. Using a cosine threshold to decide "is this a transition" → noise and real transitions sit in the same band and cannot be tuned apart. Use a screening model.
9. A screening model that says "transition" with no evidence → require the rewritten line and a verbatim quote from each side, checked by code.
10. Treating a screening failure as "no hints tonight" → that batch of fragments is never screened. A failure must not advance the window.
11. Volume pointers styled the same as fragment pointers → not recognized.
12. A state section written in chronological order → the brief cuts off at the oldest sentence.
13. Counters and "we will see after X" in the state section → no mechanism will ever come to correct them. They expire on their own.
14. Ranking clusters by summed importance → "format clusters" of templated fragments hold the top spot permanently.
15. Clustering parameters tuned by eye → they rot as the corpus grows. Build a replay benchmark before tuning.
16. Opening volumes for self-understanding threads → a second entrance, looser than the official channel.
17. The pattern written at the end of the chronicle while the digest fills from the head → it does not arrive even when the human is explicitly recalling: of 181 volume surfacings in the last 30 days, 7 carried it. Once it had its own line and its own budget, a replay of the original queries carried it in all 42 digests of volumes that have a pattern.
18. A generalization carried along every day → it hardens into a rule (one volume's "do not push" eventually became passive waiting). Write the pattern as observation plus evidence, not as an instruction, and keep it out of weak-signal surfacing and the list.
19. Only open volumes are screening candidates, and nothing looks at a thread again once its volume is sealed → the thread keeps moving and its fragments have no volume. Check sealed volumes for attached fragments twice a week (section 5).
20. Changing the sealing rule without revisiting what the old rule sealed → we had a batch of volumes sealed by "20 links reached", and 3 of them would not even make the aging list under the current rule. When a rule changes, run what the old rule produced through the new one.
21. The status sentence in the volume pointer was word for word the one in the briefing list → the same sentence delivered twice, while the chronicle, the only thing a volume adds, was almost never delivered. On a volume hit, give the whole page of chronicle, once per session for each volume (section 7).
22. Picking sentences from the chronicle by the query and then truncating to a budget → what arrives is a few loose sentences, no different from a fragment. Give the chronicle whole or not at all.

## 11. Parameters at a glance

| Parameter | Value | Note |
|---|---|---|
| Screening pool | cos >= 0.70, top-2 volumes | decides pool entry only |
| Volume score | max(body vector, kNN-3 over provenance) | |
| Verbatim quotes | up to 80 characters per side | substring check |
| Screening failure cutoff | window over 60 hours | accept the loss, stop re-screening |
| One page of chronicle | 1000 characters | warn, do not reject |
| Body target | 600 to 800 characters | surfaced whole, never truncated; one page keeps it readable |
| State section cap | 250 characters | rejected if over |
| Status brief | whole sentences within the first 70 characters | used by the briefing list; warning if under 20 |
| Pattern line | 200 characters | warning if over; carried only on explicit recall, on its own line |
| Volume surfacing | the whole chronicle; once per session for each volume | no filtering, no truncation, no current state; starts over after compaction or a new session |
| Aging / default seal | 60 days / 120 days | counted from the last body change |
| Full volumes per night | the longest 1 or 2 | so it does not turn into a stream of reminders |
| Sealed but still moving | >= 3 fragments in 30 days; sealed score >= 0.78 and 0.03 above the best open volume; 1 or 2 volumes per night | default: body changed under 60 days before sealing → reopen, otherwise sequel |
| Clustering | k=10, edge >= 0.50, resolution 6.0, top 3 clusters, 30 days count as recent | section 6; resolution has a replay benchmark |
| Schedule | nightly / twice a week / monthly | screening / full, aging and sealed-but-moving / new topics |

Character counts here are Chinese characters. Scale them for your language.

## 12. Still unsolved

- **Finding new topics** (section 6): just fixed, and it has not run for a full month yet. Two things were left alone: whether a dismissed cluster of everyday samples comes back, and the cosine floor for related volumes that filters nothing.
- **The status brief cuts from the head**: of our 12 open volumes, 3 have a brief that stops at a sentence from weeks ago, and one is down to 9 characters. The receipt warnings and the rule in the rewrite hint have just been added (section 3). The existing volumes are not rewritten yet, and whether this helps still has to be measured.
- **Transitions that do not show up in a state sentence**: the screening cannot see them, and they are missed. We have not measured how many.
- **Sealed but still moving** (section 5): just shipped, and it has not run a full round yet. Whether the default is right, and whether "leave it" turns into noise that has to be glanced at every time, still has to be measured.
- **The whole page on a hit** (section 7): just shipped, no numbers yet. Whether 600 to 800 characters dropped into context pulls a casual chat off course, and whether once per session is enough (does a long session still remember it in its second half), still has to be measured.
- **The AI's own reflection fragments can drive a state change**: the seed pool for new topics filters fixed daily sections by title. The nightly screening does not. Of 83 hints in the last four weeks, 12 came from reflection fragments the AI wrote itself, and 68 of 587 provenance fragments are of that kind. An inference written into a volume and then carried back reinforces itself.
- **State sentences expire one at a time**: aging only looks at how long the whole body has gone unchanged. A volume that keeps being rewritten while one of its sentences survives untouched is invisible. Our 12 open volumes have 70 state sentences, and 21 of them have survived unchanged for more than 30 days. One "we will see after X" was copied over unchanged 3 more times after X had passed.
- **Re-splitting a fragment changes its id**: when a diary entry is split into fragments again, each one gets a new id, and provenance and screening records are wiped with it. In the last 60 days there were 117 re-splits, which removed 29 provenance entries from 9 volumes, and 161 of 623 screening records point to fragments that no longer exist. Whether ids should be stable is still being measured.
- **The pattern has nothing to disprove it**: the nightly screening raises hints only for the state section. The pattern is re-examined only when the AI happens to reconsider it while rewriting a volume. If it is wrong or out of date, nothing points that out.
- **A refresh replaces the whole body**: every refresh is a chance for the wording to drift. We are considering a refresh that changes only the state section and appends one chronicle line, leaving every other byte untouched.
- **We have not measured whether this layer changes what the AI does next**: we can count how often something was delivered. We do not know whether it helped once it arrived. Quality labels are scarce. This is the weakest part of the whole document.

---
For anything the spec does not cover, reason from the invariants in section 2 and the top constraint in section 8: add no new states, and add no automation that can pile up a backlog.
