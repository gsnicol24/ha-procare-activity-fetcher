"""Synthetic records only. Run with python -m unittest discover -s tests."""
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/procare_activities"))
from bottles import bottle_action, synchronize

START = datetime(2020, 1, 1, tzinfo=timezone.utc)


def record(key=1, minutes=1, **data):
    return {"id": key, "activity_time": (START + timedelta(minutes=minutes)).isoformat(),
            "data": data or {"desc": "Drank 2 oz of breast milk"}}


class Store:
    saved = None

    async def async_load(self):
        return copy.deepcopy(self.saved)

    async def async_save(self, state):
        self.saved = copy.deepcopy(state)


class Bottles(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Store()
        self.send = AsyncMock()

    async def poll(self, rows, minute, dry=False, available=True):
        return await synchronize(rows, self.store, "dummy", dry, lambda: available,
                                 self.send, START + timedelta(minutes=minute))

    def test_payload(self):
        row = record()
        self.assertEqual(bottle_action(row, "dummy"), dict(
            device_id="dummy", start_time=row["activity_time"], amount=59.1471,
            units="ml", bottle_type="breast_milk"))
        self.assertEqual(bottle_action(record(amount=75, units="ml", milk_type="formula"),
                                       "dummy")["amount"], 75)

    def test_ambiguous(self):
        for data in [dict(desc="drank all"), dict(desc="2 oz"), dict(desc="formula"),
                     dict(amount=2, milk_type="formula"), dict(desc="offered 2 oz formula"),
                     dict(amount="0 ml", milk_type="formula"),
                     dict(amount=2, unit="ml", units="oz", milk_type="formula"),
                     dict(amount="2 ml", milk_type="formula", bottle_type="breast milk"),
                     dict(desc="2 oz formula", milk_type="soy milk")]:
            with self.subTest(data=data):
                self.assertIsNone(bottle_action(record(**data), "dummy"))

    async def test_restart_and_delay(self):
        await self.poll([record(minutes=-1)], 0)
        await self.poll([record(key=2, minutes=4)], 5)
        await self.poll([record(), record(key=2, minutes=4), record(minutes=-1)], 10)
        self.assertEqual(self.send.await_count, 2)

    async def test_dry_run_and_activation(self):
        await self.poll([], 0, dry=True)
        result = await self.poll([record()], 2, dry=True)
        self.assertEqual(len(result["preview"]), 1)
        await self.poll([record()], 3)
        self.send.assert_not_awaited()

    async def test_missing_service_then_ambiguous_failure(self):
        await self.poll([], 0)
        await self.poll([record()], 2, available=False)
        self.send.side_effect = TimeoutError
        result = await self.poll([], 3)
        self.assertEqual(result["unconfirmed"], 1)
        await self.poll([record()], 4)
        self.send.assert_awaited_once()
