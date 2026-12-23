# Распространение через менеджеры пакетов

Здесь лежат **шаблоны и инструкции** для Homebrew (cask), winget, AUR, **`.deb` (Debian/Ubuntu)** и **RPM/COPR (Fedora)**, а также Flatpak и apt-зеркала для **WISP**. Исходники приложения не обязаны жить в этих форматах — достаточно стабильных **GitHub Releases** (`papanya02/wisp`) с zip/AppImage.

Имена пакетов/команд `i2pchat` и `i2pchat-tui` сохраняются для совместимости с обновлениями; отображаемое имя и релизные артефакты — **WISP** (`WISP-*`, `WISP.AppImage`).

## Каналы

| Канал | Файлы | Действие мейнтейнера |
|-------|-------|----------------------|
| Windows (GUI/TUI) | [`winget/`](winget/), [`winget-tui/`](winget-tui/) | Два отдельных PR в [`microsoft/winget-pkgs`](https://github.com/microsoft/winget-pkgs): `MetanoicArmor.WISP` (GUI zip без встроенного i2pd) и `MetanoicArmor.WISP.TUI`. Каталоги `manifests/.../I2PChat/` и плоские `1.2.x`–`1.4.0` — исторические манифесты upstream I2PChat; для WISP создайте `manifests/m/MetanoicArmor/WISP/1.8.0/`. Артефакты: `WISP-windows-x64-winget-v*.zip`, `WISP-windows-tui-x64-winget-v*.zip`. |
| macOS | [`homebrew/`](homebrew/) | Cask-файлы в [`homebrew/Casks/`](homebrew/Casks/): `i2pchat` (GUI `WISP.app`) и `i2pchat-tui` (TUI zip). Публичный tap для WISP ещё не заведён; после публикации tap скопируйте туда `.rb` (или откройте PR в `homebrew-cask`). Версия/SHA256 — заготовка до первого релиза WISP. |
| Arch Linux | [`aur/`](aur/) | Шаблоны `i2pchat-bin` (`WISP.AppImage`) и `i2pchat-tui-bin` (`WISP-linux-*-tui-v*.zip`), плюс git-версии `i2pchat-ng-git` / `i2pchat-ng-tui-git` из `papanya02/wisp` (ветка `python`). Обновление на AUR — см. [`aur/README.md`](aur/README.md). |
| Flatpak | [`flatpak/`](flatpak/) | Шаблоны `net.i2pchat.I2PChat` / `net.i2pchat.I2PChat.TUI` для PR в [Flathub](https://github.com/flathub/flathub); app-id сохранены, URL/пути обновлены на WISP. |
| Debian/Ubuntu | [`debian/`](debian/) | Скрипт [`build-deb-from-appimage.sh`](debian/build-deb-from-appimage.sh) (GUI) и [`build-tui-deb-from-release-zip.sh`](debian/build-tui-deb-from-release-zip.sh); CI — [`release-linux-pkgs.yml`](../.github/workflows/release-linux-pkgs.yml). Пакеты: `i2pchat_<version>_{amd64,arm64}.deb`, `i2pchat-tui_<version>_{amd64,arm64}.deb`. |
| apt + GitHub Pages (это же репо) | [`apt/`](apt/) | Целевой URL зеркала: `https://papanya02.github.io/wisp/`; пока `KEY.gpg` не опубликован (404), используйте `.deb` с GitHub Releases. Инструкция — [`apt/README.md`](apt/README.md). |
| Fedora | [`fedora/`](fedora/) | [`i2pchat.spec`](fedora/i2pchat.spec), скрипт [`build-rpm-from-release.sh`](fedora/build-rpm-from-release.sh) (артефакт `WISP-linux-x86_64-v<version>.zip` → AppImage); опционально [COPR](https://copr.fedorainfracloud.org/). |

## Версии и checksums

Версии в шаблонах — заготовки под первый релиз WISP **1.8.0**; SHA256, помеченные `0000…0000`, нужно заменить после публикации релиза. Корневой файл [`VERSION`](../VERSION) может опережать тег.

Скрипт:

```bash
./packaging/refresh-checksums.sh          # latest release papanya02/wisp
./packaging/refresh-checksums.sh 1.8.0    # конкретный тег (без v)
```

Он выводит SHA256 для релизных zip (GUI + TUI, включая `*-winget-*` и macOS/Windows/Linux) и для `icon.png`, плюс строки для cask и winget.

Если на релизе **вручную заменили только Linux zip**, обновите **`SHA256SUMS`** (как после `build-linux.sh`):

```bash
./packaging/refresh-linux-sha256sums.sh v1.8.0
gh release upload v1.8.0 dist/SHA256SUMS --clobber
```

При публикации **`SHA256SUMS.asc`** пересоздайте подпись от нового файла.

## См. также

- [**packaging/docker/README.md**](docker/README.md) — Docker: Linux **x86_64** (`run-linux-build.sh`) и **aarch64** (`build-linux-aarch64.sh`).
- [**docs/INSTALL.md**](../docs/INSTALL.md) и [**INSTALLATION.md**](../INSTALLATION.md) — установка с релизов по платформам.
- Корневой [README.md](../README.md) — Quick Start.
