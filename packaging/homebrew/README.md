# Homebrew (Cask)

Каски ставят **Python** macOS-сборки WISP с [papanya02/wisp Releases](https://github.com/papanya02/wisp/releases). В формулах версия **1.8.0** — заготовка под первый релиз WISP; SHA256 — placeholder `0000…` до публикации релиза (после релиза подставьте значения из `packaging/refresh-checksums.sh`). **1.5.0** и **1.5.1** — старые десктоп-C++ сборки upstream; их хеши сюда не подставлять.

- [`Casks/i2pchat.rb`](Casks/i2pchat.rb) — GUI: `WISP.app` из zip релиза (**arm64** / **x64** отдельные URL и SHA256 в `on_arm` / `on_intel`).
- [`Casks/i2pchat-tui.rb`](Casks/i2pchat-tui.rb) — только TUI: **`on_arm`** → `WISP-macOS-arm64-tui-vX.Y.Z.zip`, **`on_intel`** → `WISP-macOS-x64-tui-vX.Y.Z.zip` (без `.app`).

## Отдельный tap-репозиторий

Канонические cask-файлы WISP ведутся в основном репозитории в [`Casks/`](Casks/). Публичный tap для WISP ещё не заведён: старые команды `brew tap metanoicarmor/i2pchat` относятся к upstream I2PChat и не ставят WISP. После публикации tap владельцем репозитория скопируйте обновлённые `.rb` в его `Casks/` и используйте, например:

```bash
brew tap <owner>/wisp
brew install --cask i2pchat
brew install --cask i2pchat-tui
```

## PR в homebrew-cask

Альтернатива — один pull request в [Homebrew/homebrew-cask](https://github.com/Homebrew/homebrew-cask) с тем же содержимым `i2pchat.rb` / `i2pchat-tui.rb` (после проверки [документации по cask](https://docs.brew.sh/Cask-Cookbook)).

## Обновление версии

После публикации нового тега `vX.Y.Z` на GitHub обновите `version`, `sha256` в **обоих** cask. Скрипт [`../refresh-checksums.sh`](../refresh-checksums.sh) печатает строки для GUI и TUI zip.
