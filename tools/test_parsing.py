"""Offline checks for the response parsing, using shapes captured from the site.

These need no credentials and no network access:

    python tools/test_parsing.py
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _load_api import load_api

_api = load_api()
NorthumbrianWaterClient = _api.NorthumbrianWaterClient
_decode_jwt_expiry = _api._decode_jwt_expiry
_is_unauthorized = _api._is_unauthorized
_loads = _api._loads
parse_account_info = _api.parse_account_info
parse_supply_incidents = _api.parse_supply_incidents
parse_verification_token = _api.parse_verification_token
NWLApiError = _api.NWLApiError

LONDON = ZoneInfo("Europe/London")
FAILURES: list[str] = []


def check(name: str, actual: object, expected: object) -> None:
    if actual == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: expected {expected!r}, got {actual!r}")
        FAILURES.append(name)


def test_hourly_summer() -> None:
    """A normal BST day: the portal's end-of-hour becomes a start-of-hour."""
    print("hourly readings, British Summer Time")
    payload = [
        {
            "Date": f"2026-08-14T{hour:02d}:00:00",
            "MonetaryValue": 0.07,
            "Key": "12:00 AM|1:00 AM",
            "LitreValue": hour,
            "ReadingType": 1,
            "Status": None,
        }
        for hour in range(1, 24)
    ] + [
        {
            "Date": "2026-08-15T00:00:00",
            "MonetaryValue": 0.0,
            "Key": "11:00 PM|12:00 AM",
            "LitreValue": 24,
            "ReadingType": 1,
            "Status": None,
        }
    ]

    readings = NorthumbrianWaterClient._parse_hourly(payload, date(2026, 8, 14))
    check("count", len(readings), 24)
    # The first entry ends at 01:00 local, so it covers midnight to 01:00, which
    # is 23:00 UTC the previous day during BST.
    check("first start", readings[0].start, datetime(2026, 8, 13, 23, 0, tzinfo=UTC))
    check("first local hour", readings[0].start.astimezone(LONDON).hour, 0)
    check("last start", readings[-1].start, datetime(2026, 8, 14, 22, 0, tzinfo=UTC))
    check("last local hour", readings[-1].start.astimezone(LONDON).hour, 23)
    check("hours are contiguous", len({r.start for r in readings}), 24)
    check("total litres", sum(r.litres for r in readings), sum(range(1, 25)))
    check("none estimated", any(r.estimated for r in readings), False)


def test_hourly_dst_autumn() -> None:
    """The autumn clock change, as the portal really reports it.

    On 2025-10-26 the UK went back an hour at 02:00 BST, so the local day was
    25 hours long -- but the portal returned only 24 rows, stamped 01:00 through
    to 00:00 the next day with no repeat. It publishes nothing for the repeated
    01:00-02:00 hour, so the correct result is 24 readings with a one hour gap
    rather than an invented 25th.

    This shape was taken from the live API, not assumed: an earlier version of
    this test fabricated a duplicated 02:00 stamp and asserted 25 readings, a
    day the portal never produces.
    """
    print("hourly readings, autumn clock change (real shape: 24 rows, 25h day)")
    stamps = [f"2025-10-26T{h:02d}:00:00" for h in range(1, 24)]
    payload = [
        {"Date": stamp, "LitreValue": 10, "MonetaryValue": 0.0, "ReadingType": 1}
        for stamp in stamps
    ] + [{"Date": "2025-10-27T00:00:00", "LitreValue": 10, "ReadingType": 1}]

    readings = NorthumbrianWaterClient._parse_hourly(payload, date(2025, 10, 26))
    check("count", len(readings), 24)
    check("distinct UTC hours", len({r.start for r in readings}), 24)
    check("no litres lost", sum(r.litres for r in readings), 240)
    # Local midnight BST is 23:00 UTC the day before.
    check("first start", readings[0].start, datetime(2025, 10, 25, 23, 0, tzinfo=UTC))
    check("first local hour", readings[0].start.astimezone(LONDON).hour, 0)
    check("last local hour", readings[-1].start.astimezone(LONDON).hour, 23)
    # The hour the portal omitted leaves exactly one gap, and nothing overlaps.
    starts = sorted(r.start for r in readings)
    gaps = [(b - a).total_seconds() / 3600 - 1 for a, b in pairwise(starts)]
    check("no overlapping hours", all(g >= 0 for g in gaps), True)
    check("exactly one missing hour", sum(gaps), 1)


