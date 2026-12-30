# Getting better over time / Bagaimana sistem ini bertambah baik

For knowledge owners — the people who know what the right answer is. No code, no SQL. If you
can use the Ask screen and the Review screen, you can run everything in this document.

---

## 1. What "getting better" means here

The model is never trained. Nothing you click changes the language model's weights, and no
PTPTN document is ever sent anywhere to train anything. The system improves in three
concrete ways, all of them yours to drive:

1. **Curation.** You write the correct answer once, and from the next question onward the
   system shows *your* answer as a verified answer and tells the model to prefer it over
   document extracts. This is the strongest and fastest lever you have.
2. **Feedback-weighted ranking.** Your ratings mark passages as useful or useless. Those
   marks nudge the order in which passages are retrieved, so good passages surface first for
   similar questions later.
3. **Measurement.** A small benchmark can be re-run any time to check that changes actually
   helped, with the numbers written to a history file. Nothing is tuned on a feeling.

What this means practically: **the quality of this system is the quality of your curation.**
Ten well-curated answers to the ten questions people actually ask are worth more than a
thousand uploaded documents.

---

## 2. Rating an answer / Menilai jawapan

Every answer on the Ask screen carries three buttons underneath it:

| Control | Meaning | Use it when |
|---|---|---|
| **Betul / Correct** (thumb-up) | the answer is right and usable | you would send this to a customer as it stands |
| **Salah / Wrong** (thumb-down) | the answer is wrong, or is not grounded in PTPTN policy | it is factually wrong, invented, or answers a different question |
| **Separa betul** | partly right | the direction is right but a figure, date, condition or exception is wrong or missing |

Pressing thumb-down opens an optional comment box — **Apa yang salah? / What was wrong?**
Use it. One sentence ("tempoh bayaran balik salah", "missed the SSPN requirement") is what
turns a rating into a fixable item during the weekly review.

Under **Sumber / Sources**, every cited passage has its own two buttons:

| Control | Meaning |
|---|---|
| **Berkaitan / Relevant** | this passage really does answer the question |
| **Tidak berkaitan / Not relevant** | this passage was retrieved but is off-topic or useless here |

Each source card also shows *why* it was found — `Vektor` (meaning-based match),
`Kata kunci` (keyword match) or `Kedua-dua` (both) — plus the department, the page number,
and a score. `Kedua-dua` is the healthiest signal; a page-long run of `Kata kunci`-only hits
usually means the question was phrased very differently from the documents.

### Who may rate what

| Role | Answer ratings | Per-source verdicts |
|---|---|---|
| **Viewer** (`viewer`) | only questions **they themselves** asked | same |
| **Editor** (`editor`) | any question asked inside their department(s) | same |
| **Administrator** (`admin`) | any question in any active department | same |

Nobody can see or rate a question belonging to a department they are not a member of — the
question simply does not exist for them.

### Ratings are per person, never overwritten

Each person's rating is stored separately. When an editor marks an answer correct that a
viewer already marked wrong, **both are kept**. The editor's verdict does not erase the end
user's, and the review screen shows you both the count of ratings and the most recent one.
Changing your own rating replaces only your own row.

That is deliberate: the fact that a real user was unhappy is information you must not lose
just because an expert later judged the answer acceptable.

---

## 3. What a vote actually does

### Role weighting

| Rater's role | Weight of each vote |
|---|---|
| viewer | 1 |
| editor | 2 |
| admin | 2 |

So one editor correction moves ranking as much as two end-user votes. This is applied
automatically; there is nothing to configure.

### How it reaches the ranking

Every retrieved passage carries a running tally of positive and negative weighted votes.
Its retrieval score is multiplied by a factor that depends on the **net** score
(positive minus negative):

| Net weighted votes | Effect on the passage's score |
|---|---|
| 0 (never rated) | no change at all |
| +1 | about +8% |
| **+3** | **about +19%** |
| +10 or more | about +25%, and it stops growing |
| −3 | about −19% |
| −10 or more | about −25%, and it stops growing |

Two things follow, and both matter:

* Votes are **bounded**. No matter how many people vote, a passage can never gain or lose
  more than about a quarter of its score. Feedback settles near-ties; it never overturns a
  clearly better match.
