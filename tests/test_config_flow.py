"""Tests for the Modbus Local Gateway config flow."""
# pylint: disable=too-many-lines, unexpected-keyword-arg, protected-access

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigSubentryFlow,
)
from homeassistant.const import CONF_FILENAME, CONF_HOST, CONF_PORT, Platform
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pymodbus.framer.base import FramerType
import pytest
from pytest_homeassistant_custom_component.common import HomeAssistant, MockConfigEntry
import voluptuous as vol

from custom_components.modbus_local_gateway.config_flow import (
    ConfigFlowHandler,
    DeviceSubentryFlowHandler,
    _async_move_device,
    _device_schema,
    _dropdown,
)
from custom_components.modbus_local_gateway.const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CONNECTION_TYPE,
    CONF_DEVICE,
    CONF_DEVICE_ID,
    CONF_GATEWAY_TYPE,
    CONF_LEGACY_ENTITY_IDS,
    CONF_LEGACY_ENTITY_IDS_DEFAULT,
    CONF_PARITY,
    CONF_PREFIX,
    CONF_PROXY_DEVICE,
    CONF_RESTORE_ENTITY_IDS,
    CONF_STOPBITS,
    DOMAIN,
    OPTIONS_EXPECTED_OFFLINE,
    OPTIONS_REFRESH,
    OPTIONS_WRITE_FUNCTION,
    SUBENTRY_TYPE_DEVICE,
    TRANSPORT_SERIAL_PROXY,
)
from custom_components.modbus_local_gateway.entity_management.const import WriteFunction
from custom_components.modbus_local_gateway.helpers import get_device_config
from custom_components.modbus_local_gateway.serial_proxy import (
    ProxyPort,
    SerialSupportUnavailable,
)
from custom_components.modbus_local_gateway.tcp_client import (
    AsyncModbusTcpClientGateway,
)

from .conftest import (
    device_data,
    gateway_data,
    mock_gateway_entry,
    mock_serial_gateway_entry,
    serial_gateway_data,
)

DEVICE_INPUT = {
    CONF_DEVICE_ID: 1,
    CONF_FILENAME: "test.yaml",
    CONF_PREFIX: "test",
    OPTIONS_REFRESH: 10,
    OPTIONS_WRITE_FUNCTION: WriteFunction.SINGLE.value,
}

# One AUX-2 port and the form that asks for it: the URL and serial number
# are the ones `serial_gateway_data` stores, and the settings are the ones
# it holds, so a gateway added through this form is that entry exactly.
AUX2_URL = "esphome-hass://esphome/abc123?port_name=uart0"
AUX2_PORT_INPUT = {
    CONF_DEVICE: AUX2_URL,
    CONF_BAUDRATE: 19200,
    CONF_BYTESIZE: 7,
    CONF_PARITY: "E",
    CONF_STOPBITS: 2,
}


def _aux2_port(**overrides: Any) -> ProxyPort:
    """Return one AUX-2 port, as the scan of proxy ports reports it."""
    values: dict[str, Any] = {
        "url": AUX2_URL,
        "serial_number": "aabbccddeeff-uart0",
        "entry_id": "abc123",
        "port_name": "uart0",
        "device_name": "Home Assistant Connect AUX-2",
        "port_label": "uart0 (RS232)",
    }
    values.update(overrides)
    return ProxyPort(**values)


def _proxy_ports(ports: list[ProxyPort]) -> Any:
    """Patch the reading of proxy ports to find `ports`."""
    return patch(
        "custom_components.modbus_local_gateway.config_flow.async_get_proxy_ports",
        return_value=ports,
    )


def _probe(report: str | None) -> Any:
    """Patch the probe of a port to report `report` for opening it."""
    return patch(
        "custom_components.modbus_local_gateway.config_flow.async_validate_port",
        return_value=report,
    )


