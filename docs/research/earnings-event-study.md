# Earnings moves are big but directionless

**Sai Shreyas Vyamajala** · Research note from Arcus · Data run 23 September 2026

## The answer first

Around an earnings report, large US stocks move a lot against the market, **6.1% on average**. But **only 47.5% of reports beat the S&P 500**, which is no better than a coin flip. Earnings reliably move these stocks, just in no predictable direction.

![Earnings event study results](earnings-event-study.png)

## The question

Arcus explains portfolios to new investors, and earnings season is when they get nervous. I wanted to know two things before showing anyone a number. How much does a stock usually move around its earnings report? And is there any consistent direction to that move?

## Method

- **Sample:** 160 earnings reports, 8 each from 20 large US stocks (AAPL, MSFT, NVDA, AMZN, GOOGL, META, TSLA, AVGO, JPM, V, UNH, XOM, WMT, JNJ, PG, HD, MA, COST, ORCL, CRM). None skipped.
- **Window:** five trading days around each report, from the close two days before the reaction day to the close three days after. Reports released after the close count from the next trading day.
- **Measure:** abnormal return, meaning the stock's return minus the S&P 500's (SPY) over the same window.
- **Rule:** any event with incomplete price history is skipped and counted, never filled in. The code is in `backend/analytics/event_study.py`.

## Results

| Measure | Result |
|---|---|
| Average size of the move vs the S&P 500, ignoring direction | **6.1%** (median 4.2%) |
| Reports that beat the S&P 500 | **47.5%** (76 of 160) |
| Average signed abnormal return | **minus 0.3%** |
| Event day volume vs prior 20 day average | **2.5x** |
| Volatility in the 5 days after vs the 20 days before | **up 11%** |
| Largest moves | UNH minus 26%, CRM plus 26%, AVGO plus 25% |

## Is 47.5% different from 50%?

No. With 160 events, chance alone produces anything from about **42% to 58%** most of the time (95% range). A binomial test on 76 of 160 gives a two sided p value of **0.58**. The direction is indistinguishable from a coin flip, while the size of the move is large and consistent.

## What it means

Earnings are a **size event, not a direction event**. For an investor, the useful question is not "will it go up?" but "can my portfolio absorb a 6% move in either direction this week?" For anyone pricing risk, the measurable thing around earnings is volatility and volume, not the sign of the move.

## Limits I would flag before anyone asks

- **Market adjusted, not beta adjusted.** High beta names like TSLA and NVDA inflate the 6.1%. A proper market model is the next version.
- **Mega caps only, one period.** 20 large US stocks over roughly two years of reports, in a volatile stretch for tech. The figure will be lower for the broad market.
- **Descriptive, not predictive.** 160 events support the headline finding, not claims about any subgroup or single stock.
- **One run date.** A rerun on 6 October gave 48.1%, because each stock's oldest report rolls off. The conclusion did not change.

## What I would test next

1. Rerun with a beta adjusted market model across the Russell 1000.
2. Compare each realized move with the **implied move** priced into at the money options before the report. Is the options market's expected move too high, too low, or about right?
3. Split by surprise size, to see whether a big earnings beat changes the direction at all.

## A note on how I found it

At first I logged the 47.5% and moved on to building the frontend. When I came back to it, I saw it was the real finding.