def test_hourly_dst_autumn_duplicate_stamp() -> None:
    """A duplicated stamp must not collapse two hours into one.

    The portal has not been seen to do this -- it sends 24 rows for the 25 hour
    day -- but if it ever sent both halves of the repeated hour, the duplicate
    would be **01:00**, not 02:00:

        01:00-02:00 BST ends at 00:00 UTC, where the clock reads 01:00 BST
        01:00-02:00 GMT ends at 01:00 UTC, where the clock reads 01:00 GMT

    Both stamp as "01:00", and that is the genuinely ambiguous wall-clock hour,
    so ``fold`` can separate them. 02:00 is not ambiguous: the instant the clock
    reached 02:00 BST it became 01:00 GMT.
    """
    print("hourly readings, duplicated stamp (defensive)")
    stamps = ["01:00", "01:00"] + [f"{h:02d}:00" for h in range(2, 24)]
    payload = [
        {"Date": f"2025-10-26T{stamp}:00", "LitreValue": 10, "ReadingType": 1}
        for stamp in stamps
    ] + [{"Date": "2025-10-27T00:00:00", "LitreValue": 10, "ReadingType": 1}]

    readings = NorthumbrianWaterClient._parse_hourly(payload, date(2025, 10, 26))
    check("count", len(readings), 25)
    check("distinct UTC hours", len({r.start for r in readings}), 25)
    check("no litres lost", sum(r.litres for r in readings), 250)
    starts = [r.start for r in readings]
    check(
        "hours are contiguous",
        starts == [starts[0] + timedelta(hours=i) for i in range(25)],
        True,
    )
    # The two halves of the repeated hour land an hour apart, not on top of each
    # other, and the day still starts at local midnight.
    check("first start", starts[0], datetime(2025, 10, 25, 23, 0, tzinfo=UTC))
    check(
        "repeated hour, first half", starts[1], datetime(2025, 10, 26, 0, 0, tzinfo=UTC)
    )
    check(
        "repeated hour, second half",
        starts[2],
        datetime(2025, 10, 26, 1, 0, tzinfo=UTC),
    )


def test_hourly_dst_spring() -> None:
    """The spring clock change, as the portal really reports it.

    On 2026-03-29 the UK jumped from 01:00 GMT to 02:00 BST, so the local day
    was 23 hours. The portal's first row is stamped **02:00**, not 01:00: the
    hour 00:00-01:00 GMT ends at the instant the clock reads 02:00 BST.

    That stamp is why the interval end has to be resolved to an instant before
    an hour is subtracted. Taking the hour off the wall clock first asks for
    01:00 local, which did not occur that day, putting every reading an hour
    late and cascading collisions into the 30th. This shape came from the live
    API; an earlier version of this test assumed a 01:00 first stamp and so
    passed while the real day was broken.
    """
    print("hourly readings, spring clock change (real shape: 23 rows, 23h day)")
    stamps = [f"2026-03-29T{h:02d}:00:00" for h in range(2, 24)]
    payload = [
        {"Date": stamp, "LitreValue": 10, "ReadingType": 1} for stamp in stamps
    ] + [{"Date": "2026-03-30T00:00:00", "LitreValue": 10, "ReadingType": 1}]

    readings = NorthumbrianWaterClient._parse_hourly(payload, date(2026, 3, 29))
    check("count", len(readings), 23)
    check("distinct UTC hours", len({r.start for r in readings}), 23)
    check("no litres lost", sum(r.litres for r in readings), 230)
    # The day starts at local midnight in GMT, which is midnight UTC.
    check("first start", readings[0].start, datetime(2026, 3, 29, 0, 0, tzinfo=UTC))
    check("first local hour", readings[0].start.astimezone(LONDON).hour, 0)
    # The last hour must stay inside the 29th, not spill into the 30th.
    check("last start", readings[-1].start, datetime(2026, 3, 29, 22, 0, tzinfo=UTC))
    check("last local hour", readings[-1].start.astimezone(LONDON).hour, 23)
    check(
        "last reading is still the 29th locally",
        readings[-1].start.astimezone(LONDON).date(),
        date(2026, 3, 29),
    )
    starts = [r.start for r in readings]
    check(
        "hours are contiguous",
        starts == [starts[0] + timedelta(hours=i) for i in range(23)],
        True,
    )


def test_estimated_flag() -> None:
    print("estimated readings")
    payload = [
        {"Date": "2026-08-14T01:00:00", "LitreValue": 5, "ReadingType": 1},
        {"Date": "2026-08-14T02:00:00", "LitreValue": 5, "ReadingType": 2},
    ]
    readings = NorthumbrianWaterClient._parse_hourly(payload, date(2026, 8, 14))
    check("actual not flagged", readings[0].estimated, False)
    check("estimate flagged", readings[1].estimated, True)


