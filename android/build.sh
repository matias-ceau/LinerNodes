#!/bin/bash
# Build an app of this folder without Gradle: ./build.sh app OUTPUT.apk
# Needs a JDK 17, and an Android SDK with build-tools 35 and the platform 35.
# The key that signs is made the first time, and never leaves this machine. Without the same
# key a new version cannot take the place of the one on the phone: keep it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source_=$here/$1
output=$(realpath -m "$2")
sdk=${ANDROID_HOME:-/opt/android-sdk}
tools=$(ls -d "$sdk"/build-tools/35.* | tail -1)
platform=$sdk/platforms/android-35/android.jar
export JAVA_HOME=${JAVA_HOME_17:-/usr/lib/jvm/java-17-openjdk}
export PATH=$JAVA_HOME/bin:$PATH
key=${LINERNODES_KEY:-$HOME/.android/linernodes.jks}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

mkdir -p "$work/gen" "$work/classes" "$work/dex" "$work/flat"
[ -d "$source_/res" ] && "$tools/aapt2" compile --dir "$source_/res" -o "$work/flat/res.zip"
"$tools/aapt2" link -o "$work/app.apk" -I "$platform" --manifest "$source_/AndroidManifest.xml" \
    --min-sdk-version 33 --target-sdk-version 34 --java "$work/gen" \
    --version-code "$(git -C "$here" rev-list --count HEAD)" --version-name "$(git -C "$here" describe --always)" \
    $(ls "$work"/flat/*.zip 2>/dev/null || true)
find "$source_/java" "$work/gen" -name '*.java' > "$work/sources"
javac -Xlint:all,-options -Werror -encoding UTF-8 --release 17 -classpath "$platform" -d "$work/classes" @"$work/sources"
find "$work/classes" -name '*.class' > "$work/compiled"
"$tools/d8" --release --min-api 33 --lib "$platform" --output "$work/dex" @"$work/compiled"
(cd "$work/dex" && jar uf "$work/app.apk" classes.dex)
"$tools/zipalign" -f 4 "$work/app.apk" "$work/aligned.apk"
if [ ! -f "$key" ]; then
    (umask 077; keytool -genkeypair -keystore "$key" -storepass linernodes -alias linernodes \
        -keyalg RSA -keysize 3072 -validity 20000 -dname CN=LinerNodes)
fi
mkdir -p "$(dirname "$output")"
"$tools/apksigner" sign --ks "$key" --ks-pass pass:linernodes --out "$output" "$work/aligned.apk"
rm -f "$output.idsig"
echo "$output"
