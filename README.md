# Financial Intelligence Dashboard

A Malaysia-focused global business-news dashboard. It collects publisher RSS feeds from global agencies, financial publications, Asia and Malaysia, filters articles by time and category, stores the results, and can optionally use the OpenAI API to create concise summaries and conditional industry context.

## Current MVP

- 15 business and market categories, including geopolitics & trade and markets & investing.
- 3-hour, 6-hour, 12-hour, 24-hour, 48-hour, 7-day and 30-day filters.
- Search, manual refresh, trending topic counts and importance labels.
- Publisher allowlist to avoid presenting arbitrary sites as vetted sources.
- PostgreSQL storage on Render, with SQLite available for local development.
- Render Cron Job blueprint for scheduled collection every 30 minutes.
- Optional AI summaries. Without an OpenAI API key, the app displays the publisher's RSS excerpt and clearly labels AI analysis as disabled.

## Important editorial and legal boundaries

- Collection uses RSS feeds and publisher-attributed Google News RSS search feeds. It does not attempt to bypass paywalls, login walls, robots restrictions or other access controls.
- The dashboard stores headlines, publisher attribution, publication time, a short RSS excerpt, generated summary and original article URL. It does not republish full copyrighted articles.
- Feed availability, publisher terms and source coverage can change. The allowlist is a starting point and should be reviewed before production use.
- Summaries and industry context are informational, can be incomplete, and are not investment recommendations. Verify important claims against the original publisher and official disclosures.

## Run locally

Python 3.11+ is recommended.

    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env
    uvicorn app.main:app --reload

Open http://127.0.0.1:8000.

To run collection manually:

    python -m app.main --ingest

Set OPENAI_API_KEY in your local environment to enable AI-generated summaries. Keep secrets in environment variables; never commit a real .env file.

## Render deployment

The collector searches global and Malaysia/ASEAN editions for each category over a 30-day window, and includes a curated publisher allowlist covering Reuters, Bloomberg, CNBC, Financial Times, Wall Street Journal, Associated Press, BBC, Nikkei Asia, Channel NewsAsia, South China Morning Post, Malaysian business media and selected official economic institutions. Direct RSS feeds supplement the search feeds. The publisher allowlist is a practical editorial filter, not a guarantee of completeness or endorsement.\n\nThe root render.yaml defines:
- A free-tier Python web service.
- A PostgreSQL database (Render will show the selected plan and any cost in the Blueprint plan).
- A cron job scheduled every 30 minutes.

The OpenAI API key is intentionally a secret prompt and is optional for the initial deploy. Leave it unset to run in RSS-excerpt mode. Add it later in the Render Dashboard to enable AI enrichment.

Before applying a Blueprint, review the full plan and any costs in Render. Free web services may spin down when idle; database pricing, expiry and availability depend on the plan Render offers at deployment time.

## API

- GET /api/health
- GET /api/meta
- GET /api/articles?hours=24&category=Semiconductors&q=chip
- GET /api/trending?hours=24
- POST /api/refresh

## Project structure

    app/main.py       API, database models, RSS ingestion and optional AI enrichment
    static/           Dashboard interface
    render.yaml       Render Blueprint
