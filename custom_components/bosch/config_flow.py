"""Config flow for the Bosch CT200 integration."""

from __future__ import annotations

import asyncio
import base64
import hashlib

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import ACCESS_TOKEN, DEVICE_ID, DOMAIN, GATEWAY, REFRESH_TOKEN, UUID
from .scope import (
    ALL_GROUPS,
    DEFAULT_PRESET,
    OPT_GROUPS,
    OPT_PRESET,
    PRESET_CUSTOM,
    PRESET_OPTIONS,
    PRESETS,
    enabled_groups,
    is_unique_id_excluded,
)
from .exceptions import PointTTransientError

from .const import get_logger  # noqa: E402

_LOGGER = get_logger(__name__)


class BoschFlowHandler(config_entries.ConfigFlow):
    """Handle a Bosch CT200 config flow."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return the options flow (system profile)."""
        return BoschOptionsFlow()

    def __init__(self) -> None:
        """Initialize the OAuth2-only config flow."""
        self._auth_code: str | None = None
        self._code_verifier: str | None = None
        self._pending_access_token: str | None = None
        self._pending_refresh_token: str | None = None
        self._pending_gateways: list[dict] = []
        # NOTE: do not assign self._reauth_entry_id here — modern HA defines it as
        # a read-only property on ConfigFlow that returns self.context["entry_id"].

    def _extract_code_from_input(self, user_input: str) -> str:
        """Extract the authorization code from a pasted redirect URL or raw code."""
        import urllib.parse

        user_input = user_input.strip()
        if not user_input:
            return ""

        if "://" in user_input or user_input.startswith("com.bosch"):
            try:
                params = urllib.parse.parse_qs(urllib.parse.urlsplit(user_input).query)
            except ValueError:
                return ""

            return params.get("code", [""])[0].strip()

        return user_input

    def _map_oauth_exchange_error(self, err: ConfigEntryAuthFailed) -> str:
        """Map token exchange failures to the most specific manual-flow error."""
        message = str(err).strip().casefold()

        if not message:
            return "auth_failed"

        if "cannot connect" in message or "network" in message or "timeout" in message:
            return "network_error"

        if "invalid response" in message or "server" in message:
            return "auth_failed"

        return "invalid_code"

    @staticmethod
    def _map_transient_error(err: PointTTransientError) -> str:
        """Map transient SingleKey ID / PointT failures to a retryable form error."""
        if err.status is None:
            # Network error or timeout: no HTTP answer at all.
            return "network_error"
        # HTTP 429 / 5xx / unexpected answer: the service is temporarily unavailable.
        return "service_unavailable"

    @classmethod
    def _map_request_error(cls, err: Exception) -> str:
        """Map errors of PointT requests made after a successful token POST."""
        if isinstance(err, PointTTransientError):
            return cls._map_transient_error(err)
        if isinstance(err, aiohttp.ClientResponseError):
            if err.status == 429 or err.status >= 500:
                return "service_unavailable"
            return "auth_failed"
        # aiohttp.ClientError (no HTTP answer) or asyncio.TimeoutError
        return "network_error"

    async def _async_tokens_updated(self, access_token: str, refresh_token: str) -> None:
        """Keep the latest confirmed token pair when a temporary client rotates it."""
        self._pending_access_token = access_token
        self._pending_refresh_token = refresh_token

    def _new_client(self, session, device_id: str):
        """Create a temporary client using (and tracking) the current token pair.

        Bosch may rotate the refresh token whenever a client refreshes after a
        401. The callback carries the new pair across the temporary clients of
        this flow, so the entry / reauth result always stores the latest one.
        """
        from .pointt_rest_client import PointTRestClient

        return PointTRestClient(
            session=session,
            device_id=device_id,
            access_token=self._pending_access_token,
            refresh_token=self._pending_refresh_token,
            token_update_callback=self._async_tokens_updated,
        )

    @staticmethod
    def _select_ct200_gateway(gateways: list[dict]) -> dict | None:
        """Select the first CT200/EasyControl gateway from a gateway list."""
        for gateway in gateways:
            if gateway.get("deviceType") == "rrc2":
                return gateway
        return None

    @staticmethod
    def _filter_ct200_gateways(gateways: list[dict]) -> list[dict]:
        """Return only CT200/EasyControl gateways."""
        return [gateway for gateway in gateways if gateway.get("deviceType") == "rrc2"]

    def _filter_unconfigured_gateways(self, gateways: list[dict]) -> list[dict]:
        """Return CT200 gateways that are not already configured."""
        configured_device_ids = {
            entry.data.get(DEVICE_ID)
            for entry in self._async_current_entries()
            if getattr(entry, "data", None)
        }
        return [
            gateway
            for gateway in gateways
            if gateway.get("deviceId") not in configured_device_ids
        ]

    def _show_gateway_selection_form(self, errors: dict[str, str] | None = None):
        """Render the CT200 gateway selection step."""
        options = {
            gateway["deviceId"]: f'Bosch CT200 ({gateway["deviceId"]})'
            for gateway in self._pending_gateways
        }
        return self.async_show_form(
            step_id="select_gateway",
            data_schema=vol.Schema({vol.Required("device_id"): vol.In(options)}),
            errors=errors or {},
        )

    async def _async_create_entry_for_gateway(self, *, session, device_id: str):
        """Fetch device info and create a config entry for a selected gateway.

        Uses the flow's current token pair (self._pending_*), which reflects
        any rotation that happened while talking to PointT.
        """
        client = self._new_client(session, device_id)
        device_info = await client.get_device_info()
        # get_device_info() returns {"uuid": None} when the /gateway/uuid leaf is
        # missing, so `.get("uuid", device_id)` would not fall back. Use the
        # stable PointT gateway ID instead of an empty UUID. Entries that were
        # created with a real UUID are not affected: this only runs when a new
        # entry is created, and their uuid / unique_id stay unchanged.
        uuid = device_info.get("uuid") or device_id

        await self.async_set_unique_id(uuid)
        self._abort_if_unique_id_configured()

        _LOGGER.debug("Adding Bosch OAuth2 entry.")
        return self.async_create_entry(
            title=f"Bosch CT200 ({device_id})",
            data={
                DEVICE_ID: device_id,
                UUID: uuid,
                ACCESS_TOKEN: self._pending_access_token,
                REFRESH_TOKEN: self._pending_refresh_token,
            },
        )

    def _build_code_challenge(self) -> str:
        """Build the PKCE challenge for the current verifier."""
        assert self._code_verifier is not None
        challenge_bytes = hashlib.sha256(self._code_verifier.encode()).digest()
        return base64.urlsafe_b64encode(challenge_bytes).decode().rstrip("=")

    def _show_oauth_browser_form(self, errors: dict[str, str] | None = None):
        """Render the manual browser/code entry step."""
        from .oauth_helper import build_auth_url

        if self._code_verifier is None:
            from .oauth_helper import generate_pkce_pair

            self._code_verifier, code_challenge = generate_pkce_pair()
        else:
            code_challenge = self._build_code_challenge()

        return self.async_show_form(
            step_id="oauth_browser",
            data_schema=vol.Schema({vol.Required("code"): str}),
            errors=errors or {},
            description_placeholders={"auth_url": build_auth_url(code_challenge)},
        )

    async def async_step_user(self, user_input=None):
        """Start the OAuth browser/code flow immediately."""
        return await self.async_step_oauth_browser(user_input)

    async def async_step_oauth_browser(self, user_input=None):
        """Show the OAuth authorization URL and collect the authorization code."""
        if user_input is None:
            return self._show_oauth_browser_form()

        auth_input = user_input.get("code", "").strip()
        if not auth_input:
            return self._show_oauth_browser_form(errors={"code": "no_code"})

        auth_code = self._extract_code_from_input(auth_input)
        if not auth_code:
            return self._show_oauth_browser_form(errors={"code": "no_code"})

        self._auth_code = auth_code
        return await self.async_step_oauth_exchange()

    async def async_step_oauth_exchange(self, user_input=None):
        """Exchange the authorization code for tokens and discover the device."""
        from .pointt_rest_client import exchange_code_for_tokens

        del user_input

        try:
            session = async_get_clientsession(self.hass)
            access_token, refresh_token = await exchange_code_for_tokens(
                session=session,
                code=self._auth_code,
                code_verifier=self._code_verifier,
            )
            self._pending_access_token = access_token
            self._pending_refresh_token = refresh_token

            temp_client = self._new_client(session, "")
            gateways = self._filter_ct200_gateways(await temp_client.get_gateways())
            gateways = self._filter_unconfigured_gateways(gateways)

            if not gateways:
                _LOGGER.error("No CT200 gateways available for this account")
                return self._show_oauth_browser_form(errors={"base": "no_devices"})

            if len(gateways) == 1:
                return await self._async_create_entry_for_gateway(
                    session=session,
                    device_id=gateways[0]["deviceId"],
                )

            self._pending_gateways = gateways
            return self._show_gateway_selection_form()
        except PointTTransientError as err:
            _LOGGER.warning("OAuth setup temporarily failed: %s", err)
            return self._show_oauth_browser_form(
                errors={"base": self._map_transient_error(err)}
            )
        except ConfigEntryAuthFailed as err:
            _LOGGER.error("OAuth token exchange failed: %s", err)
            return self._show_oauth_browser_form(
                errors={"base": self._map_oauth_exchange_error(err)}
            )
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning("PointT request after sign-in failed: %s", err)
            return self._show_oauth_browser_form(
                errors={"base": self._map_request_error(err)}
            )
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Error during OAuth setup: %s", err)
            return self._show_oauth_browser_form(errors={"base": "auth_failed"})

    def _show_reauth_form(self, errors: dict[str, str] | None = None):
        """Render the reauth step (browser/paste flow, distinct step_id)."""
        from .oauth_helper import build_auth_url

        if self._code_verifier is None:
            from .oauth_helper import generate_pkce_pair

            self._code_verifier, code_challenge = generate_pkce_pair()
        else:
            code_challenge = self._build_code_challenge()

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required("code"): str}),
            errors=errors or {},
            description_placeholders={"auth_url": build_auth_url(code_challenge)},
        )

    async def async_step_reauth(self, entry_data):
        """Start the reauth flow when the refresh token is rejected."""
        del entry_data
        # HA's ConfigFlow exposes self._reauth_entry_id as a read-only property that
        # reads from self.context["entry_id"]; nothing to set here.
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Re-run the browser/paste OAuth flow and update the existing entry."""
        from .pointt_rest_client import exchange_code_for_tokens

        if user_input is None:
            return self._show_reauth_form()

        auth_input = user_input.get("code", "").strip()
        if not auth_input:
            return self._show_reauth_form(errors={"code": "no_code"})

        auth_code = self._extract_code_from_input(auth_input)
        if not auth_code:
            return self._show_reauth_form(errors={"code": "no_code"})

        entry = (
            self.hass.config_entries.async_get_entry(self._reauth_entry_id)
            if self._reauth_entry_id
            else None
        )
        if entry is None:
            return self.async_abort(reason="reauth_unknown_entry")

        try:
            session = async_get_clientsession(self.hass)
            access_token, refresh_token = await exchange_code_for_tokens(
                session=session,
                code=auth_code,
                code_verifier=self._code_verifier,
            )

            self._pending_access_token = access_token
            self._pending_refresh_token = refresh_token

            # Verify the new authorization actually covers the configured device.
            temp_client = self._new_client(session, "")
            gateways = await temp_client.get_gateways()
            existing_device_id = entry.data.get(DEVICE_ID)
            if not any(
                gateway.get("deviceId") == existing_device_id
                for gateway in gateways
            ):
                return self._show_reauth_form(
                    errors={"base": "reauth_device_mismatch"}
                )
        except PointTTransientError as err:
            _LOGGER.warning("OAuth reauth temporarily failed: %s", err)
            return self._show_reauth_form(
                errors={"base": self._map_transient_error(err)}
            )
        except ConfigEntryAuthFailed as err:
            _LOGGER.error("OAuth reauth token exchange failed: %s", err)
            return self._show_reauth_form(
                errors={"base": self._map_oauth_exchange_error(err)}
            )
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning("PointT request during reauth failed: %s", err)
            return self._show_reauth_form(
                errors={"base": self._map_request_error(err)}
            )
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Error during OAuth reauth: %s", err)
            return self._show_reauth_form(errors={"base": "auth_failed"})

        self.hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                # Latest confirmed pair (may have rotated during the check).
                ACCESS_TOKEN: self._pending_access_token,
                REFRESH_TOKEN: self._pending_refresh_token,
            },
        )
        # Reload once, also while the entry is loaded: its update listener
        # reloads only on option changes (token rotation must not reload), and
        # HA 2026.12 rejects async_update_reload_and_abort with a listener.
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="reauth_successful")

    async def async_step_select_gateway(self, user_input=None):
        """Select one CT200 gateway when multiple are available."""
        if user_input is None:
            return self._show_gateway_selection_form()

        device_id = user_input.get("device_id")
        matching_gateway = next(
            (gateway for gateway in self._pending_gateways if gateway.get("deviceId") == device_id),
            None,
        )
        if matching_gateway is None:
            return self._show_gateway_selection_form(errors={"base": "invalid_device"})

        session = async_get_clientsession(self.hass)
        try:
            return await self._async_create_entry_for_gateway(
                session=session,
                device_id=device_id,
            )
        except ConfigEntryAuthFailed as err:
            # Confirmed rejection: the pending tokens are useless; start over
            # with a fresh sign-in.
            _LOGGER.error("Bosch rejected the sign-in while loading the CT200: %s", err)
            self._pending_access_token = None
            self._pending_refresh_token = None
            self._pending_gateways = []
            self._code_verifier = None
            return self._show_oauth_browser_form(errors={"base": "auth_failed"})
        except (PointTTransientError, aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning("Reading CT200 device info failed: %s", err)
            return self._show_gateway_selection_form(
                errors={"base": self._map_request_error(err)}
            )


class BoschOptionsFlow(config_entries.OptionsFlow):
    """Entity scope: preset and feature groups.

    Entities of unselected groups are not created and not polled. Saving
    reloads the integration; nothing is written to the Bosch device.
    """

    def __init__(self) -> None:
        """Initialize the flow."""
        self._preset: str | None = None
        self._groups: list[str] = []

    async def async_step_init(self, user_input=None):
        """Choose a preset."""
        if user_input is not None:
            self._preset = user_input[OPT_PRESET]
            return await self.async_step_groups()

        current = dict(self.config_entry.options).get(OPT_PRESET, DEFAULT_PRESET)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(OPT_PRESET, default=current): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=PRESET_OPTIONS,
                            translation_key=OPT_PRESET,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            description_placeholders={"detected_dhw": self._detected_dhw_system()},
        )

    async def async_step_groups(self, user_input=None):
        """Adjust the feature groups pre-selected by the preset."""
        if user_input is not None:
            self._groups = [g for g in ALL_GROUPS if g in user_input.get(OPT_GROUPS, [])]
            if sorted(self._groups) != sorted(PRESETS.get(self._preset, [])):
                self._preset = PRESET_CUSTOM
            return await self.async_step_confirm()

        options = dict(self.config_entry.options)
        if self._preset == PRESET_CUSTOM:
            default = sorted(enabled_groups(options))
        else:
            default = list(PRESETS[self._preset])
        return self.async_show_form(
            step_id="groups",
            data_schema=vol.Schema(
                {
                    vol.Optional(OPT_GROUPS, default=default): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=ALL_GROUPS,
                            translation_key=OPT_GROUPS,
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_confirm(self, user_input=None):
        """Show what the selection removes or adds before saving."""
        new_options = {OPT_PRESET: self._preset, OPT_GROUPS: self._groups}
        if user_input is not None:
            return self.async_create_entry(data=new_options)
        removed, added = self._preview(new_options)
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "removed": "\n".join(f"- `{entity_id}`" for entity_id in removed) or "–",
                "added": ", ".join(added) or "–",
            },
        )

    def _preview(self, new_options: dict) -> tuple[list[str], list[str]]:
        """(entity IDs that will be removed, groups that will be added).

        Computed from the entity registry alone, so it also works while the
        integration is not loaded.
        """
        old_groups = enabled_groups(dict(self.config_entry.options))
        new_groups = enabled_groups(new_options)
        added = [g for g in ALL_GROUPS if g in new_groups - old_groups]
        # Same fallback as the setup repair for entries without a UUID.
        uuid = self.config_entry.data.get(UUID) or self.config_entry.data.get(DEVICE_ID)
        if not uuid:
            return [], added
        registry = er.async_get(self.hass)
        removed = sorted(
            entry.entity_id
            for entry in er.async_entries_for_config_entry(registry, self.config_entry.entry_id)
            if is_unique_id_excluded(uuid, entry.unique_id, new_options)
        )
        return removed, added

    def _runtime_data(self) -> dict:
        data = self.hass.data.get(DOMAIN, {}).get(self.config_entry.data.get(UUID), {})
        return data if isinstance(data, dict) else {}

    def _detected_dhw_system(self) -> str:
        """Fresh hotWaterSystem as reported by the CT200 ('–' if unknown/stale)."""
        gateway = self._runtime_data().get(GATEWAY)
        if gateway is None:
            return "–"
        values = []
        for dhw in gateway.dhw_circuits:
            source = dhw.source_path("hot_water_system")
            if source and gateway.is_path_fresh(source) and dhw.hot_water_system:
                values.append(str(dhw.hot_water_system))
        return ", ".join(values) or "–"


config_entries.HANDLERS.register(DOMAIN)(BoschFlowHandler)
