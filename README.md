# audit_seo (Codex / OpenCode plugin)

Codex-first GEO + SEO audit plugin.

This project is a practical adaptation of `geo-seo-claude` for OpenCode/Codex usage.
It exposes a plugin tool named `audit_seo` so you can send a URL and get an
automated GEO + SEO audit report directly in chat.

## What this plugin does

- Runs technical + GEO checks for a website URL
- Reviews AI crawler access (`robots.txt`) and `llms.txt`
- Scores content citability for AI answers
- Evaluates schema coverage and platform readiness
- Returns a prioritized markdown report with quick wins

## Tool name

- `audit_seo`

## Tool arguments

- `url` (required): target URL
- `mode` (optional): `quick` or `full` (default: `full`)
- `max_pages` (optional): pages to analyze in full mode (1-50, default: 20)
- `format` (optional): `markdown` or `json` (default: `markdown`)

## Quick install

1) Clone repository

```bash
git clone https://github.com/shelpakovzhenya-art/audit_seo.git
cd audit_seo
```

2) Install dependencies

```bash
python -m pip install -r requirements.txt
npm install
```

3) Add plugin to OpenCode config (`~/.opencode/opencode.json` or your active config)

```json
{
  "$schema": "https://opencode.ai/config.json",
  "plugin": [
    "github:shelpakovzhenya-art/audit_seo"
  ]
}
```

4) Restart OpenCode.

## Usage examples

- "Run `audit_seo` for https://example.com"
- "Do a quick GEO audit for https://example.com"
- "Analyze https://example.com in full mode and return JSON"

## Local CLI check

You can run the core audit script directly:

```bash
python scripts/audit_codex.py --url https://example.com --mode quick --format markdown
```

## Notes

- Python 3.8+ is required
- If Python is in a custom path, set env variable `AUDIT_SEO_PYTHON`
- The repository still contains original GEO skill docs/scripts from upstream,
  but the Codex plugin entry point is `index.js` and the main runner is
  `scripts/audit_codex.py`

## Credit

Adapted from the original GEO framework by Zubair Trabzada:
`https://github.com/zubair-trabzada/geo-seo-claude`
