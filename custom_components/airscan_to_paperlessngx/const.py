"""Constants for the airscan_to_paperlessngx integration."""

from datetime import timedelta

DOMAIN = "airscan_to_paperlessngx"
DEFAULT_NAME = "AirScan to Paperless-ngx"

CONF_SCANNER_TRACKER = "scanner_tracker"
CONF_SCANNER_HOST = "scanner_host"
CONF_PAPERLESS_SERVER_TRACKER = "paperless_server_tracker"
CONF_PAPERLESS_HOST = "paperless_host"
CONF_PAPERLESS_PORT = "paperless_port"
CONF_PAPERLESS_SSL = "paperless_ssl"
CONF_CONTENT_TYPE = "content_type"
CONF_AUTO_INSTALL_SENTENCES = "auto_install_sentences"
CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE = False

CONTENT_TYPE_OPTIONS: list[str] = ["Text", "Photo", "TextAndPhoto"]
DEFAULT_CONTENT_TYPE = "TextAndPhoto"

DEFAULT_PAPERLESS_PORT = 8000
DEFAULT_PAPERLESS_SSL = False

PENDING_DIR_NAME = "pending_scans"

SERVICE_SCAN = "scan"
SERVICE_RETRY_PENDING = "retry_pending"
SERVICE_PARAM_PAGES = "pages"

RETRY_INTERVAL = timedelta(minutes=5)
STORAGE_VERSION = 1

STEP_IDLE = "idle"
STEP_SCANNING = "scanning"
STEP_WAITING_FOR_NEW_PAGE = "waiting_for_new_page"
STEP_UPLOADING = "uploading"
