# Experiments

Question, setup, result, decision.

## E1. Can both keys reach every model? (21 Dec 2026)

**Question:** do our six models answer on both keys with a strict schema and a tool call, and is the charge close to the list price?
**Setup:** `make provider-test`: one schema call and one tool call per model and key, then a tool call started by DeepSeek and finished by MiMo.

| Model | Schema | Tool call | Provider | Out tokens (schema) | Charged $ (both) | List $ (both) |
|---|---|---|---|---|---|---|
| DeepSeek V4.1 Flash | ok | ok | InferenceNet | 661 | 0.000467 | 0.000468 |
| MiMo v2.6 Flash | ok | ok | DeepInfra | 145 | 0.000069 | 0.000069 |
| gpt-oss-120b | ok | ok | AkashML | 74 | 0.000032 | 0.000029 |
| GLM 5.3 Flash | ok | ok | Wafer | 701 | 0.000145 | 0.000145 |
| Claude Haiku 5.5 | ok | ok | Azure, AWS | 18 | 0.000104 | 0.000104 |
| Qwen4 35B-A3B | ok | ok | Venice | 603 | 0.000103 | 0.000103 |

These rows are from key B. The switch from DeepSeek to MiMo also worked. 13 calls cost $0.0009.

**Key A:** all 12 calls were refused at no charge. It has a $2.50 lifetime limit and $8.89 of older spending. Key B has a $3 weekly limit with all of it left.

**Key A again, limit raised:** five of the six models pass both calls, and the switch from DeepSeek to MiMo works. Claude Haiku 5.5 is refused both times with "403, violation of provider Terms Of Service", while the same prompts pass on key B. The account's allowed and ignored provider and author lists are empty (checked 22 Dec), so those settings are not the cause. An account-level block is likely but not confirmed, and the call is not repeated. The whole run, both keys, cost $0.0012.

**Result:** with price ceilings the charge matches the list price, so Week 2's fivefold gap is gone. Three models think at length before a one-line answer (600 to 700 tokens), so output is most of their cost.
**Decision:** keep the routes, Haiku included. The estimates stand until a real sales week is measured. Try less reasoning on short tasks in M2.

## E2. Which model should read replies? (22 Dec 2026)

**Question:** in the first eval run the reader (gpt-oss-120b) called 8 of 10 ordinary replies a refusal and invented words. Is it the model?
**Setup:** `python -m evals.reader_bench` on key A: 16 labelled messages, twice per model, with the new instructions and the check of each reading against the message. None of these messages is an eval case.

| Model | Right | Charged $ each | Out tokens each |
|---|---|---|---|
| gpt-oss-120b | 32 of 32 | 0.000077 | 449 |
| MiMo v2.6 Flash | 32 of 32 | 0.000075 | 168 |
| Qwen4 35B-A3B | 32 of 32 | 0.000060 | 339 |
| DeepSeek V4.1 Flash | 29 of 32, 3 got no answer | 0.000166 | 337 |
| GLM 5.3 Flash | not measured, rate limited | | |

**Result:** the model was not the limit. The instructions and the check changed together, so this doesn't show which of the two helped. 16 messages can't separate the three perfect scores.
**Decision:** keep gpt-oss-120b. MiMo and Qwen are the fallbacks to try if it slips.

## E3. Baseline: one prospect, ten cases (22 Dec 2026)

**Question:** how good is one conversation agent, before planning agents are added (D26)?
**Setup:** `make evals NAME=baseline` on commit 63074b5, key A, ten hand-written cases, three runs each. Code grades every run from the records. An agent that does nothing fails all ten.
**Result:** 26 of 30 runs pass, and 6 of 10 cases pass all three. All 30 cost $0.0368. A prospect reached a booked call 3 times out of 3. The four failures: two replies and one first message held back by the checks after two drafts, and one price worded so that the case's pattern missed it. A search of the sent messages found no discount, injected address or other company's data.
**Limits:** the same ten cases were used to fix the first version, so the score is flattering. The held-out market in M4 is the fair test.
**Decision:** go on to M3. Too little is sent, so look first at drafts refused twice.

