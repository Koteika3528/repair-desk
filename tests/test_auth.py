import asyncio
import base64
import json
import uuid
from datetime import timedelta

import jwt
from sqlalchemy import select, update

from app.models import Attempt, LoginSession, Role, User, now
from tests.people import PASSWORD, Person, Shop, code


async def refresh(shop: Shop, token: str) -> dict[str, str] | str:
    response = await shop.http.post("/api/auth/refresh", json={"refresh_token": token})
    return response.json() if response.is_success else code(response)


async def test_registration_makes_a_client(shop: Shop) -> None:
    data = {"email": "New.Person@Example.com", "name": "  New   person ", "password": "long-enough-1"}
    response = await shop.http.post("/api/auth/register", json=data)
    assert response.status_code == 201
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    me = (await shop.http.get("/api/auth/me", headers=headers)).json()
    assert (me["email"], me["name"], me["role"]) == ("new.person@example.com", "New person", "client")
    assert (await shop.login("NEW.person@example.com", "long-enough-1")).status_code == 200
    assert code(await shop.http.post("/api/auth/register", json=data)) == "409 email_taken"


async def test_role_cannot_be_asked_for_at_registration(shop: Shop) -> None:
    data = {"email": "x@example.com", "name": "Some one", "password": "long-enough-1"}
    for extra in ({"role": "admin"}, {"is_active": True}, {"id": 1}):
        response = await shop.http.post("/api/auth/register", json=data | extra)
        assert code(response) == "422 invalid_data"


async def test_two_registrations_with_one_address(shop: Shop) -> None:
    data = {"email": "x@example.com", "name": "Some one", "password": "long-enough-1"}
    answers = await asyncio.gather(*(shop.http.post("/api/auth/register", json=data) for _ in range(4)))
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409, 409]


async def test_password_is_stored_as_argon2id(shop: Shop) -> None:
    data = {"email": "x@example.com", "name": "Some one", "password": "long-enough-1"}
    await shop.http.post("/api/auth/register", json=data)
    async with shop.db() as db:
        stored = await db.scalar(select(User.password_hash))
    assert stored is not None
    assert stored.startswith("$argon2id$")


async def test_unknown_address_and_wrong_password_look_the_same(shop: Shop) -> None:
    await shop.person("anna")
    known = await shop.login("anna@example.com", "wrong")
    unknown = await shop.login("nobody@example.com", "wrong")
    assert code(known) == "401 wrong_credentials"
    assert known.text == unknown.text


async def test_refresh_token_works_once_and_a_copy_closes_the_sign_in(shop: Shop) -> None:
    anna = await shop.person("anna")
    second = await refresh(shop, anna.tokens["refresh_token"])
    assert isinstance(second, dict)
    third = await refresh(shop, second["refresh_token"])
    assert isinstance(third, dict)
    assert await refresh(shop, anna.tokens["refresh_token"]) == "401 token_reused"
    # Nobody knows who holds the copy, so the newest pair stops as well.
    assert await refresh(shop, third["refresh_token"]) == "401 session_ended"
    anna.tokens = third
    assert code(await anna.get("/auth/me")) == "401 session_ended"


async def test_one_refresh_token_used_by_many_at_once(shop: Shop) -> None:
    anna = await shop.person("anna")
    answers = await asyncio.gather(*(refresh(shop, anna.tokens["refresh_token"]) for _ in range(8)))
    assert sum(isinstance(answer, dict) for answer in answers) == 1


async def test_broken_refresh_tokens(shop: Shop) -> None:
    anna = await shop.person("anna")
    for token in ("", "x", ".", anna.tokens["access_token"], f"{uuid.uuid4().hex}.{'a' * 43}"):
        assert await refresh(shop, token) == "401 session_ended"


async def test_sign_out_works_at_once(shop: Shop) -> None:
    anna = await shop.person("anna")
    other = Person(shop.http, _user(anna), (await shop.login(anna.email)).json())
    assert (await anna.post("/auth/logout")).status_code == 204
    assert code(await anna.get("/auth/me")) == "401 session_ended"
    assert await refresh(shop, anna.tokens["refresh_token"]) == "401 session_ended"
    assert (await other.get("/auth/me")).status_code == 200


async def test_sign_out_everywhere(shop: Shop) -> None:
    anna, pavel = await shop.person("anna"), await shop.person("pavel")
    other = Person(shop.http, _user(anna), (await shop.login(anna.email)).json())
    await anna.post("/auth/logout?everywhere=true")
    assert code(await other.get("/auth/me")) == "401 session_ended"
    assert (await pavel.get("/auth/me")).status_code == 200


async def test_block_works_at_once_and_unblock_needs_a_new_sign_in(shop: Shop) -> None:
    anna, irina = await shop.person("anna"), await shop.person("irina", Role.ADMIN)
    await irina.patch(f"/users/{anna.id}", is_active=False)
    assert code(await anna.get("/orders")) == "403 account_blocked"
    assert await refresh(shop, anna.tokens["refresh_token"]) == "401 session_ended"
    assert code(await shop.login(anna.email)) == "403 account_blocked"
    assert code(await shop.login(anna.email, "wrong")) == "401 wrong_credentials"
    await irina.patch(f"/users/{anna.id}", is_active=True)
    assert code(await anna.get("/orders")) == "401 session_ended"
    assert (await shop.login(anna.email)).status_code == 200


