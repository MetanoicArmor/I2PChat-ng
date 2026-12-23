# -*- mode: python ; coding: utf-8 -*-
"""Slim PyInstaller bundle: Textual TUI only (no PyQt6 / qasync).

Release TUI zips use this output under dist/WISP-tui/.
The main WISP.spec still produces dist/WISP/ for GUI + in-.app TUI (shared Qt onedir).
"""
import glob
import os
import sys

_SPECDIR = os.path.dirname(os.path.abspath(SPEC))

_icon_file = 'wisp.ico' if sys.platform == 'win32' else 'icon.png'

_i2pd_binaries = []
if sys.platform == 'darwin':
    import platform as _platform

    _i2pd_sub = 'darwin-x64' if _platform.machine() == 'x86_64' else 'darwin-arm64'
    _i2pd_dir = os.path.join('vendor', 'i2pd', _i2pd_sub)
    _i2pd_path = os.path.join(_i2pd_dir, 'i2pd')
    if os.path.isfile(_i2pd_path):
        _i2pd_binaries.append((_i2pd_path, _i2pd_dir))
        _i2pd_binaries.extend(
            (dy, _i2pd_dir) for dy in glob.glob(os.path.join(_i2pd_dir, '*.dylib'))
        )
elif sys.platform == 'win32':
    _i2pd_path = os.path.join('vendor', 'i2pd', 'windows-x64', 'i2pd.exe')
    if os.path.isfile(_i2pd_path):
        _i2pd_binaries.append((_i2pd_path, os.path.join('vendor', 'i2pd', 'windows-x64')))
    _i2pd_binaries.extend(
        (dll, os.path.join('vendor', 'i2pd', 'windows-x64'))
        for dll in glob.glob(os.path.join('vendor', 'i2pd', 'windows-x64', '*.dll'))
    )
else:
    import platform

    _mach = platform.machine()
    if _mach in ('aarch64', 'arm64'):
        _i2pd_sub = 'linux-aarch64'
    else:
        _i2pd_sub = 'linux-x86_64'
    _i2pd_dir = os.path.join('vendor', 'i2pd', _i2pd_sub)
    _i2pd_path = os.path.join(_i2pd_dir, 'i2pd')
    if os.path.isfile(_i2pd_path):
        _i2pd_binaries.append((_i2pd_path, _i2pd_dir))
        _i2pd_binaries.extend(
            (so, _i2pd_dir) for so in glob.glob(os.path.join(_i2pd_dir, '*.so*'))
        )

if os.environ.get("I2PCHAT_OMIT_BUNDLED_I2PD", "").strip().lower() in ("1", "true", "yes"):
    _i2pd_binaries = []

_codec_binaries = []
if sys.platform == 'darwin':
    import platform as _codec_platform

    _codec_sub = 'darwin-x64' if _codec_platform.machine() == 'x86_64' else 'darwin-arm64'
    _codec_dir = os.path.join('vendor', 'codecs', _codec_sub)
    _codec_binaries.extend(
        (dy, _codec_dir) for dy in glob.glob(os.path.join(_codec_dir, '*.dylib'))
    )
elif sys.platform == 'win32':
    _codec_dir = os.path.join('vendor', 'codecs', 'win-x64')
    _codec_binaries.extend(
        (dll, _codec_dir) for dll in glob.glob(os.path.join(_codec_dir, '*.dll'))
    )
else:
    import platform as _codec_platform

    _codec_mach = _codec_platform.machine()
    _codec_sub = 'linux-aarch64' if _codec_mach in ('aarch64', 'arm64') else 'linux-x86_64'
    _codec_dir = os.path.join('vendor', 'codecs', _codec_sub)
    _codec_binaries.extend(
        (so, _codec_dir) for so in glob.glob(os.path.join(_codec_dir, '*.so*'))
    )

_tui_datas = [
    ('VERSION', '.'),
    ('LICENSE', '.'),
    ('THIRD_PARTY_NOTICES.md', '.'),
    ('AUTHORS', '.'),
    ('CHANGELOG.md', '.'),
    ('icon.png', '.'),
    ('vendor/i2pd/i2pd.sha256', 'vendor/i2pd'),
    ('vendor/i2pd/LICENSE', 'vendor/i2pd'),
    ('i2pchat/blindbox/blindbox_server_example.py', 'i2pchat/blindbox'),
    ('i2pchat/blindbox/blindbox_service_standalone.py', 'i2pchat/blindbox'),
    ('i2pchat/blindbox/fail2ban', 'i2pchat/blindbox/fail2ban'),
    ('i2pchat/blindbox/daemon', 'i2pchat/blindbox/daemon'),
]

# Dependency graph from run_tui → chat_python covers i2pchat; do not mirror I2PChat.spec's
# full i2pchat/**/*.py hiddenimports (that forces main_qt and pulls Qt into TUI zips).
_hiddenimports = [
    'rich',
    'textual',
    'pyperclip',
    'cffi',
    '_cffi_backend',
    'nacl',
    'nacl.secret',
    'nacl.public',
    'nacl.signing',
    'nacl.encoding',
    'nacl.exceptions',
    'PIL',
    'PIL.Image',
    'opuslib',
]

_qt_excludes = [
    'PyQt6',
    'PyQt6.QtCore',
    'PyQt6.QtGui',
    'PyQt6.QtWidgets',
    'PyQt6.QtMultimedia',
    'PyQt6.QtOpenGL',
    'PyQt6.QtPrintSupport',
    'PyQt6.sip',
    'PyQt6.QtSvg',
    'qasync',
    'PySide6',
    'PySide2',
    'shiboken6',
    'shiboken2',
]

_pathex = [_SPECDIR]

a = Analysis(
    ['i2pchat/run_tui.py'],
    pathex=_pathex,
    binaries=_i2pd_binaries + _codec_binaries,
    datas=_tui_datas,
    hiddenimports=_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=_qt_excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

_exe_common = dict(
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[_icon_file],
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='WISP-tui',
    console=True,
    **_exe_common,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='WISP-tui',
)