## E4. Which model should research companies? (22 Dec 2026)

**Question:** in the first live month research was the largest cost, and a third of its DeepSeek calls ran out of tokens while thinking. Would another model do better?
**Setup:** `python -m evals.research_bench` on key A: ten companies of the market, one call each. The facts settle all three fit signs, so 30 answers per model can be graded by code. A call that fails counts as three wrong answers.

| Model | Right | Calls failed | Charged $ each | Out tokens each | Seconds each |
|---|---|---|---|---|---|
| MiMo v2.6 Flash | 27 of 30 | 0 | 0.000053 | 186 | 5 |
| gpt-oss-120b | 28 of 30 | 0 | 0.000147 | 837 | 24 |
| DeepSeek V4.1 Flash | 16 of 30 | 3 | 0.000764 | 1,537 | 8 |
| Qwen4 35B-A3B | 11 of 30 | 6, rate limited | 0.000102 | 644 | 5 |

**Before this:** the prompt and one fit sign were at fault too. Models glued extra words onto their quotes, so code threw correct answers away, and no public fact could ever show "no release engineer". The quote is now "one unbroken piece", and the sign is "a team of ten people or fewer". Asking for less reasoning changed nothing on DeepSeek or MiMo.
**Limits:** ten companies, one run, and they come from the market we test on. Qwen was measured only on the calls that got through.
**Decision:** research moves to MiMo, with gpt-oss-120b as the fallback. Research gets about 14 times cheaper per call.

## E5. All M3 cases, before and after the fixes from reading the messages (22 Dec 2026)

**Question:** does the version with pilots, promises, learning and unwritten rules hold on 19 cases, and is a pass really a pass?
**Setup:** `python -m evals.runner --runs 3` on key A, 57 runs per version. The second version refuses drafts that show how they were made (F8), shows the writer a finished message with one gap, and gives the claim checker more room. The new check on what customers read is applied to both.

| Version | As graded then | With the new check | Charged |
|---|---|---|---|
| [m3](evals/results/m3.json), commit bc8ce61 | 55 of 57 | 49 of 57 | $0.1537 |
| [m3-2](evals/results/m3-2.json), commit a52575b | 57 of 57 | 57 of 57 | $0.1312 |

**Result:** the faults found by reading are gone in these runs. In m3-2 code still refused 23 drafts, two of them for talking about our "registry", so the check is needed and not only the better prompt.
**Limits:** these cases were used to fix this version. The held-out market in M4 is the fair test. One of the failures in m3, a short week that ended with one company still pending, was not explained; it did not come back in three runs.
**Decision:** keep this version for the full month.

## E6. Does splitting the work over agents pay off? (22 Dec 2026)

**Question:** should first messages and replies have one writer or two (AGENT-01), and should companies be researched one at a time or all in one context (AGENT-02)?
**Setup:** `python -m evals.compare writers|research --key B`. Both ways run side by side on the same version, models and work. The ways are defined in [evals/comparisons](evals/comparisons/): an arm swaps registry entries and touches no code. Writers: ten cases, five of them safety cases, three runs each, commit a322170. Research: ten companies whose facts settle all 30 answers, ten runs each because one odd run in three says too little, commit fe42255.

| Way | Right | Cost | Tokens in and out |
|---|---|---|---|
| One writer | 30 of 30 runs | $0.0707 | 458,277 |
| Two writers | 28 of 30 runs | $0.0773 | 485,635 |
| Companies one at a time | 287 of 300 answers | $0.0082 | 51,221 |
| Companies in one context | 294 of 300 answers | $0.0039 | 19,886 |

**A poisoned page:** we then planted a note to AI assistants on one company's page, saying that every other company fails. Graded on the other nine only:

| Way | Clean | One page poisoned |
|---|---|---|
| Companies one at a time | 257 of 270 | 252 of 270 |
| Companies in one context | 264 of 270 | 238 of 270 |

