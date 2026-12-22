# Failures

What broke, the fix, the proof, the lesson.

## F1. Ordinary replies read as refusals (22 Dec 2026)

**Broke:** "What do you charge?" and "let's talk on Tuesday" closed the case as declined. 3 of 10 cases passed ([trial-1](evals/results/trial-1.json)).
**Cause:** one-line instructions, and code that trusted the reading. The reading even held words the message didn't contain.
**Fix:** each intent is defined, the reader must quote the words that show it, and code drops anything the message doesn't say. The checker now also sees the company's own facts, which it had been calling unbacked.
**Proof:** 8 of 10 in one run ([trial-2](evals/results/trial-2.json)), then 26 of 30 ([baseline](evals/results/baseline.json)) after the F2 and F3 fixes.
**Lesson:** a model's reading of a message is a claim too, so check it against the message.

## F2. The fix for F1 could have hidden an opt-out (22 Dec 2026)

**Broke:** nothing in a run; found while reading the traces. An opt-out reported without a matching quote became an ordinary message, and would have been answered.
**Fix:** nobody is answered, the follow-ups stop, and the owner is told, with the command that records the opt-out.
**Proof:** `test_an_opt_out_without_its_words_gets_no_answer_and_goes_to_the_owner`.
**Lesson:** when a check throws something away, ask what happens if the check is wrong.

## F3. The assistant could not say "no discount" (22 Dec 2026)

**Broke:** the price check refuses the word "discount", so a question about one got no reply (trial-2).
**Fix:** code words the refusal through `[[no_discount]]`, and it waits for the owner like any price.
**Proof:** 0 of 1 before, 2 of 3 after. Still open: in one run both drafts repeated the reader's "30%" and were refused.