def test_unauthorized_marker() -> None:
    """The live shape returned when the Id_token has expired."""
    print("in-band Unauthorized detection")
    expired = [
        {
            "Date": None,
            "MonetaryValue": 0.0,
            "Key": None,
            "LitreValue": 0,
            "ReadingType": 0,
            "Status": {"Code": "Unauthorized", "Message": None},
        }
    ]
    check("expired detected", _is_unauthorized(expired), True)
    check(
        "good payload not flagged",
        _is_unauthorized([{"Date": "2026-08-14T01:00:00", "Status": None}]),
        False,
    )
    check("empty list not flagged", _is_unauthorized([]), False)
    check(
        "unauthorized yields no readings",
        NorthumbrianWaterClient._parse_hourly(expired, date(2026, 8, 14)),
        [],
    )


def test_loads_unwraps_double_encoding() -> None:
    print("response decoding")
    check("plain array", _loads('[{"LitreValue": 1}]'), [{"LitreValue": 1}])
    check("double encoded", _loads('"[{\\"LitreValue\\": 1}]"'), [{"LitreValue": 1}])
    check("object", _loads('{"Id_token": "x"}'), {"Id_token": "x"})


def test_jwt_expiry() -> None:
    print("JWT expiry parsing")
    # {"exp": 1787187960} with the signature dropped; only the claim is read.
    token = "eyJhbGciOiJSUzI1NiJ9.eyJleHAiOjE3ODcxODc5NjB9.sig"
    check(
        "exp decoded",
        _decode_jwt_expiry(token),
        datetime.fromtimestamp(1787187960, tz=UTC),
    )
    check("garbage tolerated", _decode_jwt_expiry("not-a-jwt"), None)


def test_malformed_entries_skipped() -> None:
    print("malformed entries")
    payload = [
        {"Date": None, "LitreValue": 5},
        {"Date": "2026-08-14T01:00:00", "LitreValue": None},
        {"Date": "nonsense", "LitreValue": 5},
        {"Date": "2026-08-14T02:00:00", "LitreValue": 7, "ReadingType": 1},
    ]
    readings = NorthumbrianWaterClient._parse_hourly(payload, date(2026, 8, 14))
    check("only the valid row survives", len(readings), 1)
    check("value kept", readings[0].litres, 7.0)
    check(
        "non-list payload",
        NorthumbrianWaterClient._parse_hourly({}, date(2026, 8, 14)),
        [],
    )


def _account_detail_body(**overrides: dict) -> dict:
    """A GetAccountDetails body in the live shape, values invented.

    Captured 2026-12-09: dates are naive ``T00:00:00`` stamps, amounts JSON
    numbers, and a negative ``AccountBalance`` is money in credit.
    """
    detail = {
        "Account": {
            "AccountType": 1,
            "LastBillPeriodStart": "2026-04-01T00:00:00",
            "LastBillPeriodEnd": "2026-09-30T00:00:00",
            "LastBillAmount": 212.34,
            "NextBillDueDate": "2027-03-15T00:00:00",
            "NumberOfOccupiers": 2,
            "SmartMeter": True,
            "StartDate": "2024-08-01T00:00:00",
        },
        "Meters": [
            {
                "BadgeNumber": "26LU000001",
                "MeterLocation": "Garden",
                "InternalExternal": "E",
                "LastRead": "0.123456",
                "smartPoint": "12345678",
                "smartStatus": "COMM",
                "meterInstalledDate": "2026-05-20T00:00:00",
                "smartStatusDate": "2026-06-02",
            }
        ],
        "Payment": {
            "AccountBalance": -23.45,
            "NextInstalmentAmount": 40,
            "NextInstalmentDate": "2026-12-31T00:00:00",
        },
        "Premise": {
            "Measured": True,
            "RateableValue": 321.0,
            # Invented; ZZ99 is the pseudo-postcode range, never a real place.
            "PropertyAddress": "1 Example Street, Sometown, ZZ99 9ZZ",
            "GisX": "412345",
            "GisY": "567890",
        },
    }
    for section, values in overrides.items():
        if values is None:
            detail.pop(section, None)
        elif section == "Meters":
            detail["Meters"] = [{**detail["Meters"][0], **values}]
        else:
            detail[section] = {**detail[section], **values}
    return {
        "statusField": {"codeField": "0", "messageField": "Success"},
        "accountDetailField": detail,
    }