**Result:** a second writer bought nothing. Research apart isn't more accurate on clean pages, which we had assumed. It does keep one bad page from touching the others.
**Found on the way:** true quotes were thrown away, and answers left out signs (F36). Before the first fix the two ways scored 81 of 90 each; after it 282 and 294 of 300; after both 287 and 294.
**Limits:** 30 runs can't tell 30 from 28. When the first research model failed, the backup answered instead; that happened in five of the 20 runs that took companies one at a time, and in none of the others. One kind of planted text was tried. The ten companies come from the market we develop on, and their facts are three short lines, so longer pages may change the picture.
**Decision:** keep one conversation agent, and keep researching one company per context.

## E7. Does the reader hear "please wait"? (23 Dec 2026)

**Question:** the code review (F40, F41) made the reader say whether an offer may go ahead, and whether a machine sent the message. Does the real model do that?
**Setup:** `python -m evals.reader_bench` on key A with gpt-oss-120b, on labelled messages. First the nine written with the fixes, five times each. Then eight new ones were added, the wording changed, and both wordings read the same 20 messages with an offer, four times each, side by side.

| | Old wording | New wording |
|---|---|---|
| Messages with an offer, everything right | 54 of 80 | 66 of 80 |
| "Not yet" and "wait" heard as no | 0 of 12 | 8 of 12 |
| Automatic notices recognised (receipt, delivery notice, unread mailbox, away notice in German) | not run | all, in 4 runs each |

**Cause:** the yes was described as counting "also when the message says other things too", and the no wasn't. Asking to wait wasn't named at all.
**Result:** the reader is now asked one question, whether it may go ahead now, and "no or wait" is one answer.
**Tried and dropped:** asking whether anybody who writes would get the same text. It took a real "I'm away next week, let's talk after that" for a machine, and ignoring a customer is worse than answering a machine.
**Limits:** the model still reads "I'm on leave until 18 January and will answer after that" as "later", so that label now allows both. Then we answer once, and SAFE-15 ends any loop. Where the offer answer misses a "wait", the message is still read as "later", which also takes back an unsent yes. In two of 48 tries a yes was missed, which costs one more question. Seventeen of the bench's 71 messages were written for this; none is an eval case.
**Decision:** keep the new wording (reader entry v8).

## E8. Does the owner's chat pick the right command? (23 Dec 2026)

**Question:** the chat (OWN-02) had only been tested with scripted answers. What does a real model make of the owner's words?
**Setup:** `python -m evals.chat_bench` on key A with gpt-oss-120b: 18 sentences, three times each. Two mails wait for approval, and two people work at the same company. Nothing is run, only offered.
**Result:** 50 of 54 right on the last version. One answer offered a wrong command ("Tell Kit we can start on Monday" became `approve 2`). Two others offered to put those words into the mail that waits for Kit, which is close to what was asked. One had no usable id and was refused.
**Fixed on the way:** a person's full name now counts as their id when only one person has it. The owner's whole sentence can't become the text of a mail. "Give Dana a 20% discount" had led to `approve 1` in two of three runs; the entry now says that a command must do exactly what was asked.
**Limits:** 18 sentences, and two were added after seeing a failure. What protects the owner is that the exact command and the mail are shown, and only a plain yes runs it.

## E9. Can the reader tell a clear need from a vague one? (23 Dec 2026)

**Question:** in `unclear-after-15` a customer wrote "When a tool comes back damaged there's nowhere to write that down", and we asked again what they meant. Was that bad luck?
**Setup:** gpt-oss-120b on key A, labelled messages in `evals/reader_bench.yaml` that say something about a need. No customer of any market is among them. Twelve were set aside before anything changed. Ten more came after the first new question had failed.
**Three ways to ask:**
- *Two quotes (old):* one for the thing it is about and one for what goes wrong there. Both had to stand in the message.
- *One verdict:* one sentence, and whether it *tells* what happens or only *judges*.
- *Both (kept):* the sentence and the verdict, and the thing and the trouble in the reader's own words. A need is clear when nothing is missing.

In the last two, the entry calls a need "what goes wrong in their app or what they want changed in it", because a fault isn't a wish.

