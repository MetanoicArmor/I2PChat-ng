# I2PChat v1.7.2

## EN

### Scope

**`python`** stays the shipping desktop (PyQt6 and the Textual TUI). Android stays Kotlin + Compose over `cpp/core`. Handshake **v4** is unchanged.

### Highlights

- **Chat stays ahead of a file:** text, delivery receipts, and keepalives are written before the next file chunk, so a message does not wait out the transfer and the peer still sees you online. There is still no mid-file resume: a dropped receive starts over.
- **TUI sends the file to the contact you selected.** The Media table keeps its scroll position while the list refreshes.
- **Clear history removes the transcript and the cached attachments** for that chat (Android, GUI, and TUI). The GUI can delete one message and its cached file. Files outside the profile downloads and images directories are left alone.
- **Android chat:** opening a conversation shows the end of history; Reply is the first long-press action and a left swipe replies; Enter no longer echoes the last composed word; a trust request uses its own notification; opening a chat clears that conversation’s notifications.
- **Late packets:** a small sequence gap is accepted so a delayed frame does not tear the session down. A large gap reconnects quietly.

### Compatibility

- Wire handshake **v4** is unchanged versus **1.4.x**–**1.7.1**.
- Both ends should be on **1.7.2** for text and keepalives during a file transfer. Older peers still talk; a file send on 1.7.1 still blocks chat until the file finishes.

### Verification

```bash
gpg --keyserver keys.openpgp.org --recv-keys 2BA0C56D8240077F9773248A2C05CFB3F6DFDF99
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c SHA256SUMS   # or: shasum -a 256 -c SHA256SUMS
```

Per-platform build jobs skip GPG (`I2PCHAT_SKIP_GPG_SIGN=1`); the `sign-checksums` job merges platform sums and must upload `SHA256SUMS.asc`. Re-sign locally if needed: `./scripts/sign_release_checksums.sh v1.7.2`.

## RU

### Кратко

Ветка **`python`** остаётся десктопом (PyQt6 и Textual TUI). Android — Kotlin поверх `cpp/core`. Handshake **v4** не менялся.

### Основные изменения

- **Чат идёт раньше файла:** текст, квитанции и keepalive пишутся до следующего куска, поэтому сообщение не ждёт конца передачи, а собеседник не пропадает из сети. Докачки с середины файла по-прежнему нет: оборванный приём начинается заново.
- **TUI отправляет файл выбранному контакту.** Таблица Media не сбрасывает прокрутку при обновлении.
- **Очистка истории удаляет переписку и кэшированные вложения** этого чата (Android, GUI и TUI). В GUI можно удалить одно сообщение вместе с файлом из кэша. Файлы вне каталогов загрузок и картинок профиля не трогаются.
- **Android:** чат открывается на конце истории; Reply первый в меню, свайп влево отвечает; Enter не дублирует последнее слово; запрос доверия идёт отдельным уведомлением; открытие чата снимает его уведомления.
- **Опоздавшие пакеты:** небольшой разрыв номеров принимается и не рвёт сессию. Большой разрыв тихо переподключает.

### Совместимость

- Handshake **v4** тот же, что у **1.4.x**–**1.7.1**.
- Чтобы текст и keepalive шли во время файла, оба конца лучше держать на **1.7.2**.

---

### 🌐 Cross-platform I2P Chat Client

**One app. Three platforms. No Python required.**

| Platform | Download | Launch |
|----------|----------|--------|
| Windows | `I2PChat-windows-x64-v1.7.2.zip` | Unzip → run I2PChat.exe |
| Linux | `I2PChat-linux-x86_64-v1.7.2.zip` | Unzip → chmod +x I2PChat.AppImage → run |
| macOS | `I2PChat-macOS-arm64-v1.7.2.zip` | Unzip → open I2PChat.app |
