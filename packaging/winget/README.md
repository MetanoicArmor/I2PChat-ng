# winget

Пакет **`MetanoicArmor.WISP`** (GUI, `*-winget-*` zip). Отдельный идентификатор **TUI** — только в [`../winget-tui/`](../winget-tui/): в [winget-pkgs](https://github.com/microsoft/winget-pkgs) это **два разных приложения**, поэтому нужны **два отдельных PR** (бот отклоняет один PR с обоими наборами файлов).

**Путь в форке winget-pkgs (GUI):** `manifests/m/MetanoicArmor/WISP/<version>/`. Каталоги `manifests/.../I2PChat/` и плоские версии `1.2.x`–`1.4.0` в этом дереве — исторические манифесты upstream I2PChat; для нового релиза WISP создайте каталог `manifests/m/MetanoicArmor/WISP/1.8.0/` с обновлёнными YAML и реальными SHA256.

## Публикация в community-репозитории

1. Форкните [microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs).
2. Сгенерируйте/скопируйте **три** YAML для `MetanoicArmor.WISP` в ветку, например:

   `manifests/m/MetanoicArmor/WISP/1.8.0/`

3. Откройте **отдельный** pull request по [инструкции winget-pkgs](https://github.com/microsoft/winget-pkgs/blob/master/README.md).
4. Для **TUI** — второй PR из [`../winget-tui/`](../winget-tui/) (`manifests/m/MetanoicArmor/WISP/TUI/<version>/`).

Проверка локально (при установленном [wingetcreate](https://github.com/microsoft/winget-create) или клиенте winget):

После создания каталога манифеста `manifests/m/MetanoicArmor/WISP/1.8.0/` (шаблоны YAML и реальные SHA256 из `refresh-checksums.sh`; исторические манифесты upstream I2PChat лежат отдельно и не переписываются):

```powershell
winget validate --manifest .\packaging\winget\manifests\m\MetanoicArmor\WISP\1.8.0
```

## Обновление на новый релиз

Скопируйте каталог под новую версию, обновите `PackageVersion` во всех трёх файлах, `InstallerUrl` / `InstallerSha256` и при необходимости `ReleaseDate`. Либо используйте [`../refresh-checksums.sh`](../refresh-checksums.sh) и вручную подставьте значения в YAML.

## Microsoft: Installers Scan / `binaryValidation` / ESRP (i2pd)

Пайплайн **winget-pkgs** распаковывает zip и прогоняет бинарники; **встроенный i2pd** даёт детекции вроде **Win64/Riskware.I2PD.A** и падает **Installers Scan**.

**Решение в этом репозитории:** `build-windows.ps1` после обычных архивов делает **второй** проход PyInstaller с `I2PCHAT_OMIT_BUNDLED_I2PD=1` (см. `WISP.spec` / `WISP-tui.spec`) и упаковывает:

- `WISP-windows-x64-winget-v<версия>.zip`
- `WISP-windows-tui-x64-winget-v<версия>.zip`

Манифесты winget указывают на **эти** URL. В архивах **нет** вендорного i2pd — для работы нужен **системный** i2pd (SAM) либо полный zip с релиза GitHub.

**Перед merge в winget-pkgs:**

1. Залить оба `*-winget-*.zip` на **тот же** GitHub Release, что и обычные Windows zip.
2. Подставить SHA256: вывод в конце `build-windows.ps1` или `./packaging/refresh-checksums.sh vX.Y.Z` (секции *winget*).
3. В `MetanoicArmor.WISP*.installer.yaml` заменить placeholder `0000…0000` на реальные хеши и запушить в ветку PR.

### Блок для PR в winget-pkgs (смена URL на `*-winget-*` и Installers Scan)

Если в PR или в обсуждении спрашивают, **зачем** в манифесте URL на `WISP-*-winget-*.zip` вместо обычного zip — вставьте цитату ниже (англ.). Источник для ссылки: этот файл в репозитории WISP — [`packaging/winget/README.md`](README.md).

> We switched the manifest to the **`WISP-*-winget-*`** release assets built **without** the embedded i2pd binary so the installer passes Microsoft’s **Installers Scan** (`binaryValidation` / ESRP). The standard `WISP-windows-x64-v*.zip` (and the full TUI zip) on GitHub Releases still include the bundled i2pd router for users who want it. i2pd upstream: https://github.com/PurpleI2P/i2pd