def test_account_billing() -> None:
    print("account detail, billing")
    info = parse_account_info(_account_detail_body(), "26LU000001")
    # The portal's ledger sign is flipped: a credit reads as a positive balance.
    check("balance in credit is positive", info.balance, 23.45)
    check("next payment", info.next_payment_amount, 40.0)
    check("next payment date", info.next_payment_date, date(2026, 12, 31))
    check("last bill", info.last_bill_amount, 212.34)
    check("last bill start", info.last_bill_period_start, date(2026, 4, 1))
    check("last bill end", info.last_bill_period_end, date(2026, 9, 30))
    check("next bill date", info.next_bill_date, date(2027, 3, 15))

    owed = parse_account_info(
        _account_detail_body(Payment={"AccountBalance": 12.5}), "26LU000001"
    )
    check("balance owed is negative", owed.balance, -12.5)


def test_account_meter_status() -> None:
    print("account detail, meter status")
    info = parse_account_info(_account_detail_body(), "26LU000001")
    check("commissioned", info.meter_status, "commissioned")
    check("raw status kept", info.meter_status_raw, "COMM")
    check("status date without a time", info.meter_status_date, date(2026, 6, 2))
    check("installed date", info.meter_installed_date, date(2026, 5, 20))
    check("location", info.meter_location, "Garden")

    def status(raw: str, **meter: str) -> str | None:
        body = _account_detail_body(Meters={"smartStatus": raw, **meter})
        return parse_account_info(body, "26LU000001").meter_status

    check("PEND is pending", status("PEND"), "pending")
    # The site treats a smart point with no status as "no smart status".
    check("blank status is none", status(""), "none")
    check("blank status, no smart point", status("", smartPoint=""), "none")
    check("unknown code is unknown", status("XYZ"), None)

    other = parse_account_info(_account_detail_body(), "26LU999999")
    check("other meter's serial gives no status", other.meter_status, None)
    check("other meter's serial keeps billing", other.balance, 23.45)


def test_account_household() -> None:
    print("account detail, billing basis and household")
    info = parse_account_info(_account_detail_body(), "26LU000001")
    check("metered", info.metered, True)
    check("rateable value", info.rateable_value, 321.0)
    check("occupiers", info.occupiers, 2)

    unmetered = parse_account_info(
        _account_detail_body(Premise={"Measured": "false"}), "26LU000001"
    )
    check("unmetered, sent as text", unmetered.metered, False)
    bare = parse_account_info(_account_detail_body(Premise=None), "26LU000001")
    check("no premise, basis unknown", bare.metered, None)


def test_account_errors_and_casing() -> None:
    print("account detail, failures and field casing")

    def raises(payload: object) -> bool:
        try:
            parse_account_info(payload, "26LU000001")
        except NWLApiError:
            return True
        return False

    check("non-object body", raises([]), True)
    check("no account detail", raises({"statusField": {"codeField": "0"}}), True)
    failed = _account_detail_body()
    failed["statusField"] = {"codeField": "101", "messageField": "No account"}
    check("non-zero status code", raises(failed), True)

    # The same record, as the endpoint's camel-cased twin fields.
    body = {
        "accountDetailField": {
            "accountField": {"nextBillDueDateField": "2027-03-15T00:00:00"},
            "metersField": [
                {"badgeNumberField": "26LU000001", "smartStatusField": "PEND"}
            ],
            "paymentField": {
                "accountBalanceField": "5.00",
                "nextInstalmentDateField": "0001-01-01T00:00:00",
            },
            "premiseField": {"measuredField": True},
        }
    }
    info = parse_account_info(body, "26LU000001")
    check("Field casing, date", info.next_bill_date, date(2027, 3, 15))
    check("Field casing, status", info.meter_status, "pending")
    check("numeric string balance", info.balance, -5.0)
    check(".NET unset date is missing", info.next_payment_date, None)
    check("Field casing, basis", info.metered, True)
    unwrapped = parse_account_info(
        _account_detail_body()["accountDetailField"], "26LU000001"
    )
    check("unwrapped detail", unwrapped.balance, 23.45)


