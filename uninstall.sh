#!/usr/bin/env bash
set -euo pipefail

echo "audit_seo uninstall helper"
echo ""
echo "1) Remove plugin from your OpenCode config (opencode.json):"
echo "   github:shelpakovzhenya-art/audit_seo"
echo ""
echo "2) Restart OpenCode."
echo ""
echo "Optional cleanup:"
echo "  - Remove this repository folder"
echo "  - Remove Python deps if unused:"
echo "    pip uninstall beautifulsoup4 requests lxml playwright Pillow urllib3 validators reportlab flask rich"
