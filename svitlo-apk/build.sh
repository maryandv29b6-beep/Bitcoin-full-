#!/usr/bin/env bash
# Builds svitlo51.apk with the plain Android build-tools (no Gradle).
# Usage: BT=<build-tools dir> ANDROID_JAR=<android-34 android.jar> ./build.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${BT:?set BT to the build-tools folder}" "${ANDROID_JAR:?set ANDROID_JAR}"
OUT=build
rm -rf "$OUT" && mkdir -p "$OUT/gen" "$OUT/classes"

"$BT/aapt2" compile --dir res -o "$OUT/res.zip"
"$BT/aapt2" link -I "$ANDROID_JAR" --manifest AndroidManifest.xml \
  --min-sdk-version 26 --target-sdk-version 34 --version-code 3 --version-name 1.2 \
  --java "$OUT/gen" -o "$OUT/base.apk" "$OUT/res.zip"

javac -encoding UTF-8 --release 11 -classpath "$ANDROID_JAR" -d "$OUT/classes" \
  $(find src "$OUT/gen" -name '*.java')
"$BT/d8" --lib "$ANDROID_JAR" --min-api 26 --release --output "$OUT" $(find "$OUT/classes" -name '*.class')

cp "$OUT/base.apk" "$OUT/unaligned.apk"
(cd "$OUT" && zip -q -j unaligned.apk classes.dex)
"$BT/zipalign" -f -p 4 "$OUT/unaligned.apk" "$OUT/aligned.apk"

KEY=${KEYSTORE:-release.jks}
if [ ! -f "$KEY" ]; then
  keytool -genkeypair -keystore "$KEY" -storepass svitlo51 -keypass svitlo51 -alias svitlo \
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Svitlo 5.1" >/dev/null
fi
"$BT/apksigner" sign --ks "$KEY" --ks-pass pass:svitlo51 --key-pass pass:svitlo51 --out svitlo51.apk "$OUT/aligned.apk"
"$BT/apksigner" verify svitlo51.apk && echo "Built $(pwd)/svitlo51.apk"
