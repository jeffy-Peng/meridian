# WeChat Source Connector

## Positioning

`wechat_search` is a WeChat public-account discovery connector. It is not a full official WeChat article API.

Current role:
- Discover recent Chinese-language signals from WeChat public-account articles.
- Use Sogou Weixin search as the retrieval index.
- Store title, account name, snippet, publication time, and a durable search-result URL.
- Treat results as Tier C secondary evidence unless corroborated by official filings, company websites, or top media.

## Why Not Direct WeChat Crawling

Arbitrary public-account articles do not expose a stable official public API. Direct article links often require dynamic tokens, browser state, or anti-bot checks. Sogou result links may redirect to anti-spider pages when fetched by script.

For reliability, this connector stores a Sogou search-result URL instead of pretending every article has a stable direct URL.

## Current Retrieval Query

For each China-region company, the config adds:

```text
wechat://search?query=<Chinese company name> 2026 AI 组织 战略&days=45
```

The adapter:
- Fetches Sogou Weixin search.
- Parses article title, snippet, account name, and Sogou timestamp.
- Keeps only items published within the `days` window.
- Requires the company alias to appear in the title.
- Applies normal raw-item and event deduplication.

## Upgrade Path

Preferred upgrades, in order:

1. Authorized official-account API for owned or partner accounts.
2. Search API or paid content-index provider with stable article URLs.
3. Browser-cookie based connector for Sogou/WeChat search, only on a machine with explicit user login and rate limits.
4. Manual weak-signal pool for Maimai/Xiaohongshu/WeChat social chatter, not the main event stream.

## Quality Rules

- Do not treat WeChat-only results as first-hand facts.
- Do not let items enter the event stream if the company name only appears in the snippet.
- Use WeChat results to discover leads, then prefer official/company/regulatory/top-media confirmation.
- Keep rate limits conservative to avoid anti-spider blocks.
