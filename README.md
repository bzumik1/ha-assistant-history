# Assistant History for Home Assistant

The **Assistant History** integration lets the voice assistant of Home Assistant answer questions about the past of your home.
Without it, the assistant only knows what your home is like right now.
It reads the records that Home Assistant already has, it cannot change anything, and it needs no external service.

## Use cases

- Ask *“When was the garage last open?”* or *“How long was the bedroom window open last night?”*
- Ask *“Who turned on the kitchen light?”* and learn whether it was a person or an automation.
- Ask *“How cold was it outside last night?”*, *“When was it last below minus ten?”* or *“Which room was the coldest?”*
- Ask *“How much electricity did we use yesterday?”* or *“Did we use more this month than last month?”*
- Ask *“What happened at home while we were away?”*
- Ask *“Was the light in the living room on at ten in the evening?”*

## Prerequisites

- Home Assistant 2026.12 or newer with the [Recorder](https://www.home-assistant.io/integrations/recorder/) integration, which is part of the default configuration.
- A voice assistant whose conversation agent is a large language model, such as Google Gemini, OpenAI or Anthropic, with **Device control** selected under **AI tools** in the settings of the agent.
- The entities that you want to ask about are [exposed](https://www.home-assistant.io/voice_control/voice_remote_expose_devices/) to the assistant.

## Languages

You can ask in every language that your language model understands.
The model turns the question into a search with a name, a time and other filters, so the integration never has to recognize words of any language.
Names are compared without case and diacritics and with some tolerance to their endings, in any script, and states can be named as in Home Assistant, in the language of your home or in English.

The texts in the settings of Home Assistant are in English and Czech. Other languages show the English ones.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=bzumik1&repository=ha-assistant-history&category=integration)

1. Select the button above to open this repository in the Marketplace of your Home Assistant. If the Marketplace does not know the repository yet, it offers to add it as a custom repository first, which needs a GitHub connection.
2. Select **Install**.
3. Restart Home Assistant if the Marketplace asks you to.
<!-- ha-marketplace:exclude-end -->

## Setup

[![Open your Home Assistant instance and start setting up the Assistant History integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=assistant_history)

The integration asks for no settings. Select **Turn on the history**.
Every conversation agent with **Device control** turned on can then look into the history.
To try it, ask when a light was last on.

## What you can ask

The integration gives the agent one tool, **Get history**. The agent chooses what to search for:

| What | Possibilities |
| --- | --- |
| Which entities | One entity by its name, everything in an area or on a floor, a kind of entity such as lights or people, a device class such as windows or temperatures, or the whole home |
| When | Today, yesterday, the day before yesterday, last night, a day of the week, this or last week, month or year, last weekend, the last hours, any dates and times, or one moment. Without a time, all records are searched. |
| States | Only the times when something was open, on, away, playing and so on, or when a number was above or below a limit |
| Attributes | Instead of the state, for example the set temperature of a thermostat, when it really heated, the brightness of a light or what a media player played |
| Comparison | Every hour, day, week, month or year separately |

The answer depends on what the entity is:

| Entity | What the assistant learns |
| --- | --- |
| Lights, doors, people, media players and others with states | How many times each state began, how long it lasted in total, when it last was, and the changes with who or what caused them |
| Temperatures and other measurements | The lowest and the highest value with their times, the average, and the value at the beginning and at the end |
| Energy, water, gas and other meters | How much was used |
| Doorbells, buttons and scenes | How many times and when it happened |

### Examples

| You say | What the agent searches for |
| --- | --- |
| *“When was the garage last open?”* | The garage door, state open, all records |
| *“How many times did someone open the front door yesterday?”* | The front door, yesterday |
| *“When was it last below minus ten outside?”* | The outdoor temperature, below −10, all records |
| *“On which day last week did we use the most electricity?”* | The electricity meter, last week, by day |
| *“Was anyone at home on Friday at noon?”* | People, one moment |
| *“What did we watch yesterday?”* | The TV, yesterday, the attribute with the title |

## Options

Go to **Settings** > **Devices & services** > **Assistant History** and select **Configure**.

| Option | Description |
| --- | --- |
| Say who or what caused a change | Whether the assistant learns which person, automation, script or other exposed entity changed something. On by default. |
| Additional statistics | Statistics without an entity, such as those that an energy supplier adds, that the assistant can look into as well. None by default. |

## How far back it sees

Home Assistant keeps two kinds of records, and the integration uses the one that knows more about the question:

- **States** with every change are kept for 10 days by default. You can change that with [`purge_keep_days`](https://www.home-assistant.io/integrations/recorder/#purge_keep_days).
- **Long-term statistics** of measurements and meters are kept forever, one record per hour.

So the assistant can tell you how cold it was last January, but not when you turned on a light a month ago.
When the records do not reach far enough, it is told to say so.

## Privacy

- The assistant only sees entities that are exposed to it. When you stop exposing an entity, it no longer sees its past either.
- The history is shared. Everyone who can talk to the assistant, including children and guests, can ask when somebody left or came home, if people are exposed, and who changed something. Turn off **Say who or what caused a change** if you do not want the latter.
- The language model works with the answers, so its provider receives the part of the history that the agent looks up. If your agent runs locally, nothing leaves your home.
- The integration stores nothing itself.
- Diagnostics contain no names and no history.

## Data updates

The integration does not poll and has no entities.
It reads the database of the recorder when the assistant asks, and adds the current states, so a change from a second ago is included.

## Limits

| What | Limit |
| --- | --- |
| Entities searched at once | 150 |
| Entities with their own list of changes | 3. With more, the changes of all are in one list. |
| Listed changes | The last 25 of one entity, 12 of each of two or three, and 40 of more entities. The counts and the total times include all changes. |
| Whole home without a time | The last 24 hours |
| Attributes | The last 31 days of the searched time |
| Search for a limit without a time, such as the last frost | One year |
| Separate hours, days and so on | 62. With more, longer parts are used, such as weeks instead of days. |

## Known limitations

- A language model decides what to search for and how to say the answer, so it sometimes makes a mistake. Smaller models make more of them.
- Interruptions of up to five minutes, such as a restart of Home Assistant, do not count as a change if the state is the same afterwards. The time of longer ones is left out of the total time.
- Who caused a change is known only for changes made in Home Assistant by a signed-in person, an automation, a script or another entity. A wall switch, a remote control or a voice command often has no known cause.
- When the statistics are used, the times of the lowest and the highest value are exact to an hour, and only whole hours are compared with a limit.
- Entities that the recorder [excludes](https://www.home-assistant.io/integrations/recorder/#configure-filter) have no history. The assistant says so.
- When a state lasts longer than the records reach, the assistant knows only that it began before them.
- Who caused a change is read with a part of the [Logbook](https://www.home-assistant.io/integrations/logbook/) integration that is not documented for other integrations, so a new version of Home Assistant can change it. The tests of this repository run every week with the newest stable and beta version of Home Assistant to find out early.

## Troubleshooting

### The assistant says that it has no access to the history

1. Go to **Settings** > **Devices & services** and check that **Assistant History** is set up and loaded.
2. Open the settings of the conversation agent and check that **Device control** is selected under **AI tools**.
3. Start a new conversation. An older one can still go by what the assistant said before.

### The assistant does not find an entity

Check in **Settings** > **Voice assistants** > **Expose** that the entity is exposed.
If you call it by another name than Home Assistant does, add that name to its aliases.

### Statistics chosen for the assistant no longer exist

This repair issue appears when a statistic that you chose in the options was deleted or renamed.
Open the [options](#options) and remove it, or choose another one.

### Diagnostics

To report a problem, download the diagnostics: go to **Settings** > **Devices & services** > **Assistant History**, select the three dots menu and then **Download diagnostics**.
They contain the options, the settings of the recorder, how far back the records reach and the number of exposed entities.

## Quality

The integration follows all the rules of the [integration quality scale](https://contributors.home-assistant.io/core/quality-scale/) of Home Assistant up to the **Platinum** tier, or is exempt from those that do not apply to it. The state of every rule is in [`quality_scale.yaml`](https://github.com/bzumik1/ha-assistant-history/blob/main/custom_components/assistant_history/quality_scale.yaml).
This is an assessment by the author. The Home Assistant project reviews and awards tiers only to the integrations that are part of Home Assistant, so Home Assistant shows this one as a custom integration.

## Development

```shell
uv sync --group test
uv run pytest -n auto
```

## Removing the integration

1. Go to **Settings** > **Devices & services** and select **Assistant History**.
2. Select the three dots menu and then **Delete**.

The records of Home Assistant stay as they are.