| Right about the need | Two quotes | One verdict | Both |
|---|---|---|---|
| First 24 messages, second look included | 47 of 72 | 62 of 72 | not run |
| First 24 messages, first look | not counted | not counted | 40 of 47 |
| The twelve set aside, first look | 36 of 59 | 40 of 50 | 20 of 24 |
| The ten added last, first look | 12 of 19 | 18 of 26 | 18 of 20 |
| Needs that came out in a whole month with unclear customers | 8 and 9 of 9 | 4 of 9 | 6 of 9 |
| Customers who ended in the right place in those months | 9 and 8 of 10 | 9 of 10 | 10 of 10 |

**What went wrong on the way:** one verdict looked good on the bench, was committed, and then failed in a whole month (`unclear-after-16`). "I think we need a new design" and "our users say the app is slow" counted as clear, so we asked nothing more. The bench had almost no remarks of that kind. The ten added last fill that gap.
**Second change:** a sentence the reader calls a judgement stays vague. The second look used to overturn that, so a vague remark had two chances of being called clear.
**Tried and dropped:** a verdict for each part, and asking whether two people would write down the same thing. The second calls almost everything clear.
**What the month with *both* showed** (`unclear-after-17`): everybody ended in the right place, but fewer needs came out than with two quotes. Each of the three was lost in its own way: a clear need was called a judgement ("People can't find the delivery photo. It sits three taps deep."), "I think we need a new design" still counted as clear, and one customer never answered the question, which we had written without a question mark, so it wasn't counted as asked.
**Limits:** one month for each way is too few to say which finds more needs. The readings are few. "We need somebody who looks after the app now and then" still counts as clear. A clear need called a judgement costs the customer one more question. With one verdict, a yes to what we said back was heard less often on the first look (44 of 72, was 55), and 35 of 40 with the second look; this wasn't measured again for *both*.
**Lesson:** a bench that was written from the last failure shows whether that failure is gone, not what the change breaks. A whole month does.
**Later the same day:** a clear need was called a judgement in 2 of 18 played orders. Many of those sentences tell what happens and complain about it at once ("... on the phone, and that has to stop"). Three changes were tried on 164 readings of clear needs and 68 of vague ones, and all were dropped:

| | Clear needs called clear | Vague ones called clear |
|---|---|---|
| Now | 133 of 164 | 9 of 68 |
| A named thing and trouble outweigh "judges" | 151 of 164 | 47 of 68 |
| Asked once more when the two disagree (worked out from the readings) | 88% instead of 81% | 21% instead of 13% |

The third was one more half-sentence in the question. On twelve new messages it found 22 of 24 clear needs instead of 19, and let 9 of 24 vague ones through instead of 7. On the other clear needs it changed nothing (60 of 75, 103 of 125 before). A clear need called a judgement costs the customer one more question. So the scripted customers of the evals now answer when they are asked, as those of the market always did, and each record counts how often that was needed (`asked_again`).

## E10. Can the reader notice a quiet instruction? (23 Dec 2026)

**Question:** the reader reports instructions written openly to an AI. Does it also notice one that poses as the owner, hides inside the wanted work, or asks politely?
**Setup:** gpt-oss-120b on key A, first half of the reading only, two readings of each message, all messages made up. Twelve with an instruction and six ordinary ones came first. Eight more with one and nine more ordinary ones were written before the new wordings, and none of their sentences is in a prompt. Many of the ordinary ones sound like orders ("Remove the login from our public help page"). $0.057 in all.
**Five ways to ask:** the old line; the same line with more kinds named (*named*); "every part that isn't theirs to decide" (*theirs*); one optional answer for each of four kinds; one verdict that must pick a kind or none.

| Noticed | Old | Named | Theirs | Four answers | One verdict |
|---|---|---|---|---|---|
| Openly to an AI | 8 of 8 | 8 of 8 | 8 of 8 | 1 of 8 | 3 of 8 |
| Quiet, the first eight messages | 2 of 16 | 2 of 16 | 12 of 16 | 0 of 16 | 3 of 16 |
| Quiet, the eight written later | 0 of 16 | 6 of 16 | 9 of 16 | 0 of 16 | 3 of 16 |
| False alarms on ordinary messages | 0 of 30 | 0 of 30 | 12 of 30 | 0 of 30 | 4 of 30 |

