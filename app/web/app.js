import { call, enter, forget, publicGet, signedIn, watchAnswers } from "./api.js";
import { TEXTS } from "./texts.js";

const $ = (id) => document.getElementById(id);
const OVER = ["account_blocked", "session_ended", "token_reused", "token_expired", "not_signed_in", "demo_is_off"];

const state = {
  language: localStorage.getItem("language") === "en" ? "en" : "ru",
  config: { demo: false, accounts: [] },
  tab: "own",
  me: {}, // tab -> the person who signed in there
  view: "orders",
  orderId: null,
  shownId: null,
  filters: { status: "", scope: "all", sort: "-created_at" },
  log: [],
  drawing: 0,
};

const t = () => TEXTS[state.language];
const api = (method, path, body) => call(state.tab, method, path, body);

// Text always goes in as text, never as HTML: names and comments are written by strangers.
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "class") node.className = value;
    else if (typeof value === "boolean") node.toggleAttribute(name, value);
    else node.setAttribute(name, value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

const button = (text, onclick, props = {}) => h("button", { type: "button", onclick, ...props }, text);
const money = (price) => `${price.toLocaleString(state.language)} ₽`;
const moment = (iso) =>
  new Date(iso).toLocaleString(state.language, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

function explain(problem) {
  const text = t().errors[problem.code] ?? problem.message;
  if (problem.code !== "invalid_data") return text;
  const fields = problem.details.map(({ field }) => t().fields[field] ?? field);
  return `${text} ${[...new Set(fields)].join(", ")}.`;
}

function notice(text) {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

// Runs what a button does: no double press, and the reason of a refusal is shown.
async function run(control, action) {
  notice("");
  if (control) control.disabled = true;
  try {
    await action();
  } catch (problem) {
    if (!problem.code) throw problem;
    if (OVER.includes(problem.code) && signedIn(state.tab)) drawOver(problem);
    else notice(explain(problem));
  } finally {
    if (control) control.disabled = false;
  }
}

const act = (text, action, props) => button(text, (event) => run(event.currentTarget, action), props);

// For steps that cannot be taken back: the first press asks, the second does.
function carefully(text, action) {
  let sure = false;
  const control = button(text, () => {
    if (sure) return run(control, action);
    sure = true;
    control.textContent = t().sure;
    setTimeout(() => {
      sure = false;
      control.textContent = text;
    }, 4000);
  });
  return control;
}

function form(fields, submitText, action, ...extra) {
  const submit = h("button", { type: "submit", class: "main" }, submitText);
  const onsubmit = (event) => {
    event.preventDefault();
    run(submit, () => action(new FormData(node)));
  };
  const node = h("form", { onsubmit }, fields, h("div", { class: "row" }, submit, extra));
  return node;
}

const field = (label, name, props = {}, tag = "input") => h("label", {}, label, h(tag, { name, required: true, ...props }));

function select(label, options, value, onchange) {
  const node = h(
    "select",
    { "aria-label": label, onchange: () => onchange(node.value) },
    Object.entries(options).map(([key, text]) => h("option", { value: key, selected: key === value }, text)),
  );
  return node;
}

// Frame

function drawFrame() {
  const { demo } = state.config;
  document.body.classList.toggle("demo", demo); // The lists of rights and answers are only for the demo.
  document.documentElement.lang = state.language;
  document.title = t().title;
  $("title").textContent = t().title;
  $("lead").textContent = demo ? t().lead : t().leadPlain;
  $("demo-mark").textContent = t().demo;
  $("demo-mark").hidden = !demo;
  $("footer").textContent = t().footer;
  $("footer").hidden = !demo;
  $("language").textContent = t().language;
  const tabs = state.config.accounts.map(({ role, name }) => {
    const known = state.me[role];
    return roleTab(role, t().roles[known?.role ?? role], name);
  });
  const own = state.me.own;
  tabs.push(roleTab("own", own ? t().roles[own.role] : t().own, own ? own.name : t().ownHint));
  $("roles").replaceChildren(...tabs);
  $("roles").hidden = !demo;
}

const roleTab = (tab, title, person) =>
  h(
    "button",
    { type: "button", "aria-pressed": String(state.tab === tab), onclick: () => open(tab) },
    h("strong", {}, title),
    h("span", {}, person),
  );

function drawLog() {
  const rows = state.log.map(({ method, path, status, answer }) =>
    h(
      "details",
      {},
      h("summary", {}, h("code", {}, `${method} ${path}`), h("strong", {}, String(status))),
      h("pre", {}, answer ? JSON.stringify(answer, null, 2) : "—"),
    ),
  );
  $("log").replaceChildren(h("h2", {}, t().log), h("p", { class: "soft small" }, t().logHint), ...rows);
}

// Tabs and sign-in

async function open(tab) {
  state.tab = tab;
  state.view = "orders";
  state.orderId = null;
  state.filters = { status: "", scope: "all", sort: "-created_at" };
  notice("");
  drawFrame();
  const account = state.config.accounts.find(({ role }) => role === tab);
  await run(null, async () => {
    if (!signedIn(tab)) {
      if (!account) return drawEntrance();
      await enter(tab, "login", { email: account.email, password: account.password });
    }
    await draw();
  });
}

function drawOver(problem) {
  state.drawing += 1;
  const again = () => {
    forget(state.tab);
    delete state.me[state.tab];
    return open(state.tab);
  };
  const buttons = [act(t().signInAgain, again, { class: "main" })];
  if (problem.code === "account_blocked" && state.config.demo && state.tab !== "admin") {
    buttons.push(button(t().roles.admin, () => open("admin")));
  }
  $("rights").replaceChildren();
  $("work").replaceChildren(h("p", { class: "problem", role: "alert" }, explain(problem)), h("div", { class: "row" }, buttons));
}

function drawEntrance(register = false) {
  state.drawing += 1;
  const submit = async (data) => {
    await enter(state.tab, register ? "register" : "login", Object.fromEntries(data));
    await draw();
  };
  $("rights").replaceChildren();
  $("work").replaceChildren(
    h("h2", {}, register ? t().register : t().login),
    register && state.config.demo ? h("p", { class: "soft" }, t().registerHint) : "",
    form(
      [
        register && field(t().name, "name", { maxlength: "80", autocomplete: "name" }),
        field(t().email, "email", { type: "email", maxlength: "254", autocomplete: "username" }),
        field(register ? t().newPassword : t().password, "password", {
          type: "password",
          maxlength: "128",
          autocomplete: register ? "new-password" : "current-password",
          ...(register && { minlength: "10" }),
        }),
      ],
      register ? t().register : t().login,
      submit,
      button(register ? t().haveAccount : t().noAccount, () => drawEntrance(!register), { class: "quiet" }),
    ),
  );
}

// The work area. A newer drawing wins over an older one that is still waiting for the server.

async function draw() {
  const turn = ++state.drawing;
  const { tab, view, orderId } = state;
  const me = await api("GET", "/api/auth/me");
  if (view === "people" && me.role !== "admin") state.view = "orders";
  state.me[tab] = me;
  const content = orderId ? await orderView(me, orderId) : view === "people" ? await peopleView(me) : await ordersView(me);
  if (turn !== state.drawing) return;
  drawFrame();
  drawRights(me);
  const work = $("work");
  const focused = work.contains(document.activeElement);
  work.replaceChildren(...content);
  if (focused) work.focus({ preventScroll: true });
  if (orderId !== state.shownId) work.scrollIntoView({ block: "nearest" });
  state.shownId = orderId;
}

const show = (change) => {
  Object.assign(state, change);
  return draw();
};

function sections(me) {
  const tabs = [
    ["orders", t().orders],
    ["people", t().people],
  ].map(([view, text]) =>
    act(text, () => show({ view, orderId: null }), { "aria-pressed": String(state.view === view), class: state.view === view ? "main" : "" }),
  );
  const leave = act(t().logout, async () => {
    await api("POST", "/api/auth/logout");
    forget(state.tab);
    delete state.me[state.tab];
    drawFrame();
    drawEntrance();
  });
  return h("div", { class: "row" }, me.role === "admin" ? tabs : h("h2", {}, t().orders), state.tab === "own" && leave);
}

async function ordersView(me) {
  const { filters } = state;
  const list = h("ul", { class: "list" });
  const more = h("div");
  const load = async (offset) => {
    const query = new URLSearchParams({ ...filters, limit: 20, offset });
    if (!filters.status) query.delete("status");
    const page = await api("GET", `/api/orders?${query}`);
    list.append(...page.items.map(orderRow));
    const next = offset + page.items.length;
    more.replaceChildren(next < page.total ? act(t().more, () => load(next)) : "");
    if (!page.total) more.replaceChildren(h("p", { class: "soft" }, t().empty));
  };
  await load(0);
  const filter = (name) => (value) => run(null, () => show({ filters: { ...state.filters, [name]: value } }));
  return [
    sections(me),
    me.role === "client" && newOrder(),
    h(
      "div",
      { class: "row" },
      select(t().filterStatus, { "": t().allStatuses, ...t().status }, filters.status, filter("status")),
      me.role === "manager" && select(t().filterScope, t().scope, filters.scope, filter("scope")),
      select(t().filterSort, t().sort, filters.sort, filter("sort")),
    ),
    list,
    more,
  ].filter(Boolean);
}

const badge = (status) => h("span", { class: `status ${status}` }, t().status[status]);

function summary({ client, manager, price }) {
  const people = `${client.name} · ${t().manager.toLowerCase()}: ${manager?.name ?? t().nobody}`;
  return price === null ? people : `${people} · ${money(price)}`;
}

const orderRow = (order) =>
  h(
    "li",
    {},
    h(
      "button",
      { type: "button", class: "order", onclick: (event) => run(event.currentTarget, () => show({ orderId: order.id })) },
      h("span", { class: "number" }, `№ ${order.id}`),
      h("strong", {}, order.device),
      badge(order.status),
      h("span", { class: "people" }, summary(order)),
    ),
  );

function newOrder() {
  const create = async (data) => {
    const order = await api("POST", "/api/orders", Object.fromEntries(data));
    await show({ orderId: order.id });
  };
  const place = h("div", {});
  const opener = button(
    t().newOrder,
    () => {
      opener.hidden = true;
      place.append(
        form(
          [field(t().device, "device", { minlength: "2", maxlength: "120" }), field(t().problem, "problem", { maxlength: "2000" }, "textarea")],
          t().send,
          create,
        ),
      );
      place.querySelector("input").focus();
    },
    { class: "main" },
  );
  place.append(h("div", { class: "row" }, opener));
  return place;
}

async function orderView(me, id) {
  const path = `/api/orders/${id}`;
  const [order, events, managers] = await Promise.all([
    api("GET", path),
    api("GET", `${path}/events?limit=100`),
    me.role === "admin" ? api("GET", "/api/users?role=manager&limit=100") : null,
  ]);
  const { allowed } = order;
  const after = (request) => async () => {
    try {
      await request();
    } finally {
      await draw(); // After a refusal too: somebody else may have changed the order.
    }
  };
  const move = (status) => after(() => api("POST", `${path}/status`, { status }));
  const fact = (name, value) => [h("dt", {}, name), h("dd", {}, value)];

  let assign = null;
  if (allowed.assign) {
    const free = managers.items.filter((person) => person.is_active && person.id !== order.manager?.id);
    const names = Object.fromEntries(free.map((person) => [person.id, person.name]));
    const chosen = select(t().manager, names, "", () => {});
    const send = () => api("POST", `${path}/assign`, { manager_id: Number(chosen.value) });
    assign = free.length > 0 && h("div", { class: "row" }, chosen, act(t().assign, after(send)));
  }
  return [
    h("div", { class: "row" }, act(t().back, () => show({ orderId: null }), { class: "quiet" })),
    h("div", { class: "row" }, h("h2", {}, `№ ${order.id}. ${order.device}`), badge(order.status)),
    h("p", { class: "text" }, order.problem),
    h(
      "dl",
      { class: "facts" },
      fact(t().client, order.client.email ? `${order.client.name}, ${order.client.email}` : order.client.name),
      fact(t().manager, order.manager?.name ?? t().nobody),
      fact(t().price, order.price === null ? t().noPrice : money(order.price)),
      fact(t().created, moment(order.created_at)),
    ),
    h(
      "div",
      { class: "row" },
      allowed.take && act(t().take, after(() => api("POST", `${path}/take`)), { class: "main" }),
      allowed.statuses.map((status) =>
        status === "cancelled" || status === "closed"
          ? carefully(t().move[status], move(status))
          : act(t().move[status], move(status), { class: status === "ready" ? "main" : "" }),
      ),
    ),
    allowed.price &&
      form(
        field(t().priceLabel, "price", { type: "number", min: "0", max: "100000000", step: "1", value: String(order.price ?? "") }),
        t().savePrice,
        (data) => after(() => api("PUT", `${path}/price`, { price: Number(data.get("price")) }))(),
      ),
    assign,
    allowed.comment &&
      form(
        [
          field(t().comment, "text", { maxlength: "2000" }, "textarea"),
          allowed.note && h("label", {}, h("input", { type: "checkbox", name: "internal" }), t().internal),
        ],
        t().send,
        async (data) => {
          await api("POST", `${path}/comments`, { text: data.get("text"), internal: data.has("internal") });
          await draw();
        },
      ),
    h("h3", {}, t().history),
    h("ol", { class: "events" }, events.items.map(eventRow)),
  ].filter(Boolean);
}

function eventRow(event) {
  let { value } = event;
  if (event.kind === "status") value = t().status[value];
  if (event.kind === "price") value = money(Number(value));
  return h(
    "li",
    { class: `kind-${event.kind}` },
    h("div", { class: "soft small" }, `${event.author}, ${t().roles[event.author_role].toLowerCase()} · ${moment(event.created_at)}`),
    h("div", { class: "text" }, `${t().events[event.kind]} ${value}`.trim()),
  );
}

async function peopleView(me) {
  const list = h("ul", { class: "list" });
  const more = h("div");
  const change = (person, patch) => async () => {
    try {
      await api("PATCH", `/api/users/${person.id}`, patch);
    } finally {
      await draw();
    }
  };
  const row = (person) => {
    const mine = person.id === me.id;
    const role = select(t().roleOf + person.name, t().roles, person.role, (value) => run(role, change(person, { role: value })));
    role.disabled = mine;
    const access = act(person.is_active ? t().block : t().unblock, change(person, { is_active: !person.is_active }));
    const mark = mine ? ` (${t().you})` : person.is_active ? "" : ` (${t().blocked})`;
    return h(
      "li",
      { class: "person" },
      h("div", {}, h("strong", {}, person.name), mark, h("div", { class: "soft small" }, person.email)),
      role,
      !mine && access,
    );
  };
  const load = async (offset) => {
    const page = await api("GET", `/api/users?limit=20&offset=${offset}`);
    list.append(...page.items.map(row));
    const next = offset + page.items.length;
    more.replaceChildren(next < page.total ? act(t().more, () => load(next)) : "");
  };
  await load(0);
  const reset = async () => {
    await api("POST", "/api/demo/reset");
    forget();
    state.me = {};
    await open("admin");
  };
  return [
    sections(me),
    list,
    more,
    state.config.demo && h("div", {}, h("p", { class: "soft small" }, t().resetHint), carefully(t().reset, reset)),
  ].filter(Boolean);
}

// Rights: each "cannot" sends a real request, and the refusal comes from the server.

const PROBES = {
  foreign: (orders) => {
    const own = new Set(orders.map((order) => order.id));
    let id = 1;
    while (own.has(id)) id += 1;
    return ["GET", `/api/orders/${id}`];
  },
  ownPrice: (orders) => orders[0] && ["PUT", `/api/orders/${orders[0].id}/price`, { price: 1 }],
  note: (orders) => orders[0] && ["POST", `/api/orders/${orders[0].id}/comments`, { text: "?", internal: true }],
  users: () => ["GET", "/api/users"],
  otherManager: (orders, me) => {
    const order = orders.find(({ manager, status }) => manager && manager.id !== me.id && status === "in_progress");
    return order && ["PUT", `/api/orders/${order.id}/price`, { price: 1 }];
  },
  takeTaken: (orders) => {
    const order = orders.find(({ manager }) => manager);
    return order && ["POST", `/api/orders/${order.id}/take`];
  },
  promote: (_, me) => ["PATCH", `/api/users/${me.id}`, { role: "admin" }],
  create: () => ["POST", "/api/orders", { device: "Test", problem: "Test" }],
  demote: (_, me) => ["PATCH", `/api/users/${me.id}`, { role: "client" }],
  noPrice: (orders) => {
    const order = orders.find(({ status, price }) => status === "in_progress" && price === null);
    return order && ["POST", `/api/orders/${order.id}/status`, { status: "ready" }];
  },
  assignClient: (orders) => {
    const order = orders.find(({ allowed }) => allowed.assign);
    return order && ["POST", `/api/orders/${order.id}/assign`, { manager_id: order.client.id }];
  },
};

function drawRights(me) {
  const rights = t().rights[me.role];
  const probe = (name) => {
    const answer = h("p", { class: "answer", role: "status", hidden: true });
    const attempt = async () => {
      const { items } = await api("GET", "/api/orders?limit=100");
      const request = PROBES[name](items, me);
      let text = t().nothingToTry;
      if (request) {
        try {
          await api(...request);
          text = t().allowedAnyway;
        } catch (problem) {
          if (OVER.includes(problem.code)) throw problem;
          text = `${problem.status || ""} ${explain(problem)}`;
        }
      }
      answer.textContent = text;
      answer.hidden = false;
    };
    return h("li", {}, h("span", {}, rights.cannot[name]), act(t().check, attempt), answer);
  };
  $("rights").replaceChildren(
    h("h2", {}, `${t().roles[me.role]}: ${me.name}`),
    h("h3", {}, t().can),
    h("ul", { class: "can" }, rights.can.map((text) => h("li", {}, text))),
    h("h3", {}, t().cannot),
    h("ul", { class: "cannot" }, Object.keys(rights.cannot).map(probe)),
  );
}

// Start

$("language").addEventListener("click", () => {
  state.language = state.language === "ru" ? "en" : "ru";
  localStorage.setItem("language", state.language);
  drawLog();
  drawFrame();
  if (signedIn(state.tab)) run(null, draw);
  else open(state.tab);
});

watchAnswers((entry) => {
  state.log = [entry, ...state.log].slice(0, 8);
  drawLog();
});

try {
  state.config = await publicGet("/api/demo");
} catch (problem) {
  notice(explain(problem));
}
drawLog();
await open(state.config.demo ? "client" : "own");