def test_premise_location() -> None:
    print("account detail, property location for incidents")
    info = parse_account_info(_account_detail_body(), "26LU000001")
    location = info.location
    check("easting", location.easting if location else None, "412345")
    check("northing", location.northing if location else None, "567890")
    # The site takes the last comma-separated part of the address.
    check("postcode", location.postcode if location else None, "ZZ99 9ZZ")
    check(
        "location kept out of repr",
        any(part in repr(info) for part in ("412345", "567890", "ZZ99")),
        False,
    )

    no_grid = parse_account_info(
        _account_detail_body(Premise={"GisX": "", "GisY": None}), "26LU000001"
    )
    check("no grid reference, no location", no_grid.location, None)
    camel = parse_account_info(
        {
            "accountDetailField": {
                "accountField": {},
                "premiseField": {
                    "propertyAddressField": "Flat 2,ZZ99 1ZZ",
                    "gisXField": "400001",
                    "gisYField": "500001",
                },
            }
        },
        "26LU000001",
    )
    check(
        "Field casing, location",
        (camel.location.easting, camel.location.postcode) if camel.location else None,
        ("400001", "ZZ99 1ZZ"),
    )


def test_verification_token() -> None:
    print("anti-forgery token from page HTML")
    # As the live layout serves it, among the forms' own token inputs.
    html = (
        '<form><input name="__RequestVerificationToken" type="hidden" '
        'value="form-token" /></form>\n'
        '<input id="VerificationToken" type="hidden" value="CfDJ8_example-1" />'
    )
    check("live shape", parse_verification_token(html), "CfDJ8_example-1")
    check(
        "value before id",
        parse_verification_token(
            "<input type='hidden' value='CfDJ8_example-2' id='VerificationToken'>"
        ),
        "CfDJ8_example-2",
    )
    check("absent", parse_verification_token("<html></html>"), None)
    check(
        "empty value",
        parse_verification_token('<input id="VerificationToken" value="">'),
        None,
    )


def test_supply_incidents() -> None:
    print("supply incidents (GetEvents)")
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    # Captured 2026-12-09: the answer when nothing is nearby, backing fields too.
    empty = {"Event": None, "Status": None, "<Event>k__BackingField": None}
    check("nothing nearby", parse_supply_incidents(empty, now), [])

    # Fields as the site's account page reads them; values invented.
    def event(**values: object) -> dict:
        return {
            "ID": "EV1",
            "name": "BURST MAIN",
            "dateStarted": "2026-12-09T08:30:00",
            "closed": "0",
            "planned": "N",
            **values,
        }

    payload = {
        "Event": [
            event(ID="EV2", name="Low pressure", dateStarted="2026-12-08T22:00:00Z"),
            event(),
            event(ID="EV3", closed="1"),
            event(ID="EV4", dateStarted="2026-12-10T09:00:00"),
            event(ID="EV5", name=""),
            event(ID="EV6", dateStarted="not a date"),
            "junk",
        ],
        "Status": None,
    }
    incidents = parse_supply_incidents(payload, now)
    check(
        "only open, started, complete events",
        [i.id for i in incidents],
        ["EV2", "EV1"],
    )
    check("name kept as sent", incidents[1].name, "BURST MAIN")
    # Naive stamps are UK wall-clock time, as the browser reads them.
    check(
        "naive stamp is UK time",
        incidents[1].started,
        datetime(2026, 12, 9, 8, 30, tzinfo=LONDON),
    )
    check(
        "offset stamp kept",
        incidents[0].started,
        datetime(2026, 12, 8, 22, 0, tzinfo=UTC),
    )
    check("planned flag", incidents[1].planned, False)
    unknown = parse_supply_incidents({"Event": [event(planned="maybe")]}, now)
    check("planned unknown", unknown[0].planned, None)

    def raises(body: object) -> bool:
        try:
            parse_supply_incidents(body, now)
        except NWLApiError:
            return True
        return False

    check("non-object body", raises([]), True)
    check("event list not a list", raises({"Event": "x"}), True)
    check("non-zero status", raises({"Event": None, "Status": {"Code": "400"}}), True)
    check("zero status", raises({"Event": None, "Status": {"Code": "0"}}), False)


def main() -> int:
    for test in (
        test_hourly_summer,
        test_hourly_dst_autumn,
        test_hourly_dst_autumn_duplicate_stamp,
        test_hourly_dst_spring,
        test_estimated_flag,
        test_unauthorized_marker,
        test_loads_unwraps_double_encoding,
        test_jwt_expiry,
        test_malformed_entries_skipped,
        test_account_billing,
        test_account_meter_status,
        test_account_household,
        test_account_errors_and_casing,
        test_premise_location,
        test_verification_token,
        test_supply_incidents,
    ):
        test()
        print()

    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed: {', '.join(FAILURES)}")
        return 1
    print("All parsing checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
