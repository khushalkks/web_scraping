   """
Scrape company listings and profile details from AmbitionBox.
"""

from __future__ import annotations

import csv
import html
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.ambitionbox.com"
LISTING_PATH = "/list-of-companies"
OUTPUT_CSV = "companies.csv"
PAGES_TO_SCRAPE = 5
COMPANIES_TARGET = 50
REQUEST_DELAY_SECONDS = 1.5

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

RATING_KEYS = {
    "job_security": "jobSecurityRating",
    "work_life_balance": "workLifeRating",
    "salary_and_benefits": "compensationBenefitsRating",
    "company_culture": "companyCultureRating",
    "skill_development": "skillDevelopmentRating",
    "work_satisfaction": "workSatisfactionRating",
    "career_growth": "careerGrowthRating",
    "overall_company": "overallCompanyRating",
}

CSV_COLUMNS = [
    "company_name",
    "profile_url",
    "overall_rating",
    "total_reviews",
    "industry",
    "description",
    *[
        f"rating_{name}"
        for name in (
            "job_security",
            "work_life_balance",
            "salary_and_benefits",
            "company_culture",
            "skill_development",
            "work_satisfaction",
            "career_growth",
        )
    ],
    "key_ratings_summary",
]


@dataclass
class CompanyListing:
    name: str
    profile_url: str


@dataclass
class CompanyDetails:
    name: str = ""
    overall_rating: str = ""
    total_reviews: str = ""
    industry: str = ""
    description: str = ""
    ratings: dict[str, str] = field(default_factory=dict)


def fetch_html(session: requests.Session, url: str) -> str:
    response = session.get(url, headers=HEADERS, timeout=60)
    response.raise_for_status()
    return response.text


def listing_page_url(page: int) -> str:
    if page <= 1:
        return urljoin(BASE_URL, LISTING_PATH)
    return urljoin(BASE_URL, f"{LISTING_PATH}?page={page}")


def parse_listing_page(html: str) -> list[CompanyListing]:
    soup = BeautifulSoup(html, "html.parser")
    companies: list[CompanyListing] = []
    seen_urls: set[str] = set()

    for card in soup.select(".companyCardWrapper"):
        name_tag = card.find("meta", itemprop="name")
        url_tag = card.find("meta", itemprop="url")
        if not name_tag or not url_tag:
            continue
        name = clean_text(name_tag.get("content", ""))
        profile_url = clean_text(url_tag.get("content", ""))
        if not name or not profile_url or profile_url in seen_urls:
            continue
        seen_urls.add(profile_url)
        companies.append(CompanyListing(name=name, profile_url=profile_url))

    if companies:
        return companies

    # Fallback: overview links embedded in SSR HTML
    for match in re.finditer(r'href="(/overview/[^"]+-overview)"', html):
        path = match.group(1)
        profile_url = urljoin(BASE_URL, path)
        if profile_url in seen_urls:
            continue
        slug = path.split("/")[-1].replace("-overview", "").replace("-", " ").title()
        seen_urls.add(profile_url)
        companies.append(CompanyListing(name=slug, profile_url=profile_url))

    return companies


def clean_text(value: str) -> str:
    if not value:
        return ""
    value = html.unescape(value)
    value = value.replace("\u00a0", " ")
    value = re.sub(r"\s+", " ", value).strip()
    return value


def decode_json_string(value: str) -> str:
    try:
        return json.loads(f'"{value}"')
    except (json.JSONDecodeError, TypeError):
        return value.replace("\\u0026", "&").replace("\\n", " ").strip()


def first_regex_match(pattern: str, html: str, flags: int = 0) -> str:
    match = re.search(pattern, html, flags)
    return match.group(1).strip() if match else ""


def parse_ratings_block(html: str) -> dict[str, str]:
    match = re.search(r'"ratings"\s*:\s*(\{[^}]+\})', html)
    if not match:
        return {}
    try:
        raw = json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}

    parsed: dict[str, str] = {}
    for label, json_key in RATING_KEYS.items():
        value = raw.get(json_key)
        if value is not None:
            parsed[label] = format_rating(value)
    return parsed


def format_rating(value: Any) -> str:
    try:
        number = float(value)
        return f"{number:.1f}".rstrip("0").rstrip(".") if number % 1 else str(int(number))
    except (TypeError, ValueError):
        return clean_text(str(value))


