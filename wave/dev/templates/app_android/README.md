# {{name}}

A small Android app made with WAVE. Standard Gradle project structure, ready
to open in Android Studio.

## The honest requirement

Building an APK needs:

- Android SDK (Android Studio is the easy way)
- JDK 17
- Gradle (the wrapper downloads it)
- A phone with USB debugging, or an emulator

This is several GB of downloads. WAVE does **not** download any of it by
itself. It asks first, every time.

## Build the APK

```
python -m wave build "{{folder}}"
```

If the SDK or JDK is missing, WAVE says so and stops. Install Android Studio,
open this folder in it, and build there.

Command line with the SDK ready:

```
./gradlew assembleDebug
```

The APK lands in `app/build/outputs/apk/debug/app-debug.apk`.

## Run it

Install the APK on a phone, or press Run in Android Studio.

## Files

- `settings.gradle`, `build.gradle`, `gradle.properties`
- `app/build.gradle` - app id, SDK levels
- `app/src/main/AndroidManifest.xml`
- `app/src/main/java/com/example/waveapp/MainActivity.java` - the screen
- `app/src/main/res/values/strings.xml` - the app name
