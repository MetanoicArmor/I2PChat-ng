# winget — TUI-only package (`MetanoicArmor.WISP.TUI`)

**winget** uses **`WISP-windows-tui-x64-winget-vVERSION.zip`** (no embedded i2pd — см. [`../winget/README.md`](../winget/README.md)). Полный zip с роутером: **`WISP-windows-tui-x64-vVERSION.zip`**. Отдельный `PackageIdentifier` от GUI — в [winget-pkgs](https://github.com/microsoft/winget-pkgs) это **второе приложение**, поэтому PR на TUI открывается **отдельно** от PR на [`MetanoicArmor.WISP`](../winget/); один PR с GUI+TUI бот отклонит.

1. Fork [microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs).
2. После публикации **`WISP-windows-tui-x64-winget-vX.Y.Z.zip`** (и остальных артефактов) на GitHub Release, из корня репозитория:

   ```bash
   ./packaging/refresh-checksums.sh vX.Y.Z
   ```

   Copy the printed **`InstallerSha256`** for the TUI zip into `MetanoicArmor.WISP.TUI.installer.yaml` (under the versioned folder below).
3. Open a PR to `winget-pkgs` following [their README](https://github.com/microsoft/winget-pkgs/blob/master/README.md).

Local validation (Windows, with winget):

После создания каталога манифеста `manifests/m/MetanoicArmor/WISP/TUI/1.8.0/` (см. процесс в [`../winget/README.md`](../winget/README.md)):

```powershell
winget validate --manifest .\packaging\winget-tui\manifests\m\MetanoicArmor\WISP\TUI\1.8.0
```

**Folder layout in [winget-pkgs](https://github.com/microsoft/winget-pkgs)** must mirror each `PackageIdentifier` segment after the publisher: for `MetanoicArmor.WISP.TUI` use `manifests/m/MetanoicArmor/WISP/TUI/<version>/` (not `WISP.TUI`). Исторические манифесты upstream лежат под старым `I2PChat`; для WISP создайте новые файлы под `manifests/m/MetanoicArmor/WISP/TUI/` in this tree.

Update **PackageVersion** and duplicate that path for new releases (mirror [`packaging/winget/`](../winget/) process).
