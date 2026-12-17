#!/bin/bash
# build_app.sh —— 编译 Swift 原生宿主并打包为双击即可启动的 Enroute.app。

set -euo pipefail
cd "$(dirname "$0")"

APP_DIR="Enroute.app"
BIN_DIR="$APP_DIR/Contents/MacOS"
RES_DIR="$APP_DIR/Contents/Resources"

mkdir -p "$BIN_DIR" "$RES_DIR"

echo "[build] 正在编译 Enroute..."
rm -f "$BIN_DIR/Enroute" ./Enroute
swiftc -O -framework Cocoa -framework WebKit -framework CoreGraphics \
    macos/*.swift -o "$BIN_DIR/Enroute"

cp "$BIN_DIR/Enroute" ./Enroute

cat > "$APP_DIR/Contents/Info.plist" << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>zh_CN</string>
    <key>CFBundleExecutable</key>
    <string>Enroute</string>
    <key>CFBundleIdentifier</key>
    <string>local.xuhongyang.Enroute</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>在途</string>
    <key>CFBundleDisplayName</key>
    <string>在途</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0.0</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSMinimumSystemVersion</key>
    <string>13.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppleEventsUsageDescription</key>
    <string>用于读取和拦截 Safari 当前标签页，按当前专注/休息模式控制网页访问。</string>
</dict>
</plist>
EOF

echo "[build] 已生成 $APP_DIR 与 ./Enroute"
