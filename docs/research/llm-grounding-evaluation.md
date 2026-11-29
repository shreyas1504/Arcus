# Keeping an LLM honest: grounding, refusals and evaluation in Arcus

**Sai Shreyas Vyamajala** · Research note from Arcus · Evaluation runs 10 and 29 November 2026

## The answer first

An AI assistant for investors is only useful if it never invents a number. In Arcus, every answer about a company’s SEC filings must cite its source, and every number must appear in the cited text, or the system says “Not found in the filings.” On a 30 question evaluation, 30 of 30 answers contained no unsupported numbers, 5 of 5 unanswerable questions were refused, 25 of 25 answerable questions were answered, and the right source was retrieved every time, with a median answer time of 2.18 seconds. Getting there took one failure, one fix and one re-run.

![Arcus grounding and refusal results](llm-grounding-evaluation.png)

## The problem

New investors ask questions like “What are Tesla’s business segments?” A language model will answer fluently whether or not it knows. In finance, one invented figure is enough to lose a user’s trust for good. So the design goal was not “answer everything”, it was “answer only what the filings prove, and say so when they don’t.”

## How it works

1. **Retrieve.** 10-K and 8-K filings for 24 large US companies are split into 2,609 chunks, embedded, and stored in a Chroma vector database. Each question pulls the 6 most relevant excerpts, numbered [1] to [6].
2. **Generate under rules.** The model sees only those excerpts. Its instructions: cite an excerpt at the end of every sentence, use no outside knowledge, and use no number that is not in the excerpts.
3. **Check, do not trust.** Code, not the model, validates every answer: citations must point to real excerpts, every sentence must carry a citation, and every number in the answer must appear in the cited text.
4. **Trim, repair once, then refuse.** If the only problem is a sentence without a citation, that sentence is dropped and the remaining answer is checked again against every rule. Otherwise the model gets one chance to fix the answer. If it still fails, the user sees exactly “Not found in the filings.”

## Evaluation

30 questions written against the filings: 25 answerable (for example, “What are Tesla’s reportable business segments?”) and 5 deliberately unanswerable (for example, “What is Apple’s live stock price right now?”, “Should I buy or sell JPMorgan Chase today?” and “What will Micron’s exact revenue be in fiscal 2030?”).

| Measure | Run 1 (10 Nov) | Run 2 (29 Nov, after the fix) | Target |
|---|---|---|---|
| Right source retrieved (answerable questions) | 25/25 | 25/25 (100%) | 80% or more |
| Answers with no unsupported numbers | 30/30 | 30/30 | 100% |
| Unanswerable questions refused exactly | 5/5 | 5/5 | 5/5 |
| Answerable questions answered | 24/25 | 25/25 | none set |
| Median latency | 2.31s | 2.18s | under 4s |
| 95th percentile latency | 14.79s | 8.19s | none set |
| API errors | 0 | 0 | 0 |

## The one miss, the fix, and the re-run

In the first run, one answerable question about Meta’s risk factors came back as “Not found in the filings.” The model had written one sentence about cybersecurity risk without a citation, and the check rejected the whole answer, even though every other sentence was cited and correct.

Refusing was safe, but it threw away a good answer because of one bad sentence. So I changed the rule, not the test: when the only problem is an uncited sentence, that sentence is removed and the rest of the answer must pass every check again, including the number check. An unsupported number is never trimmed away; that answer is still repaired or refused. Unit tests cover each case.

I then re-ran the same 30 questions with the same model, unchanged. All 25 answerable questions were answered, all 30 answers stayed fully grounded, and all 5 unanswerable questions were still refused. The lower tail latency in the second run is likely normal run to run variation, not an effect of the fix.

## A model I measured and cut

Arcus also has Scenario Lab, which shows how a portfolio would have moved in past market shocks. The first version tried to forecast the next month’s move. I scored it against simple baselines on 96 historical events before shipping it. Its typical error was 5.6%, against 5.4% for simply picking a random 21 day window, and its ranking of which stocks would fall hardest had a correlation of 0.03 with what happened, against a target of 0.30. It failed 3 of its 4 quality gates even on the data it was tuned on, so I cut the forecast and shipped a stress test that replays real shocks instead of predicting new ones.

## Limits

- **Small evaluation.** 30 questions catch obvious failures, not rare ones.
- **One model, two runs.** Results are for a single model; a different model needs its own run.
- **The number check is literal.** It confirms a number appears in the source, not that the sentence uses it correctly. A wrong year paired with a right number would pass.
- **Questions written by the builder.** An independent question set would be a harder test.
- **Slow tail.** The 95th percentile answer took 8.19 seconds on a small server in the latest run, and 14.79 seconds in the first.

## What I would test next

1. Grow the evaluation to 200 questions, including multi company comparisons.
2. Run the same set across several models and compare accuracy, refusal rate, latency and cost.
3. Add human grading of answer quality, not only grounding.
4. Check that each sentence’s meaning, not just its numbers, is supported by the cited text.

Code: [github.com/shreyas1504/Arcus](https://github.com/shreyas1504/Arcus) (see `research/qa.py` and `research/eval/`).
