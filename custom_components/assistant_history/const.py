"""Constants for the Assistant History integration."""

from datetime import timedelta

DOMAIN = "assistant_history"
GET_HISTORY = f"{DOMAIN}__GetHistory"

CONF_CAUSES = "causes"
DEFAULT_CAUSES = True
CONF_STATISTICS = "statistics"

DEFAULT_HOME_SPAN = timedelta(hours=24)
MAX_STATISTICS_SEARCH = timedelta(days=366)
MAX_ATTRIBUTE_SPAN = timedelta(days=31)

REACH = timedelta(days=7)
MAX_ROWS = 100_000
MAX_ROWS_PER_ENTITY = 20_000
MAX_ENTITIES = 150
MAX_DETAILED_ENTITIES = 3
MAX_LISTED_ENTITIES = 40
MAX_CHANGES = 25
MAX_CHANGES_OF_MORE = 12
MAX_HOME_CHANGES = 40
MAX_LISTED_STATES = 12
MAX_BUCKETS = 62
MAX_SUGGESTIONS = 25

ISSUE_MISSING_STATISTICS = "missing_statistics"
