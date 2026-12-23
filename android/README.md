# WISP for Android

Native phone client: **Kotlin + Jetpack Compose** UI over `cpp/core` (`libi2pchat_core` / `ChatService`). The core speaks the same vNext protocol as the Python desktop client. The APK version is the repo `VERSION` file. User-facing branding is **WISP**; package/internal identifiers remain `org.i2pchat.android` for update compatibility (see below).

Open the `android/` folder in Android Studio, or build from the repo root with `./build-android.sh`.

## First build (Android Studio)

1. Install Android Studio, **NDK r28** (`28.2.13676358`), and CMake (SDK Manager → SDK Tools).
2. File → Open → `android/`.
3. Let Gradle sync. The first native configure **downloads Boost, nlohmann/json and libsodium 1.0.20** via CMake FetchContent (slow, needs network). If CMake configure previously failed, delete `app/.cxx` and sync again.
4. Run on a **phone (arm64)** or a **x86_64 emulator** (Device Manager → system image **x86_64**, not armeabi-v7a).

The first Run on the emulator compiles native code for **x86_64**. That download/build of Boost and libsodium can take several minutes.

If install fails with `INSTALL_FAILED_NO_MATCHING_ABIS`, the AVD is not x86_64/arm64 — create a new virtual device with an **x86_64** Google APIs image.

Minimum SDK 26. Application id: `org.i2pchat.android` (retained so upstream installs can update in place and keep profiles; see **Compatibility and app-id migration** below). Default UI theme: **dark**.

## CLI build (`./build-android.sh`)

From the **repository root** (needs JDK 17+, `ANDROID_HOME` / SDK, NDK):

```bash
./build-android.sh --debug              # default — signed with the debug keystore
./build-android.sh --release            # release APK; needs I2PCHAT_ANDROID_KEYSTORE/_KEYSTORE_PASSWORD/_KEY_ALIAS/_KEY_PASSWORD,
                                        # or I2PCHAT_ANDROID_ALLOW_DEBUG_SIGNING=1 for a sideload-only build with the public debug key
./build-android.sh --debug --install    # build + adb install -r
./build-android.sh --arm32 --release    # 32-bit sideload APK, no bundled i2pd
```

Output: `dist/WISP-android-v<VERSION>-<debug|release>.apk` and a matching `.sha256` sidecar.

`--arm32` writes `dist/WISP-android-v<VERSION>-arm32-<debug|release>.apk`. It is **armeabi-v7a only**, Android 8.0+ (minSdk 26), and does not ship `libi2pd.so`. The phone needs a separate i2pd with SAM on `127.0.0.1:7656`. Play Store still wants the 64-bit APK; this one is sideload only. It uses the same application id, so it replaces the 64-bit install.

Bundled `libi2pd.so` for **arm64-v8a** and **x86_64** must exist under `app/src/main/jniLibs/` (checked into the tree). Refresh them from the official i2pd-android APKs:

```bash
./android/scripts/fetch-i2pd.sh
```

## I2P router

The core talks SAM on loopback, same as desktop.

- **Bundled i2pd (default):** PurpleI2P **3.0.0** JNI `libi2pd.so` from the official APKs (already **16 KiB** aligned; refresh with `./android/scripts/fetch-i2pd.sh`), started **in-process in a separate `:i2pd` service**. Open waits for SAM on `127.0.0.1:17656`. Chat native code is also NDK r28 / 16 KiB.
- **External SAM:** switch to system router in Settings → I2P router (`127.0.0.1:7656`).

I2P on a phone cannot hide in the background; the persistent notification is required so tunnels are not killed.

## What is implemented

Profile picker, contacts, 1:1 chat, TOFU, groups (create / join / invite / topology JSON), files and images via the system picker, emoji, BlindBox poll and replica list, router settings, backups, light/dark/system theme (default **dark**), notifications, compose drafts, history retention. Tap the green **Online! My Address** banner to copy your destination.

Profiles live under `files/i2pchat/profiles/<name>/` in the same layout as desktop, so a desktop backup bundle can be imported.

## Compatibility and app-id migration

- **Current status:** the launcher label, notification strings, and user-facing text are WISP, but the application id remains `org.i2pchat.android` and the private storage root remains `files/i2pchat/`. This lets existing upstream Android installs update in place without losing profiles or trust pins.
- **Why app id was not renamed blindly:** Android treats `org.i2pchat.android` and a new id (for example `org.i2pchat.android` → `org.wisp.messenger`) as two different apps with separate data sandboxes. Changing the id in Gradle would break in-place updates and require the old app's data to be exported.
- **Planned migration path (not yet implemented/device-tested):** keep `org.i2pchat.android` for update releases; add an explicit encrypted export/import flow (desktop-compatible profile backup bundle) so users can install a future WISP-id APK and import their profiles/trust state, then document the old-app uninstall/retention rules. Do not change `applicationId` or `file_paths.xml` until that flow is tested on device.
- **Storage migration option:** if internal storage is renamed to `files/wisp/` in a later release, perform a one-time copy/rename from `files/i2pchat/` on first launch while keeping the old directory as a fallback; `file_paths.xml` must be updated in lockstep for attachments/backups. This was intentionally not done in this change to avoid risking existing profiles without device verification.

## ARM64 packaging status

- **arm64-v8a** is the default store/sideload ABI (`default` product flavor alongside `x86_64` emulator support). It ships `libi2pd.so` (PurpleI2P i2pd 3.0.0 JNI) under `app/src/main/jniLibs/arm64-v8a/`, with SHA-256 pinned in `app/src/main/jniLibs/libi2pd.sha256` and 16 KiB ELF alignment via NDK r28.
- **x86_64** emulator libraries are checked in for local emulator testing.
- **armeabi-v7a** (`--arm32`) is a sideload-only, router-less flavor (no bundled `libi2pd.so`; requires external SAM on `127.0.0.1:7656`).
- **Verification status:** APK build/Gradle tests/device installation were not executed in the current environment (JDK 17+, Android SDK/NDK r28, Gradle, and device/emulator were unavailable). The CI workflow `.github/workflows/android.yml` is updated to publish `dist/WISP-android-v*-release.apk` and `dist/WISP-android-v*-arm32-release.apk`; run it or `./build-android.sh` on a configured machine before claiming an Android release is validated.
