# Design

Written before the ten fixed ideas were run. Later changes are listed at the end with their reason.

## Who it is for, and the question it answers

A person has one idea and wants a short clip. A picture model takes seconds or minutes per picture,
it fails now and then, and it may charge for every picture. The tool must take the idea, ask for what
is missing, show a storyboard, and then get four pictures made without losing work and without paying twice.

The question of this project is not "are the pictures beautiful?". It is:

> Can the queue finish the job, never pay twice for one picture, and never pass the spending cap,
> when the picture service is busy, silent or repeating, and when the server is killed half way?

**All money here is simulated.** One picture costs 4 simulated cents. That price is an assumption, not a
real price list. There is no payment code in this project.

## The parts

```
 browser (React)  <-- live events --  web server (FastAPI)  -- submit / query / fetch -->  picture service
                                       queue + ledger (SQLite)                              its own queue + its own bill
                                       question and storyboard writer (Ollama)              local image model (OpenVINO)
                                       clip maker (ffmpeg)
```

The picture service is a separate program with its own database. It plays the part of a supplier. This gives
two things that a single program could not give:

* a kill of the web server really leaves a picture being drawn somewhere else;
* the supplier's bill is written by other code than our ledger, so the two can be compared.

One interface covers every picture maker (`app/providers/base.py`): `submit`, `query`, `fetch`, and `lookup`
for services that know request keys. A cloud service can be added behind the same interface
(`app/providers/cloud.py`). **No real cloud service was ever called.** That adapter is only tested
against a pretend service in the tests.

## Rules for the queue

1. The hold and the state "sending" are saved before the request leaves.
2. A failed submit is sorted by one question: could the other side have accepted it?
   * No (connection refused, HTTP 429, refused text): try again, or stop, freely.
   * Maybe (time limit passed, HTTP 5xx, broken reply, or any error that nobody planned for): keep the hold and send again **with the same key**.
3. The key changes only after the service has said that the last try is over and cost nothing.
4. Waits grow: 2 s, 4 s, 8 s ... at most 60 s, each multiplied by a random 0.5 to 1.0, so that many jobs
   do not come back at the same moment. A `Retry-After` from the service (seconds or a date) is always respected, and it holds back
   the whole queue, not one job.
5. After 6 failed tries the queue stops trying and asks the person.
6. A query or a fetch without an answer costs nothing. It is repeated and never leads to a new order.
7. A service that ignores request keys is treated differently: after silence nothing is sent again.
   The person decides, and the unknown picture is counted as bought.

## The moment between "finished" and "written down"

The service finishes a picture and charges for it. Our server learns this only at the next query. If the server
dies in between, the charge exists on the supplier's bill and not in our ledger.

| Server dies ...                                             | What the database says | After the restart                                          | Money |
|-------------------------------------------------------------|------------------------|------------------------------------------------------------|-------|
| before the hold is saved                                    | queued                 | sent as if nothing happened                                | nothing spent |
| after the hold, before the request leaves                   | sending + hold         | same key is sent again; the service has never seen it      | one charge |
| after the service accepted, before we saved its job number  | sending + hold         | same key is sent again; the service gives the same picture | one charge |
| after the service finished, before we saved the charge      | drawing + hold         | query says finished; the hold becomes a charge             | one charge |
| after the charge, before the file is saved                  | saving + charge        | the file is fetched again; fetching is free                | one charge |

The hold covers the gap. In the window the page shows the 4 cents as "on hold" and not as "spent". The amount is
right, only the label is late. So at every moment: `real cost <= charges + holds <= cap`.

What this does **not** cover: a service that ignores request keys (rule 7), a service that charges more than its
quoted price (the ledger records the real amount, and the cap can be passed by the difference), and a service that
takes a request later than reply limit + settle time (5 s + 5 s) after a person pressed stop.

## The spending cap

The check and the hold are one database transaction. If charges + holds + the next price would pass the cap, the project
stops and the page asks: raise the cap, or stop. Nothing else is sent for that project until a person answers.

## Two models, one small computer

The language model and the picture model do not fit in memory together. While a question or a storyboard is due,
no new picture is sent; the pictures in flight finish; the picture service is told to free its memory; the language model
runs with `keep_alive: 0`, so it leaves memory at once. The picture service also lets go of its model after 60 idle seconds.

## How it is judged

These marks were set before the runs.

**A. Ten fixed ideas** (`data/ideas.json`), four pictures each, drawn by the local image model through the normal web
interface, with the faults of `data/faults_ideas.json` switched on and the server killed twice while a picture is being
drawn. Every "draw" request is sent twice, as a double click would. The answers to the questions are written in advance.

| Measure                                             | Pass mark          |
|-----------------------------------------------------|--------------------|
| ideas that end with a joined clip of four pictures  | 10 of 10, else report the number |
| charges on the service's bill for one ordered picture | never more than 1  |
| highest charges + holds of any project              | never above its cap |
| our ledger against the service's bill               | the same keys and the same amounts |
| total time of the 40 pictures                       | under 3 hours      |

An idea counts as finished when the clip exists, has the right length and holds four pictures that are not blank.
It does not count picture quality. Every picture is also looked at by eye before it is published. Pictures that are
unfit to show are left out and counted. They still count as finished jobs, and the README says both numbers.

