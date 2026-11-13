"""Manifest of the Google module, asserted field by field."""

import argparse
import typing

from zerknij.contracts.browser import MEET_JOIN, URL_OPENER
from zerknij.core.modules import DefaultPlacement, EventSpec, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.google import (
    GOOGLE_SECTION,
    MODULE,
    _calendar_count,
    _chat_count,
    _tasks_count,
)
from zerknij.modules.google.calendar import CalendarData
from zerknij.modules.google.chat import ChatData
from zerknij.modules.google.config import GoogleAccountName, GoogleSection
from zerknij.modules.google.login import run_auth_google
from zerknij.modules.google.tasks import TasksData


def test_manifest() -> None:
    assert MODULE.id == "google"
    assert MODULE.name == "Google"
    assert MODULE.section is GOOGLE_SECTION
    assert GOOGLE_SECTION.id == "google"
    assert GOOGLE_SECTION.model is GoogleSection
    assert GOOGLE_SECTION.default_enabled is False
    assert GOOGLE_SECTION.secrets_model is None
    assert MODULE.topics == (
        TopicSpec("calendar", CalendarData, lock="counter", count=_calendar_count),
        TopicSpec("chat", ChatData, lock="counter", count=_chat_count),
        TopicSpec("tasks", TasksData, lock="counter", count=_tasks_count),
    )
    assert MODULE.events == (EventSpec("meeting.soon", frozenset({"starts_in_s"})),)
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == (URL_OPENER,)
    assert MODULE.optional_requires == (MEET_JOIN,)
    [command] = MODULE.commands
    assert (command.name, command.parent) == ("google", "auth")
    assert command.help == "zgoda OAuth konta Google i zapis tokenu"
    assert command.run is run_auth_google


def test_auth_command_takes_an_account_from_the_account_names() -> None:
    [command] = MODULE.commands
    parser = argparse.ArgumentParser()
    command.configure(parser)
    [account] = [action for action in parser._actions if action.dest == "account"]
    assert account.required is True
    assert list(account.choices or ()) == list(typing.get_args(GoogleAccountName))
    assert list(account.choices or ()) == ["work", "private"]


def test_counters() -> None:
    # N from `data`, i.e. after lists are trimmed to `api.max_items`.
    assert _calendar_count({"events": [{}, {}], "next_id": None}) == 2
    assert _chat_count({"unread_total": 7, "spaces": [{}]}) == 7
    assert _tasks_count({"tasks": [{}, {}, {}]}) == 3


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


def test_manifest_widgets() -> None:
    assert [
        (w.type, w.topics({}), w.min_size, w.max_size, w.options, w.defaults)
        for w in MODULE.widgets
    ] == [
        ("meeting_next", ("calendar",), (3, 2), (6, 2), None, (DefaultPlacement("start", 0),)),
        ("meetings_today", ("calendar",), (3, 2), (6, 4), None, (DefaultPlacement("start", 1),)),
        ("tasks", ("tasks",), (2, 3), (6, 4), None, (DefaultPlacement("work", 2),)),
    ]
