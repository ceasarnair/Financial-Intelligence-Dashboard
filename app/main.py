from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

import feedparser
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from openai import OpenAI
from sqlalchemy import DateTime, Integer, String, Text, create_engine, func, or_, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("financial-intelligence")

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./financial_intelligence.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    engine_kwargs["connect_args"] = {"check_same_thread": False}
engine = create_engine(DATABASE_URL, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Article(Base):
    __tablename__ = "articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String(1800), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(700), index=True)
    source: Mapped[str] = mapped_column(String(200), default="Unknown")
    source_domain: Mapped[str] = mapped_column(String(250), default="")
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    categories: Mapped[str] = mapped_column(Text, default="[]")
    summary: Mapped[str] = mapped_column(Text, default="")
    implications: Mapped[str] = mapped_column(Text, default="")
    importance: Mapped[int] = mapped_column(Integer, default=2)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    original_excerpt: Mapped[str] = mapped_column(Text, default="")


CATEGORIES = [
    "Manufacturing", "Technology", "Artificial Intelligence", "Semiconductors",
    "Data Centres", "Banking & Finance", "Commodities", "Property & Construction",
    "Energy & Utilities", "Healthcare", "Malaysia Economy", "Global Economy",
    "Geopolitics & Trade", "Markets & Investing", "Corporate News",
]

# Search feeds are used to discover links from the publishers listed below.
# Google News RSS returns publisher attribution and links; we retain only
# publications on this editorial allowlist. No paywall or access control is bypassed.
TRUSTED_DOMAINS = {
    # Global financial and general news agencies
    "reuters.com", "bloomberg.com", "cnbc.com", "ft.com", "wsj.com",
    "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com", "theguardian.com",
    "economist.com", "marketwatch.com", "barrons.com", "fortune.com", "forbes.com",
    "axios.com", "politico.com", "aljazeera.com", "scmp.com", "nikkei.com",
    "asia.nikkei.com", "channelnewsasia.com", "straitstimes.com",
    # Technology and sector publications
    "techcrunch.com", "technologyreview.com", "eetimes.com", "semiengineering.com",
    "theregister.com", "wired.com", "theverge.com", "zdnet.com", "datacenterdynamics.com",
    "computerworld.com", "siliconangle.com", "spectrum.ieee.org",
    # Malaysian and regional business publications / official institutions
    "bernama.com", "thestar.com.my", "theedgemalaysia.com", "nst.com.my",
    "malaymail.com", "thevibes.com", "mida.gov.my", "miti.gov.my",
    "bnm.gov.my", "dosm.gov.my", "sc.com.my", "bursamalaysia.com",
    "theedgemarkets.com", "businesstimes.com.sg", "mas.gov.sg",
    # Global official economic and energy sources
    "imf.org", "worldbank.org", "oecd.org", "wto.org", "iea.org",
    "eia.gov", "federalreserve.gov", "ecb.europa.eu", "bls.gov", "bea.gov",
}
CATEGORY_QUERIES = {
    "Manufacturing": '"manufacturing" OR "industrial production" OR factory OR supply chain',
    "Technology": 'technology industry enterprise software cloud cybersecurity',
    "Artificial Intelligence": '"artificial intelligence" OR "generative AI" OR AI investment',
    "Semiconductors": 'semiconductor OR chipmaker OR foundry OR "chip packaging" OR wafer',
    "Data Centres": '"data centre" OR "data center" OR hyperscaler OR cloud infrastructure',
    "Banking & Finance": 'banks OR banking OR "central bank" OR interest rates OR credit OR bonds',
    "Commodities": '"palm oil" OR crude oil OR LNG OR copper OR gold OR "iron ore" OR coal',
    "Property & Construction": 'property OR real estate OR construction OR infrastructure OR REIT',
    "Energy & Utilities": 'electricity OR utilities OR renewable energy OR power grid OR LNG',
    "Healthcare": 'healthcare OR pharmaceuticals OR biotech OR medical devices OR hospitals',
    "Malaysia Economy": 'Malaysia GDP OR inflation OR trade OR investment OR fiscal policy OR ringgit',
    "Global Economy": 'global economy OR inflation OR tariffs OR trade OR recession OR monetary policy',
    "Geopolitics & Trade": 'geopolitics OR sanctions OR tariffs OR trade war OR export controls OR shipping disruption',
    "Markets & Investing": 'global markets OR stock markets OR equities OR bond yields OR currencies OR investor sentiment',
    "Corporate News": 'earnings OR results OR merger OR acquisition OR capital expenditure OR corporate guidance',
}


def google_news_url(query: str, edition: str = "global") -> str:
    from urllib.parse import quote_plus
    q = quote_plus(f"({query}) when:30d")
    editions = {
        "global": "hl=en-US&gl=US&ceid=US:en",
        "malaysia": "hl=en-MY&gl=MY&ceid=MY:en",
    }
    return f"https://news.google.com/rss/search?q={q}&{editions[edition]}"


# Two discovery editions per category widen coverage across global agencies and
# Malaysia/ASEAN reporting. Results are still restricted to TRUSTED_DOMAINS.
FEEDS = []
for category, query in CATEGORY_QUERIES.items():
    FEEDS.append((category, google_news_url(query, "global")))
    FEEDS.append((category, google_news_url(f"({query}) AND (Malaysia OR ASEAN OR Asia)", "malaysia")))

# Publisher RSS feeds add direct coverage alongside the wider agency search feeds.
FEEDS += [
    ("Technology", "https://techcrunch.com/feed/"),
    ("Artificial Intelligence", "https://www.technologyreview.com/feed/"),
    ("Semiconductors", "https://www.eetimes.com/feed/"),
    ("Semiconductors", "https://semiengineering.com/feed/"),
    ("Technology", "https://www.theregister.com/headlines.atom"),
    ("Banking & Finance", "https://www.cnbc.com/id/10001147/device/rss/rss.html"),
    ("Markets & Investing", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
    ("Technology", "https://www.cnbc.com/id/19854910/device/rss/rss.html"),
]


def normalise_domain(value: str) -> str:
    host = urlparse(value if "://" in value else "https://" + value).hostname or ""
    return host.lower().removeprefix("www.")


def trusted_domain(domain: str) -> bool:
    domain = normalise_domain(domain)
    return any(domain == allowed or domain.endswith("." + allowed) for allowed in TRUSTED_DOMAINS)


def parse_published(entry: Any) -> datetime:
    parsed = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    if parsed:
        return datetime(*parsed[:6], tzinfo=timezone.utc)
    raw = getattr(entry, "published", None) or getattr(entry, "updated", None)
    if raw:
        try:
            dt = parsedate_to_datetime(raw)
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = re.sub(r"&(?:nbsp|amp|quot|#39);", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def ai_enrich(title: str, excerpt: str, source: str, category: str) -> tuple[str, str, int, list[str]]:
    fallback = (excerpt[:850] + ("…" if len(excerpt) > 850 else "")) or "Open the original report for the full details."
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return fallback, "AI analysis is not enabled yet. Add an OpenAI API key in Render to generate industry implications.", 2, [category]
    try:
        client = OpenAI(api_key=api_key, timeout=25, max_retries=1)
        response = client.chat.completions.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": (
                    "You are a neutral business-news editor. Use only facts in the supplied headline and RSS excerpt. "
                    "Do not invent details, figures, quotes, tickers or market movements. Separate reported facts from "
                    "possible implications. This is informational journalism, not investment advice. Return JSON with "
                    "summary (80-120 words), implications (2-4 concise sentences with conditional language), "
                    "importance (integer 1-5), categories (array chosen only from: " + ", ".join(CATEGORIES) + ")."
                )},
                {"role": "user", "content": json.dumps({"headline": title, "publisher": source, "rss_excerpt": excerpt, "initial_category": category})},
            ],
        )
        data = json.loads(response.choices[0].message.content or "{}")
        cats = [c for c in data.get("categories", []) if c in CATEGORIES]
        if category not in cats:
            cats.insert(0, category)
        return (
            str(data.get("summary") or fallback)[:1800],
            str(data.get("implications") or "No clear industry implications identified from the available excerpt.")[:1200],
            max(1, min(5, int(data.get("importance", 2)))),
            cats[:5],
        )
    except Exception as exc:
        log.warning("AI enrichment unavailable: %s", type(exc).__name__)
        return fallback, "AI analysis could not be generated. Review the original article.", 2, [category]


