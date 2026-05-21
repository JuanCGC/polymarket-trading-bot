"""
Multi-source news monitor with rate-limit-aware rotation.

Each 60s cycle advances to the next source. Sources with a longer min_interval
are skipped if called too recently — the cycle just moves on to the next one.

Sources and free-tier limits:
  CoinTelegraph RSS  — no key, no limit   (every 3 min in rotation)
  CoinDesk RSS       — no key, no limit   (every 3 min in rotation)
  Decrypt RSS        — no key, no limit   (every 3 min in rotation)
  Finnhub            — 60 req/min free    (every 5 min = 96 req/8hr day)
  Whale Alert        — 10 req/min free    (every 5 min = 96 req/8hr day)
  NewsAPI            — 100 req/day free   (every 10 min = 48 req/8hr day)

NOTE: NewsAPI free plan does NOT support source filtering (Reuters/Bloomberg).
Use NEWSAPI_KEY in .env; if absent, source is skipped.
Finnhub general category covers DXY/macro context for logic arbitrage.
Whale Alert formats on-chain movements as readable headlines (exchange in/out).
"""

import calendar
import hashlib
import json
import os
import time
import threading
import requests
import feedparser
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()

_SEEN_IDS_FILE = os.path.join("logs", "seen_news_ids.json")

MIN_INTERVAL_SEC = 60  # main loop sleep floor — never faster than this

# ── Source registry ───────────────────────────────────────────────────────────
# min_interval: seconds between calls to this specific source
# bypass_filter: if True, skip crypto-keyword filter (source is pre-curated)
# required_env: env var that must be set; None = always active

_SOURCES = [
    # RSS backbone — always active, rotate through 3 feeds
    {
        "name": "CoinTelegraph", "type": "rss",
        "url": "https://cointelegraph.com/rss",
        "min_interval": 180, "required_env": None, "bypass_filter": False,
    },
    {
        "name": "CoinDesk", "type": "rss",
        "url": "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "min_interval": 180, "required_env": None, "bypass_filter": False,
    },
    {
        "name": "Decrypt", "type": "rss",
        "url": "https://decrypt.co/feed",
        "min_interval": 180, "required_env": None, "bypass_filter": False,
    },
    # Finnhub — crypto + general market/macro news
    {
        "name": "Finnhub", "type": "finnhub",
        "url": None,
        "min_interval": 300, "required_env": "FINNHUB_API_KEY", "bypass_filter": True,
    },
    # Blockchain.info mempool — large BTC movements (free, no key, no registration)
    {
        "name": "OnChain", "type": "blockchain_info",
        "url": None,
        "min_interval": 300, "required_env": None, "bypass_filter": True,
    },
    # NewsAPI — broad BTC/crypto headlines (Reuters, AP, etc. mixed)
    {
        "name": "NewsAPI", "type": "newsapi",
        "url": None,
        "min_interval": 600, "required_env": "NEWSAPI_KEY", "bypass_filter": False,
    },
    # Twitter Alpha Catcher (Nitter RSS)
    {
        "name": "Twitter_Alpha", "type": "twitter_nitter",
        "accounts": [
            "tier10k", "unusual_whales", "SECGov", "bgarlinghouse",
            "NickTimiraos", "GaryGensler", "WatcherGuru", "federalreserve",
            "DeItaone", "zerohedge", "KobeissiLetter", "lookonchain",
            "zachxbt", "EleanorTerrett", "EricBalchunas",
            "realDonaldTrump", "POTUS", "elonmusk"
        ],
        "min_interval": 120, "required_env": None, "bypass_filter": True,
    },
]

# Keyword filters for non-curated sources (RSS, NewsAPI)
CRYPTO_KEYWORDS = [
    "bitcoin", "btc", "ethereum", "eth", "solana", "sol", "crypto",
    "blockchain", "defi", "stablecoin", "usdc", "usdt", "whale",
    "dxy", "dollar index", "fed rate", "rate cut", "rate hike",
    "federal reserve", "inflation", "cpi",
]

HIGH_IMPACT_KEYWORDS = [
    "etf", "sec", "fed", "federal reserve", "rate cut", "rate hike",
    "hack", "exploit", "ban", "regulation", "lawsuit", "crash", "surge",
    "all-time high", "ath", "liquidation", "flash crash", "whale",
    "blackrock", "fidelity", "coinbase", "binance", "tether",
    "approved", "rejected", "arrested", "seized", "sanctioned",
    "dxy", "dollar index", "inflation", "cpi", "strategic reserve",
]


