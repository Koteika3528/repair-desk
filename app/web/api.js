// Talks to the API. Each tab of the page has its own sign-in, so three roles can be open side by side.
// The tokens live in sessionStorage: they are gone when the browser tab is closed.

export class ApiProblem extends Error {
  constructor(status, error) {
    super(error.message);
    this.status = status;
    this.code = error.code;
    this.details = error.details ?? [];
  }
}

const KEY = "repair-desk";
const tokens = JSON.parse(sessionStorage.getItem(KEY) ?? "{}");
const renewing = {};
let onAnswer = () => {};

export const watchAnswers = (listener) => (onAnswer = listener);
export const signedIn = (tab) => tab in tokens;

export function forget(tab) {
  if (tab) delete tokens[tab];
  else Object.keys(tokens).forEach((name) => delete tokens[name]);
  save();
}

function save() {
  sessionStorage.setItem(KEY, JSON.stringify(tokens));
}

async function send(method, path, body, accessToken) {
  const headers = {};
  if (body) headers["Content-Type"] = "application/json";
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let response;
  let answer = null;
  try {
    response = await fetch(path, { method, headers, body: body && JSON.stringify(body) });
    const text = await response.text();
    answer = text ? JSON.parse(text) : null;
  } catch {
    throw new ApiProblem(0, { code: "network", message: "Network error" });
  }
  // Tokens are not for the screen.
  onAnswer({ method, path, status: response.status, answer: answer?.access_token ? { "…": "tokens" } : answer });
  if (!response.ok) throw new ApiProblem(response.status, answer?.error ?? { code: "server_error", message: "" });
  return answer;
}

export async function enter(tab, action, data) {
  tokens[tab] = await send("POST", `/api/auth/${action}`, data);
  save();
}

export async function call(tab, method, path, body) {
  const pair = tokens[tab];
  if (!pair) throw new ApiProblem(401, { code: "session_ended", message: "" });
  try {
    return await send(method, path, body, pair.access_token);
  } catch (problem) {
    if (problem.code !== "token_expired") throw problem;
  }
  if (tokens[tab] === pair) await renew(tab);
  return send(method, path, body, tokens[tab]?.access_token);
}

// A refresh token works once, so parallel requests wait for one renewal.
function renew(tab) {
  renewing[tab] ??= enter(tab, "refresh", { refresh_token: tokens[tab].refresh_token }).finally(() => {
    delete renewing[tab];
  });
  return renewing[tab];
}

export const publicGet = (path) => send("GET", path);
