"""Constants for the Modbus Local Gateway integration."""

from homeassistant.const import CONF_FILENAME, Platform
from pymodbus.framer.base import FramerType

from .entity_management.const import WriteFunction

DOMAIN = "modbus_local_gateway"

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TEXT,
    Platform.DATETIME,
    Platform.TIME,
    Platform.DATE,
]

CONF_CONNECTION_TYPES: dict[str, str] = {
    FramerType.SOCKET.value: "Modbus TCP",
    FramerType.RTU.value: "Modbus RTU over TCP",
}

CONF_WRITE_FUNCTION_TYPES: dict[str, str] = {
    WriteFunction.SINGLE.value: "Preset Single Register (FC 0x06)",
    WriteFunction.MULTIPLE.value: "Preset Multiple Registers (FC 0x10)",
}

CONF_DEVICE_ID = "slave_id"
CONF_DEVICE_INFO = "device_info"
CONF_DEFAULT_DEVICE_ID = 1
CONF_DEFAULT_PORT = 502
CONF_PREFIX = "prefix"
CONF_CONNECTION_TYPE = "connection_type"
CONF_DEFAULT_CONNECTION_TYPE = FramerType.SOCKET.value

# Gateway connection transports. Entries without CONF_TRANSPORT are network
# gateways (Modbus TCP or RTU over TCP) and keep the entry data they have.
CONF_TRANSPORT = "transport"
TRANSPORT_NETWORK = "network"
TRANSPORT_SERIAL_PROXY = "serial_proxy"

# What the flow asks for first: the kind of gateway connection, before
# anything about it. Two of the kinds are framers, so the network step
# carries the choice on as its connection type; the third is an AUX-2,
# which carries on to the serial steps instead.
CONF_GATEWAY_TYPE = "gateway_type"
GATEWAY_TYPES: dict[str, str] = {
    **CONF_CONNECTION_TYPES,
    TRANSPORT_SERIAL_PROXY: "Home Assistant Connect AUX-2",
}
# Which AUX-2 the gateway is behind, asked before the port of it to open.
CONF_PROXY_DEVICE = "proxy_device"

# Home Assistant Connect AUX-2 (ESPHome serial proxy). A serial entry stores
# the proxy port to open plus its UART settings; none of these are framer
# values, so CONF_CONNECTION_TYPES never lists them.
DOMAIN_ESPHOME = "esphome"
SERIAL_PORT_SCHEME = "esphome-hass"
CONF_DEVICE = "device"
CONF_SERIAL_NUMBER = "serial_number"
CONF_BAUDRATE = "baudrate"
CONF_BYTESIZE = "bytesize"
CONF_PARITY = "parity"
CONF_STOPBITS = "stopbits"
SERIAL_DEFAULT_BAUDRATE = 9600
SERIAL_DEFAULT_BYTESIZE = 8
SERIAL_DEFAULT_PARITY = "N"
SERIAL_DEFAULT_STOPBITS = 1
# What a serial entry stores as its connection type: a proxy port is a
# serial port, and RTU is the framer a serial port speaks. It is never one
# of CONF_CONNECTION_TYPES' own keys, so a network gateway cannot pick it.
SERIAL_CONNECTION_TYPE = FramerType.RTU.value
# What a port probe that fails is reported as lives with the probe itself,
# in serial_proxy: it is what the proxy said, not a setting of the entry.
OPTIONS_REFRESH = "refresh"
OPTIONS_DEFAULT_REFRESH = 30
OPTIONS_WRITE_FUNCTION = "write_function"
OPTIONS_DEFAULT_WRITE_FUNCTION = WriteFunction.SINGLE.value
# A device that stops answering on purpose - a solar inverter after dark - is
# not a fault, so its transitions are logged as information rather than as a
# warning. It is still probed and still goes unavailable.
OPTIONS_EXPECTED_OFFLINE = "expected_offline"
OPTIONS_DEFAULT_EXPECTED_OFFLINE = False

# The config entry is the gateway connection; every device behind it is a
# config sub-entry of that entry.
SUBENTRY_TYPE_DEVICE = "device"

# Entity ids are never renamed (issue #168). This only decides whether entities
# created from now on are *suggested* the <host>_<key> object id that
# v2026.02.0 forced onto everybody, or the name Home Assistant derives itself.
#
# A gateway added from now on has nothing to protect and nothing to migrate, so
# it gets the name that says which gateway it is on. The setting stays, because
# an install that wants its existing ids keeps them and can still ask for the
# one-click restore on its Configure page.
CONF_LEGACY_ENTITY_IDS = "legacy_entity_ids"
CONF_LEGACY_ENTITY_IDS_DEFAULT = False
# A gateway set up before one-entry-per-gateway said nothing about entity ids
# and kept the ids it had, so it stays on them through the migration whatever a
# new gateway defaults to. That is also what keeps it being offered
# "Restore entity ids of this integration" on its Configure page, so the
# migration writes this rather than following the default.
CONF_MIGRATED_LEGACY_ENTITY_IDS = True
CONF_RESTORE_ENTITY_IDS = "restore_entity_ids"

# Oldest Home Assistant this integration runs on. Config sub-entries and the
# registry arguments used to move devices and entities between them are needed
# from this release on, and `loader.py` never enforces a floor declared in the
# manifest, so `__init__.py` checks the running version itself.
MIN_HOMEASSISTANT_VERSION = "2026.9.0"

# Keys of a device sub-entry, in the order the flow asks for them.
SUBENTRY_KEYS: tuple[str, ...] = (
    CONF_PREFIX,
    CONF_DEVICE_ID,
    CONF_FILENAME,
    OPTIONS_REFRESH,
    OPTIONS_WRITE_FUNCTION,
)
