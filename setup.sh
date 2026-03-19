#!/bin/bash
set -e

echo "================================================"
echo "  QZone → Notion Sync - Setup"
echo "================================================"

cd "$(dirname "$0")"

# Check Python3
if ! command -v python3 &> /dev/null; then
    echo "❌ python3 not found. Please install Python 3.10+"
    exit 1
fi

# Ensure python3-venv is available
if ! python3 -m venv --help &> /dev/null; then
    echo "📦 Installing python3-venv..."
    sudo apt update -qq && sudo apt install -y python3-venv
fi

# Create venv
if [ ! -f "venv/bin/activate" ]; then
    rm -rf venv
    echo "📦 Creating virtual environment..."
    python3 -m venv venv
fi

if [ ! -f "venv/bin/activate" ]; then
    echo "❌ Failed to create venv. Try: python3 -m venv venv"
    exit 1
fi

# Install dependencies
echo "📥 Installing Python dependencies..."
source venv/bin/activate
pip install --upgrade pip -q
pip install -r requirements.txt -q

# Install Playwright browser
echo "🌐 Installing Playwright Chromium..."
playwright install --with-deps chromium

# Create .env if not exists
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo ""
    echo "⚠️  Please edit .env with your credentials:"
    echo "    nano .env"
    echo ""
fi

mkdir -p data logs

echo ""
echo "✅ Setup complete!"
echo ""
echo "  1. Edit config:    nano .env"
echo "  2. Edit categories: nano categories.json"
echo "  3. Edit tags:       nano tags.json"
echo "  4. Get cookies:    source venv/bin/activate && python cookie_manager.py"
echo "  5. Test run:       python sync.py"
echo "  6. Set cron:       crontab -e"
echo "     Add: 0 0,12 * * * cd $(pwd) && $(pwd)/venv/bin/python sync.py >> $(pwd)/logs/cron.log 2>&1"
echo ""
