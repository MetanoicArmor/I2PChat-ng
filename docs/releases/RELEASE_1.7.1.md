# I2PChat v1.7.1

## EN

### Scope

**`python`** stays the shipping desktop (PyQt6 and the Textual TUI). Android stays Kotlin + Compose over `cpp/core`. Handshake **v4** is unchanged.

### Highlights

- **Call media encryption:** per-call ChaCha20-Poly1305 (I2C3) so local/peer routers do not see media plaintext; invite/accept carry keys; plaintext media with old peers still allowed when marked in the UI.
- **I2P-livable media path:** Opus frames bundle to ~10 datagrams/s; video stays at 1 fps until inbound media flows, then capped so the tunnel queue does not starve the return path.
- **Faster call connect:** the media DATAGRAM destination is warmed up with chat tunnels and kept across hangups, so a new call does not wait another half minute on SESSION CREATE. Accept waits up to 180s without cancelling a slow tunnel build.
- **Clearer voice:** call audio runs at 48 kHz (no hollow 16→48 resample); short Opus PLC + silence instead of a ringing tone; the desktop mic gate that clipped talk-overs is gone; playout buffers are short so speech is not delayed by hundreds of ms beyond I2P itself.

### Compatibility

- Wire handshake **v4** is unchanged versus **1.4.x**–**1.7.0**.
- Both ends should be on **1.7.1** for encrypted media, warm datagram reuse, and 48 kHz audio. Older peers still talk; media may stay unencrypted or at the older 16 kHz path depending on the peer build.

### Verification

```bash
gpg --keyserver keys.openpgp.org --recv-keys 2BA0C56D8240077F9773248A2C05CFB3F6DFDF99
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c SHA256SUMS   # or: shasum -a 256 -c SHA256SUMS
```

Per-platform build jobs skip GPG (`I2PCHAT_SKIP_GPG_SIGN=1`); the `sign-checksums` job merges platform sums and must upload `SHA256SUMS.asc`. Re-sign locally if needed: `./scripts/sign_release_checksums.sh v1.7.1`.

## RU

### Кратко

Ветка **`python`** остаётся десктопом (PyQt6 и Textual TUI). Android — Kotlin поверх `cpp/core`. Handshake **v4** не менялся.

### Основные изменения

- **Шифрование медиа звонка:** ChaCha20-Poly1305 (I2C3) на звонок; ключи в invite/accept; со старыми клиентами возможен plaintext с пометкой в UI.
- **Живой медиапуть по I2P:** Opus пачками ~10 датаграм/с; видео 1 к/с до появления RX, затем ограничение, чтобы очередь туннеля не глушила обратный канал.
- **Быстрее соединение звонка:** DATAGRAM для медиа прогревается вместе с чатом и не сбрасывается на hangup; accept ждёт до 180 с, не отменяя долгую сборку тоннелей.
- **Чище голос:** 48 кГц без металлического ресемпла; короткое PLC вместо гудения; убран гейт микрофона, который резал начало фраз; короткие буферы воспроизведения.

### Совместимость

- Handshake **v4** тот же, что у **1.4.x**–**1.7.0**.
- Для шифрования медиа, тёплого DATAGRAM и 48 кГц оба конца лучше держать на **1.7.1**.

---

### 🌐 Cross-platform I2P Chat Client

**One app. Three platforms. No Python required.**

| Platform | Download | Launch |
|----------|----------|--------|
| Windows | `I2PChat-windows-x64-v1.7.1.zip` | Unzip → run I2PChat.exe |
| Linux | `I2PChat-linux-x86_64-v1.7.1.zip` | Unzip → chmod +x I2PChat.AppImage → run |
| macOS | `I2PChat-macOS-arm64-v1.7.1.zip` | Unzip → open I2PChat.app |