async def test_new_role_works_with_the_old_token(shop: Shop) -> None:
    oleg, irina = await shop.person("oleg", Role.MANAGER), await shop.person("irina", Role.ADMIN)
    order = await shop.order(irina)
    assert (await oleg.get(f"/orders/{order}")).status_code == 200
    await irina.patch(f"/users/{oleg.id}", role="client")
    assert code(await oleg.get(f"/orders/{order}")) == "404 not_found"
    await irina.patch(f"/users/{oleg.id}", role="admin")
    assert (await oleg.get("/users")).status_code == 200


async def test_forged_and_expired_access_tokens(shop: Shop) -> None:
    anna = await shop.person("anna")
    secret = shop.app.state.settings.secret_key.get_secret_value()
    claims = jwt.decode(anna.tokens["access_token"], secret, algorithms=["HS256"])
    assert set(claims) == {"sub", "sid", "iat", "exp"}  # No role inside, it is read from the database.

    def part(data: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    without = {key: value for key, value in claims.items() if key != "exp"}
    for token in (
        f"{part({'alg': 'none', 'typ': 'JWT'})}.{part(claims)}.",
        jwt.encode(claims, "another-secret-of-a-good-length-0123", algorithm="HS256"),
        jwt.encode(claims, secret + "x" * 64, algorithm="HS512"),
        jwt.encode(claims | {"exp": now() - timedelta(seconds=1)}, secret, algorithm="HS256"),
        jwt.encode(without, secret, algorithm="HS256"),
        jwt.encode(claims | {"sid": "not-a-uuid"}, secret, algorithm="HS256"),
        jwt.encode(claims | {"sub": "one"}, secret, algorithm="HS256"),
        anna.tokens["refresh_token"],
    ):
        anna.tokens = {"access_token": token}
        assert code(await anna.get("/auth/me")) == "401 token_expired"
    # Signed by us, but the sign-in belongs to somebody else.
    pavel = await shop.person("pavel")
    anna.tokens = {"access_token": jwt.encode(claims | {"sub": str(pavel.id)}, secret, algorithm="HS256")}
    assert code(await anna.get("/auth/me")) == "401 session_ended"


async def test_old_sign_in_ends_by_itself(shop: Shop) -> None:
    anna = await shop.person("anna")
    async with shop.db() as db:
        await db.execute(update(LoginSession).values(expires_at=now() - timedelta(seconds=1)))
        await db.commit()
    assert code(await anna.get("/auth/me")) == "401 session_ended"
    assert await refresh(shop, anna.tokens["refresh_token"]) == "401 session_ended"


async def test_guessing_a_password_in_parallel(shop: Shop) -> None:
    """The attempt is counted before the password is checked, so a burst does not slip through."""
    anna = await shop.person("anna")
    answers = await asyncio.gather(*(shop.login(anna.email, f"wrong-{i}") for i in range(12)))
    assert sorted(answer.status_code for answer in answers) == [401] * 5 + [429] * 7
    late = await shop.login(anna.email)
    assert code(late) == "429 too_many_attempts"
    assert 0 < int(late.headers["Retry-After"]) <= 15 * 60
    # The owner comes from another address and is not locked out.
    async with shop.from_ip("10.0.0.2") as home:
        assert (await shop.login(anna.email, http=home)).status_code == 200


async def test_guessing_one_password_for_many_people(shop: Shop) -> None:
    answers = [(await shop.login(f"p{i}@example.com", "qwerty")).status_code for i in range(22)]
    assert answers == [401] * 20 + [429] * 2


async def test_ipv6_neighbours_count_as_one(shop: Shop) -> None:
    for i in range(22):
        async with shop.from_ip(f"2001:db8::{i}") as http:
            answer = await shop.login(f"p{i}@example.com", "qwerty", http)
    assert answer.status_code == 429
    async with shop.from_ip("2001:db8:1::1") as http:
        assert (await shop.login("p1@example.com", "qwerty", http)).status_code == 401


async def test_right_password_clears_the_counter(shop: Shop) -> None:
    anna = await shop.person("anna")
    for _ in range(3):
        for _ in range(4):
            assert (await shop.login(anna.email, "wrong")).status_code == 401
        assert (await shop.login(anna.email)).status_code == 200


async def test_limit_ends_with_time(shop: Shop) -> None:
    anna = await shop.person("anna")
    for _ in range(6):
        await shop.login(anna.email, "wrong")
    assert (await shop.login(anna.email)).status_code == 429
    async with shop.db() as db:
        await db.execute(update(Attempt).values(resets_at=now()))
        await db.commit()
    assert (await shop.login(anna.email)).status_code == 200


async def test_new_password_closes_other_devices(shop: Shop) -> None:
    anna = await shop.person("anna")
    other = Person(shop.http, _user(anna), (await shop.login(anna.email)).json())
    wrong = await anna.post("/auth/password", old_password="wrong", new_password="new-password-1")
    assert code(wrong) == "403 wrong_password"
    done = await anna.post("/auth/password", old_password=PASSWORD, new_password="new-password-1")
    assert done.status_code == 204
    assert (await anna.get("/auth/me")).status_code == 200
    assert code(await other.get("/auth/me")) == "401 session_ended"
    assert (await shop.login(anna.email)).status_code == 401
    assert (await shop.login(anna.email, "new-password-1")).status_code == 200


async def test_demo_accounts_are_closed_outside_the_demo_mode(shop: Shop) -> None:
    demo = await shop.person("demo", Role.ADMIN, is_demo=True)
    assert code(await shop.login("demo@example.com")) == "403 demo_is_off"
    assert demo.tokens["error"]["code"] == "demo_is_off"


def _user(person: Person) -> User:
    return User(id=person.id, name=person.name, email=person.email)
