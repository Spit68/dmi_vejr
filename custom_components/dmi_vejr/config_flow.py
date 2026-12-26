"""One integration, one device per selected DMI location."""
import logging
from uuid import uuid4

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DOMAIN, NAME
from .cities import SELECTED, catalogue, change, label, read

_LOGGER = logging.getLogger(__name__)
ERRORS = (OSError, ValueError, KeyError, TypeError, aiohttp.ClientError)

def dropdown(cities):
    options = [{"label": label(city), "value": code} for code, city in cities.items()]
    return vol.Schema({
        vol.Required("city_id"): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=options,
                mode=selector.SelectSelectorMode.DROPDOWN
            )
        )
    })

class CitySteps:
    _available = None

    async def async_step_search(self, user_input=None):
        return await self.async_step_choose(user_input)

    async def async_step_choose(self, user_input=None):
        errors = {}

        if self._available is None:
            try:
                cities = await catalogue(self.hass)
                selected = await self.hass.async_add_executor_job(
                    read, SELECTED
                )
            except ERRORS:
                _LOGGER.exception("Cannot load city lists")
                return self.async_abort(reason="load_failed")

            grouped = {}

            for city in sorted(
                cities.values(),
                key=lambda c: label(c).casefold()
            ):
                if city["id"] not in selected:
                    grouped.setdefault(label(city), []).append(city)

            self._available = {
                name if len(group) == 1 else f"{name} [{city['id']}]": city
                for name, group in grouped.items()
                for city in group
            }

            if not self._available:
                return self.async_abort(reason="duplicate")

        if user_input is not None:
            city = self._available.get(user_input.get("city_id"))

            if city is None:
                errors["city_id"] = "choose_city"
            else:
                try:
                    if not await change(
                        self.hass,
                        additions={city["id"]: city}
                    ):
                        return self.async_abort(reason="duplicate")
                except ERRORS:
                    _LOGGER.exception("Cannot save city")
                    return self.async_abort(reason="save_failed")

                return self.finish()

        return self.async_show_form(
            step_id="choose",
            data_schema=vol.Schema({
                vol.Optional("city_id"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(self._available),
                        multiple=False,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN
                    )
                )
            }),
            errors=errors
        )

class ConfigFlow(CitySteps, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return await self.async_step_search(user_input)

    def finish(self):
        return self.async_create_entry(title=NAME, data={})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return CityOptions()

class CityOptions(CitySteps, config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        try:
            self._selected = await self.hass.async_add_executor_job(read, SELECTED)
        except ERRORS:
            _LOGGER.exception("Cannot read selected cities")
            return self.async_abort(reason="load_failed")
        if not self._selected:
            return await self.async_step_search()
        return self.async_show_menu(step_id="init", menu_options=["search", "remove"])

    async def async_step_remove(self, user_input=None):
        if user_input is not None:
            code = user_input["city_id"]
            if code not in self._selected:
                return self.async_abort(reason="invalid_city")
            try:
                await change(self.hass, remove=code)
            except ERRORS:
                _LOGGER.exception("Cannot remove city")
                return self.async_abort(reason="save_failed")
            return self.finish()
        return self.async_show_form(step_id="remove", data_schema=dropdown(self._selected))

    def finish(self):
        # The city data live in byer.json. Signal a change for automatic reload.
        return self.async_create_entry(title="", data={"revision": uuid4().hex})
