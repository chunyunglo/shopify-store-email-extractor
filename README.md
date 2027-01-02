# Shopify Store Email Extractor (Shopify Contact & Lead Scraper)

Shopify Store Email Extractor takes a list of Shopify store URLs and returns, for each store, the public business emails, phone numbers, social media links, rating and currency shown on the store's own pages. One call costs US$0.004 per store analyzed (50 stores = US$0.20 at most).

This is a Shopify store contact finder, not a store search engine: you supply the store URLs or domains (for example from your own prospect list), and the tool checks whether each one is really a Shopify store and extracts the contact details it publishes.

## What you get: Shopify store leads from URLs

For every store URL you get one row with a `status` field so you can tell a store with no contact details apart from a failed request.

- `status`: `ok`, `not_shopify`, `invalid_input`, `not_found`, `blocked`, `robots_disallowed` or `fetch_failed`
- `isShopify`, `storeName`, `description`, `language`, `currency`, `myshopifyDomain`
- `emails`, `primaryEmail`, `emailCount` (role-based business addresses such as info@, support@, hello@, sales@ by default)
- `phones`, `primaryPhone` (from tel: links, normalized to digits with an optional leading +)
- `instagram`, `facebook`, `tiktok`, `twitter`, `youtube`, `pinterest`, `linkedin`
- `ratingValue`, `reviewCount` (only when the store publishes schema.org aggregateRating data)
- `contactPageUrl`, `finalUrl`, `error`

## Input example

```json
{
  "storeUrls": ["https://www.allbirds.com", "gymshark.com"],
  "includeNamedEmails": false,
  "fetchContactPage": true
}
```

- `storeUrls`: up to 50 http(s) URLs or bare domains. Duplicates are removed.
- `includeNamedEmails`: default false; when false, only role-based business addresses are returned.
- `fetchContactPage`: default true; fetches one contact page if the home page shows no email or phone.
- `html` / `pageUrl`: optional advanced input to analyze a page you already have, offline (HTML up to 500,000 characters).

## Output example

```json
{
  "url": "https://acmesocks.com",
  "status": "ok",
  "isShopify": true,
  "storeName": "Acme Socks",
  "currency": "USD",
  "myshopifyDomain": "acme-socks.myshopify.com",
  "emails": ["info@acmesocks.com"],
  "primaryEmail": "info@acmesocks.com",
  "emailCount": 1,
  "phones": ["+15550101234"],
  "primaryPhone": "+15550101234",
  "instagram": "https://www.instagram.com/acmesocks/",
  "facebook": null,
  "ratingValue": null,
  "reviewCount": null,
  "error": null
}
```

## Pricing

US$0.004 per store analyzed (pay per event, one event per output row). A 50-store call costs at most US$0.20.

## For AI agents (MCP)

This Actor works as an MCP tool through Apify's MCP server. One call analyzes up to 50 stores and returns one row per store, each with an explicit `status`. Copy-paste input:

```json
{"storeUrls": ["https://www.allbirds.com"]}
```

A call with one store costs US$0.004. Check `status` first: `ok` with `emailCount` 0 means the store was read but publishes no role-based email; `blocked`, `robots_disallowed` or `fetch_failed` mean the page could not be read.

## Limits and responsible use

- Only the home page and at most one contact page per store are fetched, with a plain identified user agent.
- robots.txt is honoured. If a site answers 401, 403 or 429 the row is marked `blocked` and the tool does not retry or work around it.
- Only data published on the store's own public pages is read. No login, no private data, no third-party databases.
- By default only role-based business addresses are returned. You are responsible for using contact data lawfully (GDPR, CAN-SPAM, local anti-spam law).
- It does not discover stores by keyword or category. Pages that load contact details only through JavaScript may show no email.
- Private, local and non-http(s) addresses are rejected. Fetched pages are limited to about 2 MB.

## Credits

Built with Requests (Apache-2.0) and Beautiful Soup 4 (MIT). No upstream open-source scraper is wrapped; the extraction logic is original to this Actor.


---
**Hosted version:** [Apify Store](https://apify.com/chun_yung_lo/shopify-store-email-extractor) · **Docs:** [https://chunyunglo.github.io/afw-tools/shopify-store-email-extractor/](https://chunyunglo.github.io/afw-tools/shopify-store-email-extractor/)
