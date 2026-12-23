#!/bin/bash
# Ставит собранное приложение в «Программы» без Finder: закрывает запущенный Shotter, заменяет и открывает.
set -euo pipefail
cd "$(dirname "$0")"
[ -d dist/Shotter.app ] || { echo "Сначала соберите приложение: ./build_dmg.sh"; exit 1; }
pkill -f "Shotter.app/Contents/MacOS/Shotter" 2>/dev/null || true
sleep 1
rm -rf /Applications/Shotter.app
ditto dist/Shotter.app /Applications/Shotter.app
open /Applications/Shotter.app
echo "Установлено и запущено: /Applications/Shotter.app"
