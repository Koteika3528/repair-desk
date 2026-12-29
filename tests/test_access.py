"""Who can reach what. The server is asked directly, the page is not involved."""

import re

import pytest

from app.models import Role, Status
from tests.people import Shop, code

PUBLIC = {
    ("post", "/api/auth/register"),
    ("post", "/api/auth/login"),
    ("post", "/api/auth/refresh"),
    ("get", "/api/demo"),
}


async def test_every_route_needs_a_sign_in(shop: Shop) -> None:
    """Reads the list of routes from the app, so a new route without a check fails here."""
    paths = shop.app.openapi()["paths"]
    closed = [(verb, path) for path, verbs in paths.items() for verb in verbs if (verb, path) not in PUBLIC]
    assert len(closed) >= 14
    for verb, path in closed:
        address = re.sub(r"\{\w+\}", "1", path)
        response = await shop.http.request(verb, address)
        assert code(response) == "401 not_signed_in", (verb, path)
        assert response.headers["WWW-Authenticate"] == "Bearer"
        response = await shop.http.request(verb, address, headers={"Authorization": "Bearer nonsense"})
        assert code(response) == "401 token_expired", (verb, path)


@pytest.mark.parametrize(
    ("role", "verb", "path", "data", "answer"),
    [
        (Role.CLIENT, "GET", "/users", {}, "403 forbidden"),
        (Role.CLIENT, "PATCH", "/users/1", {"role": "admin"}, "403 forbidden"),
        (Role.CLIENT, "POST", "/demo/reset", {}, "403 forbidden"),
        (Role.MANAGER, "GET", "/users", {}, "403 forbidden"),
        (Role.MANAGER, "PATCH", "/users/1", {"role": "admin"}, "403 forbidden"),
        (Role.MANAGER, "POST", "/orders", {"device": "Phone", "problem": "Broken"}, "403 forbidden"),
        (Role.MANAGER, "POST", "/demo/reset", {}, "403 forbidden"),
        (Role.ADMIN, "POST", "/orders", {"device": "Phone", "problem": "Broken"}, "403 forbidden"),
        (Role.ADMIN, "POST", "/demo/reset", {}, "404 not_found"),
    ],
)
async def test_routes_closed_for_a_role(
    shop: Shop, role: Role, verb: str, path: str, data: dict[str, str], answer: str
) -> None:
    person = await shop.person("someone", role)
    assert code(await person.ask(verb, path, **data)) == answer


async def test_someone_elses_order_looks_like_a_missing_one(shop: Shop) -> None:
    anna, pavel = await shop.person("anna"), await shop.person("pavel")
    theirs = await shop.order(pavel)
    for number in (theirs, 999_999):
        answers = [
            await anna.get(f"/orders/{number}"),
            await anna.get(f"/orders/{number}/events"),
            await anna.post(f"/orders/{number}/comments", text="hello"),
            await anna.post(f"/orders/{number}/comments", text="hello", internal=True),
            await anna.post(f"/orders/{number}/status", status="cancelled"),
            await anna.post(f"/orders/{number}/take"),
            await anna.post(f"/orders/{number}/assign", manager_id=anna.id),
            await anna.put(f"/orders/{number}/price", price=1),
        ]
        assert {(answer.status_code, answer.text) for answer in answers} == {(404, answers[0].text)}
    assert (await pavel.get(f"/orders/{theirs}")).json()["status"] == "new"


async def test_filters_do_not_open_other_peoples_orders(shop: Shop) -> None:
    anna, pavel = await shop.person("anna"), await shop.person("pavel")
    own = await shop.order(anna)
    await shop.order(pavel, device="Secret device")
    for query in ("", "?scope=all", "?scope=free", "?scope=mine", "?status=new", "?q=Broken"):
        page = (await anna.get(f"/orders{query}")).json()
        assert ([order["id"] for order in page["items"]], page["total"]) == ([own], 1), query
    assert (await anna.get("/orders?q=Secret")).json()["total"] == 0


async def test_client_sees_neither_notes_nor_their_number(shop: Shop) -> None:
    anna, oleg = await shop.person("anna"), await shop.person("oleg", Role.MANAGER)
    order = await shop.order(anna, oleg, Status.IN_PROGRESS)
    await oleg.post(f"/orders/{order}/comments", text="Careful with this one", internal=True)
    await oleg.post(f"/orders/{order}/comments", text="Hello")
    seen_by_staff = (await oleg.get(f"/orders/{order}/events")).json()
    seen_by_client = (await anna.get(f"/orders/{order}/events")).json()
    assert [event["value"] for event in seen_by_staff["items"]] == ["Hello", "Careful with this one"]
    assert [event["value"] for event in seen_by_client["items"]] == ["Hello"]
    assert seen_by_client["total"] == 1
    assert code(await anna.post(f"/orders/{order}/comments", text="x", internal=True)) == "403 forbidden"


async def test_addresses_are_for_the_staff_only(shop: Shop) -> None:
    anna, oleg = await shop.person("anna"), await shop.person("oleg", Role.MANAGER)
    order = await shop.order(anna, oleg, Status.IN_PROGRESS)
    assert "@" not in (await anna.get(f"/orders/{order}")).text
    assert (await oleg.get(f"/orders/{order}")).json()["client"]["email"] == anna.email


async def test_manager_changes_only_their_own_orders(shop: Shop) -> None:
    anna = await shop.person("anna")
    oleg, marina = await shop.person("oleg", Role.MANAGER), await shop.person("marina", Role.MANAGER)
    hers = await shop.order(anna, marina, Status.IN_PROGRESS, price=10)
    free = await shop.order(anna)
    for number in (hers, free):
        assert (await oleg.get(f"/orders/{number}")).status_code == 200
        assert code(await oleg.put(f"/orders/{number}/price", price=1)) == "403 not_your_order"
        assert code(await oleg.post(f"/orders/{number}/status", status="cancelled")) == "403 not_your_order"
        assert code(await oleg.post(f"/orders/{number}/assign", manager_id=oleg.id)) == "403 forbidden"
    assert (await marina.get(f"/orders/{hers}")).json()["price"] == 10


async def test_buttons_match_what_the_server_allows(shop: Shop) -> None:
    """`allowed` in the answer draws the buttons. Each promise and each refusal in it is tried for real."""
    people = {
        "anna": await shop.person("anna"),
        "oleg": await shop.person("oleg", Role.MANAGER),
        "marina": await shop.person("marina", Role.MANAGER),
        "irina": await shop.person("irina", Role.ADMIN),
    }
    checked = 0
    for name, person in people.items():
        for status in Status:
            manager = None if status == Status.NEW else people["oleg"]

            async def fresh(status: Status = status, manager: object = manager) -> str:
                return f"/orders/{await shop.order(people['anna'], manager, status, 5)}"  # type: ignore[arg-type]

            allowed = (await person.get(await fresh())).json()["allowed"]
            answers = {
                "take": await person.post(f"{await fresh()}/take"),
                "assign": await person.post(f"{await fresh()}/assign", manager_id=people["marina"].id),
                "price": await person.put(f"{await fresh()}/price", price=7),
                "comment": await person.post(f"{await fresh()}/comments", text="x"),
                "note": await person.post(f"{await fresh()}/comments", text="x", internal=True),
            }
            for action, answer in answers.items():
                assert answer.is_success == allowed[action], (name, status, action, answer.text)
            for target in Status:
                answer = await person.post(f"{await fresh()}/status", status=target.value)
                assert answer.is_success == (target.value in allowed["statuses"]), (name, status, target)
            checked += len(answers) + len(Status)
    assert checked == 200