@pytest.mark.asyncio
async def test_async_step_user(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    """Test the gateway steps of the config flow.

    The kind of gateway is asked for first, and a network gateway is then
    asked for its connection exactly as it always was.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass

    with patch(
        "custom_components.modbus_local_gateway.config_flow.AsyncModbusTcpClientGateway"
        ".async_get_client_connection",
        return_value=mock_client,
    ):
        result = await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: FramerType.SOCKET.value}
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "network"

        result = await flow.async_step_network(
            user_input={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: 502,
                CONF_CONNECTION_TYPE: "socket",
            }
        )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "Gateway connection"}

        mock_client.connected = True
        result = await flow.async_step_network(
            user_input={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: 502,
                CONF_CONNECTION_TYPE: "socket",
            }
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["title"] == "Modbus Gateway (127.0.0.1:502)"
        assert result["data"] == gateway_data("127.0.0.1", 502)
        assert result["version"] == 2


@pytest.mark.asyncio
async def test_async_step_user_stores_the_entity_id_choice(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    """The choice about entity ids is stored with the gateway.

    It has to survive a restart: an upgrade that finds it unset has to keep
    every existing entity id exactly as it was.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass
    mock_client.connected = True

    with patch(
        "custom_components.modbus_local_gateway.config_flow.AsyncModbusTcpClientGateway"
        ".async_get_client_connection",
        return_value=mock_client,
    ):
        await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: FramerType.SOCKET.value}
        )
        result = await flow.async_step_network(
            user_input={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: 502,
                CONF_CONNECTION_TYPE: "socket",
                CONF_LEGACY_ENTITY_IDS: True,
            }
        )

    assert result["data"][CONF_LEGACY_ENTITY_IDS] is True


