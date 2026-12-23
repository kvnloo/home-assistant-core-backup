"""Rainforest data."""

import asyncio
from collections.abc import Awaitable, Callable
import logging
from xml.parsers.expat import ExpatError

import aioeagle
import aiohttp
from eagle100 import Eagle as Eagle100Reader
from requests.exceptions import ConnectionError as ConnectError, HTTPError, Timeout

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import aiohttp_client

from .const import TYPE_EAGLE_100, TYPE_EAGLE_200

_LOGGER = logging.getLogger(__name__)

# Older gateways may silently drop HTTPS traffic, so don't wait long for them.
HTTPS_ATTEMPT_TIMEOUT = 10
REQUEST_TIMEOUT = 30

UPDATE_100_ERRORS = (ConnectError, HTTPError, Timeout)


class RainforestError(HomeAssistantError):
    """Base error."""


class CannotConnect(RainforestError):
    """Error to indicate a request failed."""


class InvalidAuth(RainforestError):
    """Error to indicate bad auth."""


async def async_request_hub[_T](
    hass: HomeAssistant,
    cloud_id: str,
    install_code: str,
    host: str,
    request: Callable[[aioeagle.EagleHub], Awaitable[_T]],
) -> _T:
    """Run a request over HTTPS, falling back to HTTP.

    The EAGLE 3 only answers over HTTPS, with a self-signed certificate. Its
    HTTP port redirects to an address that is usually unreachable, so trying
    HTTP first would hang until the timeout.
    """
    hub = aioeagle.EagleHub(
        aiohttp_client.async_get_clientsession(hass, verify_ssl=False),
        cloud_id,
        install_code,
        host=host,
        protocol="https",
    )
    try:
        async with asyncio.timeout(HTTPS_ATTEMPT_TIMEOUT):
            return await request(hub)
    except (KeyError, ExpatError, TimeoutError, aiohttp.ClientError) as err:
        _LOGGER.debug("HTTPS request to %s failed, trying HTTP: %r", host, err)

    hub = aioeagle.EagleHub(
        aiohttp_client.async_get_clientsession(hass), cloud_id, install_code, host=host
    )
    async with asyncio.timeout(REQUEST_TIMEOUT):
        return await request(hub)


async def async_get_type(
    hass, cloud_id, install_code, host, required_hardware_address: str | None = None
):
    """Try API call 'get_network_info' to see if target is Eagle-100 or Eagle-200."""
    try:
        meters = await async_request_hub(
            hass, cloud_id, install_code, host, lambda hub: hub.get_device_list()
        )
    except aioeagle.BadAuth as err:
        raise InvalidAuth from err
    except TimeoutError as err:
        raise CannotConnect from err
    except KeyError, aiohttp.ClientError:
        # This can happen if it's an eagle-100
        meters = None

    if meters is not None:
        hardware_address = next(
            (
                meter.hardware_address
                for meter in meters
                if getattr(meter, "connection_status", None) == "Connected"
                and (
                    required_hardware_address is None
                    or meter.hardware_address == required_hardware_address
                )
            ),
            None,
        )
        return TYPE_EAGLE_200, hardware_address

    reader = Eagle100Reader(cloud_id, install_code, host)

    try:
        response = await hass.async_add_executor_job(reader.get_network_info)
    except ValueError as err:
        # This could be invalid auth because it doesn't check
        # 401 and tries to read JSON.
        raise InvalidAuth from err
    except UPDATE_100_ERRORS as error:
        _LOGGER.error("Failed to connect during setup: %s", error)
        raise CannotConnect from error

    # Branch to test if target is Legacy Model
    if (
        "NetworkInfo" in response
        and response["NetworkInfo"].get("ModelId") == "Z109-EAGLE"
    ):
        return TYPE_EAGLE_100, None

    return None, None
