# Arcus — AI-Powered Portfolio Analytics Platform

[![CI](https://github.com/shreyas1504/Arcus/actions/workflows/ci.yml/badge.svg)](https://github.com/shreyas1504/Arcus/actions/workflows/ci.yml)
[![Pipelines](https://github.com/shreyas1504/Arcus/actions/workflows/pipelines.yml/badge.svg)](https://github.com/shreyas1504/Arcus/actions/workflows/pipelines.yml)

**Conversational AI meets institutional-grade risk analytics.** Ask your portfolio anything. Get Sharpe ratios, VaR, Monte Carlo simulations, and stress tests — explained in plain English.

🌐 **Live Demo:** [arcus-insights.com](https://arcus-insights.com)

### Research notes

Published write-ups from Arcus measurements live in [`docs/research/`](docs/research/README.md):
[Keeping an LLM honest](docs/research/llm-grounding-evaluation.md) (grounding eval, 25/25 answered, 2.18s median) and
[Earnings moves are big but directionless](docs/research/earnings-event-study.md) (160 earnings reports).

---

## What It Does

Arcus gives retail investors the same risk analytics that hedge funds use — without the complexity. Pick your stocks, set a date range, and get a full quantitative breakdown with plain-English interpretations.

| Feature | What It Tells You |
|---|---|
| **Health Score (0–100)** | One number summarising portfolio quality. Green (>70) = healthy. |
| **Sharpe / Sortino Ratio** | Risk-adjusted return — are you being rewarded for the risk you're taking? |
| **Beta vs S&P 500** | How much your portfolio amplifies market swings. |
| **Value at Risk (95%)** | Worst expected daily loss on a bad day. |
| **Max Drawdown** | Deepest peak-to-trough loss — the gut-check number. |
| **Monte Carlo Simulation** | 300+ simulated future paths using Geometric Brownian Motion. |
| **Efficient Frontier** | Random portfolios plotted on a risk-return map with your current vs optimal allocation. |
| **Stress Testing** | Estimated losses under 2008 Crisis, COVID Crash, Dot-Com Bust, and custom scenarios. |
| **AI Chat (Arcus AI)** | Ask questions about your portfolio in natural language. |
| **Sector Analysis** | GICS sector breakdown with concentration warnings. |
| **Correlation Heatmap** | Pairwise stock correlations — are your holdings truly diversified? |
| **News Impact** | How your holdings have actually reacted to their last 8 earnings reports. |
| **Arcus Research** | Answers questions about your holdings using only their SEC filings, with a citation on every sentence. |

---

## Product Philosophy

Arcus was built on one observation: retail investors have access to the same raw data as hedge funds, but not the analytical infrastructure to interpret it.

**Key product decisions:**
- **Health Score (0–100) as the primary UX anchor** — Sharpe ratios and VaR percentages are meaningless to most users. A single score reduces cognitive load and gives immediate feedback without requiring financial literacy.
- **AI grounded in live portfolio data, not general knowledge** — Arcus AI is explicitly constrained to only reference data injected from the user's actual portfolio. The system prompt enforces: "Use only the provided portfolio data; do not invent missing values." Hallucinated figures destroy trust in a financial product.
- **MVP scope: 5 core risk metrics before advanced features** — Sharpe, Beta, VaR, Max Drawdown, and Health Score shipped first. Monte Carlo, Efficient Frontier, and Stress Testing came after validating users understood the core output.
- **Conversational interface over raw dashboards** — the AI Chat layer exists because numbers without interpretation don't drive decisions. Users need to ask "is my portfolio too risky?" not just see a Beta of 1.4.

**Success metric:** A retail investor with no finance background can understand their portfolio risk posture and get one actionable recommendation in under 60 seconds.

---

## Tech Stack

### Backend
| Tool | Purpose |
|---|---|
| **FastAPI** | REST API with automatic OpenAPI docs |
| **Python 3.11+** | Core analytics engine |
| **NumPy / Pandas** | Numerical computation and data manipulation |
| **SciPy** | Portfolio optimisation (SLSQP constrained minimiser) |
| **yfinance** | Historical price data from Yahoo Finance |
| **NVIDIA Nemotron 3 Ultra** | Arcus AI chat (grounded in live portfolio context with multi-turn memory) and filing-only answers for Arcus Research, via NVIDIA's API |
| **VADER** | Headline sentiment for News Impact |
| **SEC EDGAR + BeautifulSoup** | 10-K and earnings-release ingestion for Arcus Research |
| **BGE small + Chroma** | Local embeddings (`BAAI/bge-small-en-v1.5`) and the persistent vector index for filings |

### Frontend
| Tool | Purpose |
|---|---|
| **React 18 + TypeScript** | Component-based UI |
| **Vite** | Lightning-fast build tooling |
| **Tailwind CSS** | Utility-first styling with dark theme |
| **Framer Motion** | Smooth animations and transitions |
| **Recharts** | Interactive financial charts |
| **Shadcn/ui** | Accessible component library |

### Data pipelines (offline, never on the request path)
| Tool | Purpose |
|---|---|
| **Postgres 16** | Warehouse for the Scenario Lab rebuild: raw staging tables and dbt marts |
| **dbt** | Staging → intermediate → mart models, plus data tests and source freshness |
| **Apache Airflow 2.10** | Orchestrates the rebuild locally in Docker (LocalExecutor) |
| **Docker Compose** | Runs Postgres and Airflow locally for demos and development |
| **GitHub Actions** | Pipeline tests on every push, a weekly gated rebuild, release and pin PR |

---

## Architecture

```mermaid
flowchart LR
    subgraph Frontend["Frontend: React + Vite (GitHub Pages / Vercel)"]
        Pages["Dashboard · Results · Chat · Research"]
    end

    subgraph Backend["Backend: FastAPI (Render)"]
        PortfolioAPI["/api/portfolio/*"]
        ChatAPI["/api/v2/chat"]
        NewsAPI["/api/news/*"]
        ResearchAPI["/api/research/*"]
        ScenarioAPI["/api/scenario/*"]
    end

    Pages --> PortfolioAPI
    Pages --> ChatAPI
    Pages --> NewsAPI
    Pages --> ResearchAPI
    Pages --> ScenarioAPI

    PortfolioAPI --> Analytics["Risk metrics · Monte Carlo · optimizer"]
    Analytics --> Yahoo[("Yahoo Finance")]
    NewsAPI --> EventStudy["Earnings event study · headline classifier · VADER"]
    EventStudy --> Yahoo
    NewsAPI --> RSS[("RSS news feeds")]
    ChatAPI --> ChatLLM["NVIDIA Nemotron 3 Ultra"]

    ResearchAPI --> Retrieve["Per-ticker retrieval (top 6)"]
    Retrieve --> Chroma[("Chroma: SEC filing chunks")]
    Retrieve --> Nemotron["NVIDIA Nemotron 3 Ultra"]
    Nemotron --> Validator["Citation + number validator"]
    ResearchAPI --> Quota[("SQLite: 20 questions/day")]
    SEC[("SEC EDGAR")] -. "offline: ingest → chunk → embed" .-> Chroma

    ScenarioAPI --> Engine["Replay engine: precedents · factor betas · paths"]
    Engine --> Library[("Event library: library.npz + calibration")]
    Engine --> Yahoo
    Pipeline["Data pipelines: Postgres · dbt · Airflow (offline)"] -. "gated release + pin PR, human merge" .-> Library
```

Portfolio analytics, News Impact and Arcus AI work from live market data and
the user's portfolio. Arcus Research works from a prebuilt index of SEC filings
and sits behind feature flags (`RESEARCH_ENABLED` on the backend,
`VITE_ENABLE_RESEARCH` on the frontend). Scenario Lab reads a prebuilt event
library that Render downloads at build time from a SHA256-pinned GitHub release.
The [data pipelines](#data-pipelines-postgres--dbt--airflow) rebuild that library
offline; Postgres, dbt and Airflow are never on the API's request path.

---

## Getting Started

### Prerequisites
- Python 3.11+
- Node.js 18+
- npm

### 1. Clone

```bash
git clone https://github.com/shreyas1504/Arcus.git
cd Arcus
```

### 2. Backend Setup

```bash
pip install -r backend/requirements.txt
uvicorn backend.main:app --reload --port 8000
```

### 3. Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

### 4. Open

- **Frontend:** [http://localhost:8080](http://localhost:8080)
- **API Docs:** [http://localhost:8000/docs](http://localhost:8000/docs)

---

## Testing

Arcus has **340+ automated tests** across the backend and frontend. Every push and pull request to `main` runs both suites in GitHub Actions ([`ci.yml`](.github/workflows/ci.yml)), and the frontend is only built and deployed if they pass.

### Backend — pytest

```bash
pip install -r backend/requirements-dev.txt
pytest backend/tests
```

| File | Covers |
|---|---|
| `test_metrics.py` | Sharpe, Sortino, Beta, VaR, CVaR, max drawdown, annualised return/volatility, Calmar, alpha, information ratio, diversification score, correlation matrix, health score |
| `test_event_study.py` | Headline classification and the earnings event study (abnormal return, volatility change, volume spike, skipped events) |
| `test_cors.py` | Allowed origins and the Vercel preview regex, including lookalike domains |
| `test_research.py` | Research universe, SEC filing selection and section extraction, chunking, citation/number validation, quota, feature flag |
| `test_research_edge_cases.py` | Research request validation, ticker normalization, rate limiting, model failures, repair-then-fallback, number formats, multi-ticker retrieval |

### Frontend — Vitest + Testing Library

```bash
cd frontend
npm test
```

| File | Covers |
|---|---|
| `calculations.test.ts` | Portfolio metrics: weight normalisation, Sharpe, covariance volatility, VaR/CVaR, health score, HHI concentration, edge cases |
| `sandbox.test.ts` | What-if sandbox: metric recalculation, stress scenarios, weight updates, Sharpe recommendations |
| `portfolio-flow.test.ts` | Settings persistence, API request formation, sector derivation, PDF metric consistency, goal alignment |
| `chatbot.test.ts` | Portfolio context sent to the AI, chat launcher flow, chat API behaviour |
| `news-impact.test.tsx` | News Impact panel rendering and formatting |
| `sentiment-badge.test.tsx` | Sentiment pill and badge components |
| `api-base.test.ts` | API base URL resolution |
| `research.test.tsx` | Research tab: supported tickers, citation rendering, error and empty states |

---

## Project Structure

```
Arcus/
├── backend/
│   ├── main.py                 # FastAPI app entry point
│   ├── config.py               # Constants and demo portfolios
│   ├── analytics/
│   │   ├── metrics.py          # All risk calculations + interpretations
│   │   └── event_study.py      # Earnings event study + headline classification
│   ├── data/
│   │   └── fetcher.py          # yfinance data fetching + caching
│   ├── models/
│   │   ├── monte_carlo.py      # GBM simulation engine
│   │   └── optimizer.py        # Sharpe maximisation solver
│   ├── routers/
│   │   ├── portfolio.py        # /api/portfolio/* endpoints
│   │   ├── chat.py             # AI chatbot endpoint
│   │   ├── news.py             # Live market news feed + News Impact
│   │   ├── research.py         # /api/research/* (flag, quota, citations)
│   │   └── adapter.py          # /api/v2/* adapter layer
│   └── tests/                  # pytest suite
├── research/
│   ├── ingest.py               # SEC EDGAR download + section extraction
│   ├── chunk.py                # 800-token chunks, 100-token overlap
│   ├── store.py                # BGE embeddings → Chroma "filings"
│   ├── embedder.py             # ONNX BGE query embeddings (no torch)
│   ├── fetch_assets.py         # Build-time download of the published index
│   ├── qa.py                   # Retrieval, Nemotron, grounding validator
│   └── eval/                   # 30-question benchmark + live edge cases
├── scenario/
│   ├── events/                 # 144 curated, cross-verified shocks (JSONL)
│   ├── data.py                 # Market data snapshot, SHA256 manifest
│   ├── build_library.py        # Factor paths, context, embeddings -> assets
│   ├── engine.py               # Replay engine behind /api/scenario/*
│   ├── backtest.py             # Dev/holdout backtest and calibration
│   └── fetch_assets.py         # Build-time download of the pinned library release
├── pipelines/                  # Offline rebuild: Postgres + dbt + Airflow (see pipelines/README.md)
│   ├── loaders/                # Download, SHA256 verify, Postgres staging load
│   ├── dbt/                    # Staging, intermediate and mart models + data tests
│   ├── airflow/                # Dockerfile and the scenario_rebuild DAG (SEC DAG: placeholder, not built)
│   ├── run.py                  # The pipeline steps, shared by Airflow, Actions and the CLI
│   ├── parity.py               # SQL marts must equal the Python library build
│   ├── publish.py              # Publish decision + pin rewrite
│   ├── docker-compose.yml      # Postgres 16 + Airflow 2.10
│   └── tests/                  # Edge-case tests E1-E17
├── automation/n8n/             # Weekday filings-digest workflow + setup guide
├── frontend/
│   ├── src/
│   │   ├── pages/              # Index, Onboarding, Dashboard, Results, Chat, Research
│   │   ├── components/         # Reusable UI components + charts
│   │   ├── lib/                # API client, utilities
│   │   └── test/               # Vitest suite
│   ├── vite.config.ts
│   └── package.json
└── .github/
    └── workflows/
        ├── ci.yml              # Tests, build, and deploy to GitHub Pages
        ├── pipelines.yml       # Pipeline tests, fixture rebuild, Airflow DAG import (every push)
        ├── scenario-assets-rebuild.yml  # Weekly / manual gated rebuild, release + pin PR
        └── keep-backend-warm.yml        # Pings Render so the free instance stays awake
```

---

## Key API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/portfolio/analyze` | Full portfolio analysis with all metrics |
| `POST` | `/api/portfolio/monte-carlo` | Monte Carlo simulation |
| `POST` | `/api/portfolio/efficient-frontier` | Efficient frontier computation |
| `POST` | `/api/portfolio/stress-test` | Historical stress test scenarios |
| `POST` | `/api/v2/chat` | AI chatbot conversation |
| `GET` | `/api/news/market` | Live RSS market news feed |
| `GET` | `/api/news/sentiment/{ticker}` | VADER sentiment across a ticker's recent headlines |
| `POST` | `/api/news/event-impact` | Earnings event study for a list of tickers |
| `GET` | `/api/research/status` | Whether Arcus Research is enabled and its index is loaded |
| `POST` | `/api/research/ask` | Filing-only answer with citations (`question`, `tickers`, `client_id`); a valid `X-Automation-Key` header skips the daily quota |

---

## News Impact

Headlines tell you what happened. The News Impact panel tells you what it has
historically been worth to your holdings.

**Headline classification.** Every live headline is bucketed into `EARNINGS`,
`POLICY`, `GEOPOLITICAL` or `OTHER` by a literal, whole-word keyword list — no
model, no scoring, and the rules are readable in
`backend/analytics/event_study.py`. Anything that matches nothing is `OTHER`
rather than a guess.

**Earnings event study.** For each ticker, Arcus takes the last 8 reported
earnings dates from Yahoo Finance and measures the market's reaction over the
day **-1 to +3** window. Day 0 is the session that carries the reaction: an
announcement at or after the 16:00 close is measured from the next trading day.

| Measure | How it is computed |
|---|---|
| **Abnormal return** | The ticker's cumulative return across the window minus SPY's over the same window. |
| **Volatility change** | Standard deviation of daily returns over the 5 sessions after the event vs the 20 sessions before. |
| **Volume spike** | Event-day volume divided by the prior 20-session average volume. |

Results are aggregated per ticker and overall as a mean, a median, and the
share of reactions that were positive. Results are cached for 6 hours.

**On missing data.** Any event whose window runs off the end of the available
price history — a report from last week, a recent listing — is skipped, counted,
and reported in the response. Skipped events contribute nothing to the averages,
and a study with no usable events renders an empty state. No figure shown in
this panel is estimated, interpolated or sampled.

---

## Arcus Research

Arcus Research answers questions about a user's indexed holdings using only SEC
filings. The fixed universe contains 24 companies: the first 20 Arcus popular
stocks plus Micron (`MU`), AMD, Intel (`INTC`) and Applied Materials (`AMAT`);
NVIDIA is already included.

```mermaid
flowchart LR
    SEC[SEC EDGAR] --> Ingest[10-K and 8-K ingestion]
    Ingest --> Chunk[800-token chunks]
    Chunk --> BGE[BGE embeddings]
    BGE --> Chroma[Chroma filings collection]
    Question[Portfolio question] --> Retrieve[Top-6 per-ticker retrieval]
    Chroma --> Retrieve
    Retrieve --> Nemotron[NVIDIA Nemotron 3 Ultra]
    Nemotron --> Guard[Citation and number validator]
    Guard --> API[FastAPI research endpoint]
    API --> UI[Research tab]
```

### Corpus

For each company, ingestion downloads the latest non-amended 10-K and the two
latest 8-K filings reporting Item 2.02 results. It extracts:

- 10-K Item 1 — Business
- 10-K Item 1A — Risk Factors
- 10-K Item 7 — Management's Discussion and Analysis
- Each 8-K's Exhibit 99.1 earnings release

The expected clean corpus is 63 source filings and 105 logical documents.
Every request to SEC EDGAR must identify the caller with a real name and email.

### Local setup

Serving needs only `requirements-research.txt` (Chroma plus an ONNX copy of the
embedding model). Rebuilding the index also needs torch and sentence-transformers:

```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r backend/requirements-research-index.txt

export SEC_USER_AGENT="Your Name your@email.com"
export NVIDIA_API_KEY="nvapi-..."
export RESEARCH_ENABLED=true
export VITE_ENABLE_RESEARCH=true

python -m research.ingest
python -m research.chunk
python -m research.store
python -m research.eval.run_eval

# with the backend running on :8000
python -m research.eval.edge_cases
```

To serve from the published index instead of rebuilding it, run
`python -m research.fetch_assets`.

`BAAI/bge-small-en-v1.5` creates local normalized embeddings: sentence-transformers
when building the index, and the same model's ONNX export through onnxruntime
when answering queries (identical vectors, no torch on the server). Chroma persists
the `filings` collection under `research/data/chroma` by default. Answer
generation calls NVIDIA's hosted API (`integrate.api.nvidia.com`, free keys from
[build.nvidia.com](https://build.nvidia.com)) with
`nvidia/nemotron-3-ultra-550b-a55b`; override it with `RESEARCH_MODEL`.

The backend rejects unsupported tickers, validates every citation, verifies
that every answer number occurs in a retrieved excerpt, and returns
`Not found in the filings.` when evidence or grounding is insufficient.

### Deployment

Research runs on Render's free plan. The build installs
`requirements-research.txt` and runs `python -m research.fetch_assets`, which
downloads the prebuilt Chroma index and ONNX embedder (135 MB) from the
`research-index-v2` GitHub release and checks its SHA-256. With Research
loaded the backend peaked at about 340 MB in local measurement, under the
plan's 512 MB.

To publish a rebuilt index, pack it with
`python -m research.fetch_assets --pack arcus-research-assets.tar.gz`, upload
it to a new release, and update `ASSET_URL` and `ASSET_SHA256` in
`research/fetch_assets.py`.

The flags are backend `RESEARCH_ENABLED=true` and frontend
`VITE_ENABLE_RESEARCH=true`; without them the tab is hidden and the endpoint
returns 404. `GET /api/research/status` reports `ready: true` once the index
loads. A SQLite counter allows 20 successful questions per anonymous browser
per UTC day; on the free plan's ephemeral disk it resets on each deploy.

### Evaluation

The 30-question benchmark is in `research/eval/questions.jsonl`: 25 answerable
questions with expected source sections and five questions whose answers are
outside the corpus. `research/eval/run_eval.py` writes measured results to
`research/eval/results.md`.

| Metric | Measured | Target |
|---|---:|---:|
| Top-6 retrieval hit rate | **100.0% (25/25)** | ≥80% |
| Answers with no unsupported numbers | **100% (30/30)** | 100% |
| Exact not-found responses | **5/5** | 5/5 |
| Median end-to-end latency | **2.31s** (p95 14.8s) | <4s |
| Answerable questions answered | 24/25 | — |

Measured on the complete 24-company index (2,609 chunks) with
`nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's API and the ONNX query
embedder (2026-11-10). Number
grounding is enforced by the validator, so the cost of strictness shows up as
answerable questions falling back to "Not found in the filings." The one miss
in this run, Meta's regulatory and privacy risks, is model variance: Nemotron
sometimes leaves a sentence of a long risk list uncited and the validator
rejects the answer (1 of 3 reruns answered with four citations). Long
risk-factor answers drive the p95 latency.

### Automation

[`automation/n8n`](automation/n8n/README.md) contains an importable n8n
workflow that emails a weekday filings digest for a watchlist kept in Google
Sheets and logs each run. It authenticates with an `X-Automation-Key` header;
when it matches the server's `AUTOMATION_KEY`, the request skips the daily
quota.

Known limits: tables may lose visual relationships during HTML-to-text
conversion; unusual SEC heading markup may require extraction fallbacks;
filings are refreshed manually; the browser quota is not account-grade
enforcement; NVIDIA API capacity and backend cold starts can exceed the
four-second latency target. Foreign issuers such as TSMC (`TSM`) file 20-F and
6-K reports, which ingestion does not parse. The number check matches values, not units, so
"$20.3 million" would pass against a source saying "$20.3 billion". "Latest"
questions may be answered from the older of the two earnings releases, and
companies that renamed segments (Microsoft in 2026) can get either naming
depending on which filing is retrieved.

---

## Arcus Scenario Lab

Ask "what if China blockades Taiwan?" and Scenario Lab replays the closest **real**
past market shocks on your exact holdings, company by company:

- each holding's 21-day move in that shock: its **actual** move if it traded then,
  otherwise an **estimate** from its sensitivity to the S&P 500, its sector, rates and oil
- the portfolio's move, its worst fall within three months, and how long it took to recover
- which holdings drove the damage, and a replay of seven major crises (2000, 9/11, 2008,
  2010, 2011, COVID, 2025 tariffs) with how often the portfolio fell harder than the S&P

**It is a stress test, not a forecast.** The language model only interprets the question;
every number comes from price history or a tested factor model. Arcus cannot predict
whether or when a shock happens. An early version that tried to forecast the next month
was no better than predicting no change, so it was dropped
(`scenario/eval/results_forecast_v1.md`).

```mermaid
flowchart LR
    Q[Question] --> P[Nemotron parse: category, adverse or favorable]
    P --> R[BGE search over 144 verified shocks]
    R --> H[Per-holding replay: actual prices or factor betas x the shock's real moves]
    H --> O[Portfolio move, worst fall, recovery, exposure]
    C[Crisis set: S&P -10% within 21 days] --> H
    O --> N[Template narrative, numbers only from the replay]
    N --> UI[Scenario Lab page]
```

### Accuracy (tested once on 32 unseen 2023+ shocks)

Each test shock is treated as the scenario: betas use only prices before it, the estimate
uses that shock's real factor moves, and the result is compared with what the stocks
actually did, over 200 random portfolios and 6 archetypes per shock. The pass marks were
fixed before any test (`docs/scenario-lab/PLAN.md`, section v2).

| Check | 2023+ holdout [90% CI] | Pass mark |
|---|---|---|
| Portfolio 21-day move vs beta × S&P | 24% lower error [20, 29] (1.6% vs 2.2%) | ≥ 10% lower |
| Ranking which holdings get hit hardest | Spearman 0.47 [0.42, 0.51] | ≥ 0.30 |
| Worst fall within 63 days vs beta × S&P | 23% lower error [19, 27] | ≥ 10% lower |
| Recovery time (7 buckets) | within one bucket 93%; exact 70% vs 59% for beta | ≥ 75%, and beat beta |

The 1999–2022 dev results are similar (`scenario/eval/results.md`). Caveats: the stock
universe is today's large caps (survivorship bias), and 128 events were scored (96 dev, 32 holdout),
so intervals are wide. See `scenario/MODEL_CARD.md`.

### How it's built

- **Event library:** 144 shocks from 1999 to 2026, each with a source page and a verbatim
  quote, written by one tool and verified by another (`scenario/events/`,
  `scripts/verify_event_sources.py`). Dates follow the 4 pm, weekend and holiday rule.
- **Market data:** SPY, nine sector ETFs, SOXX, the 10-year yield, Brent, VIX, the credit
  spread, and the daily geopolitical-risk and policy-uncertainty indexes, snapshotted
  with SHA256 (`scenario/data.py`). Nothing is filled in or interpolated.
- **Library build:** 504-day factor paths, day -1 market context and an embedding per
  event; byte-identical rebuilds (`scenario/build_library.py`).
- **Engine:** ridge factor model on the three years before the question
  (`scenario/factors.py`) and the replay engine (`scenario/engine.py`).
- **Backtest:** `scenario/backtest.py` (`dev-v2`, then a one-time `holdout`).

### Local setup

```bash
python -m scenario.data                 # market data snapshot -> scenario/raw/
python -m scenario.build_library        # -> scenario/assets/
python -m scenario.backtest download-universe
python -m scenario.backtest dev-v2      # dev results, threshold, crisis set
export SCENARIO_ENABLED=true VITE_ENABLE_SCENARIOS=true
```

To serve from the published library instead of rebuilding it, run
`python -m scenario.fetch_assets`.

---

## Data Pipelines (Postgres + dbt + Airflow)

The Scenario Lab library is a build artifact. `pipelines/` rebuilds it from fresh
market data behind a chain of tests, and a new library reaches users only after a person
merges a pull request. It's a separate, offline system: the API never queries Postgres,
and Render never installs dbt or Airflow. The full guide, with the interview walkthrough,
is in [`pipelines/README.md`](pipelines/README.md).

### Pipeline architecture

```mermaid
flowchart LR
    subgraph Sources["Sources"]
        YF[("Yahoo Finance: SPY, 9 sector ETFs, SOXX")]
        FRED[("FRED: 10y, Brent, VIX, credit spread")]
        IDX[("GPR + EPU daily indexes")]
        EV[("scenario/events/*.jsonl: 144 curated shocks")]
    end

    subgraph Load["Ingest (pipelines/loaders)"]
        DL["acquire: scenario.data download, retries, per-series report"]
        VF["verify: SHA256 + rows/first/last vs manifest"]
        EG["events_gate: test_scenario_events.py"]
        ST["load: raw_* tables, one transaction"]
    end

    subgraph WH["Postgres 16 warehouse (dbt)"]
        RAW[("raw: raw_prices · raw_factor_series · raw_events · raw_manifest")]
        STG["staging views"]
        INT["intermediate: SPY calendar, factor levels with 5-day as-of rule"]
        MART[("marts: dim_events · fct_factor_returns · fct_event_factor_paths · dim_data_freshness")]
        TST{{"dbt tests + source freshness"}}
    end

    subgraph Build["Build and gates"]
        BL["scenario.build_library (unchanged, ONNX BGE)"]
        PAR{{"parity: SQL marts == library arrays"}}
        CAL{{"calibration gate: same holdout events"}}
        PK["pack: scenario.fetch_assets --pack"]
        CMP["compare with the pinned live release"]
    end

    YF --> DL
    FRED --> DL
    IDX --> DL
    DL --> VF --> EG --> ST
    EV --> EG
    ST --> RAW --> STG --> INT --> MART --> TST
    TST --> BL --> PAR --> CAL --> PK --> CMP
    MART -.-> PAR
    CMP --> DEC{"publish decision"}
```

Every arrow is a gate: the first failing step stops the run, so a red dbt test means no
library build, no archive and nothing to publish. Each step is one command,
`python -m pipelines.run step <name>`, so Airflow, GitHub Actions and a laptop all run
the same pipeline.

### From rebuild to production

```mermaid
flowchart TB
    Push["git push (any branch)"] --> PW["pipelines.yml: pytest E1-E17 on Postgres 16, fixture rebuild, Airflow DAG import"]
    Sched["weekly schedule / manual dispatch"] --> RB["scenario-assets-rebuild.yml: live rebuild, every gate"]
    Airflow["Airflow in Docker (local demo)"] --> Steps["same pipelines.run steps"]
    RB --> D{"all gates green, data changed, PUBLISH=true?"}
    D -- "no (default)" --> Art["Actions artifact only, live pin unchanged"]
    D -- yes --> Rel["GitHub release scenario-assets-vN"]
    Rel --> PR["PR: new URL + SHA256 in scenario/fetch_assets.py"]
    PR --> Human["human review and merge"]
    Human --> Render["Render build: python -m scenario.fetch_assets"]
    Render --> API["/api/scenario/* serves the new library"]
    Warm["keep-backend-warm.yml: pings /health"] -. "keeps the server awake, never rebuilds data" .-> API
```

### Data model

| Layer | Tables | Notes |
|---|---|---|
| raw | `raw_prices`, `raw_factor_series`, `raw_events`, `raw_manifest`, `raw_load_log` | Copied as downloaded, each row keyed to its file's SHA256; missing prints stay NULL |
| intermediate | `int_spy_calendar`, `int_factor_levels` | SPY's own trading days; Brent and the 10-year use the latest print at most 5 days old, otherwise NULL |
| marts | `dim_events`, `dim_factors`, `fct_factor_returns`, `fct_event_factor_paths`, `dim_data_freshness` | About 1M rows; equal to `factor_history.npz` and `library.npz` |

### What the gates catch

| Area | Edge cases | Gate |
|---|---|---|
| Ingest | E1 wrong or missing SHA256 · E2 partial download · E3 empty or truncated file · E4 re-run · E5 timeouts | `loaders/verify.py`, download report, transactional load, retries then red |
| Market data | E6 no weekend or holiday bars · E7 no back-filled history · E8 stale data | dbt rule tests, `is_stale` test, `dbt source freshness` |
| Library | E9 duplicate event id · E10 curated-event checks · E11 incomplete pack · E12 byte-identical rebuild | dbt `unique`, `test_scenario_events.py`, `fetch_assets.pack`, deterministic build |
| Release | E13 stop on failure · E14 `PUBLISH=false` · E15 pin vs archive · E16 app CI unaffected · E17 serving vs rebuild documented | runner + Airflow `all_success`, publish decision, `test_scenario_assets.py`, contract tests |

Every ID has a test named `test_eNN_*` in `pipelines/tests/`, and a meta-test fails if
one goes missing.

**Scope:** Airflow orchestrates the Scenario Lab rebuild only. The Research SEC corpus is
still built by hand with `python -m research.ingest`; its Airflow DAG is an empty placeholder
for a planned phase 2, not a working pipeline.

### Run it

```bash
python3.11 -m venv .venv-pipeline && .venv-pipeline/bin/pip install -r pipelines/requirements.txt
docker compose -f pipelines/docker-compose.yml up -d postgres
.venv-pipeline/bin/python -m pytest pipelines/tests -q                 # edge-case tests
.venv-pipeline/bin/python -m pipelines.run all --source fixture        # offline rebuild, ~10 s
.venv-pipeline/bin/python -m pipelines.run all --source live           # real data
docker compose -f pipelines/docker-compose.yml up --build -d           # Airflow on http://localhost:8080
```

> **Local demo credentials only.** `pipelines-demo` (Postgres) and `admin` / `admin` (Airflow) exist only in the local Docker Compose stack and the throwaway CI service containers. No deployed service uses them, and Postgres binds to `127.0.0.1` only.

A real run on live data, recorded by `python -m pipelines.report`: [`pipelines/runs/2026-11-26-live.md`](pipelines/runs/2026-11-26-live.md) (all 11 steps passed; 1,036,867 values matched between the dbt marts and the Python build).

## Disclaimer

This tool is for educational and demonstration purposes only. It does not constitute financial advice. Always do your own research before making investment decisions.

---

## AI Integration Details

The AI layer (backend/routers/chat.py) is built around three explicit design principles:

**Grounding:** Every conversation turn dynamically injects the user's live portfolio — tickers, weights, prices, and all computed metrics (Sharpe, Sortino, VaR, CVaR, Beta, Max Drawdown, Alpha, Annualized Return, Volatility, Health Score) — into the system prompt. The model only sees what the user's portfolio actually contains.

**Safety / Hallucination Prevention:** The system prompt explicitly instructs the model not to invent missing values, and to clearly state when data is unavailable. This prevents confidently stated incorrect financial figures. On a 41-question grounding test (`backend/evals/grounding_eval.py`, Nemotron 3 Ultra as both assistant and judge, 2026-11-10), replies containing an invented figure fell from 23/41 without the rule to 4/41 with it; the remaining cases were suggested target weights and clearly labelled assumptions. Missing data was acknowledged in 18/18 cases and 0/4 false premises were accepted.

**Multi-Turn Context:** Full conversation history is passed on every request, enabling coherent follow-up questions across a session. Investor risk tolerance and target return are also injected per turn for personalized responses.

---

**Built by [Sai Shreyas Vyamajala](https://github.com/shreyas1504)**
