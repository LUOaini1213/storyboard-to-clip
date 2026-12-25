# Storyboard to clip

This web tool turns one sentence into a short clip: it asks for missing details, writes a storyboard of four pictures, and draws them in a queue.
10 of 10 fixed ideas ended with a clip while faults were switched on, and no picture was paid for twice.
The pictures come from a small image model on one laptop, and **all money here is simulated**.

![The recorded page: four finished pictures, the spending bar and the list of what happened](docs/page.jpg)

The page in `site/` plays back the ten recorded runs and shows a film of about one minute. It needs no server and no login.

## Why the queue is the point

A picture service is slow. Sometimes it is busy, sometimes it does not answer, and it charges for each picture.
Without more help, a simple script then has a bad choice. If it sends the request again, it may pay twice. If it does not, the picture may never come.

This project treats that as the main problem. Two things solve most of it:

* **A request key** is a number that goes with each order. If the same number comes twice, the service knows that it is the same order.
  It gives back the same picture and charges once. After silence the queue sends the order again with the same key.
* **Money set aside.** The price of a picture is set aside before the order leaves, and it counts against the spending cap at once.
  So the cap holds even when an answer is missing.

The queue also saves every step on disk before the next one starts, so it carries on after a stop of the server. It waits longer after each fault.
It stops and asks a person when there is no way to find out if a picture was bought.

