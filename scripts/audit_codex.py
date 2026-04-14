#!/usr/bin/env python3
"""
Run GEO + SEO audits for the OpenCode Codex plugin.

This script reuses the original repository analyzers and produces a single
prioritized report for one URL.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import requests
import urllib3
from bs4 import BeautifulSoup

from citability_scorer import analyze_page_citability
from fetch_page import crawl_sitemap, fetch_llms_txt, fetch_page, fetch_robots_txt
from llmstxt_generator import validate_llmstxt


CRITICAL_CRAWLERS = [
    "GPTBot",
    "ClaudeBot",
    "PerplexityBot",
    "OAI-SearchBot",
    "Google-Extended",
]

SECURITY_HEADERS = [
    "Strict-Transport-Security",
    "Content-Security-Policy",
    "X-Frame-Options",
    "X-Content-Type-Options",
    "Referrer-Policy",
    "Permissions-Policy",
]

BINARY_EXTENSIONS = (
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".css",
    ".js",
    ".xml",
    ".zip",
    ".rar",
    ".7z",
    ".mp4",
    ".mp3",
    ".avi",
    ".mov",
)

SOCIAL_PATTERNS = {
    "youtube": ["youtube.com", "youtu.be"],
    "reddit": ["reddit.com"],
    "linkedin": ["linkedin.com"],
    "wikipedia": ["wikipedia.org", "wikidata.org"],
    "github": ["github.com"],
    "x": ["twitter.com", "x.com"],
    "facebook": ["facebook.com"],
}

CORE_SCHEMA_TYPES = {
    "organization",
    "localbusiness",
    "website",
    "article",
    "newsarticle",
    "product",
    "faqpage",
    "howto",
    "service",
    "person",
}

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def clamp(value: float, low: int = 0, high: int = 100) -> int:
    return int(max(low, min(high, round(value))))


def ratio(part: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return part / total


def score_label(score: int) -> str:
    if score >= 90:
        return "Excellent"
    if score >= 75:
        return "Good"
    if score >= 60:
        return "Fair"
    if score >= 40:
        return "Poor"
    return "Critical"


def normalize_url(raw_url: str) -> str:
    candidate = (raw_url or "").strip()
    if not candidate:
        raise ValueError("URL is required")

    if not re.match(r"^https?://", candidate, re.IGNORECASE):
        candidate = f"https://{candidate}"

    parsed = urlparse(candidate)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"Invalid URL: {raw_url}")

    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("Only http/https URLs are supported")

    path = parsed.path or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            "",
            "",
        )
    )


def to_http_url(url: str) -> str:
    parsed = urlparse(url)
    return urlunparse(("http", parsed.netloc, parsed.path, "", "", ""))


def has_ssl_error(payload: Any) -> bool:
    text = json.dumps(payload, ensure_ascii=False).lower()
    return "certificate verify failed" in text or "ssl" in text and "verify" in text


def canonicalize_candidate_url(candidate_url: str, base_url: str) -> str | None:
    if not candidate_url:
        return None

    absolute = urljoin(base_url, candidate_url)
    parsed = urlparse(absolute)
    base = urlparse(base_url)

    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if parsed.netloc.lower() != base.netloc.lower():
        return None

    path = parsed.path or "/"
    lowered = path.lower()
    if any(lowered.endswith(ext) for ext in BINARY_EXTENSIONS):
        return None

    clean_path = path.rstrip("/") or "/"
    return urlunparse((base.scheme, base.netloc, clean_path, "", "", ""))


def discover_pages(
    homepage_url: str,
    homepage_data: dict[str, Any],
    mode: str,
    max_pages: int,
) -> list[str]:
    if mode == "quick" or max_pages <= 1:
        return [homepage_url]

    discovered = [homepage_url]
    seen = {homepage_url}

    try:
        sitemap_urls = crawl_sitemap(homepage_url, max_pages=max_pages * 4, timeout=12)
    except Exception:
        sitemap_urls = []

    for page_url in sitemap_urls:
        canonical = canonicalize_candidate_url(page_url, homepage_url)
        if not canonical or canonical in seen:
            continue
        seen.add(canonical)
        discovered.append(canonical)
        if len(discovered) >= max_pages:
            break

    if len(discovered) < max_pages:
        for link in homepage_data.get("internal_links", []):
            candidate = canonicalize_candidate_url(link.get("url", ""), homepage_url)
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            discovered.append(candidate)
            if len(discovered) >= max_pages:
                break

    def sort_key(url: str) -> tuple[int, int, str]:
        parsed = urlparse(url)
        segments = [segment for segment in parsed.path.split("/") if segment]
        depth = len(segments)
        penalty = 0
        lowered = parsed.path.lower()
        if any(token in lowered for token in ["/tag/", "/author/", "/page/", "/wp-"]):
            penalty = 1
        return (depth + penalty, len(parsed.path), url)

    remaining = sorted(discovered[1:], key=sort_key)
    return [homepage_url] + remaining[: max_pages - 1]


def fetch_pages(urls: list[str], timeout: int = 15) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for url in urls:
        results.append(fetch_page(url, timeout=timeout))
    return results


def detect_business_type(homepage_data: dict[str, Any]) -> dict[str, Any]:
    title = homepage_data.get("title") or ""
    description = homepage_data.get("description") or ""
    h1_text = " ".join(homepage_data.get("h1_tags", []))
    content_preview = (homepage_data.get("text_content") or "")[:4000]
    corpus = " ".join([title, description, h1_text, content_preview]).lower()

    signals = {
        "SaaS": [
            "free trial",
            "pricing",
            "book demo",
            "sign up",
            "software",
            "platform",
            "api",
        ],
        "Local Business": [
            "call us",
            "book now",
            "our location",
            "service area",
            "hours",
            "near me",
            "address",
        ],
        "E-commerce": [
            "add to cart",
            "buy now",
            "shop",
            "product",
            "checkout",
            "sku",
            "shipping",
        ],
        "Publisher": [
            "blog",
            "news",
            "editorial",
            "article",
            "author",
            "published",
            "journal",
        ],
        "Agency": [
            "case study",
            "our services",
            "portfolio",
            "book a call",
            "clients",
            "consulting",
            "strategy",
        ],
    }

    scores = {name: 0 for name in signals}
    for category, keywords in signals.items():
        for keyword in keywords:
            if keyword in corpus:
                scores[category] += 1

    best_category = max(scores, key=scores.get)
    best_score = scores[best_category]

    if best_score == 0:
        best_category = "General"
        confidence = 25
    else:
        confidence = clamp(35 + best_score * 12, 0, 95)

    return {
        "category": best_category,
        "confidence": confidence,
        "signal_scores": scores,
    }


def collect_schema_types(node: Any, bucket: set[str]) -> None:
    if isinstance(node, dict):
        schema_type = node.get("@type")
        if isinstance(schema_type, str):
            bucket.add(schema_type)
        elif isinstance(schema_type, list):
            for item in schema_type:
                if isinstance(item, str):
                    bucket.add(item)

        for value in node.values():
            collect_schema_types(value, bucket)
    elif isinstance(node, list):
        for item in node:
            collect_schema_types(item, bucket)


def score_technical(page_results: list[dict[str, Any]]) -> dict[str, Any]:
    total = max(1, len(page_results))

    title_ok = sum(1 for page in page_results if (page.get("title") or "").strip())
    description_ok = sum(
        1 for page in page_results if (page.get("description") or "").strip()
    )
    h1_ok = sum(1 for page in page_results if len(page.get("h1_tags", [])) > 0)
    canonical_ok = sum(1 for page in page_results if (page.get("canonical") or "").strip())
    schema_ok = sum(1 for page in page_results if len(page.get("structured_data", [])) > 0)
    ssr_ok = sum(1 for page in page_results if page.get("has_ssr_content") is not False)
    https_ok = sum(
        1
        for page in page_results
        if str(page.get("url") or "").lower().startswith("https://")
    )

    security_total = 0.0
    for page in page_results:
        headers = page.get("security_headers", {})
        present = sum(1 for header in SECURITY_HEADERS if headers.get(header))
        security_total += present / len(SECURITY_HEADERS)
    security_ratio = security_total / total

    image_count = 0
    image_alt_count = 0
    for page in page_results:
        for image in page.get("images", []):
            src = (image.get("src") or "").strip()
            if not src:
                continue
            image_count += 1
            if (image.get("alt") or "").strip():
                image_alt_count += 1

    image_alt_ratio = 1.0 if image_count == 0 else ratio(image_alt_count, image_count)

    thin_content_pages = sum(1 for page in page_results if int(page.get("word_count") or 0) < 250)

    score = clamp(
        ratio(title_ok, total) * 12
        + ratio(description_ok, total) * 12
        + ratio(h1_ok, total) * 10
        + ratio(canonical_ok, total) * 10
        + ratio(schema_ok, total) * 12
        + ratio(ssr_ok, total) * 16
        + security_ratio * 13
        + image_alt_ratio * 9
        + ratio(https_ok, total) * 6
    )

    return {
        "score": score,
        "details": {
            "title_coverage": clamp(ratio(title_ok, total) * 100),
            "meta_description_coverage": clamp(ratio(description_ok, total) * 100),
            "h1_coverage": clamp(ratio(h1_ok, total) * 100),
            "canonical_coverage": clamp(ratio(canonical_ok, total) * 100),
            "schema_coverage": clamp(ratio(schema_ok, total) * 100),
            "ssr_coverage": clamp(ratio(ssr_ok, total) * 100),
            "https_coverage": clamp(ratio(https_ok, total) * 100),
            "security_header_coverage": clamp(security_ratio * 100),
            "image_alt_coverage": clamp(image_alt_ratio * 100),
            "thin_content_pages": thin_content_pages,
            "total_pages": total,
            "total_images": image_count,
            "images_with_alt": image_alt_count,
        },
    }


def crawler_status_to_score(status: str) -> int:
    normalized = (status or "").upper()
    if normalized in {"ALLOWED", "ALLOWED_BY_DEFAULT"}:
        return 100
    if normalized == "NOT_MENTIONED":
        return 75
    if normalized == "NO_ROBOTS_TXT":
        return 60
    if normalized == "PARTIALLY_BLOCKED":
        return 35
    if normalized in {"BLOCKED", "BLOCKED_BY_WILDCARD"}:
        return 0
    return 50


def score_crawlers(
    robots_data: dict[str, Any],
    llms_data: dict[str, Any],
    llms_validation: dict[str, Any],
) -> dict[str, Any]:
    statuses = robots_data.get("ai_crawler_status", {})
    values = []
    blocked = []
    partial = []
    not_mentioned = []

    for crawler in CRITICAL_CRAWLERS:
        status = statuses.get(crawler, "NOT_MENTIONED")
        values.append(crawler_status_to_score(status))

        normalized = status.upper()
        if normalized in {"BLOCKED", "BLOCKED_BY_WILDCARD"}:
            blocked.append(crawler)
        elif normalized == "PARTIALLY_BLOCKED":
            partial.append(crawler)
        elif normalized == "NOT_MENTIONED":
            not_mentioned.append(crawler)

    base = sum(values) / max(1, len(values))
    score = base

    if not robots_data.get("exists"):
        score -= 10

    llms_exists = bool(llms_data.get("llms_txt", {}).get("exists"))
    llms_full_exists = bool(llms_data.get("llms_full_txt", {}).get("exists"))
    llms_valid = bool(llms_validation.get("format_valid"))

    if llms_exists:
        score += 8
    else:
        score -= 8

    if llms_full_exists:
        score += 2

    if llms_exists and llms_valid:
        score += 5
    elif llms_exists and not llms_valid:
        score -= 5

    return {
        "score": clamp(score),
        "details": {
            "critical_status": {
                crawler: statuses.get(crawler, "NOT_MENTIONED")
                for crawler in CRITICAL_CRAWLERS
            },
            "blocked_critical": blocked,
            "partially_blocked_critical": partial,
            "not_mentioned_critical": not_mentioned,
            "robots_exists": bool(robots_data.get("exists")),
            "llms_txt_exists": llms_exists,
            "llms_full_exists": llms_full_exists,
            "llms_txt_format_valid": llms_valid,
        },
    }


def score_citability(citability_data: dict[str, Any]) -> dict[str, Any]:
    if "error" in citability_data:
        return {
            "score": 20,
            "details": {
                "error": citability_data.get("error"),
                "average_citability_score": 0,
                "total_blocks_analyzed": 0,
                "optimal_length_passages": 0,
                "grade_distribution": {"A": 0, "B": 0, "C": 0, "D": 0, "F": 0},
            },
        }

    average = float(citability_data.get("average_citability_score") or 0)
    blocks = int(citability_data.get("total_blocks_analyzed") or 0)
    optimal = int(citability_data.get("optimal_length_passages") or 0)
    grade_distribution = citability_data.get("grade_distribution") or {}

    score = average
    if blocks < 3:
        score -= 10
    if blocks > 0 and optimal == 0:
        score -= 5

    high_quality = int(grade_distribution.get("A", 0)) + int(grade_distribution.get("B", 0))
    if blocks > 0 and ratio(high_quality, blocks) >= 0.5:
        score += 5

    return {
        "score": clamp(score),
        "details": {
            "average_citability_score": round(average, 1),
            "total_blocks_analyzed": blocks,
            "optimal_length_passages": optimal,
            "grade_distribution": grade_distribution,
            "top_5_citable": citability_data.get("top_5_citable", []),
            "bottom_5_citable": citability_data.get("bottom_5_citable", []),
        },
    }


def run_citability_with_fallback(url: str) -> dict[str, Any]:
    primary = analyze_page_citability(url)
    if "error" not in primary:
        return primary

    if not has_ssl_error(primary):
        return primary

    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        return primary

    fallback_url = to_http_url(url)
    fallback = analyze_page_citability(fallback_url)
    if "error" in fallback:
        return primary

    fallback["ssl_fallback_used"] = True
    fallback["original_url"] = url
    return fallback


def score_schema(page_results: list[dict[str, Any]]) -> dict[str, Any]:
    total = max(1, len(page_results))
    pages_with_schema = 0
    invalid_schema_pages = 0
    schema_types: set[str] = set()

    for page in page_results:
        entries = page.get("structured_data", [])
        if entries:
            pages_with_schema += 1
        if any(
            str(error).lower().startswith("invalid json-ld")
            for error in page.get("errors", [])
        ):
            invalid_schema_pages += 1
        for entry in entries:
            collect_schema_types(entry, schema_types)

    normalized_types = {schema_type.lower() for schema_type in schema_types}
    core_hits = sorted(normalized_types.intersection(CORE_SCHEMA_TYPES))

    coverage_ratio = ratio(pages_with_schema, total)
    type_score = (min(len(schema_types), 10) / 10) * 25
    core_score = (min(len(core_hits), 5) / 5) * 15
    validity_penalty = ratio(invalid_schema_pages, total) * 20

    score = clamp((coverage_ratio * 60) + type_score + core_score - validity_penalty)

    return {
        "score": score,
        "details": {
            "pages_with_schema": pages_with_schema,
            "schema_coverage": clamp(coverage_ratio * 100),
            "invalid_schema_pages": invalid_schema_pages,
            "schema_types": sorted(schema_types),
            "core_schema_hits": core_hits,
        },
    }


def score_eeat(
    homepage_data: dict[str, Any],
    page_results: list[dict[str, Any]],
    schema_types: list[str],
) -> dict[str, Any]:
    internal_links = homepage_data.get("internal_links", [])
    internal_urls = " ".join(link.get("url", "").lower() for link in internal_links)

    has_about = any(token in internal_urls for token in ["/about", "/team", "/company"])
    has_contact = any(token in internal_urls for token in ["/contact", "/support", "/help"])

    schema_lower = {item.lower() for item in schema_types}
    has_author_schema = bool(schema_lower.intersection({"person", "author", "organization"}))

    total = max(1, len(page_results))
    avg_word_count = sum(int(page.get("word_count") or 0) for page in page_results) / total
    has_depth = avg_word_count >= 350

    text_blob = " ".join(
        [
            homepage_data.get("title") or "",
            homepage_data.get("description") or "",
            (homepage_data.get("text_content") or "")[:5000],
        ]
    ).lower()

    trust_keywords = [
        "case study",
        "research",
        "data",
        "award",
        "certified",
        "experience",
        "founded",
        "testimonial",
    ]
    trust_signals = sum(1 for keyword in trust_keywords if keyword in text_blob)
    has_trust_signals = trust_signals >= 2

    current_year = datetime.now(timezone.utc).year
    has_freshness_signal = bool(re.search(rf"\b({current_year}|{current_year - 1})\b", text_blob))

    score = 0
    score += 20 if has_about else 0
    score += 20 if has_contact else 0
    score += 20 if has_author_schema else 0
    score += 20 if has_depth else 0
    score += 10 if has_trust_signals else 0
    score += 10 if has_freshness_signal else 0

    return {
        "score": clamp(score),
        "details": {
            "has_about_page_signal": has_about,
            "has_contact_signal": has_contact,
            "has_author_schema_signal": has_author_schema,
            "average_word_count": round(avg_word_count, 1),
            "has_depth_signal": has_depth,
            "trust_signal_count": trust_signals,
            "has_freshness_signal": has_freshness_signal,
        },
    }


def extract_social_presence(url: str) -> dict[str, Any]:
    result = {"found_platforms": [], "error": None}
    try:
        try:
            response = requests.get(url, timeout=15)
        except requests.exceptions.SSLError:
            response = requests.get(url, timeout=15, verify=False)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "lxml")

        found = set()
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"].lower()
            for platform, patterns in SOCIAL_PATTERNS.items():
                if any(pattern in href for pattern in patterns):
                    found.add(platform)

        result["found_platforms"] = sorted(found)
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)

    return result


def score_brand(social_presence: dict[str, Any]) -> dict[str, Any]:
    found_platforms = set(social_presence.get("found_platforms", []))
    priority_platforms = ["youtube", "reddit", "wikipedia", "linkedin", "github"]
    priority_hits = sum(1 for platform in priority_platforms if platform in found_platforms)

    score = clamp(
        ratio(priority_hits, len(priority_platforms)) * 80
        + ratio(len(found_platforms), len(SOCIAL_PATTERNS)) * 20
    )

    return {
        "score": score,
        "details": {
            "found_platforms": sorted(found_platforms),
            "priority_hits": priority_hits,
            "error": social_presence.get("error"),
        },
    }


def score_platform_readiness(
    crawler_details: dict[str, Any],
    citability_score: int,
    technical_score: int,
    schema_score: int,
    brand_score: int,
) -> dict[str, Any]:
    statuses = crawler_details.get("critical_status", {})

    chatgpt = clamp(
        (
            crawler_status_to_score(statuses.get("GPTBot", "NOT_MENTIONED"))
            + crawler_status_to_score(statuses.get("OAI-SearchBot", "NOT_MENTIONED"))
            + citability_score
            + schema_score
        )
        / 4
    )
    perplexity = clamp(
        (
            crawler_status_to_score(statuses.get("PerplexityBot", "NOT_MENTIONED"))
            + citability_score
            + brand_score
        )
        / 3
    )
    google_aio = clamp(
        (
            crawler_status_to_score(statuses.get("Google-Extended", "NOT_MENTIONED"))
            + technical_score
            + schema_score
        )
        / 3
    )

    return {
        "score": clamp((chatgpt + perplexity + google_aio) / 3),
        "details": {
            "chatgpt": chatgpt,
            "perplexity": perplexity,
            "google_aio": google_aio,
        },
    }


def build_findings(report: dict[str, Any]) -> dict[str, list[str]]:
    scores = report["scores"]
    crawler_details = report["signals"]["crawler"]["details"]
    technical_details = report["signals"]["technical"]["details"]
    schema_details = report["signals"]["schema"]["details"]

    findings = {
        "critical": [],
        "high": [],
        "medium": [],
        "low": [],
    }

    blocked_critical = crawler_details.get("blocked_critical", [])
    if len(blocked_critical) >= 2:
        findings["critical"].append(
            "Critical AI crawlers are blocked: " + ", ".join(blocked_critical)
        )

    if scores["technical"] < 45:
        findings["critical"].append(
            "Technical foundation is weak (missing metadata, low SSR coverage, or security headers)."
        )

    if not crawler_details.get("llms_txt_exists"):
        findings["high"].append("Missing /llms.txt file for AI crawler guidance.")
    elif not crawler_details.get("llms_txt_format_valid"):
        findings["high"].append("Existing /llms.txt is malformed and should be fixed.")

    if schema_details.get("schema_coverage", 0) < 35:
        findings["high"].append("Structured data coverage is low across sampled pages.")

    if scores["ai_citability"] < 55:
        findings["high"].append("Content blocks are not citation-ready for AI systems.")

    thin_pages = technical_details.get("thin_content_pages", 0)
    total_pages = max(1, technical_details.get("total_pages", 1))
    if ratio(thin_pages, total_pages) >= 0.5:
        findings["medium"].append(
            "More than half of sampled pages have thin content (<250 words)."
        )

    if technical_details.get("image_alt_coverage", 0) < 70:
        findings["medium"].append("Image alt text coverage is below recommended threshold (70%).")

    if scores["brand_authority"] < 40:
        findings["medium"].append(
            "Low off-site brand authority signals (few social/entity references on homepage)."
        )

    if technical_details.get("security_header_coverage", 0) < 50:
        findings["low"].append("Security headers are incomplete.")

    if technical_details.get("meta_description_coverage", 0) < 80:
        findings["low"].append("Meta descriptions are missing on part of the sampled pages.")

    for level in findings:
        if not findings[level]:
            findings[level] = ["No major issues detected at this level."]

    return findings


def build_action_plan(report: dict[str, Any]) -> list[str]:
    actions = []
    crawler_details = report["signals"]["crawler"]["details"]
    schema_details = report["signals"]["schema"]["details"]
    technical_details = report["signals"]["technical"]["details"]
    scores = report["scores"]

    blocked = crawler_details.get("blocked_critical", [])
    if blocked:
        actions.append(
            "Unblock critical crawlers in robots.txt and edge firewall rules: "
            + ", ".join(blocked)
            + "."
        )

    if not crawler_details.get("llms_txt_exists"):
        actions.append("Publish /llms.txt with key sections, canonical URLs, and contact details.")
    elif not crawler_details.get("llms_txt_format_valid"):
        actions.append("Fix /llms.txt formatting (title, description, sections, and markdown links).")

    if schema_details.get("schema_coverage", 0) < 35:
        actions.append(
            "Add JSON-LD on core pages (Organization/WebSite plus page-level schemas such as Article/Product/Service)."
        )

    if scores["ai_citability"] < 60:
        actions.append(
            "Rewrite key sections into direct answer blocks (100-200 words, specific facts, source-backed claims)."
        )

    if technical_details.get("security_header_coverage", 0) < 50:
        actions.append(
            "Harden security headers (HSTS, CSP, X-Frame-Options, X-Content-Type-Options, Referrer-Policy)."
        )

    if technical_details.get("image_alt_coverage", 0) < 70:
        actions.append("Add descriptive alt text to all editorial and product images.")

    if scores["brand_authority"] < 50:
        actions.append(
            "Strengthen brand entity signals with consistent profiles on YouTube, Reddit, LinkedIn, Wikipedia/Wikidata, and GitHub where relevant."
        )

    if not actions:
        actions.append("Keep current setup and monitor monthly for regression.")

    return actions[:7]


def build_markdown_report(report: dict[str, Any]) -> str:
    scores = report["scores"]
    findings = report["findings"]
    actions = report["action_plan"]
    crawler_status = report["signals"]["crawler"]["details"]["critical_status"]

    lines = []
    lines.append(f"# audit_seo report for {report['target']['normalized_url']}")
    lines.append("")
    lines.append(f"- Generated: {report['meta']['generated_at_utc']}")
    lines.append(f"- Mode: {report['meta']['mode']}")
    lines.append(
        f"- Business type: {report['business_type']['category']} ({report['business_type']['confidence']}% confidence)"
    )
    lines.append(f"- Pages analyzed: {report['pages']['analyzed_count']}")
    lines.append("")
    lines.append(
        f"## Overall GEO score: {scores['overall']}/100 ({score_label(scores['overall'])})"
    )
    lines.append("")
    lines.append("| Category | Score |")
    lines.append("|---|---:|")
    lines.append(f"| AI Citability | {scores['ai_citability']} |")
    lines.append(f"| Brand Authority | {scores['brand_authority']} |")
    lines.append(f"| Content E-E-A-T | {scores['content_eeat']} |")
    lines.append(f"| Technical Foundations | {scores['technical']} |")
    lines.append(f"| Structured Data | {scores['schema']} |")
    lines.append(f"| Platform Readiness | {scores['platform']} |")
    lines.append("")
    lines.append("## Critical Issues")
    for item in findings["critical"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## High Priority Issues")
    for item in findings["high"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## Medium Priority Issues")
    for item in findings["medium"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## AI Crawler Access (critical crawlers)")
    lines.append("| Crawler | Status |")
    lines.append("|---|---|")
    for crawler in CRITICAL_CRAWLERS:
        lines.append(f"| {crawler} | {crawler_status.get(crawler, 'NOT_MENTIONED')} |")
    lines.append("")
    lines.append("## Quick Wins (next 7 days)")
    for index, action in enumerate(actions, start=1):
        lines.append(f"{index}. {action}")
    lines.append("")
    lines.append("## Pages Sampled")
    for url in report["pages"]["analyzed_urls"][:20]:
        lines.append(f"- {url}")

    return "\n".join(lines).strip() + "\n"


def run_audit(target_url: str, mode: str, max_pages: int) -> dict[str, Any]:
    normalized_url = normalize_url(target_url)
    effective_url = normalized_url
    homepage_data = fetch_page(effective_url, timeout=15)

    if has_ssl_error(homepage_data) and urlparse(effective_url).scheme == "https":
        fallback_url = to_http_url(effective_url)
        fallback_homepage = fetch_page(fallback_url, timeout=15)
        if fallback_homepage.get("status_code"):
            effective_url = fallback_url
            homepage_data = fallback_homepage

    pages = discover_pages(effective_url, homepage_data, mode, max_pages)
    page_results = [homepage_data]
    if len(pages) > 1:
        page_results.extend(fetch_pages(pages[1:], timeout=15))

    robots_data = fetch_robots_txt(effective_url, timeout=15)
    llms_data = fetch_llms_txt(effective_url, timeout=15)
    llms_validation = validate_llmstxt(effective_url)
    citability_data = run_citability_with_fallback(effective_url)
    social_presence = extract_social_presence(effective_url)

    business_type = detect_business_type(homepage_data)
    technical = score_technical(page_results)
    crawler = score_crawlers(robots_data, llms_data, llms_validation)
    schema = score_schema(page_results)
    citability = score_citability(citability_data)
    brand = score_brand(social_presence)
    eeat = score_eeat(
        homepage_data,
        page_results,
        schema["details"].get("schema_types", []),
    )
    platform = score_platform_readiness(
        crawler["details"],
        citability["score"],
        technical["score"],
        schema["score"],
        brand["score"],
    )

    overall = clamp(
        citability["score"] * 0.25
        + brand["score"] * 0.20
        + eeat["score"] * 0.20
        + technical["score"] * 0.15
        + schema["score"] * 0.10
        + platform["score"] * 0.10
    )

    report = {
        "meta": {
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"),
            "mode": mode,
        },
        "target": {
            "input_url": target_url,
            "normalized_url": normalized_url,
            "effective_url": effective_url,
        },
        "business_type": business_type,
        "pages": {
            "analyzed_count": len(page_results),
            "analyzed_urls": [page.get("url") for page in page_results],
        },
        "scores": {
            "overall": overall,
            "ai_citability": citability["score"],
            "brand_authority": brand["score"],
            "content_eeat": eeat["score"],
            "technical": technical["score"],
            "schema": schema["score"],
            "platform": platform["score"],
            "crawler_access": crawler["score"],
        },
        "signals": {
            "technical": technical,
            "crawler": crawler,
            "schema": schema,
            "citability": citability,
            "brand": brand,
            "eeat": eeat,
            "platform": platform,
            "llms_validation": llms_validation,
            "robots": robots_data,
        },
    }

    report["findings"] = build_findings(report)
    report["action_plan"] = build_action_plan(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run GEO + SEO audit for Codex plugin")
    parser.add_argument("--url", required=True, help="Target website URL")
    parser.add_argument(
        "--mode",
        default="full",
        choices=["quick", "full"],
        help="quick = homepage only, full = multi-page",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=20,
        help="Maximum pages to analyze in full mode (1-50)",
    )
    parser.add_argument(
        "--format",
        default="markdown",
        choices=["markdown", "json"],
        help="Output format",
    )
    parser.add_argument("--save-json", help="Optional path to write full JSON report")
    parser.add_argument(
        "--save-markdown",
        help="Optional path to write markdown report",
    )
    args = parser.parse_args()

    max_pages = max(1, min(50, args.max_pages))
    if args.mode == "quick":
        max_pages = 1

    try:
        report = run_audit(args.url, args.mode, max_pages)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    markdown = build_markdown_report(report)

    if args.save_json:
        with open(args.save_json, "w", encoding="utf-8") as file_obj:
            json.dump(report, file_obj, indent=2, ensure_ascii=False)

    if args.save_markdown:
        with open(args.save_markdown, "w", encoding="utf-8") as file_obj:
            file_obj.write(markdown)

    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(markdown)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
