#!/bin/bash
# Собирает Shotter.app (PyInstaller) и Shotter.dmg с ярлыком на /Applications.
set -euo pipefail
cd "$(dirname "$0")"

# старые смонтированные копии образа мешают: Finder создаёт «Shotter 1», «Shotter 2» и можно поставить прежнюю версию
for mp in /Volumes/Shotter*; do [ -d "$mp" ] && hdiutil detach "$mp" >/dev/null 2>&1 || true; done

.venv/bin/pyinstaller --noconfirm --clean --windowed --name Shotter \
  --osx-bundle-identifier com.shotter.app --icon assets/Shotter.icns \
  --hidden-import Quartz --hidden-import Vision --hidden-import Foundation --hidden-import objc --hidden-import AppKit \
  main.py

PLIST=dist/Shotter.app/Contents/Info.plist
/usr/libexec/PlistBuddy -c "Add :LSUIElement bool true" "$PLIST" 2>/dev/null || true
V="${VERSION:-0.0.0}"; V="${V#v}"  # номер версии передаёт сборка на GitHub
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $V" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $V" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :NSScreenCaptureUsageDescription string 'Shotter делает снимки экрана'" "$PLIST" 2>/dev/null || true
# переводчик: системный Translation доступен только из Swift, поэтому это отдельная программа внутри приложения
if command -v swiftc >/dev/null; then
  swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos15.0" translate.swift -o build/shotter-translate
  cp build/shotter-translate dist/Shotter.app/Contents/MacOS/
else
  echo "swiftc не найден: приложение соберётся без перевода (нужны Command Line Tools)"
fi
# подпись: локальный сертификат «Shotter Local Signing» даёт приложению постоянную идентичность,
# и разрешение «Запись экрана» не слетает после пересборки. Без сертификата подпись ad-hoc.
APP=dist/Shotter.app
ID="Shotter Local Signing"
if security find-identity -p codesigning | grep -q "$ID"; then
  SIGN=(codesign --force --sign "$ID")
  FINAL=("${SIGN[@]}")
  echo "подпись сертификатом: $ID"
else
  SIGN=(codesign --force --sign -)
  FINAL=("${SIGN[@]}" -r='designated => identifier "com.shotter.app"')
  echo "сертификат не найден, подпись ad-hoc (разрешение будет слетать после пересборки)"
fi
# вложенный код подписываем изнутри наружу (--deep ломает подпись фреймворков Qt)
find "$APP" -depth \( -name "*.dylib" -o -name "*.so" \) -type f -exec "${SIGN[@]}" {} \;
find "$APP" -depth -name "*.framework" -type d -exec "${SIGN[@]}" {} \; 2>/dev/null || true
[ -f "$APP/Contents/MacOS/shotter-translate" ] && "${SIGN[@]}" "$APP/Contents/MacOS/shotter-translate"
"${FINAL[@]}" "$APP"
codesign -v --strict "$APP" && echo "подпись корректна"
codesign -d -r- "$APP" 2>&1 | tail -1

rm -rf dist/dmg Shotter.dmg
mkdir dist/dmg
cp -R dist/Shotter.app dist/dmg/
ln -s /Applications dist/dmg/Applications
for try in 1 2 3; do  # образ иногда занят системой сразу после создания
  hdiutil create -volname Shotter -srcfolder dist/dmg -ov -format UDZO Shotter.dmg && break
  [ "$try" = 3 ] && exit 1
  sleep 5
done
echo "Готово: $(pwd)/Shotter.dmg"
