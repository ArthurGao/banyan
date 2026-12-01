"""Background work while a role's model is out of reach (design §7.1, provider `aicli`).

A role on the owner's subscription answers only while `liteaicli connect` runs on their computer.
When it does not, or the subscription's daily limit is reached, a job is not failing: it pauses
without spending an attempt, for as long as it takes (owner decision 2026-11-30). The connector
coming back makes the offline-paused jobs due at once (`watch`); the retry delay is only a
backstop, long enough that a database that scales to zero (Neon) stays asleep meanwhile.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from banyan.jobs import JobQueue, RetryLater
from banyan.jobs.runner import Activity, sleep_or_stop
from banyan.llm import Role, Unavailable

log = logging.getLogger("banyan.worker")

# A pause's reason is stored as the job's `last_error` and is a tag, not prose: a reconnect wakes
# the jobs whose `last_error` is exactly OFFLINE_REASON. Do not reword it.
OFFLINE_REASON = "paused: the subscription connector is offline"
OVER_LIMIT_REASON = "paused: the subscription's daily limit is reached"
OFFLINE_RETRY_S = 6 * 3600.0
BUSY_REASON = "paused: the subscription is busy with other calls"
BUSY_RETRY_S = 30.0  # lite-aicli's slots free up as soon as the calls in them end
# The daily limit resets at the connector's local midnight, which the server cannot see: its own
# local midnight, at most this far away.
OVER_LIMIT_MAX_S = 6 * 3600.0
WATCH_EVERY_S = 5.0
RETRY_FIRST_S, RETRY_MAX_S = 1.0, 60.0  # the watcher's backoff after an error


def _until_midnight_s(now: datetime) -> float:
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return min((midnight - now).total_seconds(), OVER_LIMIT_MAX_S)


@dataclass(frozen=True)
class Policy:
    reason: str
    retry_after_s: Callable[[datetime], float]


POLICIES: dict[Unavailable, Policy] = {
    "connector_offline": Policy(OFFLINE_REASON, lambda now: OFFLINE_RETRY_S),
    "over_limit": Policy(OVER_LIMIT_REASON, _until_midnight_s),
    "busy": Policy(BUSY_REASON, lambda now: BUSY_RETRY_S),
}


def retry_after_s(unavailable: Unavailable, now: datetime | None = None) -> float:
    return POLICIES[unavailable].retry_after_s(now or datetime.now().astimezone())


def pause(unavailable: Unavailable) -> RetryLater:
    return RetryLater(POLICIES[unavailable].reason, after_s=retry_after_s(unavailable))


@dataclass
class Connector:
    """The hub as the worker sees it: whether the owner's connector is online, which roles reach
    their model through it, and how many jobs this process paused while it was offline (None:
    unknown, as after a start)."""

    online: Callable[[], bool]
    serves: Callable[[Role], bool]
    paused: int | None = None

    def paused_offline(self) -> None:
        if self.paused is not None:
            self.paused += 1


async def watch(
    connector: Connector,
    queue: JobQueue,
    activity: Activity,
    stop: asyncio.Event,
    *,
    every_s: float = WATCH_EVERY_S,
    retry_s: float = RETRY_FIRST_S,
) -> None:
    """Checks the hub's live connection (in memory: no query while nothing changes); when it turns
    on and jobs may be waiting, makes the offline-paused jobs due and wakes the worker. It starts as
    offline, so jobs paused before a restart resume on the first connection. An error is logged in
    one line and retried with backoff; the watcher keeps going until `stop`."""
    was_online = False
    backoff = retry_s
    while not stop.is_set():
        try:
            now_online = connector.online()
            if now_online and not was_online and connector.paused != 0:
                connector.paused = 0  # before the update: a pause after it counts again
                resumed = await queue.due_now(OFFLINE_REASON)
                if resumed:
                    activity.touch()
                    log.info("the connector is back: %d paused job(s) due now", resumed)
            was_online = now_online
        except Exception as exc:
            connector.paused = None  # unknown again: the next check queries
            log.warning(
                "watching the connector failed (%s: %s); again in %.0f s",
                type(exc).__name__, exc, backoff,
            )  # fmt: skip
            await sleep_or_stop(stop, backoff)
            backoff = min(backoff * 2, RETRY_MAX_S)
            continue
        backoff = retry_s
        await sleep_or_stop(stop, every_s)
