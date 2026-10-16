"""Topics and events still wired by hand in `Daemon`: none since the macros moved into their
module; F1 removes this transition.
"""

from zerknij.core.modules import EventSpec, TopicSpec

UNMIGRATED_TOPICS: tuple[TopicSpec, ...] = ()

UNMIGRATED_EVENTS: tuple[EventSpec, ...] = ()
