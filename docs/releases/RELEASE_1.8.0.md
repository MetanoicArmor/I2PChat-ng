# I2PChat v1.8.0

## EN

### Scope

**`python`** stays the shipping desktop (PyQt6 and the Textual TUI). Android stays Kotlin + Compose over `cpp/core`. Handshake **v4** is unchanged.

### Highlights

- **Voice notes (desktop + Android):** hold-to-record Opus-in-Ogg, Telegram-style inline bubbles for sent and received notes, and in-chat playback (desktop dock stays hidden for voice files).
- **Outbound file queue:** one pending send at a time per peer; the next file waits for `FILE_ACK`. Safer cancel/resume for the queue path.
- **Optional block transfers:** peers that advertise `CAPS|blocks=1` can use `BLOCK_MANIFEST` / `K` frames for resume by missing index; peers without `CAPS` keep the classic `F`/`D`/`E` flow.
- **Bundled Opus** for desktop builds so voice encode/decode does not depend on a system codec package alone.
- **Android:** durable `sent-voice` cache so a note is not deleted before the peer ACKs; ignore late `FILE_PROGRESS` after a finished transfer; fix crash on duplicate wire message ids.
- **Desktop:** connect before send when the peer is not live; match `FILE_ACK` by transfer id then name; correct Ogg granule duration (48 kHz); fix play-slot crash when opening a voice bubble.

### Compatibility

- Wire handshake **v4** is unchanged versus **1.4.x**–**1.7.2**. Older peers still chat and exchange classic files.
- Block transfer is **optional** (`CAPS`); a 1.7.x peer never sees `K` frames from a sender that falls back to `F`/`D`/`E`.
- Voice notes are ordinary files named `voice-*.ogg`. Older clients receive a file, not an inline bubble. Both ends should be on **1.8.0** for record UI, bubbles, and reliable voice send/ACK.

### Verification

```bash
gpg --keyserver keys.openpgp.org --recv-keys 2BA0C56D8240077F9773248A2C05CFB3F6DFDF99
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c SHA256SUMS   # or: shasum -a 256 -c SHA256SUMS
```

Per-platform build jobs skip GPG (`I2PCHAT_SKIP_GPG_SIGN=1`); the `sign-checksums` job merges platform sums and must upload `SHA256SUMS.asc`. Re-sign locally if needed: `./scripts/sign_release_checksums.sh v1.8.0`.

## RU

### Кратко

Ветка **`python`** остаётся десктопом (PyQt6 и Textual TUI). Android — Kotlin поверх `cpp/core`. Handshake **v4** не менялся.

### Основные изменения

- **Голосовые сообщения (десктоп + Android):** запись Opus-in-Ogg, пузыри в стиле Telegram для исходящих и входящих, воспроизведение в чате.
- **Очередь исходящих файлов:** один активный send на пира; следующий ждёт `FILE_ACK`. Надёжнее отмена и возобновление очереди.
- **Опциональные блочные передачи:** при `CAPS|blocks=1` — `BLOCK_MANIFEST` / кадры `K` и докачка по индексу; без `CAPS` остаётся классический `F`/`D`/`E`.
- **Вшитый Opus** в десктопные сборки.
- **Android:** кэш `sent-voice` до ACK; поздний `FILE_PROGRESS` не возвращает завершённую передачу; фикс краша на дубликатах wire id.
- **Десктоп:** connect перед send; `FILE_ACK` по id, затем по имени; длительность Ogg на 48 kHz; фикс краша слота воспроизведения.

### Совместимость

- Handshake **v4** тот же, что у **1.4.x**–**1.7.2**. Старые пиры по-прежнему общаются и шлют обычные файлы.
- Блочный режим опционален. Голосовые для старых клиентов — просто файл `voice-*.ogg`. Для записи, пузырей и стабильного ACK оба конца лучше держать на **1.8.0**.

---

### 🌐 Cross-platform I2P Chat Client

**One app. Three platforms. No Python required.**

| Platform | Download | Launch |
|----------|----------|--------|
| Windows | `I2PChat-windows-x64-v1.8.0.zip` | Unzip → run I2PChat.exe |
| Linux | `I2PChat-linux-x86_64-v1.8.0.zip` | Unzip → chmod +x I2PChat.AppImage → run |
| macOS | `I2PChat-macOS-arm64-v1.8.0.zip` | Unzip → open I2PChat.app |