@pytest.mark.asyncio
async def test_async_step_user_default_is_prefixed_entity_ids(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    """A gateway added from now on names its entities after the gateway.

    It has nothing to migrate and nothing to protect, so it should not start
    every entity it will ever create with a name that does not say which
    gateway it is on.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass
    mock_client.connected = True

    with patch(
        "custom_components.modbus_local_gateway.config_flow.AsyncModbusTcpClientGateway"
        ".async_get_client_connection",
        return_value=mock_client,
    ):
        await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: FramerType.SOCKET.value}
        )
        result = await flow.async_step_network(
            user_input={CONF_HOST: "127.0.0.1", CONF_PORT: 502}
        )

    assert result["data"][CONF_LEGACY_ENTITY_IDS] is CONF_LEGACY_ENTITY_IDS_DEFAULT
    assert CONF_LEGACY_ENTITY_IDS_DEFAULT is False


@pytest.mark.asyncio
async def test_async_step_user_offers_standard_connection_type_names(
    hass: HomeAssistant,
) -> None:
    """The connections are offered under their protocol names.

    The stored value is the `FramerType`, so the label has to describe the
    protocol on the wire for a user to pick the right one. The gateway step
    offers the same names beside the AUX-2, which is a device rather than
    a framer, and the kind chosen there is the connection type the network
    step opens on.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass

    result = await flow.async_step_user(user_input=None)
    assert result["type"] == FlowResultType.FORM
    assert result["data_schema"] is not None

    options = next(
        validator.config["options"]
        for key, validator in result["data_schema"].schema.items()
        if str(key.schema) == CONF_GATEWAY_TYPE
    )
    assert options == [
        {"value": FramerType.SOCKET.value, "label": "Modbus TCP"},
        {"value": FramerType.RTU.value, "label": "Modbus RTU over TCP"},
        {"value": TRANSPORT_SERIAL_PROXY, "label": "Home Assistant Connect AUX-2"},
    ]

    result = await flow.async_step_user(
        user_input={CONF_GATEWAY_TYPE: FramerType.RTU.value}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "network"
    assert result["data_schema"] is not None

    key, validator = next(
        (key, validator)
        for key, validator in result["data_schema"].schema.items()
        if str(key.schema) == CONF_CONNECTION_TYPE
    )
    assert key.default() == FramerType.RTU.value
    assert validator.config["options"] == [
        {"value": FramerType.SOCKET.value, "label": "Modbus TCP"},
        {"value": FramerType.RTU.value, "label": "Modbus RTU over TCP"},
    ]


@pytest.mark.asyncio
async def test_async_step_user_aborts_on_a_known_gateway(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    """A second entry for the same connection is refused.

    One connection is one config entry with one socket and one gateway device.
    """
    mock_gateway_entry().add_to_hass(hass)

    flow = ConfigFlowHandler()
    flow.hass = hass
    mock_client.connected = True

    with patch(
        "custom_components.modbus_local_gateway.config_flow.AsyncModbusTcpClientGateway"
        ".async_get_client_connection",
        return_value=mock_client,
    ):
        await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: FramerType.SOCKET.value}
        )
        result = await flow.async_step_network(
            user_input={
                CONF_HOST: "localhost",
                CONF_PORT: 123,
                CONF_CONNECTION_TYPE: "socket",
            }
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.asyncio
async def test_async_step_user_aborts_on_an_unsupported_home_assistant(
    hass: HomeAssistant,
) -> None:
    """An old Home Assistant is told so instead of being left half configured."""
    flow = ConfigFlowHandler()
    flow.hass = hass

    with patch(
        "custom_components.modbus_local_gateway.config_flow"
        ".is_supported_home_assistant",
        return_value=False,
    ):
        result = await flow.async_step_user(user_input=None)

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "unsupported_home_assistant_version"


@pytest.mark.asyncio
async def test_the_aux2_choice_lists_the_devices(hass: HomeAssistant) -> None:
    """An AUX-2 is offered under the name Home Assistant knows it by.

    A port only means something next to its device, so the device is asked
    for first and the ports of that device after it, rather than as one
    long list of ports whose device is nowhere to be seen.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass

    with _proxy_ports([_aux2_port()]):
        result = await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: TRANSPORT_SERIAL_PROXY}
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "aux2"
    assert result["data_schema"] is not None
    options = next(
        validator.config["options"]
        for key, validator in result["data_schema"].schema.items()
        if str(key.schema) == CONF_PROXY_DEVICE
    )
    assert options == [{"value": "abc123", "label": "Home Assistant Connect AUX-2"}]


@pytest.mark.asyncio
async def test_an_aux2_gateway_is_stored_with_its_port(hass: HomeAssistant) -> None:
    """The whole AUX-2 path: device, port, settings, probe, entry.

    Nothing is stored before the port has taken the settings, and nothing
    but the port and those settings is asked for - the transport and the
    framer are not choices a proxy port has.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass

    with _proxy_ports([_aux2_port()]), _probe(None) as probe:
        result = await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: TRANSPORT_SERIAL_PROXY}
        )
        assert result["step_id"] == "aux2"

        result = await flow.async_step_aux2(user_input={CONF_PROXY_DEVICE: "abc123"})
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "aux2_port"

        result = await flow.async_step_aux2_port(user_input=dict(AUX2_PORT_INPUT))

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Modbus Gateway (aabbccddeeff-uart0)"
    assert result["data"] == serial_gateway_data()
    assert result["version"] == 2

    assert probe.await_args is not None
    assert probe.await_args.args[1].url == AUX2_URL
    assert probe.await_args.kwargs == {
        "baudrate": 19200,
        "bytesize": 7,
        "parity": "E",
        "stopbits": 2,
    }


@pytest.mark.asyncio
async def test_an_aux2_is_asked_for_again_when_none_were_found(
    hass: HomeAssistant,
) -> None:
    """No ports is something to fix, not a dead end.

    The device may still be in the middle of being adopted, so the choice
    is offered again rather than the flow ending: submitting the form once
    it is adopted gets on with it.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass

    with _proxy_ports([]):
        result = await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: TRANSPORT_SERIAL_PROXY}
        )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "no_proxy_ports"}

    with _proxy_ports([_aux2_port()]):
        result = await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: TRANSPORT_SERIAL_PROXY}
        )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "aux2"


@pytest.mark.asyncio
async def test_the_aux2_choice_says_when_ports_cannot_be_read(
    hass: HomeAssistant,
) -> None:
    """A library that is not there is not the same as a device that is not.

    One is an installation problem and the other a device waiting to be
    adopted, and each needs its own instruction.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass

    with patch(
        "custom_components.modbus_local_gateway.config_flow.async_get_proxy_ports",
        side_effect=SerialSupportUnavailable("serial_support_unavailable"),
    ):
        result = await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: TRANSPORT_SERIAL_PROXY}
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "serial_support_unavailable"}


