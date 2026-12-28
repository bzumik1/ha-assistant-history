"""Config flow for the Assistant History integration."""

from typing import Any, override

import probatio

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.recorder import async_migration_in_progress
from homeassistant.helpers.selector import (
    BooleanSelector,
    StatisticSelector,
    StatisticSelectorConfig,
)

from . import AssistantHistoryConfigEntry
from .const import CONF_CAUSES, CONF_STATISTICS, DEFAULT_CAUSES, DOMAIN

TITLE = "Assistant history"
TITLES = {"cs": "Historie pro asistenta"}
OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_CAUSES, default=DEFAULT_CAUSES): BooleanSelector(),
        probatio.Optional(CONF_STATISTICS): StatisticSelector(
            StatisticSelectorConfig(multiple=True)
        ),
    }
)


class AssistantHistoryConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Assistant History."""

    @staticmethod
    @callback
    @override
    def async_get_options_flow(
        config_entry: AssistantHistoryConfigEntry,
    ) -> OptionsFlowWithReload:
        """Create the options flow."""
        return AssistantHistoryOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the setup after checking that the history can be read."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not async_migration_in_progress(self.hass):
                title = TITLES.get(self.hass.config.language, TITLE)
                return self.async_create_entry(title=title, data={})
            errors["base"] = "migration_in_progress"
        return self.async_show_form(step_id="user", errors=errors)


class AssistantHistoryOptionsFlow(OptionsFlowWithReload):
    """Handle the options of Assistant History."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
