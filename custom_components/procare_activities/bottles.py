"""Build a bottle action only from explicit, unambiguous source data."""
import re
from datetime import datetime, timezone

MILKS = {kind.replace("_", " "): kind for kind in (
    "formula", "breast_milk", "cow_milk", "goat_milk", "soy_milk", "other",
)}
MILKS["expressed breast milk"] = "breast_milk"
MILKS["ebm"] = "breast_milk"
MILKS["breastmilk"] = "breast_milk"
UNITS = {"oz": "oz", "fl oz": "oz", "ounces": "oz", "ml": "ml", "milliliters": "ml"}
VOLUME = r"(?P<amount>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>fl oz|ounces|oz|milliliters|ml)"
DESCRIPTION = re.compile(r"(?:drank\s+)?" + VOLUME + r"(?:\s+(?:of\s+)?(?P<milk>[a-z ]+))?")


def normalized(value):
    return str(value or "").strip().lower().replace("_", " ")


def bottle_action(record, device):
    data = record.get("data") or {}
    if not isinstance(data, dict):
        return None
    desc = normalized(data.get("desc") or record.get("comment"))
    match = DESCRIPTION.fullmatch(desc)
    milk_labels = {normalized(data[k]) for k in ("milk_type", "bottle_type") if data.get(k)}
    if len({MILKS.get(label, label) for label in milk_labels}) > 1:
        return None
    milk = next(iter(milk_labels), "")
    stated_milk = (match["milk"] if match else desc) or ""
    if stated_milk and stated_milk not in MILKS:
        return None
    if milk and stated_milk and MILKS.get(milk) != MILKS[stated_milk]:
        return None
    kind = MILKS.get(milk or stated_milk)
    raw = normalized(data.get("amount"))
    unit_labels = {normalized(data[k]) for k in ("units", "unit") if data.get(k)}
    if any(label not in UNITS for label in unit_labels) or len({UNITS[label] for label in unit_labels}) > 1:
        return None
    unit = next(iter(unit_labels), "")
    if unit and match and UNITS[unit] != UNITS[match["unit"]]:
        return None
    structured = re.fullmatch(VOLUME, raw + " " + unit) if unit else re.fullmatch(VOLUME, raw)
    if raw and not structured:
        if not match or raw != match["amount"] or unit:
            return None
    volumes = [v for v in (structured, match) if v]
    if not kind or not volumes:
        return None
    amounts = {float(v["amount"]) * (29.5735295625 if UNITS[v["unit"]] == "oz" else 1)
               for v in volumes}
    if len(amounts) != 1:
        return None
    amount = round(amounts.pop(), 4)
    if not 0 < amount <= 2000:
        return None
    return dict(device_id=device, start_time=record["activity_time"], amount=amount,
                bottle_type=kind, units="ml")


async def synchronize(records, store, device, dry_run, available, dispatch, now=None, generation=None):
    """Persist dispatch intent before crossing the non-idempotent service boundary."""
    now = now or datetime.now(timezone.utc)
    state = await store.async_load() or {}
    target = [device, dry_run, generation]
    if state.get("target") != target:
        state.update(target=target, since=now.isoformat(), pending={})
        state.setdefault("claimed", {})
        await store.async_save(state)
    cutoff = datetime.fromisoformat(state["since"])
    preview = []
    skipped = 0
    for record in records:
        key = str(record.get("id") or "")
        try:
            stamp = datetime.fromisoformat(record["activity_time"])
            if not stamp.tzinfo or not cutoff < stamp <= now:
                continue
        except (ValueError, KeyError, TypeError):
            continue
        if not key:
            skipped += 1
            continue
        if key in state["claimed"]:
            continue
        action = bottle_action(record, device)
        if not action:
            skipped += 1
            state["pending"].pop(key, None)
        elif dry_run:
            preview.append(action)
        else:
            state["pending"][key] = action
    if not dry_run:
        await store.async_save(state)
        for key, action in list(state["pending"].items()):
            if not available():
                break
            del state["pending"][key]
            state["claimed"][key] = "unconfirmed"
            await store.async_save(state)
            try:
                await dispatch(action)
            except Exception:
                continue
            state["claimed"][key] = "sent"
            await store.async_save(state)
    return dict(dry_run=dry_run, preview=preview, incomplete=skipped,
                waiting=len(state["pending"]), unconfirmed=sum(
                    status == "unconfirmed" for status in state["claimed"].values()))
