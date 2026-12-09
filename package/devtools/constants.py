"""Shared constants for the devtools worker and UI service."""

import re

DEBUG_PORT = 9421
CDP_PORT_START = 62000
CDP_PORT_END = 65535
SERVICE_EVENT_BATCH_LIMIT = 80

MINIAPP_LOCATION_PROBE = 'String(globalThis.location && globalThis.location.href || "")'


def miniapp_appid_from_location(href):
    match = re.fullmatch(r'https://servicewechat\.com/(wx[0-9a-f]{16})/[^/?#]+/page-frame\.html(?:[?#].*)?', str(href))
    return match[1] if match else ''
