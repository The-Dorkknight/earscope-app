# Building the Android app

You only need this if you want your own APK. Most people should download one
from [Releases](../../releases/latest).

## On your own computer

You need Python 3.10–3.13 and about 5 GB of free disk space.

```sh
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install briefcase
briefcase package android -p debug-apk
```

The APK appears in `dist/`. The first build downloads a private copy of Java
and the Android SDK (5–15 minutes). With USB debugging on, `briefcase run
android -d` installs it on your phone and shows the app's log.

## On GitHub (automatic)

Every push runs `.github/workflows/build-android.yml`. The APK is under the
run's **Artifacts**, and on `main` it is also attached to the release
(`release.yml` creates the release from the version in `pyproject.toml`).
The workflows have not been run by the author yet; if one fails, open the red
step on the **Actions** tab and report it in an issue.

## Optional: sign updates with your own key

Android only installs an update over an older version when both are signed
with the same key. Without your own key, each GitHub build uses a throwaway
key, so users must uninstall before updating. Create a key once:

```sh
keytool -genkeypair -v -keystore earscope-release.jks -alias earscope \
        -keyalg RSA -keysize 4096 -validity 10000
```

**Back up the `.jks` file and its password** (a password manager is fine). If
you lose them you can never ship an update that installs over the old app.
`.gitignore` already stops `.jks` files being committed. Then add four
repository secrets under *Settings → Secrets and variables → Actions*:

| Secret | Value |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | the `.jks` file as base64 (`base64 -w0 earscope-release.jks`, or `base64 -i file.jks` on macOS) |
| `ANDROID_KEYSTORE_PASSWORD` | the keystore password |
| `ANDROID_KEY_ALIAS` | `earscope` |
| `ANDROID_KEY_PASSWORD` | the key password (usually the same) |

Builds then produce a signed `EarViolator4000-x.y.z.apk` instead of a `-debug` one.

## Releasing a new version

Change `version` in `pyproject.toml` and `VERSION` / `BUILD_DATE` at the top of
`src/earscope/ne3web.py`, add a line to `CHANGELOG.md`, commit and push. The
release workflow creates the new release. Android refuses to install a lower
version over a higher one, so versions must only go up.