@pytest.mark.asyncio
async def test_a_second_gateway_on_the_same_port_is_refused(
    hass: HomeAssistant,
) -> None:
    """One proxy port is one gateway entry.

    A port can be held only once, and two entries on it would share the
    serial number their gateway device is keyed by.
    """
    mock_serial_gateway_entry().add_to_hass(hass)

    flow = ConfigFlowHandler()
    flow.hass = hass

    with _proxy_ports([_aux2_port()]), _probe(None) as probe:
        await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: TRANSPORT_SERIAL_PROXY}
        )
        await flow.async_step_aux2(user_input={CONF_PROXY_DEVICE: "abc123"})
        result = await flow.async_step_aux2_port(user_input=dict(AUX2_PORT_INPUT))

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # The other entry holds the port: it is not even opened to find that out.
    probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_port_that_refuses_the_settings_is_shown_on_the_form(
    hass: HomeAssistant,
) -> None:
    """A refusal from the port comes back on the form that asked for it.

    The device only reports what it can do when its port is opened, so the
    failure arrives here - with the settings that were asked for still on
    the form to be changed, and no entry stored.
    """
    flow = ConfigFlowHandler()
    flow.hass = hass

    with _proxy_ports([_aux2_port()]), _probe("port_busy"):
        await flow.async_step_user(
            user_input={CONF_GATEWAY_TYPE: TRANSPORT_SERIAL_PROXY}
        )
        await flow.async_step_aux2(user_input={CONF_PROXY_DEVICE: "abc123"})
        result = await flow.async_step_aux2_port(user_input=dict(AUX2_PORT_INPUT))

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "aux2_port"
    assert result["errors"] == {"base": "port_busy"}
    assert result["data_schema"] is not None
    defaults = {
        str(key.schema): key.default()
        for key in result["data_schema"].schema
        if key.default is not vol.UNDEFINED
    }
    assert defaults == AUX2_PORT_INPUT
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.asyncio
async def test_gateway_flow_asks_for_the_first_device(
    hass: HomeAssistant, mock_client: AsyncMock, enable_custom_integrations: None
) -> None:
    """A gateway is not left empty: the device flow follows it.

    The gateway says where to read, the device says what to read, so the second
    half of the configuration is asked for as soon as the first half is stored.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_GATEWAY_TYPE: FramerType.SOCKET.value},
    )
    await hass.async_block_till_done()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "network"

    with (
        patch(
            "custom_components.modbus_local_gateway.config_flow"
            ".AsyncModbusTcpClientGateway.async_get_client_connection",
            return_value=mock_client,
        ),
        patch.object(mock_client, "connected", True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "localhost", CONF_PORT: 123, CONF_CONNECTION_TYPE: "socket"},
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert "next_flow" in result
    assert result["next_flow"][0] == "config_subentries_flow"

    # The flow is waiting for the first device, not finished.
    assert ConfigSubentryFlow is not None
    assert result["next_flow"] != (FlowResultType.ABORT, None)


def _reachable_client() -> AsyncMock:
    """A client whose gateway answers, so a connection can be stored."""
    client = AsyncMock(spec=AsyncModbusTcpClientGateway)
    client.connected = True
    return client


@pytest.mark.asyncio
async def test_async_step_reconfigure_refuses_an_unreachable_gateway(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A gateway that does not answer is not stored as the connection.

    Every device behind the entry reads through that connection, so saving a
    host and port nothing answers on would make all of them unavailable, and the
    form is the only place to say so.
    """
    entry = mock_gateway_entry()
    entry.add_to_hass(hass)
    unreachable = AsyncMock(spec=AsyncModbusTcpClientGateway)
    unreachable.connected = False

    result = await entry.start_reconfigure_flow(hass)
    with patch(
        "custom_components.modbus_local_gateway.config_flow"
        ".AsyncModbusTcpClientGateway.async_get_client_connection",
        return_value=unreachable,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_HOST: "10.0.0.5",
                CONF_PORT: 502,
                CONF_CONNECTION_TYPE: "socket",
                CONF_LEGACY_ENTITY_IDS: True,
            },
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"] == {"base": "Gateway connection"}
    assert entry.data == gateway_data()


