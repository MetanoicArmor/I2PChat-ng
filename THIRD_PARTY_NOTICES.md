# Third-party notices

WISP is a fork/rebrand of **I2PChat-ng** / **I2PChat** by Vade and contributors
(https://github.com/MetanoicArmor/I2PChat). Upstream authorship and license notices are preserved
in `AUTHORS` and `LICENSE`.

## WISP and upstream I2PChat

- **License:** GNU Affero General Public License, version 3.0 or later
  (`AGPL-3.0-or-later`). Full text: `LICENSE`.
- **Upstream project:** I2PChat-ng, https://github.com/MetanoicArmor/I2PChat-ng
  (also https://github.com/MetanoicArmor/I2PChat).
- **Authors:** see `AUTHORS`.
- Modifications in this repository add WISP branding, bundled router lifecycle management,
  automatic SAM configuration, app-data migration, packaging/icon changes, and documentation.
  Modified source files remain under AGPL-3.0-or-later.

## Bundled i2pd router

Desktop builds and Android native libraries bundle **i2pd** from the PurpleI2P project
(https://github.com/PurpleI2P/i2pd), version 2.61.0 for desktop payloads / 3.0.0 JNI for Android.
i2pd is distributed under the BSD 3-Clause License:

```
Copyright (c) 2013-2023, The PurpleI2P Project

All rights reserved.

Redistribution and use in source and binary forms, with or without modification, are
permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of
conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice, this list of
conditions and the following disclaimer in the documentation and/or other materials
provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors may be used
to endorse or promote products derived from this software without specific prior written
permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY
EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR
TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

The same text is shipped as `vendor/i2pd/LICENSE` and included in desktop bundles alongside
`vendor/i2pd/i2pd.sha256`.

Linux desktop payloads include the following shared libraries alongside i2pd, each under its own
upstream license: Boost (`libboost_json`, `libboost_program_options`, `libboost_url`; Boost
Software License 1.0), OpenSSL (`libcrypto`, `libssl`; Apache License 2.0), zlib (`libz`; zlib
License), and miniupnpc (`libminiupnpc`; BSD 3-Clause). macOS/Windows i2pd payloads similarly rely
on their upstream runtime libraries; see the corresponding i2pd distribution for details.

Android bundles PurpleI2P `libi2pd.so` and uses CMake `FetchContent` at build time to fetch Boost,
nlohmann/json, and libsodium (see `android/README.md`), retaining their respective licenses.

## Audio/video codecs

- **Opus** (`libopus`, via `opuslib` / staged native libraries): BSD 3-Clause License
  (Xiph.Org / Skype / Broadcom contributions).
- **VP8/PyAV** (optional via the `call-media` dependency group and staged native libraries):
  libvpx is BSD 3-Clause; PyAV and FFmpeg components retain their respective licenses.

Native codec binaries are produced by `scripts/stage_bundled_opus.py` and are not committed to
the repository; packagers are responsible for retaining their license texts in redistributed
artifacts.

## Python dependencies

Runtime and build dependencies are declared in `pyproject.toml` and pinned in `uv.lock`. Each
dependency is distributed under its own license. Major components include:

- **PyQt6 / Qt** — GPL v3 / commercial Qt license options; PyQt6 is GPL v3.
- **Textual**, **Rich** — MIT.
- **PyNaCl / libsodium** — Apache License 2.0 (PyNaCl and libsodium).
- **cryptography** — Apache 2.0 / BSD.
- **Pillow** — HPND / MIT-CMU.
- **keyring**, **pyperclip**, **qasync**, **opuslib** — MIT/BSD-style licenses (see installed
  package metadata).
- **PyInstaller** (build only) — GPL v2 with bootloader exception.
- **pytest**, **pip-audit**, **PyAV** (dev/optional) — their respective MIT/BSD/Apache licenses.

For complete license texts, consult the installed distributions or `uv.lock` package sources.

## Android and C++ core

- `cpp/core` and Android Kotlin/Compose code are part of this repository under AGPL-3.0-or-later.
- Android build uses AndroidX/Compose/Kotlin and NDK libraries under Apache 2.0/BSD-style licenses;
  see `android/` Gradle metadata.

## Upstream historical notices

Licenses/notices in upstream `docs/`, release notes, and packaging recipes remain for attribution
and historical reference. Where upstream docs mention the old `I2PChat` project URLs or package
names, they identify the upstream project; current WISP release endpoints live at
`https://github.com/papanya02/wisp`.
