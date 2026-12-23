"""WISP user-facing identity constants.

Internal Python package names (``i2pchat``), protocol markers (``I2PCHAT-*``),
environment variables (``I2PCHAT_*``), profile filenames and the keyring service
name intentionally stay unchanged so existing profiles, backups and peers keep
working across the rebrand.
"""

from __future__ import annotations

APP_NAME = "WISP"
APP_DATA_DIR_NAME = "WISP"
LEGACY_APP_DATA_DIR_NAME = "I2PChat"
LEGACY_LINUX_APP_DATA_DIR_NAME = ".i2pchat"
APP_DATA_DIR_ENV = "WISP_APP_DATA_DIR"
MACOS_BUNDLE_ID = "org.wisp.messenger"
KEYRING_SERVICE = "i2pchat"
PROFILE_FORMAT_MARKER = "I2PCHAT"
