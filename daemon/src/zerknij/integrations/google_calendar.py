"""Google Calendar client (spec §7.8): the list of events of the primary calendar."""

from datetime import UTC, datetime
from typing import Any

import httpx

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.integrations.google_account import GoogleAccount
from zerknij.integrations.google_auth import SCOPE_CALENDAR
from zerknij.integrations.google_http import google_json

EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
SERVICE = "Google Calendar"
# We do not fetch further pages: the first 50 by start time cover the nearest meetings.
MAX_RESULTS = 50


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class CalendarClient:
    def __init__(self, http: httpx.AsyncClient, account: GoogleAccount) -> None:
        self._http = http
        self._account = account

    async def events(self, time_min: datetime, time_max: datetime) -> dict[str, Any]:
        params: dict[str, str | int] = {
            "timeMin": _utc(time_min),
            "timeMax": _utc(time_max),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": MAX_RESULTS,
        }
        body = await google_json(
            self._http,
            self._account,
            EVENTS_URL,
            service=SERVICE,
            scopes=(SCOPE_CALENDAR,),
            params=params,
        )
        if not isinstance(body, dict):
            raise SourceFailure(
                ErrorKind.INTERNAL,
                f"{SERVICE}: nieoczekiwany kształt odpowiedzi ({type(body).__name__})",
            )
        return body
