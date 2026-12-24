"""Constants for the airscan_to_paperlessngx integration."""

from datetime import timedelta

DOMAIN = "airscan_to_paperlessngx"
DEFAULT_NAME = "AirScan to Paperless-ngx"

CONF_PRINTER_TRACKER = "printer_tracker"
CONF_PAPERLESS_SERVER_TRACKER = "paperless_server_tracker"
CONF_PAPERLESS_PORT = "paperless_port"
CONF_PAPERLESS_SSL = "paperless_ssl"
CONF_SYNC_SCANNER_OCR = "sync_scanner_ocr"

DEFAULT_PAPERLESS_PORT = 8000
DEFAULT_PAPERLESS_SSL = False
DEFAULT_SYNC_SCANNER_OCR = True

PENDING_DIR_NAME = "pending_scans"

SERVICE_SCAN = "scan"
SERVICE_RETRY_PENDING = "retry_pending"
SERVICE_PARAM_PAGES = "pages"

RETRY_INTERVAL = timedelta(minutes=5)
STORAGE_VERSION = 1

STEP_IDLE = "en attente"
STEP_SCANNING = "scan en cours"
STEP_UPLOADING = "envoi vers paperless en cours"
SCAN_SETTINGS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"
                   xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">
  <pwg:Version>2.63</pwg:Version>
  <scan:Intent>Document</scan:Intent>
  <pwg:InputSource>Platen</pwg:InputSource>
  <pwg:ContentType>TextAndPhoto</pwg:ContentType>
  <scan:ColorMode>RGB24</scan:ColorMode>
  <scan:XResolution>300</scan:XResolution>
  <scan:YResolution>300</scan:YResolution>
  <pwg:DocumentFormat>application/pdf</pwg:DocumentFormat>
  <scan:DocumentFormatExt>application/pdf</scan:DocumentFormatExt>
</scan:ScanSettings>
"""