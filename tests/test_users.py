import asyncio

from app.models import Role
from tests.people import Shop, code


async def test_admin_finds_people(shop: Shop) -> None:
    irina = await shop.person("irina", Role.ADMIN)
    for name in ("anna", "pavel"):
        await shop.person(name)
    page = (await irina.get("/users?role=client&sort=name")).json()
    assert [person["name"] for person in page["items"]] == ["anna", "pavel"]
    assert (await irina.get("/users?q=PAV")).json()["total"] == 1
    assert "password" not in (await irina.get("/users")).text


async def test_admin_cannot_change_themselves(shop: Shop) -> None:
    irina = await shop.person("irina", Role.ADMIN)
    assert code(await irina.patch(f"/users/{irina.id}", role="client")) == "409 yourself"
    assert code(await irina.patch(f"/users/{irina.id}", is_active=False)) == "409 yourself"


async def test_wrong_changes(shop: Shop) -> None:
    irina, anna = await shop.person("irina", Role.ADMIN), await shop.person("anna")
    assert code(await irina.patch("/users/999999", role="client")) == "404 not_found"
    for data in ({"role": "owner"}, {"role": None}, {"email": "x@example.com"}, {"is_demo": True}):
        assert code(await irina.patch(f"/users/{anna.id}", **data)) == "422 invalid_data"


async def test_admins_who_block_each_other_leave_one(shop: Shop) -> None:
    irina, boris = await shop.person("irina", Role.ADMIN), await shop.person("boris", Role.ADMIN)
    for data in ({"is_active": False}, {"role": "client"}):
        answers = await asyncio.gather(
            irina.patch(f"/users/{boris.id}", **data), boris.patch(f"/users/{irina.id}", **data)
        )
        assert sorted(answer.status_code for answer in answers) == [200, 403]
        winner, loser = (irina, boris) if answers[0].is_success else (boris, irina)
        await winner.patch(f"/users/{loser.id}", is_active=True, role="admin")
        loser.tokens = (await shop.login(loser.email)).json()