@pytest.mark.asyncio
async def test_async_step_reconfigure(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Changing the connection of a gateway keeps its devices and entities.

    The devices behind it are sub-entries, so they are not touched: their entity
    ids, unique ids, device ids and history stay where they are.
    """
    entry = mock_gateway_entry()
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    with patch(
        "custom_components.modbus_local_gateway.config_flow"
        ".AsyncModbusTcpClientGateway.async_get_client_connection",
        return_value=_reachable_client(),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_HOST: "10.0.0.5",
                CONF_PORT: 502,
                CONF_CONNECTION_TYPE: "socket",
                CONF_LEGACY_ENTITY_IDS: True,
            },
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == gateway_data("10.0.0.5", 502, legacy_entity_ids=True)
    assert entry.title == "Modbus Gateway (10.0.0.5:502)"
    assert len(entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)) == 1


@pytest.mark.asyncio
async def test_async_step_reconfigure_offers_the_restore(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """A gateway in the pre-2026.02 style is offered the entity ids back."""
    entry = mock_gateway_entry(legacy_entity_ids=True)
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    fields = {str(key.schema) for key in result["data_schema"].schema}
    assert CONF_RESTORE_ENTITY_IDS in fields


@pytest.mark.asyncio
async def test_async_step_reconfigure_has_no_restore_to_offer_when_new(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """There is nothing to restore for entities created in the host style."""
    entry = mock_gateway_entry(legacy_entity_ids=False)
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    fields = {str(key.schema) for key in result["data_schema"].schema}
    assert CONF_RESTORE_ENTITY_IDS not in fields


@pytest.mark.asyncio
async def test_async_step_reconfigure_restores_entity_ids(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Restoring is done when asked for, and only then.

    Nothing else may rename an entity: a forced rename breaks the automations and
    history that use the old one.
    """
    entry = mock_gateway_entry(legacy_entity_ids=True)
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    with (
        patch(
            "custom_components.modbus_local_gateway.config_flow"
            ".AsyncModbusTcpClientGateway.async_get_client_connection",
            return_value=_reachable_client(),
        ),
        patch(
            "custom_components.modbus_local_gateway.config_flow"
            ".async_restore_legacy_entity_ids",
            AsyncMock(),
        ) as restore,
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_HOST: "localhost",
                CONF_PORT: 123,
                CONF_CONNECTION_TYPE: "socket",
                CONF_LEGACY_ENTITY_IDS: True,
                CONF_RESTORE_ENTITY_IDS: True,
            },
        )
        await hass.async_block_till_done()

    restore.assert_awaited_once_with(hass, entry)


@pytest.mark.asyncio
async def test_async_step_reconfigure_without_restore_leaves_entity_ids(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Reconfiguring without asking for a restore changes no entity id."""
    entry = mock_gateway_entry(legacy_entity_ids=True)
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    with (
        patch(
            "custom_components.modbus_local_gateway.config_flow"
            ".AsyncModbusTcpClientGateway.async_get_client_connection",
            return_value=_reachable_client(),
        ),
        patch(
            "custom_components.modbus_local_gateway.config_flow"
            ".async_restore_legacy_entity_ids",
            AsyncMock(),
        ) as restore,
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_HOST: "localhost",
                CONF_PORT: 123,
                CONF_CONNECTION_TYPE: "socket",
                CONF_LEGACY_ENTITY_IDS: True,
                CONF_RESTORE_ENTITY_IDS: False,
            },
        )
        await hass.async_block_till_done()

    restore.assert_not_awaited()


@pytest.mark.asyncio
async def test_async_step_reconfigure_refuses_a_known_gateway(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Two config entries cannot point at one connection."""
    mock_gateway_entry().add_to_hass(hass)
    other = mock_gateway_entry()
    other.add_to_hass(hass)

    result = await other.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={
            CONF_HOST: "localhost",
            CONF_PORT: 123,
            CONF_CONNECTION_TYPE: "socket",
            CONF_LEGACY_ENTITY_IDS: True,
        },
    )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "already_configured"}