# ── Timestamp helpers ─────────────────────────────────────────────────────────

def _parse_feedparser_time(entry) -> datetime | None:
    try:
        t = entry.get("published_parsed")
        if t:
            return datetime.fromtimestamp(calendar.timegm(t), tz=timezone.utc)
    except Exception:
        pass
    return None


def _unix_to_dt(ts) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc) if ts else None
    except Exception:
        return None


def _iso_to_dt(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


# ── Per-source fetchers ───────────────────────────────────────────────────────

def _fetch_rss(source_name: str, url: str) -> list[dict]:
    try:
        r = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return []
        feed = feedparser.parse(r.text)
        out = []
        for entry in feed.entries:
            title = entry.get("title", "").strip()
            if not title:
                continue
            uid = hashlib.md5(f"{source_name}:{title}".encode()).hexdigest()
            out.append({
                "id":               uid,
                "title":            title,
                "published_at":     entry.get("published", ""),
                "published_datetime": _parse_feedparser_time(entry),
                "source":           source_name,
                "url":              entry.get("link", ""),
            })
        return out
    except Exception:
        return []


def _fetch_finnhub() -> list[dict]:
    """
    Fetch crypto and general market news from Finnhub.
    General category covers DXY, S&P500, Fed — useful for logic arbitrage correlations.
    Free tier: 60 req/min. We call at most every 5 min = well within limits.
    """
    key = os.getenv("FINNHUB_API_KEY", "")
    if not key:
        return []
    out = []
    for category in ("crypto", "general"):
        try:
            r = requests.get(
                "https://finnhub.io/api/v1/news",
                params={"category": category, "token": key},
                timeout=10,
            )
            if r.status_code != 200:
                continue
            for item in r.json()[:15]:
                title = item.get("headline", "").strip()
                if not title:
                    continue
                uid = hashlib.md5(f"finnhub:{title}".encode()).hexdigest()
                out.append({
                    "id":               uid,
                    "title":            title,
                    "published_at":     str(item.get("datetime", "")),
                    "published_datetime": _unix_to_dt(item.get("datetime")),
                    "source":           f"Finnhub/{category}",
                    "url":              item.get("url", ""),
                })
        except Exception:
            pass
    return out


def _fetch_blockchain_info_whales() -> list[dict]:
    """
    Detect large BTC transactions from blockchain.info unconfirmed mempool.
    Free, no API key, no registration. Returns 100 recent mempool txs.
    Filter: outputs >= WHALE_BTC BTC (default 50 BTC ≈ $5M at $100k price).

    Unconfirmed txs are real-time (just broadcast) → published_datetime = now,
    so the logic-arb 15-min age check always passes for these.

    Input/output pattern heuristic:
      many → 1  = consolidation (whale accumulation signal)
      1 → many  = distribution (exchange deposit / sell signal)
    """
    WHALE_BTC = 10.0   # minimum BTC to report (~$1M at $100k); raise to reduce noise
    try:
        r = requests.get(
            "https://blockchain.info/unconfirmed-transactions",
            params={"format": "json"},
            timeout=15,
        )
        if r.status_code != 200:
            return []

        now_dt = datetime.now(timezone.utc)
        out = []
        for tx in r.json().get("txs", []):
            total_sat = sum(o.get("value", 0) for o in tx.get("out", []))
            btc = total_sat / 1e8
            if btc < WHALE_BTC:
                continue

            tx_hash = tx.get("hash", "")
            inputs  = tx.get("vin_sz", 1)
            outputs = tx.get("vout_sz", 1)

            if outputs > inputs * 3:
                pattern = "distribution — possible exchange deposit or sell"
            elif inputs > outputs * 3:
                pattern = "consolidation — possible whale accumulation"
            else:
                pattern = "large transfer"

            title = (
                f"WHALE TX: {btc:,.1f} BTC in mempool | "
                f"{inputs}in -> {outputs}out | {pattern}"
            )
            uid = hashlib.md5(f"bci:{tx_hash}".encode()).hexdigest()

            # Use tx timestamp if available, else now (mempool = just broadcast)
            tx_time = tx.get("time", 0)
            pub_dt  = _unix_to_dt(tx_time) if tx_time else now_dt

            out.append({
                "id":               uid,
                "title":            title,
                "published_at":     str(tx_time),
                "published_datetime": pub_dt,
                "source":           "OnChain",
                "url":              f"https://blockchain.info/tx/{tx_hash}",
            })
        return out
    except Exception:
        return []


def _fetch_newsapi() -> list[dict]:
    """
    Fetch recent BTC/crypto headlines from NewsAPI.
    Free developer plan: 100 req/day. We call every 10 min = 48 req/8hr day.
    NOTE: Free plan does NOT support source filtering (Reuters/Bloomberg require paid).
          Using q= search instead — returns mixed sources.
    """
    key = os.getenv("NEWSAPI_KEY", "")
    if not key:
        return []
    try:
        r = requests.get(
            "https://newsapi.org/v2/everything",
            params={
                "q": "bitcoin OR BTC OR cryptocurrency",
                "sortBy": "publishedAt",
                "pageSize": 15,
                "language": "en",
                "apiKey": key,
            },
            timeout=10,
        )
        if r.status_code != 200:
            return []
        out = []
        for a in r.json().get("articles", []):
            title = a.get("title", "").strip()
            if not title or title == "[Removed]":
                continue
            uid = hashlib.md5(f"newsapi:{title}".encode()).hexdigest()
            source_name = a.get("source", {}).get("name", "NewsAPI")
            out.append({
                "id":               uid,
                "title":            title,
                "published_at":     a.get("publishedAt", ""),
                "published_datetime": _iso_to_dt(a.get("publishedAt", "")),
                "source":           f"NewsAPI/{source_name}",
                "url":              a.get("url", ""),
            })
        return out
    except Exception:
        return []


def _fetch_twitter_nitter(accounts: list[str]) -> list[dict]:
    """
    Fetch Twitter data without API keys using public Nitter RSS feeds.
    Iterates through a list of public instances for redundancy since they can be flaky.
    """
    instances = [
        "https://nitter.poast.org",
        "https://nitter.privacydev.net",
        "https://nitter.projectsegfau.lt",
        "https://nitter.esmailelbob.xyz",
    ]
    out = []
    
    for account in accounts:
        for instance in instances:
            url = f"{instance}/{account}/rss"
            try:
                r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code != 200:
                    continue
                feed = feedparser.parse(r.text)
                if not feed.entries:
                    continue  # Could be rate limited or invalid

                for entry in feed.entries[:5]:  # Top 5 recent tweets
                    title = entry.get("title", "").strip()
                    if not title or title.startswith("RT by") or title.startswith("R to"):
                        continue  # Skip Retweets and replies

                    # Clean up Nitter prefix (e.g. "tier10k (@tier10k): ") if exists
                    if "): " in title:
                        title = title.split("): ", 1)[-1]

                    uid = hashlib.md5(f"twitter:{account}:{title}".encode()).hexdigest()
                    out.append({
                        "id":               uid,
                        "title":            f"X/@{account}: {title}",
                        "published_at":     entry.get("published", ""),
                        "published_datetime": _parse_feedparser_time(entry),
                        "source":           "Twitter_Alpha",
                        "url":              entry.get("link", ""),
                    })
                break  # Stop trying other instances for this account
            except Exception:
                pass
            
    return out


# ── Monitor class ─────────────────────────────────────────────────────────────

class NewsAutomation:
    """
    Background news monitor. Rotates through sources one per 60s cycle,
    respecting each source's individual rate limit. Injects fresh crypto
    headlines into registered strategies via inject_news(text, published_at).

    Usage:
        monitor = NewsAutomation()
        monitor.register(crypto_strategy)
        monitor.start_monitoring(interval=60)
    """

    def __init__(self):
        self._strategies: list       = []
        self._seen_ids: dict[str, None] = self._load_seen_ids()  # ordered dict: insertion order = arrival order
        self._thread: threading.Thread | None = None
        self._running = False
        self._last_fetch: datetime | None = None
        self._total_injected  = 0
        self._errors          = 0
        self._source_index    = 0
        self._last_called: dict[str, float] = {}  # source_name -> last call timestamp
        self.recent_whale_events: dict[str, list[dict]] = {}  # asset -> list of {dt, sentiment}

    def register(self, strategy) -> "NewsAutomation":
        self._strategies.append(strategy)
        return self

    def get_whale_sentiment(self, asset: str, window_mins: int = 15) -> str:
        """
        Returns 'BEARISH' if significant exchange inflow/distribution was detected recently.
        Returns 'BULLISH' if accumulation was detected.
        Returns 'NEUTRAL' otherwise.
        """
        asset = asset.upper()
        events = self.recent_whale_events.get(asset, [])
        if not events:
            return "NEUTRAL"
            
        now = datetime.now(timezone.utc)
        recent = [e for e in events if (now - e['dt']).total_seconds() < window_mins * 60]
        
        # Veto logic: if any recent bearish event, return BEARISH
        if any(e['sentiment'] == 'BEARISH' for e in recent):
            return "BEARISH"
        if any(e['sentiment'] == 'BULLISH' for e in recent):
            return "BULLISH"
        return "NEUTRAL"

    # ── Seen-IDs persistence ──────────────────────────────────────────────────

    def _load_seen_ids(self) -> dict[str, None]:
        try:
            with open(_SEEN_IDS_FILE, encoding="utf-8") as f:
                return {k: None for k in json.load(f)}
        except Exception:
            return {}

    def _save_seen_ids(self):
        try:
            os.makedirs("logs", exist_ok=True)
            with open(_SEEN_IDS_FILE, "w", encoding="utf-8") as f:
                json.dump(list(self._seen_ids), f)
        except Exception:
            pass

    def _trim_news_history(self, keep_days: int = 7):
        """Keep only entries from the last `keep_days` days. Post-mortem reads this file."""
        path = os.path.join("logs", "news_history.jsonl")
        try:
            if not os.path.exists(path):
                return
            cutoff = datetime.now(timezone.utc).timestamp() - keep_days * 86400
            kept = []
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        ts_str = entry.get("ts", "")
                        ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
                        if ts >= cutoff:
                            kept.append(line)
                    except Exception:
                        kept.append(line)  # keep unparseable lines
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(kept) + ("\n" if kept else ""))
        except Exception:
            pass

    # ── Filtering ─────────────────────────────────────────────────────────────

    def _is_crypto_relevant(self, title: str) -> bool:
        t = title.lower()
        return any(k in t for k in CRYPTO_KEYWORDS)

    def _is_high_impact(self, title: str) -> bool:
        t = title.lower()
        return any(k in t for k in HIGH_IMPACT_KEYWORDS)

    # ── Source dispatch ───────────────────────────────────────────────────────

    def _fetch_source(self, source: dict) -> list[dict]:
        t = source["type"]
        if t == "rss":
            return _fetch_rss(source["name"], source["url"])
        if t == "finnhub":
            return _fetch_finnhub()
        if t == "blockchain_info":
            return _fetch_blockchain_info_whales()
        if t == "newsapi":
            return _fetch_newsapi()
        if t == "twitter_nitter":
            return _fetch_twitter_nitter(source.get("accounts", []))
        return []

    def _active_sources(self) -> list[dict]:
        """Return sources whose required env var is set (or have no requirement)."""
        out = []
        for s in _SOURCES:
            env = s["required_env"]
            if env is None or os.getenv(env, ""):
                out.append(s)
        return out

    # ── Inject pipeline ───────────────────────────────────────────────────────

    def _inject_headlines(self, headlines: list[dict], bypass_filter: bool):
        new = [
            h for h in headlines
            if h["id"] not in self._seen_ids
            and (bypass_filter or self._is_crypto_relevant(h["title"]))
        ]
        if not new:
            return
        # High-impact headlines first
        new.sort(key=lambda h: self._is_high_impact(h["title"]), reverse=True)

        for h in new:
            self._seen_ids[h["id"]] = None
            impact_tag = "[!] " if self._is_high_impact(h["title"]) else ""
            text = f"{impact_tag}{h['title']} [via {h['source']}]"

            # Track whale sentiment for confluence
            if h['source'] in ('OnChain', 'WhaleAlert'):
                asset = "BTC" if "BTC" in h['title'] else "ETH" if "ETH" in h['title'] else "SOL" if "SOL" in h['title'] else "BTC"
                sentiment = "NEUTRAL"
                if "distribution" in h['title'] or "exchange deposit" in h['title'] or "sell" in h['title']:
                    sentiment = "BEARISH"
                elif "consolidation" in h['title'] or "accumulation" in h['title']:
                    sentiment = "BULLISH"
                
                if sentiment != "NEUTRAL":
                    if asset not in self.recent_whale_events:
                        self.recent_whale_events[asset] = []
                    self.recent_whale_events[asset].append({'dt': datetime.now(timezone.utc), 'sentiment': sentiment})
                    self.recent_whale_events[asset] = self.recent_whale_events[asset][-10:] # Keep last 10

            for strategy in self._strategies:
                if hasattr(strategy, "inject_news"):
                    try:
                        strategy.inject_news(text, published_at=h.get("published_datetime"))
                    except Exception as _inj_err:
                        print(f"  [NEWS] inject_news error ({type(strategy).__name__}): {_inj_err}")

            self._total_injected += 1
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"\r{' '*120}\r[NEWS {ts}] {impact_tag}{h['title'][:80]}")
            # Log to file for dashboard news feed
            try:
                import json as _json, os as _os
                pub_dt = h.get("published_datetime")
                entry = {
                    "ts":          datetime.now(timezone.utc).isoformat(),
                    "title":       h["title"],
                    "source":      h["source"],
                    "high_impact": self._is_high_impact(h["title"]),
                    "pub_age_min": round((datetime.now(timezone.utc) - pub_dt).total_seconds() / 60, 1)
                                   if pub_dt else None,
                    "url":         h.get("url", ""),
                }
                _os.makedirs("logs", exist_ok=True)
                with open(_os.path.join("logs", "news_history.jsonl"), "a", encoding="utf-8") as _f:
                    _f.write(_json.dumps(entry) + "\n")
            except Exception:
                pass

        self._last_fetch = datetime.now(timezone.utc)

        if len(self._seen_ids) > 1000:
            # Evict oldest entries — dict preserves insertion order in Python 3.7+
            excess = len(self._seen_ids) - 1000
            for key in list(self._seen_ids.keys())[:excess]:
                del self._seen_ids[key]
        self._save_seen_ids()
        self._trim_news_history()

    # ── Monitor loop ──────────────────────────────────────────────────────────

    def _monitor_loop(self, interval: int):
        active = self._active_sources()
        names = [s["name"] for s in active]
        print(f"[NEWS] Monitor started | sources: {', '.join(names)} | rotation: 1 source/{interval}s")
        print(f"[NEWS] Rate limits: RSS every 3min | Finnhub every 5min | "
              f"WhaleAlert every 5min | NewsAPI every 10min")

        while self._running:
            try:
                now = time.time()
                active = self._active_sources()
                if not active:
                    time.sleep(interval)
                    continue

                # Round-robin: find the next source that's ready
                n = len(active)
                found = False
                for attempt in range(n):
                    idx = (self._source_index + attempt) % n
                    source = active[idx]
                    last = self._last_called.get(source["name"], 0)
                    if now - last >= source["min_interval"]:
                        self._source_index = (idx + 1) % n
                        try:
                            headlines = self._fetch_source(source)
                            self._inject_headlines(headlines, source["bypass_filter"])
                            self._last_called[source["name"]] = now
                        except Exception as e:
                            self._errors += 1
                            print(f"[NEWS] {source['name']} error #{self._errors}: {e}")
                        found = True
                        break

                if not found:
                    # All sources are within their cooldown — wait
                    pass

            except Exception as e:
                self._errors += 1
                print(f"[NEWS] Loop error #{self._errors}: {e}")

            time.sleep(interval)

    def start_monitoring(self, interval: int = 60) -> threading.Thread:
        """Launch daemon thread. Enforces MIN_INTERVAL_SEC floor."""
        if interval < MIN_INTERVAL_SEC:
            print(f"[NEWS] interval={interval}s below floor — clamped to {MIN_INTERVAL_SEC}s")
            interval = MIN_INTERVAL_SEC
        self._running = True
        self._thread = threading.Thread(
            target=self._monitor_loop,
            args=(interval,),
            daemon=True,
            name="news-monitor",
        )
        self._thread.start()
        return self._thread

    def stop(self):
        self._running = False

    def status(self) -> dict:
        active = self._active_sources()
        now = time.time()
        last_called_info = {
            name: f"{int(now - ts)}s ago"
            for name, ts in self._last_called.items()
        }
        # Most recently polled source (smallest elapsed time)
        last_source = (
            min(self._last_called, key=self._last_called.get)
            if self._last_called else "none"
        )
        return {
            "running":               self._running,
            "thread_alive":          self._thread.is_alive() if self._thread else False,
            "sources":               [s["name"] for s in active],
            "source_last_called":    last_called_info,
            "last_source":           last_source,
            "strategies_registered": len(self._strategies),
            "total_injected":        self._total_injected,
            "errors":                self._errors,
            "last_fetch":            self._last_fetch.isoformat() if self._last_fetch else None,
        }
