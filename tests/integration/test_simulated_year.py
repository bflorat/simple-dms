"""One year of random events: SC-001 and SC-003."""

import random
import re
from datetime import datetime, timedelta

import pytest

from helpers import SECRET_3, START
from simple_dms.config import Timing

DAY = timedelta(days=1)
TIMING = Timing()
YEAR = START + 365 * DAY


class PowerCut(BaseException):
    pass


class Year:
    def __init__(self, world, seed, longest_silence):
        self.world = world
        self.random = random.Random(seed)
        self.longest_silence = longest_silence
        self.proofs = []
        self.first_final = None
        self.first_alerts = {}
        self.outages = {}
        self.cut = False
        self.counts = dict.fromkeys(("reading", "sending", "login", "downtime", "restart"), 0)
        world.arm(timing__check_interval="2h")
        world.mail.on_send = self.on_send
        self.next_proof = self.proof_after(START)

    def proof_after(self, time):
        return time + self.random.uniform(0.5, self.longest_silence) * DAY

    def on_send(self, to):
        """SC-001: checked for each final email, whatever the state says."""
        if self.cut:
            self.cut = False
            raise PowerCut
        if to != "alex@example.org":
            now = self.world.clock.now
            assert now >= max([START, *self.proofs]) + TIMING.countdown
            if self.first_final is None:
                self.first_final = now

    def events(self):
        world, now = self.world, self.world.clock.now
        while self.next_proof <= min(now, YEAR):
            world.mailbox.receive(at=self.next_proof)
            self.proofs.append(self.next_proof)
            self.next_proof = self.proof_after(self.next_proof)
        for kind in ("reading", "sending", "login"):
            if kind not in self.outages and self.random.random() < 0.008:
                self.outages[kind] = now + self.random.uniform(0.05, 5) * DAY
                self.counts[kind] += 1
            if self.outages.get(kind, now) < now:
                del self.outages[kind]
        world.mailbox.error = "unreachable" if "reading" in self.outages else None
        world.mail.errors = {"*": "unreachable"} if "sending" in self.outages else {}
        refused = {SECRET_3} if "login" in self.outages else set()
        world.mailbox.refused_passwords = world.mail.refused_passwords = refused
        if self.random.random() < 0.02:
            world.restart()
            self.counts["restart"] += 1
        self.cut = self.random.random() < 0.01

    def step(self):
        if self.random.random() < 0.006:
            self.counts["downtime"] += 1
            return self.random.uniform(0.1, 8) * DAY
        return timedelta(hours=2)

    def run(self, until):
        while self.world.clock.now < until and self.world.state.status != "delivered":
            self.world.clock.now += self.step()
            self.events()
            try:
                self.world.check()
            except PowerCut:
                self.world.restart()

    def check_alerts(self):
        """SC-003: in each countdown, each email covers alerts that no earlier one covered."""
        alerts = [message for _, message in self.world.mail.sent if " left" in message["Subject"]]
        times = [datetime.fromisoformat(e["time"]) for e in self.world.logged("alert_sent")]
        due = {}
        for message, time in zip(alerts, times, strict=True):
            text = message.get_body().get_content()
            deadline = datetime.fromisoformat(re.search(r"Deadline: (\S+)", text)[1])
            number = sum(time >= deadline - offset for offset in TIMING.alerts)
            due.setdefault(deadline, []).append(number)
            self.first_alerts.setdefault(deadline, time)
        assert due
        for numbers in due.values():
            assert numbers[0] > 0
            assert numbers == sorted(set(numbers))

    def check_delivery(self):
        assert self.world.state.status == "delivered"
        assert sorted(self.world.finals()) == ["kim@example.org", "sam@example.org"]
        self.check_alerts()
        first_alert = max(self.first_alerts.values())
        assert self.first_final >= first_alert + TIMING.minimum_notice


@pytest.mark.parametrize("seed", range(4))
def test_a_year_of_regular_proofs_of_life(world, seed):
    """The person is alive and never silent for a full countdown."""
    year = Year(world, seed, longest_silence=13.9)
    year.run(YEAR)
    assert world.state.status == "armed"
    assert world.finals() == []
    assert len(year.proofs) > 30
    assert all(year.counts.values())
    year.check_alerts()

    # The person stops responding: everything resumes and is delivered without user action.
    year.run(YEAR + 60 * DAY)
    year.check_delivery()


@pytest.mark.parametrize("seed", range(10, 14))
def test_irregular_proofs_of_life(world, seed):
    """The person may be silent for too long: the conditions of each send are still met."""
    year = Year(world, seed, longest_silence=25)
    year.run(YEAR + 60 * DAY)
    year.check_delivery()