@pytest.mark.asyncio
async def test_async_step_reconfigure_moves_an_aux2_gateway(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Reconfiguring an AUX-2 asks the same forms it was added with.

    Both open on the device and port the entry already has, so the port
    can be moved - or another AUX-2 chosen - and only which port the reads
    go out of changes: the devices behind the gateway keep everything they
    are identified by.
    """
    entry = mock_serial_gateway_entry()
    entry.add_to_hass(hass)

    with _proxy_ports([_aux2_port()]), _probe(None):
        result = await entry.start_reconfigure_flow(hass)
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "aux2"
        assert result["data_schema"] is not None
        device = next(
            key.default()
            for key in result["data_schema"].schema
            if str(key.schema) == CONF_PROXY_DEVICE
        )
        assert device == "abc123"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PROXY_DEVICE: "abc123"},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "aux2_port"
        assert result["data_schema"] is not None
        defaults = {
            str(key.schema): key.default()
            for key in result["data_schema"].schema
            if key.default is not vol.UNDEFINED
        }
        assert defaults == AUX2_PORT_INPUT

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **AUX2_PORT_INPUT,
                CONF_BAUDRATE: 9600,
                CONF_BYTESIZE: 8,
                CONF_PARITY: "N",
                CONF_STOPBITS: 1,
            },
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == serial_gateway_data(
        baudrate=9600, bytesize=8, parity="N", stopbits=1
    )
    assert entry.title == "Modbus Gateway (aabbccddeeff-uart0)"


@pytest.mark.asyncio
async def test_async_get_subentry_flow() -> None:
    """The gateway flow declares the device flow of its sub-entries."""
    assert ConfigFlowHandler.async_get_supported_subentry_types(
        MockConfigEntry(domain=DOMAIN)
    ) == {SUBENTRY_TYPE_DEVICE: DeviceSubentryFlowHandler}


@pytest.mark.asyncio
async def test_async_step_user_creates_a_subentry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A device behind the gateway becomes a sub-entry of it."""
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        assert result["type"] == FlowResultType.FORM

        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Device ID: 1 (test)"
    subentries = entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)
    assert len(subentries) == 1
    subentry = subentries[0]
    assert subentry.unique_id == "test-localhost:123:1"
    assert dict(subentry.data) == device_data(1, prefix="test", refresh=10)


@pytest.mark.asyncio
async def test_async_step_user_names_a_device_without_a_prefix(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A device with no prefix is named after its device id alone."""
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        assert result["type"] == FlowResultType.FORM

        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {**DEVICE_INPUT, CONF_PREFIX: ""}
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Device ID: 1"


@pytest.mark.asyncio
async def test_async_step_user_stores_whether_a_device_is_expected_offline(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A device that switches itself off says so, and the setting is kept.

    It is what tells a solar inverter going quiet at dusk apart from a device
    that has fallen off the bus, so it has to survive being stored rather than
    being asked for again on every poll.
    """
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        assert result["type"] == FlowResultType.FORM

        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT | {OPTIONS_EXPECTED_OFFLINE: True}
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.CREATE_ENTRY
    subentry = entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)[0]
    assert dict(subentry.data) == device_data(
        1, prefix="test", refresh=10, expected_offline=True
    )


@pytest.mark.asyncio
async def test_async_step_user_refuses_a_known_device(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """One device is added once: two entries cannot read the same slave id."""
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )

        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {CONF_DEVICE_ID: "device_id_taken"}
    assert len(entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)) == 1