def parse_json_ld(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    aggregate: dict[str, Any] = {}
    organization: dict[str, Any] = {}
    faq_snippets: list[str] = []

    for script in soup.find_all("script", type="application/ld+json"):
        if not script.string:
            continue
        try:
            data = json.loads(script.string)
        except json.JSONDecodeError:
            continue

        items = data if isinstance(data, list) else [data]
        for item in items:
            item_type = item.get("@type", "")
            if item_type == "EmployerAggregateRating":
                aggregate = item
            elif item_type == "Organization":
                organization = item
            elif item_type == "FAQPage":
                for entity in item.get("mainEntity", []):
                    answer = entity.get("acceptedAnswer", {}).get("text", "")
                    if answer:
                        faq_snippets.append(answer)

    return {
        "aggregate": aggregate,
        "organization": organization,
        "faq_snippets": faq_snippets,
    }


def parse_industry(html: str, about_text: str, faq_snippets: list[str]) -> str:
    industry = first_regex_match(r'"industry"\s*:\s*"((?:\\.|[^"\\])*)"', html)
    if industry:
        return decode_json_string(industry)

    industries_match = re.search(r'"industries"\s*:\s*(\[[^\]]+\])', html)
    if industries_match:
        try:
            industries = json.loads(industries_match.group(1))
            if isinstance(industries, list) and industries:
                return ", ".join(clean_text(str(x)) for x in industries)
        except json.JSONDecodeError:
            pass

    primary = re.search(
        r"Primary Industry.*?(?:revenue\.)?\s*([A-Za-z0-9 &/,\-]+?)(?:Other|Office|Website|$)",
        about_text,
        re.IGNORECASE | re.DOTALL,
    )
    if primary:
        return clean_text(primary.group(1))

    for snippet in faq_snippets:
        sector = re.search(r"primarily in the (.+?) sector", snippet, re.IGNORECASE)
        if sector:
            return clean_text(sector.group(1))

    return ""


def parse_description(html: str, about_text: str, faq_snippets: list[str]) -> str:
    tag_lines = re.findall(r'"tagLine"\s*:\s*"((?:\\.|[^"\\])*)"', html)
    for raw in tag_lines:
        text = decode_json_string(raw)
        if len(text) > 20 and "palindrome" not in text.lower():
            return clean_text(text)

    for key in ("aboutCompany", "companyAbout", "aboutText", "overviewText"):
        value = first_regex_match(rf'"{key}"\s*:\s*"((?:\\.|[^"\\])*)"', html)
        if value and len(value) > 40:
            return clean_text(decode_json_string(value))

    if about_text:
        trimmed = re.sub(
            r"^(About\s+\w+\s*)?(Founded in|India Employee|Global Employee|Headquarters|Office|Website|Primary Industry).*",
            "",
            about_text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        trimmed = clean_text(trimmed)
        if len(trimmed) > 40:
            return trimmed[:1000]

    if faq_snippets:
        return clean_text(faq_snippets[0])[:1000]

    soup = BeautifulSoup(html, "html.parser")
    og = soup.find("meta", property="og:description")
    if og and og.get("content"):
        return clean_text(og["content"])

    return ""


def parse_about_section(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for heading in soup.find_all(["h2", "h3"]):
        title = heading.get_text(strip=True)
        if title.lower().startswith("about "):
            chunks: list[str] = []
            for sibling in heading.find_next_siblings():
                if sibling.name in {"h2", "h3"}:
                    break
                text = sibling.get_text(" ", strip=True)
                if text:
                    chunks.append(text)
            return clean_text(" ".join(chunks))
    return ""


def parse_company_page(html: str, fallback_name: str = "") -> CompanyDetails:
    json_ld = parse_json_ld(html)
    aggregate = json_ld["aggregate"]
    organization = json_ld["organization"]
    faq_snippets = json_ld["faq_snippets"]

    about_text = parse_about_section(html)
    ratings = parse_ratings_block(html)

    name = clean_text(organization.get("name", "")) or fallback_name
    if not name:
        soup = BeautifulSoup(html, "html.parser")
        h1 = soup.find("h1")
        if h1:
            name = clean_text(h1.get_text())

    overall_rating = ""
    if aggregate.get("ratingValue") is not None:
        overall_rating = format_rating(aggregate["ratingValue"])
    elif ratings.get("overall_company"):
        overall_rating = ratings["overall_company"]
    else:
        company_rating = first_regex_match(r'"companyRating"\s*:\s*([\d.]+)', html)
        if company_rating:
            overall_rating = format_rating(company_rating)

    total_reviews = ""
    if aggregate.get("ratingCount") is not None:
        total_reviews = str(aggregate["ratingCount"])
    else:
        reviews_live = first_regex_match(r'"companyReviewsLive"\s*:\s*(\d+)', html)
        if reviews_live:
            total_reviews = reviews_live

    industry = parse_industry(html, about_text, faq_snippets)
    description = parse_description(html, about_text, faq_snippets)

    return CompanyDetails(
        name=name,
        overall_rating=overall_rating,
        total_reviews=total_reviews,
        industry=industry,
        description=description,
        ratings=ratings,
    )


def build_key_ratings_summary(ratings: dict[str, str]) -> str:
    labels = {
        "job_security": "Job Security",
        "work_life_balance": "Work-Life Balance",
        "salary_and_benefits": "Salary & Benefits",
        "company_culture": "Company Culture",
        "skill_development": "Skill Development",
        "work_satisfaction": "Work Satisfaction",
        "career_growth": "Career Growth",
    }
    parts = []
    for key, label in labels.items():
        value = ratings.get(key)
        if value:
            parts.append(f"{label}: {value}")
    return " | ".join(parts)


def row_from_company(
    listing: CompanyListing, details: CompanyDetails
) -> dict[str, str]:
    ratings = details.ratings
    return {
        "company_name": details.name or listing.name,
        "profile_url": listing.profile_url,
        "overall_rating": details.overall_rating,
        "total_reviews": details.total_reviews,
        "industry": details.industry,
        "description": details.description,
        "rating_job_security": ratings.get("job_security", ""),
        "rating_work_life_balance": ratings.get("work_life_balance", ""),
        "rating_salary_and_benefits": ratings.get("salary_and_benefits", ""),
        "rating_company_culture": ratings.get("company_culture", ""),
        "rating_skill_development": ratings.get("skill_development", ""),
        "rating_work_satisfaction": ratings.get("work_satisfaction", ""),
        "rating_career_growth": ratings.get("career_growth", ""),
        "key_ratings_summary": build_key_ratings_summary(ratings),
    }


def write_csv(rows: list[dict[str, str]], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def scrape() -> list[dict[str, str]]:
    session = requests.Session()
    listings: list[CompanyListing] = []

    print(f"Fetching listings from pages 1-{PAGES_TO_SCRAPE}...")
    for page in range(1, PAGES_TO_SCRAPE + 1):
        url = listing_page_url(page)
        html = fetch_html(session, url)
        page_companies = parse_listing_page(html)
        print(f"  Page {page}: found {len(page_companies)} companies")
        listings.extend(page_companies)
        time.sleep(REQUEST_DELAY_SECONDS)

    # Deduplicate while preserving order
    unique_listings: list[CompanyListing] = []
    seen: set[str] = set()
    for item in listings:
        if item.profile_url in seen:
            continue
        seen.add(item.profile_url)
        unique_listings.append(item)

    unique_listings = unique_listings[:COMPANIES_TARGET]
    print(f"Scraping details for {len(unique_listings)} company profiles...")

    rows: list[dict[str, str]] = []
    for index, listing in enumerate(unique_listings, start=1):
        try:
            html = fetch_html(session, listing.profile_url)
            details = parse_company_page(html, fallback_name=listing.name)
            rows.append(row_from_company(listing, details))
            print(
                f"  [{index}/{len(unique_listings)}] "
                f"{rows[-1]['company_name']} | rating {rows[-1]['overall_rating']}"
            )
        except requests.RequestException as exc:
            print(f"  [{index}] Failed {listing.name}: {exc}")
            rows.append(
                {
                    "company_name": listing.name,
                    "profile_url": listing.profile_url,
                    "overall_rating": "",
                    "total_reviews": "",
                    "industry": "",
                    "description": "",
                    **{col: "" for col in CSV_COLUMNS if col.startswith("rating_")},
                    "key_ratings_summary": "",
                }
            )
        time.sleep(REQUEST_DELAY_SECONDS)

    return rows


def main() -> None:
    rows = scrape()
    write_csv(rows, OUTPUT_CSV)
    print(f"\nSaved {len(rows)} companies to {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
