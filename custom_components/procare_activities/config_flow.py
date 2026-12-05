"""Config flow for Procare Activities."""
import logging
from uuid import uuid4
import voluptuous as vol
import aiohttp

from homeassistant import config_entries
from homeassistant.helpers import selector
from homeassistant.core import callback
from homeassistant.const import CONF_USERNAME, CONF_PASSWORD

from .const import DOMAIN, CONF_SCHOOL_NAME, CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL
from .api import ProcareApi, ProcareApiError, ProcareAuthError, ProcareNoChildrenError

_LOGGER = logging.getLogger(__name__)

class ProcareConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Procare Activities."""

    VERSION = 1
    CONNECTION_CLASS = config_entries.CONN_CLASS_CLOUD_POLL

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BottleOptions()

    def __init__(self):
        """Initialize the config flow."""
        self._kids = []
        self._user_input = {}

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors = {}
        if user_input is not None:
            self._user_input = user_input
            session = aiohttp.ClientSession()
            school_name = user_input.get(CONF_SCHOOL_NAME)
            api = ProcareApi(
                session,
                user_input[CONF_USERNAME],
                user_input[CONF_PASSWORD],
                school_name,
            )
            
            try:
                await api.async_login()
                self._kids = await api.async_get_kids()
                await session.close()
                return await self.async_step_select_kid()

            except ProcareAuthError:
                errors["base"] = "invalid_auth"
            except ProcareNoChildrenError:
                errors["base"] = "no_children_found"
            except ProcareApiError:
                _LOGGER.exception("Cannot connect to Procare")
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            
            await session.close()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(CONF_SCHOOL_NAME): str,
                vol.Optional(CONF_UPDATE_INTERVAL, default=DEFAULT_UPDATE_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=5, max=120)
                ),
            }),
            errors=errors,
        )

    async def async_step_select_kid(self, user_input=None):
        """Handle the step to select a child."""

        # I'm so incredibly sleepy >..>  
        if user_input is not None:
            kid_id = user_input["kid"]
            kid_name = next((k["name"] for k in self._kids if k["id"] == kid_id), "Unknown Child")

            await self.async_set_unique_id(kid_id)
            self._abort_if_unique_id_configured()
            
            data = {
                "username": self._user_input[CONF_USERNAME],
                "password": self._user_input[CONF_PASSWORD],
                "kid_id": kid_id,
                "kid_name": kid_name,
            }
            if self._user_input.get(CONF_SCHOOL_NAME):
                data[CONF_SCHOOL_NAME] = self._user_input[CONF_SCHOOL_NAME]
            if CONF_UPDATE_INTERVAL in self._user_input:
                data[CONF_UPDATE_INTERVAL] = self._user_input[CONF_UPDATE_INTERVAL]

            return self.async_create_entry(
                title=f"{kid_name} Activities",
                data=data,
            )

        return self.async_show_form(
            step_id="select_kid",
            data_schema=vol.Schema({
                vol.Required("kid"): vol.In({k["id"]: k["name"] for k in self._kids}),
            }),
        )



class BottleOptions(config_entries.OptionsFlow):
    """Map this Procare child to a Huckleberry child device."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            previous = self.config_entry.options
            if user_input.get("huckleberry_device") != previous.get("huckleberry_device") or user_input.get("dry_run") != previous.get("dry_run"):
                user_input["generation"] = uuid4().hex
            else:
                user_input["generation"] = previous.get("generation")
            return self.async_create_entry(title="", data=user_input)
        options = self.config_entry.options
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            vol.Optional("huckleberry_device", description={
                "suggested_value": options.get("huckleberry_device")
            }): selector.DeviceSelector(selector.DeviceSelectorConfig(integration="huckleberry")),
            vol.Required("dry_run", default=options.get("dry_run", True)): bool,
        }))