@pytest.mark.asyncio
async def test_async_step_user_keeps_the_same_prefix_apart(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """The prefix is part of the key, so it can tell two devices apart.

    Two devices behind one gateway can have the same slave id and the same YAML
    file; the prefix is what keeps their entity ids apart.
    """
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )

        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], {**DEVICE_INPUT, CONF_PREFIX: "shed"}
        )

    assert {
        sub.unique_id for sub in entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)
    } == {"test-localhost:123:1", "shed-localhost:123:1"}


@pytest.mark.asyncio
async def test_async_step_user_refuses_an_unknown_file(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A file that cannot be read is refused before anything is stored."""
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(side_effect=FileNotFoundError),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {CONF_FILENAME: "file_not_found"}
    assert not entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)


@pytest.mark.asyncio
async def test_async_step_reconfigure_updates_the_subentry(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Changing a device's settings keeps its device where the user put it.

    The prefix and the slave id are in the registry identifiers, so they are
    renamed in place: the device keeps its id, and with it its area, its history
    and the dashboard cards pointing at it.
    """
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "test-localhost:123:1")},
        name="test slave 1",
    )
    device_id = device.id

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )

        subentry_id = entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)[0].subentry_id
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={
                "source": SOURCE_RECONFIGURE,
                "subentry_id": subentry_id,
            },
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reconfigure"

        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {
                **DEVICE_INPUT,
                CONF_DEVICE_ID: 2,
                CONF_PREFIX: "shed",
                OPTIONS_REFRESH: 30,
                OPTIONS_WRITE_FUNCTION: WriteFunction.MULTIPLE.value,
            },
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    subentry = entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)[0]
    assert subentry.unique_id == "shed-localhost:123:2"
    # The title says which device this is in the list of devices behind the
    # gateway, and it is built from the id and the prefix - both of which this
    # reconfigure changed, so the title moves with them.
    assert subentry.title == "Device ID: 2 (shed)"
    assert dict(subentry.data) == device_data(
        2,
        prefix="shed",
        refresh=30,
        write_function=WriteFunction.MULTIPLE.value,
    )

    moved = registry.async_get(device_id)
    assert moved is not None
    assert moved.identifiers == {
        (DOMAIN, "shed-localhost:123:2"),
        (DOMAIN, "shed-localhost:123:2-2"),
    }


@pytest.mark.asyncio
async def test_moving_a_device_renames_the_unique_ids_of_its_entities(
    hass: HomeAssistant,
) -> None:
    """The entities of a moved device follow it.

    Their unique ids carry the prefix and the slave id of the device, so leaving
    them behind would make Home Assistant create a second set of entities and
    leave the first one - with the history in it - behind as dead entries.
    """
    entry = mock_gateway_entry()
    entry.add_to_hass(hass)
    subentry = entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)[0]

    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={
            (DOMAIN, "test-localhost:123:1"),
            (DOMAIN, "test-localhost:123:1-1"),
        },
        name="test slave 1",
    )
    entity_registry = er.async_get(hass)
    entity = entity_registry.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "test-1-firmware_version",
        config_entry=entry,
        device_id=device.id,
        config_subentry_id=subentry.subentry_id,
    )
    entity_id = entity.entity_id

    _async_move_device(
        hass=hass,
        entry=entry,
        subentry=subentry,
        config={
            **get_device_config(entry, subentry),
            CONF_PREFIX: "shed",
            CONF_DEVICE_ID: 2,
        },
    )

    moved = entity_registry.async_get(entity_id)
    assert moved is not None
    assert moved.unique_id == "shed-2-firmware_version"
    assert moved.device_id == device.id


@pytest.mark.asyncio
async def test_async_step_reconfigure_keeps_the_device_where_it_is(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """A reconfigure that changes nothing but the refresh rate moves nothing."""
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={
            (DOMAIN, "test-localhost:123:1"),
            (DOMAIN, "test-localhost:123:1-1"),
        },
        name="test slave 1",
    )

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )

        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={
                "source": SOURCE_RECONFIGURE,
                "subentry_id": entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)[
                    0
                ].subentry_id,
            },
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], {**DEVICE_INPUT, OPTIONS_REFRESH: 45}
        )
        await hass.async_block_till_done()

    unchanged = registry.async_get(device.id)
    assert unchanged is not None
    assert unchanged.identifiers == {
        (DOMAIN, "test-localhost:123:1"),
        (DOMAIN, "test-localhost:123:1-1"),
    }


