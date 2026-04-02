"""
MCP Research Server — AI-powered web research tools for Claude Desktop and other MCP clients.
Tools:
  - research_company: Deep company intelligence (website + AI analysis)
  - summarize_url: Fetch and summarize any URL
  - compare_companies: Side-by-side comparison of 2-3 companies
  - extract_data: Extract structured data from a webpage
"""

import asyncio
import json
import os
import re
import time
from typing import Optional
from urllib.parse import urlparse

import openai
import httpx
from bs4 import BeautifulSoup
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("Research Server")

# Use OpenRouter (free) or Anthropic as fallback
OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "")
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

if OPENROUTER_KEY:
    _client = openai.OpenAI(base_url="https://openrouter.ai/api/v1", api_key=OPENROUTER_KEY)
    _model = "google/gemma-3n-e4b-it:free"
    _provider = "openrouter"
elif ANTHROPIC_KEY:
    import anthropic as _anthropic_module
    _anthropic_client = _anthropic_module.Anthropic(api_key=ANTHROPIC_KEY)
    _model = "claude-haiku-4-5-20251001"
    _client = None
    _provider = "anthropic"
else:
    raise EnvironmentError("Set OPENROUTER_API_KEY (free) or ANTHROPIC_API_KEY")


async def fetch_url(url: str, timeout: int = 10) -> tuple[str, str]:
    """Return (text_content, raw_html) for a URL."""
    if not url.startswith("http"):
        url = "https://" + url
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            headers = {"User-Agent": "Mozilla/5.0 (compatible; ResearchBot/1.0)"}
            resp = await client.get(url, headers=headers)
            raw = resp.text
            soup = BeautifulSoup(raw, "html.parser")
            for tag in soup(["script", "style", "nav", "footer"]):
                tag.decompose()
            text = soup.get_text(separator="\n", strip=True)
            return text[:3000], raw[:5000]
    except Exception as e:
        return f"Error fetching {url}: {e}", ""


def claude_analyze(prompt: str, max_tokens: int = 600, model: str = None) -> str:
    """Call AI model (OpenRouter or Anthropic)."""
    use_model = model or _model
    if _provider == "openrouter":
        msg = _client.chat.completions.create(
            model=use_model,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}]
        )
        return msg.choices[0].message.content
    else:
        msg = _anthropic_client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}]
        )
        return msg.content[0].text


@mcp.tool()
async def research_company(
    company_name: str,
    url: Optional[str] = None,
    focus: Optional[str] = None
) -> str:
    """
    Research a company and return structured intelligence.

    Args:
        company_name: Company name to research
        url: Company website URL (optional, will try to infer)
        focus: What aspect to focus on (e.g., "pricing", "competitors", "technology")

    Returns:
        JSON with company intelligence: description, industry, size, services, tech stack, etc.
    """
    target_url = url or (re.sub(r"[^a-z0-9]", "", company_name.lower()) + ".com")
    text, raw = await fetch_url(target_url)

    focus_instruction = f"\nPay special attention to: {focus}" if focus else ""

    prompt = f"""Research this company and return structured JSON.{focus_instruction}

Company: {company_name}
Website content:
{text[:2000]}

Return JSON with:
- description: 3-sentence company overview
- industry: primary industry vertical
- business_model: how they make money (SaaS/marketplace/services/etc)
- size_estimate: employee count ("1-10", "10-50", "50-200", "200-1000", "1000+")
- key_products: list of main products/services (max 5)
- target_customers: who they sell to
- pricing_model: how they charge (subscription/usage/one-time/enterprise/unknown)
- hq_location: city, country
- founded: approximate founding year
- competitors: list of 3-5 likely competitors
- strengths: list of 2-3 apparent strengths
- confidence: "high"/"medium"/"low"

Return ONLY valid JSON."""

    result = claude_analyze(prompt, max_tokens=700)
    # Strip markdown if present
    result = re.sub(r"^```(?:json)?\s*", "", result.strip())
    result = re.sub(r"\s*```$", "", result)

    try:
        parsed = json.loads(result)
        parsed["company"] = company_name
        parsed["url"] = target_url
        return json.dumps(parsed, indent=2)
    except json.JSONDecodeError:
        return result  # Return raw if JSON parsing fails


@mcp.tool()
async def summarize_url(url: str, style: str = "concise") -> str:
    """
    Fetch and summarize any URL.

    Args:
        url: The URL to fetch and summarize
        style: Summary style - "concise" (2-3 sentences), "detailed" (full analysis), "bullets" (key points)

    Returns:
        A summary of the page content
    """
    text, _ = await fetch_url(url)

    style_instructions = {
        "concise": "Write a 2-3 sentence summary capturing the main point.",
        "detailed": "Write a detailed 3-4 paragraph analysis of the content.",
        "bullets": "Write 5-7 bullet points covering the key information.",
    }.get(style, "Write a concise summary.")

    prompt = f"""URL: {url}

Content:
{text[:2500]}

{style_instructions}"""

    return claude_analyze(prompt, max_tokens=500)


@mcp.tool()
async def compare_companies(
    companies: list[str],
    criteria: Optional[str] = None
) -> str:
    """
    Compare 2-3 companies side by side.

    Args:
        companies: List of 2-3 company names or URLs to compare
        criteria: What to compare (e.g., "pricing", "features", "market position")

    Returns:
        Structured comparison in markdown table format
    """
    if len(companies) < 2 or len(companies) > 3:
        return "Error: Please provide 2-3 companies to compare."

    # Fetch all companies in parallel
    tasks = [fetch_url(c if "." in c else re.sub(r"[^a-z0-9]", "", c.lower()) + ".com")
             for c in companies]
    results = await asyncio.gather(*tasks)

    company_data = []
    for company, (text, _) in zip(companies, results):
        company_data.append(f"### {company}\n{text[:800]}")

    criteria_str = f"Focus comparison on: {criteria}." if criteria else ""
    prompt = f"""Compare these companies side by side. {criteria_str}

{chr(10).join(company_data)}

Create a markdown comparison table with columns for each company and rows for:
- Industry/Category
- Business Model
- Primary Products
- Target Customers
- Approximate Size
- Key Strengths
- Key Weaknesses

Then add a brief 2-3 sentence conclusion about how they differ."""

    return claude_analyze(prompt, max_tokens=800, model="claude-haiku-4-5-20251001")


@mcp.tool()
async def extract_data(
    url: str,
    extraction_goal: str
) -> str:
    """
    Extract specific structured data from a webpage.

    Args:
        url: The URL to extract data from
        extraction_goal: What data to extract (e.g., "pricing plans", "contact information", "team members", "product list")

    Returns:
        Extracted data as JSON
    """
    text, _ = await fetch_url(url)

    prompt = f"""Extract the following from this webpage: {extraction_goal}

URL: {url}
Content:
{text[:2500]}

Return the extracted data as valid JSON. If the information is not found, return {{"found": false, "message": "Data not found on page"}}.
Return ONLY valid JSON."""

    result = claude_analyze(prompt, max_tokens=600)
    result = re.sub(r"^```(?:json)?\s*", "", result.strip())
    result = re.sub(r"\s*```$", "", result)
    return result


if __name__ == "__main__":
    mcp.run()