def ingest_news() -> dict[str, int]:
    Base.metadata.create_all(engine)
    added = 0
    skipped = 0
    errors = 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=31)
    with SessionLocal() as db:
        for category, feed_url in FEEDS:
            try:
                import requests
                response = requests.get(feed_url, timeout=18, headers={"User-Agent": "FinancialIntelligenceDashboard/1.0 (RSS reader)"})
                response.raise_for_status()
                feed = feedparser.parse(response.content)
                for entry in feed.entries[:100]:
                    link = str(getattr(entry, "link", "")).strip()
                    title = clean_text(str(getattr(entry, "title", "")))
                    if not link or not title:
                        skipped += 1
                        continue
                    published = parse_published(entry)
                    if published < cutoff:
                        skipped += 1
                        continue
                    source_obj = getattr(entry, "source", {}) or {}
                    source_name = clean_text(str(source_obj.get("title", "") or getattr(feed.feed, "title", "") or "Publisher"))
                    source_href = str(source_obj.get("href", "") or link)
                    domain = normalise_domain(source_href)
                    if not trusted_domain(domain):
                        skipped += 1
                        continue
                    existing = db.scalar(select(Article).where(Article.url == link))
                    if existing:
                        if category not in json.loads(existing.categories or "[]"):
                            existing.categories = json.dumps((json.loads(existing.categories or "[]") + [category])[:6])
                        skipped += 1
                        continue
                    excerpt = clean_text(str(getattr(entry, "summary", "") or getattr(entry, "description", "")))[:5000]
                    digest = hashlib.sha256((title.lower() + domain).encode()).hexdigest()
                    duplicate = db.scalar(select(Article).where(Article.content_hash == digest))
                    if duplicate:
                        old_cats = json.loads(duplicate.categories or "[]")
                        if category not in old_cats:
                            duplicate.categories = json.dumps((old_cats + [category])[:6])
                        skipped += 1
                        continue
                    summary, implications, importance, categories = ai_enrich(title, excerpt, source_name, category)
                    db.add(Article(
                        url=link, title=title[:700], source=source_name[:200], source_domain=domain[:250],
                        published_at=published, categories=json.dumps(categories), summary=summary,
                        implications=implications, importance=importance, content_hash=digest,
                        original_excerpt=excerpt[:5000],
                    ))
                    added += 1
                db.commit()
            except Exception as exc:
                db.rollback()
                errors += 1
                log.warning("Feed failed (%s): %s", category, type(exc).__name__)
    log.info("Ingestion complete: added=%s skipped=%s errors=%s", added, skipped, errors)
    return {"added": added, "skipped": skipped, "errors": errors}


