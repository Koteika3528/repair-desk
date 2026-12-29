# Repair desk: an API with roles

English · [Русский](README.ru.md)

Orders of a small repair shop. A client hands in a device and follows the order, a manager works on it, an administrator runs everything. The server checks every right, and the page has buttons that try to break the rules, so you can see it refuse.

> This is a demo project. The shop, people, orders and prices are made up, and the demo data is in Russian.

<img src="docs/page.png" width="640" alt="The client's page: orders on the left, rights on the right"> <img src="docs/phone.png" width="200" alt="The same page on a phone">

## Start in three steps

You need [Docker](https://docs.docker.com/get-started/get-docker/).

1. Download the code (green *Code* button, *Download ZIP*), unpack it and open a terminal in its folder.
2. Run `docker compose up -d --build --wait`
3. Open <http://localhost:8000>

There is nothing to fill in: the demo people and orders are created on the first start. The button in the corner switches the page to English. Swagger is at <http://localhost:8000/docs>. If port 8000 is taken, put `PORT=8080` into a file named `.env`.

`docker compose down` stops it, `docker compose down -v` also deletes the data.

## Who can do what

| | Client | Manager | Administrator |
| --- | --- | --- | --- |
| Create an order | yes | no | no |
| See orders | only their own | all | all |
| Take a free order | no | yes | assigns a manager |
| Set the price, change the status | cancels a new order | only orders they took | any order |
| Write comments | in their orders | yes | yes |
| Internal notes | never sees them | yes | yes |
| Roles and blocking | no | no | yes, except themselves |

**Try this:** as the administrator, block Анна under "People", then go back to the client tab. The access is gone at once, although her token has not expired.

The page signs in as Анна, Олег and Ирина. Two more people, `pavel@example.com` and `marina@example.com`, have the same password, `demo-password`.

## Real work instead of the demo

1. Delete the demo data: `docker compose down -v`
2. Copy `.env.example` to `.env` and fill in the first two lines.
3. Run `docker compose up -d --build --wait` and register on the page.
4. Make yourself the administrator: `docker compose exec api python -m app.make_admin you@example.com`

Without the demo mode the server does not start with a missing or weak key or with the demo password of the database, and demo accounts cannot sign in. It listens only on this computer: put a reverse proxy with HTTPS in front of it.

Backup and restore:

```sh
docker compose exec db pg_dump -U desk -Fc -f /tmp/desk.dump desk
docker compose cp db:/tmp/desk.dump desk.dump
```

```sh
docker compose stop api
docker compose cp desk.dump db:/tmp/desk.dump
docker compose exec db pg_restore -U desk -d desk --clean --if-exists /tmp/desk.dump
docker compose start api
```

## Not included

Letters (address confirmation, a forgotten password), files and photos, payments, HTTPS. They can be added for a particular task.

## For developers

Python 3.13, FastAPI, SQLAlchemy 2, PostgreSQL 18, Alembic. The page is plain JavaScript without a build and loads nothing from other sites; Swagger UI takes its files from a CDN.

```sh
docker compose run --rm --build tests
```

The tests run on a real PostgreSQL in a separate database. The linter and types, with the packages from `requirements-dev.txt`: `ruff check . && mypy`.

- **Rights.** All rules are in `app/rules.py`. The same checks answer requests and tell the page which buttons to draw. Someone else's order gives a client the same 404 as a missing one.
- **Sign-in.** An access token for 15 minutes and a refresh token that works once. A refresh token used twice closes the whole sign-in, because one of the two is a copy. The cost: if the answer to a renewal is lost on the way, the person signs in again.
- **Changes at once.** The role, the block and the sign-out are read from the database on every request, not from the token.
- **Passwords.** Argon2id. Five wrong attempts for one address from one IP, then a pause; there are wider limits for the address and for the IP. The counters are in PostgreSQL.
- **Two people at once.** The order row is locked while a step is checked: of twenty attempts to take an order one passes.
- **Errors.** One shape, `{"error": {"code", "message", "details"}}`. The reason of an unexpected error stays in the log, under the number from the answer.
- **Container.** Not root, read-only, without extra privileges, with a health check. Migrations run at the start.
- **Tokens on the page.** They are in `sessionStorage`, so that three roles can be open side by side. For a product with one sign-in, an `httpOnly` cookie is the better place.

Author: koteika3528, Telegram [@kotik3528](https://t.me/kotik3528). License: [MIT](LICENSE).
