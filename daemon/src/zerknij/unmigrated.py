"""Topics and events still wired by hand in `Daemon`; plan 2 moves each into its module."""

from zerknij.core.modules import EventSpec, TopicSpec
from zerknij.macros.model import MacrosData

# A counter computes N for `data: {count: N}` outside the `active` state (spec §6). A topic that is
# neither visible nor a counter is hidden entirely (fail-closed).
UNMIGRATED_TOPICS: tuple[TopicSpec, ...] = (
    # M7 (desktop)
    TopicSpec("macros", MacrosData),
)

UNMIGRATED_EVENTS: tuple[EventSpec, ...] = (EventSpec("macro.finished", frozenset({"id", "ok"})),)
