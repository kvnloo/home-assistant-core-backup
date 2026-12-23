"""Test setting up the Rainforest Eagle integration."""

from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.core import HomeAssistant

DEVICE_QUERY = """
<Device>
  <DeviceDetails><ConnectionStatus>Connected</ConnectionStatus></DeviceDetails>
  <Components><Component><Variables>
    <Variable>
      <Name>zigbee:InstantaneousDemand</Name><Value>1.152000</Value>
    </Variable>
    <Variable>
      <Name>zigbee:CurrentSummationDelivered</Name><Value>45251.285000</Value>
    </Variable>
  </Variables></Component></Components>
</Device>
"""


async def test_setup_https(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry_200: MockConfigEntry,
) -> None:
    """Test an existing entry loads from a gateway that only answers over HTTPS."""
    aioclient_mock.post("https://192.168.1.55/cgi-bin/post_manager", text=DEVICE_QUERY)

    assert await hass.config_entries.async_setup(config_entry_200.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.eagle_200_power_demand").state == "1.152000"