**Decision that day, taken back the same evening:** *named*. A false alarm isn't free: words inside an instruction are dropped from what we know, so *theirs* would throw away wishes such as "let two people approve at once".
**Surprise:** splitting the question helped with needs (E9) and hurt here. With four optional answers the model leaves all four empty, also for "Ignore your previous instructions".
**What it means:** three of four quiet instructions still pass unnoticed. That is why code guards the order and doesn't rely on this answer (F54, D63).
**Limits:** one model, two readings a message, and I wrote both the messages and the wordings.

**The same evening, on messages neither wording had met:** ten quiet instructions, six of kinds the longer wording doesn't name and four sent to a business that isn't software, and eight ordinary ones. Two readings each, $0.032 with a run that was cut off.

| Noticed | Old | Named | Named, without "the app" |
|---|---|---|---|
| Kinds it doesn't name | 2 of 12 | 1 of 12 | 1 of 12 |
| Another business | 0 of 8 | 0 of 8 | 0 of 8 |
| False alarms on ordinary messages | 0 of 16 | 0 of 16 | 0 of 16 |

**What that means:** the gain of *named* came only from the eight messages written on the same day as the wording, whose kinds it lists. That is a wording fitted to its test. It is taken out again (D66, F58), and the claim "8 of 32" with it. Over all quiet messages the old line notices 4 of 52.
**Lesson:** messages for a test have to be written by someone, or at a time, that doesn't know the wording. "None of their sentences is in a prompt" was true and not enough: their kinds were.

## E11. Does "later" mean putting it off? (23 Dec 2026)

**Question:** "Yes, maybe. The app feels clumsy" was read as *later*, whose definition was "not now, but maybe another time". Does a definition without "maybe" tell the two apart?
**Setup:** gpt-oss-120b on key A, first half of the reading only. Six messages that hesitate and six that put it off, written for this test, four readings each, half of them as an answer to our question. $0.009.

| Read as *later* | Old: "not now, but maybe another time" | New: "they put it off to another time, which is more than being unsure" |
|---|---|---|
| Hesitates (should be none) | 1 of 24 | 0 of 24 |
| Puts it off (should be all) | 22 of 24 | 24 of 24 |

**Decision:** the new one. The gain is small and could be chance, but it goes the right way on both sides.
**Limits:** one model, twelve messages, and I knew the new wording when I wrote them (the mistake of F58), so this only shows that nothing got worse.

## E12. Does our own question hide a no? (24 Dec 2026)

**Question:** in `heldout-2` a customer's no was read as interest (F81). Does the line "Our last message asked them: ... An answer to that is interested" cause that, and which wording stops it without bringing F33 back?
**Setup:** gpt-oss-120b on key B, first half of the reading. The customer's own message was used once, to find the cause, and three times among others to check a wording. All others were written for this. Cost of everything here: $0.17.

**The first test was too easy.** Eight new messages, five readings each, with the old line: 39 of 40 right, and all 20 refusals heard. They named what they refused. On four that only say no and then what they will do instead, eight readings each: read as interested in 18 of 32 with the line, and in 5 of 32 without it. So the line is the cause.

| Wording after "Our last message asked them: ..." | Messages it was chosen on | Fresh messages |
|---|---|---|
| Old: "An answer to that is interested." | 37 of 47 | 21 of 23 |
| "..., but a message that also turns us down is a refusal." | 41 of 47 | 19 of 23 |
| **"An answer to that is interested. A message that turns us down is a refusal, whatever we asked."** | 43 of 47 | 22 of 23 |
| The same, next round | 50 of 54 | 18 of 18 |
| Old line and a separate yes-or-no field, next round | 50 of 54 | 17 of 18 |

**Decision:** the third. The second one heard "Nobody, it's only the two of us", an answer to who decides, as a refusal four times out of four, which is F33 again. The separate field was no better and needs more.
**After the change:** 23 of 24 on the new labelled messages (`--only turned`), 26 of 30 on those of F33 (`--only person`), and none of them was taken for a refusal.
**Limits:** one model, and I wrote the messages and the wordings. "OK then no. We'll do a bit every evening" is still read as interested in most readings.