**B. Fault trial with the stand-in** (plain cards drawn in a moment, so that many jobs fit in a minute). The same orders
and the same fault rules go to three callers:

1. *plain loop*: sends a request, and on a time limit sends it again;
2. *loop with a key*: the same, but each picture gets a random key that lives in memory;
3. *this queue*.

Each is run without a kill and with a kill and restart in the middle. Counted on the service's bill: pictures paid for more
than once, projects above the cap, pictures missing. Pass mark for the queue: 0, 0 and 0. The two loops have no
pass mark. If the loop with a key does as well as the queue, the README must say so.

**C. Kill trial.** The server is killed at least 20 times: at each named point of the table above, and at random moments.
Pass mark: every picture arrives, one charge each, ledger and bill agree.

**D. Mutation check.** At least 10 deliberate breaks of the engine, the ledger and the service. Every one must turn a test red.

## Counted as failure

One double charge, one cap passed, one lost picture, or a ledger that differs from the bill is a failure of the project,
whatever the pictures look like.

## Picture size and speed

640 x 384 pixels and 4 steps, chosen from the first measured pictures before the batch. See "Changes" below.

## Safety and content

The ideas are harmless everyday scenes. Descriptions with brand names, artists' styles or violent words are refused by a short
word list. This is not a safety system. The model's own safety checker is not run, because the OpenVINO runtime used here
does not load it. The word list and a look at every published picture take its place in this demo. That would not be enough
for a public service.

## Licences and sources

* Picture model: `OpenVINO/LCM_Dreamshaper_v7-int8-ov` on Hugging Face, licence MIT on the model card (read 2026-12-25),
  revision `340a03e5488f36f7f222e6efa29819850ad7e4be`. Not stored in this repository; `tools/fetch_model.py` downloads it.
* Language model: `qwen3.5:4b`, run by Ollama on this computer. Not stored here.

## Changes

* 2026-12-25, before the batch: the very first picture took 72 seconds, the later ones 5 to 12 seconds, on the built-in graphics chip. The model needed
  3.4 to 5.4 GB while loading (`results/first_pictures.json`). Fixing the model to one size cut the loading time from 130 to 23 seconds.
  Chosen: 640 x 384 pixels, 4 steps. The time limit alone would allow larger pictures. Memory is the reason to stay small:
  the first compile of a larger size may not fit beside other programs.
* The plain name "GPU" could have picked the second graphics chip of this computer, so the program looks for the built-in one by type.
* 2026-12-25, after the first ten storyboards and before any picture of the batch: two questions had been cut off in the middle, because
  the program kept only 18 words. The limit is now 30. One storyboard followed "two blue hands" in place of two friends, so the
  instruction for the main character is now more exact. All ten storyboards were then written again. No pass mark was changed.
* 2026-12-25, after the ten ideas were run: a review found that a restarted server guessed "this service knows request keys" when the picture
  service was off at that moment. With a service that ignores keys, that guess could have bought a picture twice. The answer is now
  saved with every request, and a test covers it. The same test found that the server could not start in that case; that is fixed too.
  The ten ideas ran with a service that knows keys, where this code path does the same as before, so that run was not repeated.
  The fault trial, the kill trial and the mutation check were all made with the final code.
* The first try of the kill trial hung, because its script asked a frozen server for a new storyboard. The script was fixed, not the server.
* The look at the pictures showed letters that resemble signatures on 8 pictures. They cannot be read as a name, so the pictures are published and the
  number is in the README.
* 2026-12-25, after a second review:
  * Rule 2 was not fully built. A reply that could not be read, or a date in `Retry-After`, raised an error that the queue did not expect. The picture
    then stayed in "sending" until the next restart, and two of them stopped the whole queue. No money was at risk, because the hold stayed.
    Now a reply that cannot be read counts as silence, a date is read as a date, and any unexpected error while sending counts as silence too.
    Four tests failed before the fix and pass now, and three breaks were added to the mutation check. The ten ideas met no such reply, so that run was not repeated.
  * The comparison had left out the strongest simple loop: one that builds its key from the project and the picture number. It is now the fourth caller.
    It does as well as the queue on all three counts, with and without kills, and the README says so.
  * The fault trial now gives all four callers 1 second for an answer, and the silent faults last 1.8 seconds (before: 0.5 and 0.9). On a busy computer an honest answer
    sometimes took longer than 0.5 seconds, and then the plain loop paid twice more often than the faults alone explain. One second makes that rarer, not impossible.
    The tests got a longer limit for the same reason, and the test with all faults at once may try more often, because it asks about the money and not about giving up.
  * The writer is now told to name the colours of the clothes when the story follows a person. The ten recorded runs were made with the older
    wording and are published as they are.
  * The price is still read only when the server starts. A later raise by the service can pass the cap by the difference. This is now in the README.
  * Smaller corrections: the middle value of an even number of times was the upper of the two middle ones (drawing 5.94 s, now 5.92 s; language model
    42.6 s, now 33.2 s). One more picture is marked as missing its main thing (16 of 40). The time slider on the page can now reach the end of a run.