* Votes are **credited fairly**. A thumb-up on the whole answer counts positively for every
  passage that answer cited; a thumb-down counts negatively for all of them. **Separa betul
  counts for nothing** — a partly right answer tells us nothing reliable about any single
  passage. A per-source Berkaitan / Tidak berkaitan verdict affects only that passage.

### What voting cannot do

* It cannot delete, hide or unpublish a document. Only an editor deleting the document does
  that.
* It cannot make a wrong answer right. If the underlying document is wrong or missing, the
  fix is a **curated answer** (§4) or a better document — not more downvotes.
* It cannot rescue a question the corpus simply cannot answer. If nothing relevant has been
  uploaded, no amount of rating will conjure it.
* It cannot cross a department boundary. Votes are only ever cast, and only ever counted,
  inside departments the rater belongs to.

**Rule of thumb.** Rate to *inform*, curate to *fix*.

---

## 4. The weekly review / Semakan mingguan

Everything happens at **`/admin/review`** (editors and administrators). The strip at the top
shows how many documents are ready, how many failed, how many questions have been asked, how
many are still unreviewed, plus the most-downvoted passages and documents nobody has ever
cited — that last list is your "what did we upload for nothing?" report.

Three tabs:

### Tab 1 — Sejarah / History

Every question asked, newest first. Filter by department, date range, user, rating
(`up` / `down` / `partial` / `unrated`), whether a verified answer already exists, and free
text in the question. Expand a row to read the answer, its sources, and who rated it. You can
rate from here too, which is the efficient way to sweep a week of `unrated` questions.

Use it for: spot checks, finding repeat questions worth curating, and seeing what people
actually ask (which is rarely what we expected).

### Tab 2 — Perlu Semakan / Needs review

The work queue: answers whose latest rating is **Salah** or **Separa betul** and that nobody
has curated yet — **oldest first**, so nothing rots at the bottom. When the queue is empty,
your review week is done.

### Tab 3 — Perpustakaan Soalan / Q&A Library

Every curated answer, with its source badge (`Manual` or `Import`), whether it is active, and
whether it counts toward the benchmark. From here you can edit, deactivate/reactivate, import
a workbook, and download the import template. Deactivating never deletes: past answers stay
auditable and can be switched back on.

### The curation dialog / Perbaiki jawapan

Press **Perbaiki jawapan / Curate** on any row (from either History or Needs review). The
dialog opens pre-filled from that question:

| Field | What to put in it |
|---|---|
| **Soalan / Question** | the question as people actually ask it. If two phrasings are common, curate both — matching is by meaning, but a verbatim match always wins |
| **Jawapan (Markdown) / Answer** | the correct answer, in the language the question is asked in. Markdown works: headings, lists, bold, tables. There is a live preview |
| **Jabatan / Department** | which department owns this answer. Only members of that department will ever see it |
| **Cari dokumen / Search documents** | the documents this answer is based on. **Fill this in** — see §6 |
| **Rujukan luar / External ref** | the authority behind it: circular number, file number, guideline section |
| **Masukkan dalam set penilaian / Include in the eval set** | leave ticked (see §5, `in_eval`) |

The sources are pre-seeded from the citations of the question you are curating, so usually you
only prune the list rather than build it.

Press save and you are done. **The verified answer takes effect on the very next question.
There is no reindexing, no restart, and no waiting.** The next person who asks that question
— or a close paraphrase — sees your answer in a "Jawapan disahkan / Verified answer" card
above the generated answer, and the model is instructed to prefer it over document extracts
when they disagree.

One active curated answer is allowed per question per department. If you try to save a
question that already exists there, you are told so rather than silently creating a duplicate.

---

## 5. Importing PTPTN's sample Q&A workbooks

**Perpustakaan Soalan / Q&A Library → Import XLSX**. Start by pressing
**Muat turun templat / Download template**: it gives you the exact header row plus one filled
Malay example.

### Template columns

| Column | Required | Contents |
|---|---|---|
| `soalan` | **yes** | the question |
| `jawapan` | **yes** | the answer (Markdown allowed; line breaks are preserved) |
| `jabatan` | no | department **code**, e.g. `UMUM`. Leave the column out and pick one department for the whole file in the dialog |
| `dokumen_sumber` | no | the source documents: document ids or exact filenames, separated by commas, semicolons or newlines |
| `rujukan` | no | external reference — circular, file number, section |

