"""AidyLink — intercom LAN + relay AidyChat para AidyC-OS."""

__version__ = "0.3.0"

DISCOVERY_PORT = 47832
MESSAGE_PORT = 47833
MOBILE_PORT = 47835  # HTTP+WS bridge for phone browsers on the same LAN
MOBILE_TLS_PORT = 47836  # Same bridge over TLS, for AidyC_launcher
PROTOCOL = "aidylink/1"