async def scheduled_ingestion() -> None:
    # Runs every 30 minutes while the web process is awake.
    # On Render free instances, the process may spin down during inactivity.
    while True:
        await asyncio.sleep(int(os.getenv("INGEST_INTERVAL_SECONDS", "1800")))
        try:
            await asyncio.to_thread(ingest_news)
        except Exception:
            log.exception("Scheduled ingestion failed")


@asynccontextmanager
async def lifespan(application: FastAPI):
    Base.metadata.create_all(engine)
    task = asyncio.create_task(scheduled_ingestion())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Financial Intelligence Dashboard", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
def dashboard() -> FileResponse:
    return FileResponse("static/index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "financial-intelligence-dashboard"}


@app.get("/api/meta")
def meta() -> dict[str, Any]:
    with SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(Article)) or 0
        latest = db.scalar(select(func.max(Article.collected_at)))
    return {
        "categories": CATEGORIES,
        "total_articles": total,
        "last_collected_at": latest.isoformat() if latest else None,
        "ai_enabled": bool(os.getenv("OPENAI_API_KEY")),
    }


@app.get("/api/articles")
def articles(
    category: str | None = None,
    hours: int = Query(default=24, ge=1, le=720),
    q: str | None = None,
    limit: int = Query(default=150, ge=1, le=300),
) -> dict[str, Any]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    with SessionLocal() as db:
        stmt = select(Article).where(Article.published_at >= cutoff)
        if category and category != "All News":
            stmt = stmt.where(Article.categories.contains(category))
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(or_(Article.title.ilike(pattern), Article.summary.ilike(pattern), Article.source.ilike(pattern)))
        stmt = stmt.order_by(Article.published_at.desc()).limit(limit)
        rows = db.scalars(stmt).all()
        result = [{
            "id": a.id, "title": a.title, "source": a.source, "domain": a.source_domain,
            "url": a.url, "published_at": a.published_at.isoformat(),
            "collected_at": a.collected_at.isoformat(), "categories": json.loads(a.categories or "[]"),
            "summary": a.summary, "implications": a.implications, "importance": a.importance,
        } for a in rows]
    return {"articles": result, "count": len(result), "hours": hours}


@app.post("/api/refresh")
def refresh() -> dict[str, Any]:
    try:
        return {"status": "completed", **ingest_news()}
    except Exception as exc:
        log.exception("Manual refresh failed")
        raise HTTPException(status_code=500, detail="Refresh failed. Check service logs.") from exc


@app.get("/api/trending")
def trending(hours: int = Query(default=24, ge=1, le=720)) -> dict[str, Any]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    counts: dict[str, int] = {}
    with SessionLocal() as db:
        rows = db.scalars(select(Article.categories).where(Article.published_at >= cutoff)).all()
    for raw in rows:
        for category in json.loads(raw or "[]"):
            counts[category] = counts.get(category, 0) + 1
    return {"topics": sorted([{"name": k, "count": v} for k, v in counts.items()], key=lambda x: x["count"], reverse=True)[:8]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ingest", action="store_true")
    args = parser.parse_args()
    if args.ingest:
        print(json.dumps(ingest_news()))
    else:
        import uvicorn
        uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
