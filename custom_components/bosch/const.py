"""Constants for the bosch component."""
import logging
import re
from datetime import timedelta

DOMAIN = "bosch"
ACCESS_TOKEN = "access_token"
UUID = "uuid"

GATEWAY = "gateway"
CLIMATE = "climate"
SENSOR = "sensor"
NUMBER = "number"
SELECT = "select"
SWITCH = "switch"
TIME = "time"
BINARY_SENSOR = "binary_sensor"
VALUE = "value"
ENTRY_ID = "entry_id"

DEFAULT_MIN_TEMP = 0
DEFAULT_MAX_TEMP = 100

SERVICE_PUT_STRING = "send_custom_put_string"
SERVICE_PUT_FLOAT = "send_custom_put_float"
SERVICE_GET = "send_custom_get"
SERVICE_UPDATE = "update_thermostat"

SCAN_INTERVAL = timedelta(seconds=60)
# Bulk groups with slowly changing settings are only requested this often.
# Their paths go stale after 2 x this interval (see RestGatewayWrapper).
SLOW_SCAN_INTERVAL = timedelta(minutes=15)
# Energy history (daily kWh) import into HA long-term statistics.
ENERGY_IMPORT_INTERVAL = timedelta(hours=6)
ENERGY = "energy"
# A modeled value counts as stale (entity unavailable) when its resource path
# was not validly received from PointT for longer than this.
STALE_AFTER = timedelta(minutes=10)

DEVICE_ID = "device_id"
REFRESH_TOKEN = "refresh_token"
COORDINATOR = "coordinator"

# OAuth2 endpoints
OAUTH_CLIENT_ID = "762162C0-FA2D-4540-AE66-6489F189FADC"
OAUTH_AUTH_URL = "https://singlekey-id.com/auth/connect/authorize"
OAUTH_TOKEN_URL = "https://singlekey-id.com/auth/connect/token"
OAUTH_REDIRECT_URI = "com.bosch.tt.dashtt.pointt://app/login"
POINTT_API_BASE_URL = "https://pointt-api.bosch-thermotechnology.com"
OAUTH_LOGIN_URL = "https://singlekey-id.com/de-de/login"
OAUTH_LOGIN_FLOW_ID = "R-mPKKXSaQ"

# OAuth2 scopes
OAUTH_SCOPES = (
    "openid email profile offline_access "
    "pointt.gateway.claiming pointt.gateway.removal "
    "pointt.gateway.list pointt.gateway.users "
    "pointt.gateway.resource.dashapp "
    "pointt.castt.flow.token-exchange "
    "bacon hcc.tariff.read"
)


def redact_id(value) -> str:
    """Shorten a gateway ID for logs and error messages (last 3 characters)."""
    text = str(value or "")
    return f"…{text[-3:]}" if len(text) > 3 else "…"


# Gateway IDs and UUIDs registered by the setup; removed from every log record of
# this integration (logs are often shared for support).
_REDACTED_VALUES: set[str] = set()
_GATEWAY_IN_URL = re.compile(r"(/gateways/)([^/\s?\"']+)")


def register_redaction(*values) -> None:
    """Hide these identifiers in all log records of the integration."""
    for value in values:
        text = str(value or "")
        if len(text) > 3:
            _REDACTED_VALUES.add(text)


def redact_text(text: str) -> str:
    """Replace registered identifiers and gateway IDs in PointT URLs."""
    for value in sorted(_REDACTED_VALUES, key=len, reverse=True):
        if value in text:
            text = text.replace(value, redact_id(value))
    return _GATEWAY_IN_URL.sub(lambda m: m.group(1) + redact_id(m.group(2)), text)


class _RedactingFilter(logging.Filter):
    """Redact identifiers in the final message and in tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pylint: disable=broad-except
            return True
        redacted = redact_text(message)
        if redacted != message:
            record.msg, record.args = redacted, None
        if record.exc_info and not record.exc_text:
            record.exc_text = redact_text(logging.Formatter().formatException(record.exc_info))
        elif record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        return True


_FILTER = _RedactingFilter()


def get_logger(name: str) -> logging.Logger:
    """Module logger of the integration with identifier redaction."""
    logger = logging.getLogger(name)
    if _FILTER not in logger.filters:
        logger.addFilter(_FILTER)
    return logger