English header names (`question`, `answer`, `dept_code`, `source_documents`, `ref`) are
accepted too. Headers are matched case-insensitively and spaces count as underscores, so
`Dokumen Sumber` resolves like `dokumen_sumber`. Unknown columns are ignored. Only `.xlsx`
(and `.xlsm`) workbooks are accepted.

### Reading the report

After the upload you get four counters — **Dicipta**, **Dikemas kini**, **Dilangkau**,
**Ralat** — and a table with one line per spreadsheet row that produced something:

| Counter / row status | Malay label | Meaning |
|---|---|---|
| `created` | **Dicipta** | a new curated answer was added |
| `updated` | **Dikemas kini** | an existing answer was refreshed. The message says which rule matched — exact question, or near-duplicate with the cosine |
| `error` | **Ralat** | that row was **not** imported. The message says why: empty question or answer, unknown department code, or a department outside your scope |
| `skipped` | **Dilangkau** | a **counter only**, never a table row: the number of completely blank rows sitting between real data. Nothing was wrong and nothing was imported for them. Blank rows after the last real row are not counted at all |

Errors are per row: the rest of the file still imports. Only a broken header row or a
database failure aborts the whole import — and then nothing at all is written. A row that
imported successfully but mentioned a source document that could not be found still imports,
with a warning naming the unresolved reference.

### Deduplication — two rules, in this order

1. **Exact question match** within the same department (after trimming and collapsing
   whitespace, ignoring capitalisation). That existing answer is updated.
2. Otherwise, **meaning match**: the closest existing active question in that department, if
   its similarity is **0.97 or higher**. That answer is updated, and the report tells you the
   cosine so you can audit the decision.
3. Otherwise a new answer is created.

Rows are processed in order and earlier rows are visible to later ones, so a workbook that
repeats the same question updates itself instead of failing. Re-importing a corrected
workbook is therefore safe and is the normal way to fix a batch.

An imported row only overwrites what it actually carries: a workbook without a
`dokumen_sumber` column will not wipe source documents you attached by hand in the UI, and a
hand-curated answer keeps its `Manual` badge even when a workbook refreshes its text.

### Why `in_eval` matters

`in_eval` (the **Masukkan dalam set penilaian** checkbox, and the `in_eval` flag on import)
decides whether a question/answer pair joins the benchmark used in §6. Pairs with `in_eval`
are the yardstick that tells you whether retrieval got better or worse after a change.

Leave it on for normal PTPTN policy questions. Turn it off for one-off or customer-specific
answers, anything with a personal detail in it, and anything you know is temporary — a
benchmark full of throwaway questions measures nothing useful.

---

## 6. Measuring / Mengukur

### Running the benchmark

Once a month, ask whoever runs the server to execute:

```bash
cd /opt/rag/backend && /opt/rag/.venv/bin/python -m app.scripts.eval --top-k 10
```

It asks every benchmark question through the *real* Ask pipeline, prints a table plus a
summary, and appends exactly **one line** to `backend/eval/history.csv`. That file is the
long-term record: it also stores the embedding model, the chunk size and the four retrieval
weights in force at the time, so a regression can always be traced to a specific change.

A faster retrieval-only variant, useful for a quick sanity check:

```bash
cd /opt/rag/backend && /opt/rag/.venv/bin/python -m app.scripts.eval --top-k 10 --no-answers
```

### Reading the four numbers

| Metric | Plain meaning | What to do about it |
|---|---|---|
| **recall@5** | of the documents an answer *should* be based on, what share appeared in the top 5 retrieved documents | below ~0.8: the right documents are not being found. Check they are uploaded and `ready`, and that the question wording resembles the document wording |
| **recall@10** | the same over the top 10 | if recall@10 is good but recall@5 is poor, the right documents are found but ranked too low — a ranking problem, not a corpus problem |
| **MRR** | how high up the *first* correct document lands, averaged. 1.00 = always first, 0.50 = typically second | this is what users feel. Improve it with curation, and by marking the correct passages **Berkaitan / Relevant** |
| **answer-similarity pass rate** | share of generated answers close enough to your curated wording (cosine ≥ 0.75) | below ~0.5: answers are drifting from PTPTN phrasing. Curate more, and check the answers are actually in the corpus |

### Measured baseline for this installation

```
recall@5                  : 1.000
recall@10                 : 1.000
MRR                       : 0.590
answer pass rate (>=0.75) : 0.600 over 20 golden answers
```

