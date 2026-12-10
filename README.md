# gleec-wallet-builder

CI builder for [GLEECBTC/gleec-wallet](https://github.com/GLEECBTC/gleec-wallet)
desktop releases (Linux, Windows and macOS) and Android packages.

All web asset builds use `--csp --no-web-resources-cdn`. Windows builds include
`--dart-define=GLEEC_WINDOWS_EXECUTABLE_KDF=true`; Android and macOS builds include
`--dart-define=WALLET_EXISTING_PASSKEY_ENABLED=true`. There is currently no iOS
build workflow in this repository.

## Release tags shared by all platforms

`build_type` selects the release prefix; the name of the source branch does not.

| Wallet `ref` | `build_type=debug` | `build_type=release` |
|---|---|---|
| Branch at commit `c355d9a…`, or that commit SHA | `debug_c355d9a` | `release_c355d9a` |
| Git tag `0.11.0` | `debug_0.11.0` | `release_0.11.0` |

Debug builds create GitHub prereleases; release builds create regular releases.
For a combined release, resolve the wallet branch to one full commit SHA and pass
that same SHA and `build_type` to every workflow. Alternatively, use the same
wallet Git tag for every platform. Do not mix tag and SHA refs when expecting the
same release name. A moving branch may resolve to different commits across runs.

Desktop publishes after both Linux and Windows succeed. Android and macOS attach
their verified packages to the matching release only with `stage=publish`;
`stage=build` does not publish to GitHub Releases. Each publisher preserves other
platforms' assets and existing release notes.

## Workflow: `Build Gleec Wallet Android`

Separate manual workflow on the existing `self-hosted`, `macOS`, `ARM64` runner.
Dispatch and reruns require the repository owner and this repository's `main`
branch. Android and macOS share a concurrency group to serialize runner work.

Inputs:

| Input | Purpose | Default |
|---|---|---|
| `stage` | `diagnostics`, `toolchain`, `source`, `prepare`, `signing`, `build`, or `publish` | `diagnostics` |
| `ref` | Wallet branch, tag, or commit SHA | `main` |
| `build_type` | Service settings and GitHub release prefix: `debug` or `release` | `debug` |
| `artifact_type` | `appbundle` (AAB) or a universal `apk` | `appbundle` |
| `build_number` | Android `versionCode`; increase for each Google Play upload | `16` |

Both service configurations compile with Flutter `--release` and the supplied
signing key. They select the same repository secrets as desktop/macOS, including
Matomo site `3` for debug and `2` for release (unless overridden by the existing
Matomo secrets). Android does not use the macOS `production` flavor.

Stages are cumulative. `toolchain` installs Temurin Java 17 for Apple Silicon,
Flutter 3.50.2, Android SDK 35/36, Build Tools 35/36, NDK 27.0/28.2 and CMake 3.22.1.
Java, Flutter and command-line tools are downloaded directly from their official
archives with pinned SHA-256 checksums, without third-party setup actions.
The repository owner has authorized Android SDK license acceptance.
SDK packages persist in `~/Library/Caches/gleec-wallet-builder/android-sdk`;
Java, Flutter, Gradle state, source checkouts and signing files are isolated per
run and removed afterward. The existing system Java and macOS toolchain are
left intact. Some Google tools require Rosetta, which is already available on
this runner.

`source` verifies recursive gitlinks, applies `FIREBASE_PATCH` and checks Android
SDK/NDK settings and the Firebase application ID. It explicitly sets the Gradle
properties `gleecInternalTesting=false` and `gleecUnsignedRelease=false` in the
isolated checkout. `prepare` fetches locked Dart packages, builds web
assets, checks both Android KDF static libraries against their provenance, and
generates Android build configuration with `flutter build apk --config-only`
(also for subsequent AAB builds), and verifies the Gradle wrapper without
changing its source-pinned version/checksum. AGP and Gradle versions come from
the wallet project and are reported in the build summary; Flutter/Gradle perform
compatibility checks. The workflow does not require an exact AGP version or a
literal `applicationId` declaration. SDK/NDK checks still match the installed
components; the final package's application ID is verified after compilation.

The separate `Apply AGP 9.3.2 lint fix when using 9.3.1` step changes AGP `9.3.1`
to `9.3.2` in the isolated checkout to fix the JDK 17 lint crash in `List.removeLast()`.
For any other version, or if no literal AGP version is detected, this step succeeds
without changes. The result is recorded in the build log and summary; the wallet
repository is not modified.

`signing` reads these secrets from the `android-signing` environment, restricted
to `main`:

- `ANDROID_KEYSTORE_BASE64`
- `ANDROID_KEYSTORE_PASSWORD`
- `ANDROID_KEY_ALIAS`
- `ANDROID_KEY_PASSWORD`
- `ANDROID_KEYSTORE_TYPE` (`JKS` or `PKCS12`, matching the keystore)

The workflow verifies both passwords and a signing operation with the private
key. A separate step writes a temporary `android/key.properties` in the isolated
wallet checkout, using the project's existing release-signing support (as in
`release-0.11.0`). Java's `Properties.store` preserves special characters in
credentials and paths; the file is readable and writable only by its owner.
The workflow does not patch `build.gradle`. Older refs must provide compatible
`key.properties` signing support. Gradle's `validateSigningRelease` must succeed
before compilation. The properties file is removed with the isolated checkout
by the cleanup step, including after a build failure.

