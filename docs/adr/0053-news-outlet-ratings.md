# 0053 — A fifth batch of source ratings: world news outlets for current events

**Status:** proposed (December 2026); amends [0049](0049-source-ratings-batch-3.md) (a fifth `Batch`, with the same rules)

## Context

Current-events stories are not being published. Round 68 wrote 25 stories and published none: a story needs two
readable, independent sources besides Wikipedia, and nearly every outlet that reports world news was either
unrated (refused by default) or rated restrictively. A sample of ten stories from Wikipedia's Current events portal
for 6 December 2026 found two readable independent sources for one of them.

Batch 1 had rated many outlets `citation_only` or `browser_only` on a page it could not read (a 403, a timeout, or
the fetch tool refusing the domain) rather than on anything the outlet said. ManyAges reads news only to confirm that
an outlet's reporting matches the site's own one-line summary, and cites it with a link; it republishes nothing
beyond a short quote and trains no model. That purpose does not change what robots.txt or terms allow, so each
outlet was read again.

## Method

- **robots.txt**, for about 100 outlets, fetched once each with our own bot's User-Agent (`ManyAgesBot/0.1 …`),
  never retried. A site whose robots.txt names ClaudeBot, Claude-User, Claude-Web, Claude-SearchBot or anthropic-ai
  with `Disallow: /`, or bars every bot, is closed to our scraper too: it has refused AI reading, whatever our
  bot's own name. A robots.txt that answered 401, 403 or 405 is treated as disallowing everything.
- **Terms**, for the 52 outlets whose robots.txt let us in, read with an honest client (the fetch tool, or one
  attempt with our bot). A page that answered 403, 402, a challenge or a block was recorded as unread, not retried.
- **Re-read.** Every permissive verdict's terms page was fetched again with our bot, its quoted clause checked
  against the page text, and the page searched for any clause on robots, scraping, automation, data mining, AI,
  storage or personal-use limits.
- Each record adds `clause_kind` (what kind of clause decided it), `rss` and `wire_share` to the usual fields.

## Decision

**A fifth record file**, `ingest/ratings/2026-12-07-news.json` (91 records), as batch `2026-12-07` (`BATCH_5`,
JobState `ratings_2026_12_07`), applied by `seed_sources` like batches 1–4.

- **`allowed` (11):** PBS NewsHour, Global News, InSight Crime, The Korea Herald, Focus Taiwan, Ukrinform, Meduza,
  SVT Nyheter, Arab News, Middle East Eye and allAfrica. Their terms bar reproduction, republication or commercial
  use, which ManyAges doesn't do, and say nothing on automated reading or AI. SVT and Focus Taiwan publish no terms
  with such a clause, and their own robots.txt sets `Content-Signal: ai-train=no, search=yes, ai-input=yes`
  for every crawler: an explicit yes to AI retrieval. Each gets reliability tier 3 and an RSS feed (`ingest/seed.py`).
- **Eight English VOA feeds** are added for the existing `allowed` VOA rating (public domain). VOA's English
  regional desks stopped updating in March 2025; its Persian, Russian, Ukrainian, Mandarin, Korean, Dari, Pashto and
  Kurdish services still publish English feeds of their own reporting.
- **`citation_only` (46):** every outlet refused by robots.txt (New York Times, Reuters, NPR, Le Monde, El País,
  Der Spiegel, The Hindu, USA Today and others), and those whose terms bar automated access, text and data mining
  or AI use (TIME, CBS News, Fox Business, EFE, Times of India, Hindustan Times, SCMP, Straits Times, SBS, Irish
  Times, The Scotsman, TASS, RTÉ, APA and ACLED).
- **`browser_only` (34):** outlets whose terms or robots.txt we could not read, and ten held for the owner:
  - *training-only clause* (RFE/RL: "The use of RFE/RL content to train artificial intelligence (AI) systems is
    prohibited", and nothing on reading or bots);
  - *personal, non-commercial use only* (Premium Times, Notes from Poland);
  - *no storing without consent* (swissinfo.ch, The National, Euronews, Africanews, Yonhap, The Tico Times, The
    Times of Israel). The evidence pipeline keeps fetched text, so these wait for the owner or for a mode that
    keeps only the link, title, date and a short quote.

  Each held record's note starts "HELD for the owner". To open one, the owner decides and a later batch rates it.

Nothing is opened on robots.txt alone. The rules of ADR 0044 apply unchanged: a permissive verdict applies only
when no field says it rests on something unread, and a later rating never loosens a restrictive row to another
restrictive one.

## Consequences

- Eleven outlets and eight VOA services become readable by script, from Korea, Taiwan, Ukraine, Russia, the Gulf,
  the Middle East, Africa, Latin America and Sweden. Their feeds give the RSS job something to run on for the
  first time; its earlier feeds were all disabled.
- Wire copy is still one source: PBS, Global News and Korea Herald carry AP, Reuters, Canadian Press or Yonhap
  items, which don't count as independent of the wire.
- Most large English-language outlets stay closed. They refuse Claude by name in robots.txt.
- Owner decisions on the held classes come back as a later batch; these files are not edited once applied.
