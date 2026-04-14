#!/usr/bin/env bash
set -euo pipefail

# Windows installer (run from Git Bash)

BLUE='\033[0;34m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

print_info() {
    echo -e "${BLUE}[>>] $1${NC}"
}

print_ok() {
    echo -e "${GREEN}[OK] $1${NC}"
}

print_warn() {
    echo -e "${YELLOW}[!!] $1${NC}"
}

print_err() {
    echo -e "${RED}[XX] $1${NC}"
}

print_info "Checking dependencies..."

PYTHON_CMD=""
for cmd in python3 python py; do
    if command -v "$cmd" >/dev/null 2>&1; then
        PYTHON_CMD="$cmd"
        break
    fi
done

if [ -z "$PYTHON_CMD" ]; then
    print_err "Python 3.8+ is required."
    exit 1
fi

if ! command -v npm >/dev/null 2>&1; then
    print_err "npm is required. Install Node.js 20+."
    exit 1
fi

print_ok "Python found: $($PYTHON_CMD --version 2>&1)"
print_ok "npm found: $(npm --version)"

print_info "Installing Python dependencies..."
$PYTHON_CMD -m pip install -r requirements.txt
print_ok "Python dependencies installed"

print_info "Installing plugin dependencies..."
npm install
print_ok "Node dependencies installed"

echo ""
print_ok "Installation complete"
echo ""
echo "Add this to your OpenCode config:"
echo ""
echo '  {'
echo '    "$schema": "https://opencode.ai/config.json",'
echo '    "plugin": ["github:shelpakovzhenya-art/audit_seo"]'
echo '  }'
echo ""
echo "Then restart OpenCode and ask for a website audit."
