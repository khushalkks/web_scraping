# AmbitionBox Scraper — Approach

## What the task asks for

1. Open the **company listing** (`/list-of-companies`) and collect **name + profile URL** from the **first 5 pages** (about 10 companies per page → **50 rows**).
2. Open **each profile** (`/overview/...`) and pull structured fields: overall rating, review count, industry, description, and category ratings (salary, work-life balance, job security, etc.).
3. Save everything in one **CSV** with consistent columns.

## How the script works

### Listing pages

AmbitionBox renders company cards server-side. Each card is a `.companyCardWrapper` block with schema.org metadata:

- `meta[itemprop=name]` → company name  
- `meta[itemprop=url]` → full profile URL  

Pagination uses `?page=2`, `?page=3`, … up to page 5. A short delay (`1.5s`) is added between HTTP calls to reduce load on the site.

### Company profile pages

Profile pages embed JSON in the HTML (no browser automation needed). The script reads:

| Field | Source |
|--------|--------|
| Overall rating | `EmployerAggregateRating` JSON-LD, else `"companyRating"`, else `overallCompanyRating` in ratings blob |
| Total reviews | `ratingCount` in JSON-LD, else `companyReviewsLive` |
| Industry | `"industry"` in page JSON, else Primary Industry in About section, else FAQ text |
| Description | `tagLine` / about text / FAQ snippet / `og:description` (first useful match) |
| Key ratings | `"ratings": { jobSecurityRating, workLifeRating, ... }` JSON object |

Category ratings are also stored in separate CSV columns plus a readable `key_ratings_summary` column.

### Robustness

- Missing fields stay empty instead of crashing.
- Failed profile requests still write a row with listing data.
- No hardcoded company names or ratings — everything is parsed from the live HTML.
- `requests` + `BeautifulSoup` only, as required.

## How to run

```bash
pip install -r requirements.txt
python scrape_ambitionbox.py
```

Output file: `companies.csv`

## Time estimate

Roughly **3–8 minutes** for 55 requests (5 listing + 50 profiles) with a 1.5s delay between calls. Network speed and site response time affect this.
