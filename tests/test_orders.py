import asyncio

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Order, Role, Status
from tests.people import Shop, code


async def test_order_from_the_first_call_to_the_hand_over(shop: Shop) -> None:
    anna, oleg = await shop.person("anna"), await shop.person("oleg", Role.MANAGER)
    created = await anna.post("/orders", device="  Coffee   machine ", problem="Leaks\nfrom below")
    assert created.status_code == 201
    order = created.json()
    assert (order["device"], order["problem"]) == ("Coffee machine", "Leaks\nfrom below")
    path = f"/orders/{order['id']}"

    assert (await oleg.post(f"{path}/take")).json()["status"] == "in_progress"
    assert code(await oleg.post(f"{path}/status", status="ready")) == "409 price_needed"
    assert (await oleg.put(f"{path}/price", price=3500)).json()["price"] == 3500
    assert (await oleg.post(f"{path}/status", status="ready")).json()["status"] == "ready"
    assert code(await oleg.put(f"{path}/price", price=9000)) == "409 wrong_status"
    assert (await oleg.post(f"{path}/status", status="closed")).json()["status"] == "closed"
    assert code(await oleg.post(f"{path}/status", status="in_progress")) == "409 wrong_status"
    assert code(await anna.post(f"{path}/comments", text="Thanks")) == "409 finished"

    history = (await anna.get(f"{path}/events")).json()["items"]
    assert [(event["kind"], event["value"], event["author"]) for event in reversed(history)] == [
        ("created", "", "anna"),
        ("taken", "", "oleg"),
        ("price", "3500", "oleg"),
        ("status", "ready", "oleg"),
        ("status", "closed", "oleg"),
    ]


async def test_client_cancels_only_until_the_work_starts(shop: Shop) -> None:
    anna, oleg = await shop.person("anna"), await shop.person("oleg", Role.MANAGER)
    new, taken = await shop.order(anna), await shop.order(anna, oleg, Status.IN_PROGRESS)
    assert (await anna.post(f"/orders/{new}/status", status="cancelled")).json()["status"] == "cancelled"
    assert code(await anna.post(f"/orders/{taken}/status", status="cancelled")) == "409 too_late"
    assert code(await anna.post(f"/orders/{taken}/status", status="closed")) == "403 forbidden"


async def test_twenty_managers_take_one_order_at_once(shop: Shop) -> None:
    anna = await shop.person("anna")
    oleg, marina = await shop.person("oleg", Role.MANAGER), await shop.person("marina", Role.MANAGER)
    order = await shop.order(anna)
    answers = await asyncio.gather(
        *(person.post(f"/orders/{order}/take") for person in (oleg, marina) for _ in range(10))
    )
    assert sorted(answer.status_code for answer in answers) == [200] + [409] * 19
    winner = next(answer for answer in answers if answer.is_success).json()["manager"]["id"]
    assert (await oleg.get(f"/orders/{order}")).json()["manager"]["id"] == winner
    assert (await oleg.get(f"/orders/{order}/events")).json()["total"] == 1


async def test_client_cancels_while_a_manager_takes(shop: Shop) -> None:
    anna, oleg = await shop.person("anna"), await shop.person("oleg", Role.MANAGER)
    for _ in range(10):
        order = await shop.order(anna)
        cancel, take = await asyncio.gather(
            anna.post(f"/orders/{order}/status", status="cancelled"), oleg.post(f"/orders/{order}/take")
        )
        assert sorted([cancel.status_code, take.status_code]) == [200, 409]
        saved = (await oleg.get(f"/orders/{order}")).json()
        assert saved["status"] == ("cancelled" if cancel.is_success else "in_progress")
        assert (saved["manager"] is None) == cancel.is_success


async def test_admin_assigns_only_active_managers(shop: Shop) -> None:
    anna, irina = await shop.person("anna"), await shop.person("irina", Role.ADMIN)
    oleg, marina = await shop.person("oleg", Role.MANAGER), await shop.person("marina", Role.MANAGER)
    order = await shop.order(anna)
    path = f"/orders/{order}/assign"
    for number in (anna.id, irina.id, 999_999):
        assert code(await irina.post(path, manager_id=number)) == "409 not_a_manager"
    assert (await irina.post(path, manager_id=oleg.id)).json()["status"] == "in_progress"
    assert code(await irina.post(path, manager_id=oleg.id)) == "409 already_taken"
    assert (await irina.post(path, manager_id=marina.id)).json()["manager"]["name"] == "marina"
    assert code(await oleg.put(f"/orders/{order}/price", price=1)) == "403 not_your_order"
    await irina.patch(f"/users/{oleg.id}", is_active=False)
    assert code(await irina.post(path, manager_id=oleg.id)) == "409 not_a_manager"


async def test_limit_of_open_orders_holds_in_parallel(shop: Shop) -> None:
    anna = await shop.person("anna")
    for _ in range(18):
        await shop.order(anna)
    answers = await asyncio.gather(
        *(anna.post("/orders", device="Phone", problem="Broken") for _ in range(8))
    )
    assert sorted(answer.status_code for answer in answers) == [201] * 2 + [409] * 6
    assert (await anna.get("/orders")).json()["total"] == 20


async def test_pages_have_no_gaps_and_no_repeats(shop: Shop) -> None:
    anna, oleg = await shop.person("anna"), await shop.person("oleg", Role.MANAGER)
    prices = [300, None, 100, 300, None, 200, 300]
    for price in prices:
        await shop.order(anna, price=price)
    for sort in ("-created_at", "created_at", "-updated_at", "price", "-price"):
        seen = []
        for offset in range(0, 8, 2):
            page = (await oleg.get(f"/orders?sort={sort}&limit=2&offset={offset}")).json()
            assert (page["total"], page["limit"], page["offset"]) == (7, 2, offset)
            seen += page["items"]
        assert len({order["id"] for order in seen}) == 7, sort
        if sort == "price":
            assert [order["price"] for order in seen] == [100, 200, 300, 300, 300, None, None]


@pytest.mark.parametrize(
    "query",
    ["limit=0", "limit=101", "limit=-1", "offset=-1", "offset=100001", "sort=password_hash", "status=lost"],
)
async def test_list_refuses_wrong_parameters(shop: Shop, query: str) -> None:
    anna = await shop.person("anna")
    assert code(await anna.get(f"/orders?{query}")) == "422 invalid_data"


async def test_search_takes_signs_literally(shop: Shop) -> None:
    anna = await shop.person("anna")
    await shop.order(anna, device="Laptop 100%")
    await shop.order(anna, device="Laptop 1000")
    for text, count in (("100%25", 1), ("LAPTOP", 2), ("_", 0), ("%25", 1), ("'; DROP TABLE orders; --", 0)):
        assert (await anna.get(f"/orders?q={text}")).json()["total"] == count, text


async def test_database_itself_refuses_impossible_orders(shop: Shop) -> None:
    anna, oleg = await shop.person("anna"), await shop.person("oleg", Role.MANAGER)
    for wrong in (
        Order(client_id=anna.id, device="x", problem="x", status=Status.IN_PROGRESS),
        Order(client_id=anna.id, device="x", problem="x", status=Status.READY, manager_id=oleg.id),
        Order(client_id=anna.id, device="x", problem="x", price=-1),
    ):
        async with shop.db() as db:
            db.add(wrong)
            with pytest.raises(IntegrityError):
                await db.commit()