`build` creates the selected format for `armeabi-v7a` and `arm64-v8a`. It verifies
the signature against the supplied keystore certificate, application ID
`com.gleec.gleecdex`, requested versionCode, non-debuggable manifest, and native
Flutter/app/KDF libraries. AAB validation also uses checksum-pinned Google
bundletool; APK validation uses apksigner, apkanalyzer and zipalign.
Verbose Flutter output is omitted to avoid exposing encoded service settings;
encoded Dart defines are masked as well.

The artifact `android-<artifact_type>-<run_id>` contains the signed package,
SHA-256 file and `android-build.json` provenance, retained for 14 days.
Filenames are `gleec_wallet_android_<short_sha>_<build_number>.aab` or `.apk`.
`publish` uploads the package, its `.sha256` and its `.aab.json`/`.apk.json`
metadata to the same `debug_<safe_id>` or `release_<safe_id>` GitHub release as
the desktop builds. A separate Ubuntu job validates the artifact and downloads
the published package to verify its checksum. Existing notes and other assets
are preserved; matching asset digests are skipped on retries. **Re-run failed
jobs** can retry publication without rebuilding while the artifact is retained.

This workflow does not upload to Google Play. When using Play App Signing, an
APK signed with the upload key may have a different certificate from the app
distributed by Google Play and therefore cannot update that installed app.

Example (signed build artifact, without GitHub publication):

```bash
gh workflow run build-android.yml --repo DeckerSU/gleec-wallet-builder --ref main \
  -f stage=build -f ref=release-0.11.0 -f build_type=debug \
  -f artifact_type=appbundle -f build_number=16
```