The request key does most of the work. In the trial below, a short loop with one fixed key for each picture made no mistake either: see [the comparison](#the-same-orders-four-ways-to-send-them).

## What was measured

### Ten ideas, forty pictures

| | |
|---|---|
| Ideas that ended with a clip | 10 of 10 |
| Faults that struck on purpose | 18: 5 times "too busy", 7 orders without an answer, 3 status checks without an answer, 3 failed drawings |
| The same order received again by the service | 6 times |
| Server killed while a picture was being drawn | 2 times |
| Most charges for one picture | 1 |
| Projects above their cap | 0 |
| Time to draw one picture | 5.92 s (middle value). The slowest took 41.26 s, because it also loaded the model |
| Time for all pictures and clips, with loading and faults | 5.9 minutes |
| Time for the language model, on the processor only | 12.3 minutes for 20 calls |

* 2 of the 7 orders without an answer hit only an extra copy that the test itself had sent. The queue met the other 5.
* The cap was 20 cents and each idea needed 16, so this run did not test the cap hard. The trial below used a cap of exactly 16.

"Ended with a clip" counts jobs, not beauty. Every picture was looked at by the AI assistant that helped to build this project. The author has not checked this list yet:

* 16 of 40 pictures miss the main thing they should show. All four paper boats became wooden boats, for example.
* 8 carry small letters in a corner that look like a signature and cannot be read. The picture model made them up.
* 0 were left out as unfit to show. The list is in `data/picture_review.json`.

The times are provisional. Other heavy programs ran on the laptop (average processor load 80%). An earlier test of three pictures, also on a busy computer, gave 6.17 s a picture and 23.0 s for loading the model. The repeat on a quiet computer has not been done yet. `python tools/repeat_timings.py` does it.

### The same orders, four ways to send them

The picture service was replaced by a stand-in that draws plain cards in a moment. Each caller got the same 60 orders and the same fault rules.
Everything is counted on the bill of the service. What a caller believes it has paid does not count.
The kills were aimed at the worst moment: right after the service finished a picture, before the caller could know it.

| Who orders | Kills | Pictures paid for more than once | Projects above the cap | Pictures missing |
|---|---|---|---|---|
| Plain loop | 0 | 9 | 7 | 0 |
| Loop with a random key | 0 | 0 | 0 | 0 |
| Loop with a fixed key | 0 | 0 | 0 | 0 |
| This queue | 0 | 0 | 0 | 0 |
| Plain loop | 3 | 10 | 8 | 0 |
| Loop with a random key | 3 | 3 | 3 | 0 |
| Loop with a fixed key | 3 | 0 | 0 | 0 |
| This queue | 3 | 0 | 0 | 0 |

* **Plain loop:** it sends the order again after silence. It paid twice for 9 pictures. It does count its own money, but 7 of 15 projects still passed their cap, because it did not know about the second charge. This count can change a little from run to run: on a busy computer an honest answer can also come too late.
* **Loop with a random key:** it makes up a key for each picture and keeps it in memory. Without a kill it made no mistake. After a kill it has forgotten its keys. With 3 kills it paid twice for 3 pictures.
* **Loop with a fixed key:** it builds the key from the number of the project and of the picture, so it comes to the same key again after a restart. **It did as well as the queue in this trial, also with 3 kills.**

So for these counts the queue is not needed: a simple loop with fixed keys is enough. The queue adds other things. It shows live progress.
Its cap counts money that is set aside for an order without an answer. It asks a person when the cap is reached or a purchase is unclear.
And it does not order again after silence if the service ignores request keys. The tests cover these points, but this trial does not compare them.

### Killing the server

The server process was killed 23 times: twice at each of four named points, the rest at other moments. 0 of 40 pictures were lost and 0 were
paid for twice. Our own list of payments and the bill of the service held the same orders and amounts.

The hardest moment is after the service has finished a picture and before our server has written that down. The service has already charged for it.
Our server still has the money for it set aside, so the cap holds. After the restart it asks for the state of that order and writes the charge down.
[docs/design.md](docs/design.md) has a table of every such moment.

### Do the tests notice a break?

The code was broken on purpose in 27 places, one at a time. A test turned red 27 times.

## Try it

The recorded runs:

```
python -m http.server 8000 --directory site        then open http://localhost:8000
```

The real thing, with plain cards in place of pictures (Python 3.11, ffmpeg):

```
pip install -r requirements.txt
python run.py --stand-in                            then open http://127.0.0.1:8100
```

With the image model (about 1 GB to download). The first start needs about 4.9 GB of memory and about 3 minutes, because the model is prepared for this computer. Later starts need about 3.4 GB:

```
pip install -r requirements-model.txt
python tools/fetch_model.py
python run.py
```

If [Ollama](https://ollama.com) runs with `qwen3.5:4b`, it asks the questions and writes the storyboard. If not, fixed sentences take its place, and the page says so.
Try this: start a clip, stop both programs with Ctrl+C in the middle, and start them again.

Repeat every result:

```
pip install -r requirements-model.txt -r requirements-dev.txt
python -m pytest                                    tests, with real kills
python tools/fault_trial.py --fresh                 four callers, the same faults
python tools/kill_trial.py --fresh                  the kill trial
python tools/mutation_check.py --fresh              breaks the code on purpose
python tools/run_ideas.py write ; python tools/run_ideas.py draw ; python tools/run_ideas.py report
python tools/build_site.py ; python tools/figures.py
```

## What this does not show

* **No real cloud service was ever called.** `app/providers/cloud.py` is an adapter that only met a pretend service in the tests. It is not connected to the page.
* **No payment.** The price of 4 cents is an assumption.
* The faults were made by this project. A real service can fail in other ways.
* Some services ignore request keys. After silence nobody can then find out if a picture was bought. The queue asks a person and counts the picture as bought.
* The server reads the price when it starts. If the service raises its price after that, a project can pass its cap by the difference.
* In the ten runs the answers were written before the questions were known, so many do not fit.
* The storyboards come from a small language model. Some are clumsy, and a character can look different from picture to picture.
* One laptop, one user. It was not tested with many people at the same time.
* A short word list refuses some ideas. It is not a safety system.

## Where things are

| | |
|---|---|
| `app/engine.py` | the queue: send, follow, save, try again, recover |
| `app/ledger.py` | our own list of payments: money set aside, charges and the cap |
| `app/providers/` | the interface: submit, query, fetch |
| `picture_service/` | the separate picture program, its bill, and the faults |
| `app/writer.py`, `app/clip.py` | questions and storyboard; joining the clip |
| `web/` | the page (React). `site/` holds the built page and the recorded runs |
| `docs/design.md` | the rules and pass marks, written before the runs |
| `results/` | every number on this page |

Picture model: [OpenVINO/LCM_Dreamshaper_v7-int8-ov](https://huggingface.co/OpenVINO/LCM_Dreamshaper_v7-int8-ov) (MIT). The page contains React (MIT, Meta Platforms), see [the licence texts](site/assets/THIRD_PARTY_LICENSES.txt).
Code: MIT, Wenjie Luo.

## 中文摘要

* 输入一句想法，工具先问一两个问题，再写四格分镜，排队画图，最后拼成短片。
* 开着人为故障跑了 10 个固定想法，10 个出片；没有一张图重复扣费，没有一个项目超过花费上限。
* 另外强行关掉服务器 23 次再重开，40 张图丢失 0 张、重复扣费 0 张。
* 对照：普通循环脚本在同样故障下有 9 张图付了两次；用固定请求编号的简单循环和这个队列一样好，中途关掉也一样。队列多做的是实时进度、先留出钱、说不清时问人。
* 图是笔记本上的本机小模型画的；钱是模拟的；没有接过任何真实的云端服务。
