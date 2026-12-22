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

## F4. An eval that couldn't fail (22 Dec 2026)

**Broke:** the first live try of the unwritten-rule case passed, but its pattern matched the 5 in "$250". With the pattern fixed, 0 of 3 runs passed.
**Cause:** a loose pattern in the case, and behind it a real fault: the claim checker rejected honest refusals, and the writer ignored the rules it was shown.
**Fix:** the pattern asks for "five working days". Saying no is not a claim, and the writer may state what the rules say.
**Proof:** 1 of 1 in `m3-try`. The repeated runs are in `RESULTS.md`.
**Lesson:** read the message behind a pass, not only the pass.

## F5. A one-off promise became a habit (22 Dec 2026)

**Broke:** the owner added "I'll explain how your review works after Thursday" to one reply. The assistant then wrote it into every later reply.
**Cause:** what the owner changes is learned as a wish for later messages, and a promise is not a wish.
**Fix:** promises are left out of the wishes, and repeating an open promise doesn't create a second one.
**Proof:** `test_a_wish_never_carries_a_price_a_link_or_a_rewritten_message`, `test_repeating_an_open_promise_does_not_make_a_second_one`.
**Lesson:** learning from an edit needs a filter for what was meant once.

## F6. The checker doubted the owner's own words (22 Dec 2026)

**Broke:** "This is my last note about this." was called unbacked each time, so every last follow-up was written twice and then went to the owner.
**Cause:** the sentence is fixed text in the owner's template. No writer can change it, so asking for a rewrite can't help.
**Fix:** fixed template sentences are no longer doubted. Anything the writer fills in, and any sentence with a claim or a price, still is.
**Proof:** `test_a_doubt_about_the_owners_own_template_text_is_ignored`.
**Lesson:** only ask for a rewrite when the writer can change the text.

## F7. One refused moment would have silenced a model for six hours (22 Dec 2026)

**Broke:** nothing in a run. Ten calls to gpt-oss-120b got a 403 in the same second, and the next ones, seconds later, were fine. Our pool rests a model for six hours after a 403.
**Fix:** ten minutes. A model a key may never use is listed as unreachable in the config.
**Proof:** `test_a_403_rests_the_model_only_briefly`. The reason for the 403 wasn't recorded; the benchmark now keeps it.
**Lesson:** a permanent-looking error can be a passing one, so the wait must be short enough to be wrong about.