@pytest.mark.asyncio
async def test_async_step_reconfigure_refuses_the_slave_id_of_another_device(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """A reconfigure cannot move one device onto another."""
    entry = mock_gateway_entry(slave_ids=[])
    entry.add_to_hass(hass)

    with patch(
        "custom_components.modbus_local_gateway.config_flow.create_device_info",
        MagicMock(),
    ):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], DEVICE_INPUT
        )

        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={"source": SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], {**DEVICE_INPUT, CONF_DEVICE_ID: 2}
        )

        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE_DEVICE),
            context={
                "source": SOURCE_RECONFIGURE,
                "subentry_id": entry.get_subentries_of_type(SUBENTRY_TYPE_DEVICE)[
                    0
                ].subentry_id,
            },
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {**DEVICE_INPUT, CONF_DEVICE_ID: 2}
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {CONF_DEVICE_ID: "device_id_taken"}


def test_write_function_must_be_known() -> None:
    """An unknown write function is refused by the form."""
    schema = _device_schema({"test.yaml": "Test Test"})
    with pytest.raises(vol.Invalid):
        schema({**DEVICE_INPUT, OPTIONS_WRITE_FUNCTION: "nonsense"})


def test_write_function_defaults_to_single() -> None:
    """An entry that never chose a write function keeps the one it had."""
    schema = _device_schema({"test.yaml": "Test Test"})
    defaults = {
        str(key.schema): key.default()
        for key in schema.schema
        if key.default is not vol.UNDEFINED
    }
    assert defaults[OPTIONS_WRITE_FUNCTION] == WriteFunction.SINGLE.value


def _translation(name: str) -> dict[str, Any]:
    """Read one of the integration's translation files"""
    path = (
        Path(__file__).parent.parent
        / "custom_components"
        / "modbus_local_gateway"
        / name
    )
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


@pytest.mark.parametrize("name", ["strings.json", "translations/en.json"])
def test_translations_name_the_gateway_and_the_device(name: str) -> None:
    """The two buttons on the integration page say what they add.

    The manifest declares the integration as a device, so a config flow with no
    button of its own falls back to Home Assistant's own "Add device" - which
    left both buttons on the page reading the same thing.
    """
    translations = _translation(name)

    assert translations["config"]["initiate_flow"]["user"] == "Add gateway"
    assert translations["config_subentries"]["device"]["initiate_flow"]["user"] == (
        "Add device"
    )


@pytest.mark.parametrize("name", ["strings.json", "translations/en.json"])
def test_translations_name_the_aux2_fields_and_errors(name: str) -> None:
    """Every field and error the AUX-2 forms can show has words to show.

    Home Assistant renders the key itself for a field or error it has no
    translation for, which is a worse answer than any of these.
    """
    translations = _translation(name)
    steps = translations["config"]["step"]

    assert steps["user"]["data"]["gateway_type"] == "Gateway type"
    assert steps["aux2"]["data"]["proxy_device"] == "Device"
    assert set(steps["aux2_port"]["data"]) == {
        CONF_DEVICE,
        CONF_BAUDRATE,
        CONF_BYTESIZE,
        CONF_PARITY,
        CONF_STOPBITS,
    }
    assert steps["network"]["data"]["host"]

    errors = translations["config"]["error"]
    for key in (
        "no_proxy_ports",
        "serial_support_unavailable",
        "port_busy",
        "cannot_connect",
        "unsupported_settings",
    ):
        assert errors[key]


def test_drop_in_labels_the_framer_types() -> None:
    """The dropdown offers protocol names."""
    selector = _dropdown({
        FramerType.SOCKET.value: "Modbus TCP",
        FramerType.RTU.value: "Modbus RTU over TCP",
    })
    assert selector.config["options"] == [
        {"value": FramerType.SOCKET.value, "label": "Modbus TCP"},
        {"value": FramerType.RTU.value, "label": "Modbus RTU over TCP"},
    ]