Both AAB and APK were built, signed and published for wallet `0.9.7`, versionCode
`16`, with debug service settings. Downloads are in
[debug_0.9.7](https://github.com/DeckerSU/gleec-wallet-builder/releases/tag/debug_0.9.7).
APK installation, app startup and KDF operation were also verified manually.
Retrying only the publish job succeeded without rebuilding the package.

## Workflow: `Build Gleec Wallet macOS`

Separate macOS workflow running on the
`self-hosted`, `macOS`, `ARM64` runner. Manual dispatch and reruns are restricted
to the repository owner, from this repository's `main` branch.

Available `stage` inputs:

- `diagnostics` (default): inventory installed tools and the runner's GUI session.
  Missing tools are reported without failing the inventory. No checkout or signing
  secrets are used.
- `toolchain`: install Flutter 3.50.2 for arm64, download macOS/web artifacts,
  and require full Xcode with completed first launch and CocoaPods 1.16.2.
- `source`: run the toolchain checks, check out the wallet's requested `ref`,
  verify pinned recursive submodules and apply `FIREBASE_PATCH`. The isolated
  checkout is removed after the run. `build_type` defaults to `debug`.
- `prepare`: run the source checks, fetch locked Flutter packages, install Pods,
  build web assets, then run `dart run komodo_defi_framework:prepare_apple_kdf macos`
  to prepare the binary XCFramework before Xcode resolves SwiftPM dependencies.
  Verify generated coin assets and arm64 support in the KDF executable, native
  library and `KdfMacOS.xcframework`. The native library is required at the
  configured macOS artifact destination (`macos/bin/libkdflib.dylib` for the
  current SDK). Dependency version/source changes fail the run; checksum-only
  changes for local Flutter plugin podspecs are recorded and allowed after Dart
  packages have passed `pub get --enforce-lockfile`.
  CocoaPods CDN downloads currently run with concurrency limited to one to
  investigate HTTP/2 failures on the Mac runner.
  Pod installation logs include verbose CocoaPods output. On failure, the same
  step reports DNS, curl/Ruby HTTP library versions, and bounded HTTP/1.1,
  HTTP/2 and Ruby HTTP probes against the CocoaPods index and failed public CDN
  URLs. Proxy/certificate environment variables are reported as set/unset only;
  diagnostics preserve the original installation failure.
  The web build retries once for the transformer's explicit "Coin assets were
  updated" signal; all other failures stop preparation.
- `signing`: run preparation, import the Developer ID identity into a temporary
  keychain, validate/install the matching profile, and sign a small test binary
  without interactive prompts. The keychain search list is restored and temporary
  signing material is removed after the job.

- `sandbox-check`: compare small signed helper programs with legacy signing,
  hardened runtime, and sandbox inheritance. This diagnostic does not build or
  launch the wallet; its temporary signing material is removed afterward.

- `build`: run signing preflight, compile `--release --flavor production`, and
  verify the app profile, entitlements, arm64 binaries, Developer ID signatures,
  timestamps and hardened runtime. Build service settings come from repository
  secrets; `debug`/`release` select the corresponding Matomo site ID.
  For the legacy KDF helper signing command in wallet 0.9.7, the temporary
  checkout adds `--options runtime --timestamp` to the existing Xcode build
  phase. Signing still happens inside Xcode, before framework embedding; app
  entitlements are not passed to KDF. Final binary checks remain mandatory.
  This temporary change awaits [wallet PR #3541](https://github.com/GLEECBTC/gleec-wallet/pull/3541).

- `notary-auth`: verify the toolchain/signing setup and validate Apple
  notarization credentials without rebuilding the wallet. The profile
  `AC_NOTARY_GLEEC` is created in the temporary keychain and removed afterward.

- `notarize`: build and verify the app, submit a ZIP to Apple, require
  `Accepted`, staple the ticket, and validate it with stapler and Gatekeeper.
  The submission ID is recorded in the job summary before waiting. A timeout
  queries the same submission and never automatically uploads another copy.

- `dmg`: first require a console session and Finder automation, then build and
  notarize the app and run the wallet's `contrib/make-dmg.sh`. The completed image
  is mounted readonly to verify its app signature, stapled ticket, Gatekeeper
  assessment and Applications shortcut. The DMG, SHA-256 and build manifest are
  uploaded as a 14-day artifact. An already-mounted image with the same volume
  name causes a failure; the workflow never forcibly detaches that volume.

- `dmg-check`: test Finder window layout on a small temporary disk image without
  installing Flutter, building the wallet or accessing signing secrets. Use this
  to check GUI permissions before a full build.

- `publish`: run the full DMG build, then publish from a separate Ubuntu job with
  release write access. It verifies the artifact manifest and checksum, uploads
  the DMG plus its `.sha256` and `.json` metadata, and downloads the published
  DMG to verify its checksum again. Existing release notes and other platform
  assets are preserved. Only the explicitly named macOS assets can be replaced.

`dmg` and `publish` include the small Finder layout probe before installing Flutter.
Both `debug` and `release` use Flutter release compilation and Developer ID signing;
the selected service configuration also determines `debug_<safe_id>` (prerelease)
or `release_<safe_id>` (regular release). As in the desktop workflow, `safe_id`
is the sanitized wallet tag when `ref` names a tag, otherwise its short commit SHA.
The DMG filename always uses the wallet commit: `gleecdex_macos_<short_sha>.dmg`.

DMG layout requires a logged-in GUI session for the runner user. When macOS asks
whether Terminal may control Finder, click **Allow** on the Mac. For a runner
started from Terminal, the permission is under **System Settings → Privacy &
Security → Automation → Terminal → Finder**. Run `dmg-check` once to confirm the
permission; the workflow cannot approve the macOS dialog itself.

Notarization JSON reports are also retained as artifacts, including on failures
after submission, so submission IDs remain available for diagnosis.

The SDK pinned by wallet `release-0.11.0` already creates the temporary directory
before `createTemp`, fixing KDF startup on a fresh sandboxed macOS installation.
The workflow no longer applies the SDK PR #395 backport or records its patch
status in the DMG manifest. Older wallet refs must include this SDK fix themselves.

Remove the temporary helper-signing adjustment once its PR is merged and the
wallet refs being built include the fix.

The `macos-signing` GitHub environment is restricted to `main`. The signing stage
uses `MACOS_CERTIFICATE_P12_BASE64`, `MACOS_CERTIFICATE_PASSWORD`, and
`MACOS_PROVISIONING_PROFILE_BASE64` from that environment. Profile installation
targets Xcode 16+ at `~/Library/Developer/Xcode/UserData/Provisioning Profiles`;
existing profiles are preserved. Notarization authentication uses environment
secrets `APPLE_ID` and `APPLE_APP_SPECIFIC_PASSWORD` with team `B52ZCS7TMQ`.

Environment setup uses shell commands, without third-party setup actions.
Flutter is downloaded directly from Google's official Flutter release archive.
The archive's SHA-256 and SDK git revision are pinned in the workflow and verified
before use. Each run installs into a temporary directory and removes it afterward.
When updating Flutter, update all three pins from the official
[macOS release manifest](https://storage.googleapis.com/flutter_infra_release/releases/releases_macos.json).

Xcode is installed and initialized once on the Mac by its administrator. The
workflow uses `/Applications/Xcode.app/Contents/Developer` by default; set the
repository variable `MACOS_XCODE_PATH` to use a different developer directory.
It does not change the system-wide Xcode selection or accept licenses.

Results appear in the run's job summary, logs and artifacts. For a complete build
and publication, choose `stage=publish`, the wallet `ref`, and `build_type`:

```bash
gh workflow run build-macos.yml --repo DeckerSU/gleec-wallet-builder --ref main \
  -f stage=publish -f ref=0.9.7 -f build_type=release
```

If only publication fails, use **Re-run failed jobs** while the DMG artifact is
still retained (14 days). The artifact name is stable across attempts of that
run, so publication can retry without rebuilding or resubmitting to Apple.

## Workflow: `Build Gleec Wallet Desktop`

Manually triggered (`workflow_dispatch`), **repo owner only** (enforced via
`github.actor == github.repository_owner` on every job).

### Inputs

| Input | Description | Default |
|---|---|---|
| `ref` | gleec-wallet commit SHA, branch, or tag to build | `main` |
| `build_type` | `debug` or `release` — selects the Matomo site ID and the release tag prefix | `debug` |

### What it does

1. Clones `GLEECBTC/gleec-wallet` (full history, recursive submodules) and
   checks out the requested `ref`.
2. Applies the Firebase production config patch from the `FIREBASE_PATCH`
   secret (`git apply -v`).
3. Installs Flutter 3.50.2 + platform toolchains (GTK/ninja/clang on Linux,
   MSBuild + Windows SDK 26100 on `windows-2022`).
4. `flutter pub get --enforce-lockfile`, then `flutter build web --no-pub --csp --no-web-resources-cdn`
   first — required so the build transformer downloads and registers coin
   icons, config files, and KDF assets.
5. `flutter build <platform> --no-pub --release` with `--dart-define`s taken
   from repository secrets (plus `COMMIT_HASH` and `BUILD_DATE`).
6. Packages the bundles as `gleec_wallet_linux_<id>.tar.gz` and
   `gleec_wallet_windows_<id>.zip`, where `<id>` is the sanitized tag name
   if `ref` is a tag, or the 7-char commit SHA if `ref` is a branch or
   commit.
7. On success of **both** platforms, creates a GitHub release in this repo
   tagged `debug_<id>` or `release_<id>` (debug builds are marked
   *pre-release*) and attaches the archives, SHA-256 files and JSON provenance.

Each platform uploads a separate artifact named `desktop-<platform>-<run_id>`.
The publication job reads identifiers from the JSON manifests, avoiding GitHub's
secret filtering of cross-job outputs. It requires matching full wallet and SDK
commits, workflow revision, source ref, release identifier and build type for
Linux and Windows, and validates archive checksums before publishing. Empty
identifiers, conflicting provenance and damaged packages stop publication.
Published archives are downloaded again to verify their checksums.

An existing release must record the same full wallet SHA and have the expected
prerelease status. Its notes and non-desktop assets are preserved. Legacy releases
with missing commit provenance require repair before this publisher can add files.
If only publication fails, **Re-run failed jobs** can reuse the retained artifacts
without rebuilding (retention: 5 days).

Local publication checks (requires Python 3 and PyYAML):

```bash
python3 -B -m unittest discover -s tests -v
```

These tests execute the workflow's metadata and publication code with simulated
GitHub responses; they do not upload files or modify releases.

### Required repository secrets

| Secret | Purpose |
|---|---|
| `FIREBASE_PATCH` | Firebase production config patch, applied via `git apply` after checkout |
| `FEEDBACK_API_KEY` | Cloudflare feedback service API key |
| `FEEDBACK_PRODUCTION_URL` | Cloudflare feedback service URL |
| `TRELLO_BOARD_ID` | Trello board ID for the feedback service |
| `TRELLO_LIST_ID` | Trello list ID for the feedback service |
| `MATOMO_URL` | Matomo endpoint, e.g. `https://gwa.gleec.com/gwa.php` |

### Optional repository secrets

| Secret | Purpose | Fallback |
|---|---|---|
| `MATOMO_SITE_ID_DEBUG` | Matomo site ID for debug builds | `3` |
| `MATOMO_SITE_ID_RELEASE` | Matomo site ID for release builds | `2` |
| `GH_API_PUBLIC_READONLY_TOKEN` | GitHub PAT used by the build transformer to fetch public assets | ephemeral `github.token` of the workflow run |

Missing feedback/Trello/Matomo secrets do not fail the build — the
corresponding feature is simply compiled out (with a workflow warning).
