"""Single runtime version for the Windows Office workbench."""
APP_VERSION = "5.8.0"
WINDOWS_VERSION = tuple(int(part) for part in APP_VERSION.split(".")) + (0,)
