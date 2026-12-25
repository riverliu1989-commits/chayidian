"""Application version.

Release updates change this single value, then rebuild the Windows package.
"""

APP_VERSION = "1.3.10"
# Release signing keeps all three numeric parts; the UI omits a zero patch.
APP_VERSION_LABEL = f"V{APP_VERSION.removesuffix('.0')}" if APP_VERSION.endswith(".0") else f"V{APP_VERSION}"
APP_NAME = "差1点"
# Keep the original directory and update identity for installed copies.
LEGACY_APP_NAME = "差一点"
APP_DISPLAY_NAME = f"{APP_NAME} {APP_VERSION_LABEL}"