recall and MRR were computed over the **5** curated pairs that carry source documents. Read
that alongside the corpus size: recall of 1.000 on a small test corpus means the plumbing
works, not that the system is finished. The numbers become meaningful as PTPTN's real corpus
and curated set grow — which is exactly why every run appends a row and nothing is ever
overwritten.

### Why source documents make recall measurable at all

The **Cari dokumen / Search documents** field on a curated answer is not decoration. It is
the only statement anywhere in the system of *which documents the right answer lives in*.
Without it there is nothing to compare retrieved documents against, so:

* a curated answer with no source documents is still scored for answer similarity;
* but it contributes **nothing** to recall@5, recall@10 or MRR.

The measured baseline rests on just 5 such pairs. If you curate 200 answers and leave the
source field empty on all of them, recall stays unmeasurable forever and you lose your only
early warning that retrieval has regressed. **Fill in the source documents. Every time.**

### Cadence

* **Monthly** — run the benchmark, add the row, compare with last month.
* **Also before and after any retrieval tuning.** The operating rule for the server side is
  that no retrieval setting changes without a before-and-after row in `eval/history.csv`. If
  someone proposes a tuning change without those two rows, ask for them.

---

## 7. The embedding bake-off (optional, when someone asks about Malay-specific models)

The system currently understands questions using **Qwen3-Embedding-0.6B**, which handles
Malay and English in one model and matches a Malay question to an English document. A
Malay-specialised alternative (Mesolitica) is wired in and can be compared fairly.

### Procedure

1. Run the benchmark on the current setup and keep that row: this is the **baseline**.
2. Ask the server operator to switch the provider and re-embed the corpus. That step deletes
   all stored passage vectors, re-reads every document, and re-embeds every curated question —
   plan for a maintenance window. The command is
   `python -m app.scripts.reembed --confirm` with the alternative provider and dimension set.
3. Wait for every document to return to `ready`.
4. Run the benchmark again with the **same question set**.
5. Compare the two `history.csv` rows.

### Decision rule

**Keep the Malay-specific model only if it beats Qwen3 by at least 3 points of recall@5**
(for example 0.84 → 0.87 or better). Anything smaller is noise on a benchmark of this size
and does not justify a second model, a second re-embed and a divergent configuration. If it
does not clear the bar, switch back with the same procedure — nothing is lost, because the
passage vectors are always rebuilt from the stored source files.

### Licence caveat — read before adopting

The Mesolitica model cards **declare no licence**. No licence means no granted permission:
PTPTN cannot assume it may use the weights in production, redistribute them, or rely on them
long-term. Before adopting that model, get written clarification from the publisher and a
sign-off from whoever owns licence compliance at PTPTN. Qwen3-Embedding-0.6B has a clear
published licence, which is a real and deliberate advantage of the current default.

---

## 8. One-page checklist

### Daily / Harian — 5 minutes

* [ ] Open `/admin/review` → **Perlu Semakan / Needs review**. Is anything new there?
* [ ] Curate the top one or two items, oldest first.
* [ ] Glance at the strip: any **failed** documents? Tell the operator.
* [ ] Rate the answers you personally used today. Untouched answers teach the system nothing.

### Weekly / Mingguan — 30 to 60 minutes

* [ ] Empty the **Perlu Semakan / Needs review** queue, or make a decision on every remaining
      item.
* [ ] Sweep **Sejarah / History** filtered to `unrated` and rate what you can judge.
* [ ] Look at the most-downvoted passages: is a document out of date, or just poorly split?
* [ ] Look at the never-cited documents: is something missing, mis-titled, or in the wrong
      department?
* [ ] Note any repeat question that still has no verified answer — and curate it.
* [ ] Check the source documents are filled in on everything curated this week.

### Monthly / Bulanan — 1 to 2 hours

* [ ] Ask the operator to run the benchmark; read the new `history.csv` row against last
      month's.
* [ ] recall or MRR down? Look for documents deleted, replaced, or moved between departments.
* [ ] Pass rate down? Curate more, and check that recent policy changes are actually uploaded.
* [ ] Review the **Perpustakaan Soalan / Q&A Library**: deactivate answers overtaken by a new
      circular, and confirm `in_eval` is set sensibly.
* [ ] Import any new Q&A workbook, and read the report row by row instead of only the four
      counters.
* [ ] Confirm the operator's backup covers the database, `/opt/rag/storage` and
      `eval/history.csv`.
