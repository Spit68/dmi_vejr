"""One integration, one device per selected DMI location."""
import logging
from uuid import uuid4

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers import entity_registry as er
from .source import VALUES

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
    _city = None
    _adding = False    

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
                self._city = city
                self._adding = True
                return await self.async_step_sensor_values()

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
        
    async def async_step_sensor_values(self, user_input=None):
        code = self._city["id"]

        if user_input is not None:
            if self._adding:
                try:
                    if not await change(self.hass, additions={code: self._city}):
                        return self.async_abort(reason="duplicate")
                except ERRORS:
                    _LOGGER.exception("Cannot save city")
                    return self.async_abort(reason="save_failed")
            return self.finish(code, user_input)

        fields = {}
        for key, (_, _, _, classes) in VALUES.items():
            if classes == []:
                continue

            exclude = self.own_entities()
            if key == "uv_index":
                # UV sensors have no device class, so hide all that have one
                exclude = exclude + [
                    state.entity_id
                    for state in self.hass.states.async_all("sensor")
                    if state.attributes.get("device_class")
                ]

            config = {"domain": "sensor", "exclude_entities": exclude}
            if classes:
                config["device_class"] = classes

            fields[vol.Optional(key)] = selector.EntitySelector(
                selector.EntitySelectorConfig(**config)
            )

        schema = vol.Schema(fields)

        return self.async_show_form(
            step_id="sensor_values",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.current_sensors(code)
            )
        )        

class ConfigFlow(CitySteps, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return await self.async_step_search(user_input)

    def own_entities(self):
        return []

    def current_sensors(self, code):
        return {}

    def finish(self, code, sensors):
        return self.async_create_entry(
            title=NAME, data={}, options={"sensors": {code: sensors}}
        )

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
        return self.async_show_menu(step_id="init", menu_options=["search", "remove", "sensors"])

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

    async def async_step_sensors(self, user_input=None):
        if user_input is not None:
            self._city = self._selected.get(user_input["city_id"])
            if self._city is None:
                return self.async_abort(reason="invalid_city")
            self._adding = False
            return await self.async_step_sensor_values()
        return self.async_show_form(step_id="sensors", data_schema=dropdown(self._selected))

    def own_entities(self):
        # Do not offer the integration's own sensors
        registry = er.async_get(self.hass)
        return [
            entity.entity_id
            for entity in er.async_entries_for_config_entry(
                registry, self.config_entry.entry_id
            )
        ]

    def current_sensors(self, code):
        return self.config_entry.options.get("sensors", {}).get(code, {})

    def finish(self, code=None, sensors=None):
        options = dict(self.config_entry.options)
        if code is not None:
            options["sensors"] = {**options.get("sensors", {}), code: sensors}
        # A new revision triggers the automatic reload
        options["revision"] = uuid4().hex
        return self.async_create_entry(title="", data=options)
