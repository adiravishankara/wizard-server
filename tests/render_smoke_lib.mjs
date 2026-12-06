/**
 * Shared jsdom harness for app.js renderGame smoke checks.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(ROOT, "app/static/index.html"), "utf8");
const jsSource = fs.readFileSync(path.join(ROOT, "app/static/app.js"), "utf8");

export function loadDom(width = 390) {
  const dom = new JSDOM(html, {
    url: "http://127.0.0.1:8777/",
    pretendToBeVisual: true,
    runScripts: "outside-only",
  });
  const { window } = dom;
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true });
  Object.defineProperty(window, "innerHeight", { value: 844, configurable: true });
  window.matchMedia = (query) => {
    const max = /max-width:\s*(\d+)px/.exec(query);
    const min = /min-width:\s*(\d+)px/.exec(query);
    let matches = false;
    if (max) matches = width <= Number(max[1]);
    if (min) matches = width >= Number(min[1]);
    return {
      matches,
      media: query,
      addEventListener() {},
      removeEventListener() {},
      addListener() {},
      removeListener() {},
    };
  };
  window.WebSocket = class {
    constructor() { this.readyState = 1; }
    send() {}
    close() {}
    addEventListener() {}
  };
  window.Chart = class { constructor() {} update() {} destroy() {} };
  window.PointsChart = {
    mount: () => ({ destroy() {}, update() {} }),
    distinctHues: (xs) => (xs || []).map((_, i) => i * 40),
  };
  window.alert = () => {};
  window.scrollTo = () => {};
  window.fetch = async () => ({ ok: true, status: 200, json: async () => ({}) });
  window.requestAnimationFrame = (cb) => setTimeout(cb, 0);
  window.cancelAnimationFrame = (id) => clearTimeout(id);

  const errors = [];
  window.addEventListener("error", (e) => errors.push(String(e.message || e.error)));
  const origErr = window.console.error.bind(window.console);
  window.console.error = (...args) => {
    errors.push(args.map(String).join(" "));
    origErr(...args);
  };

  const hooked = `${jsSource}\n;globalThis.__WIZARD__ = { S, renderGame, syncMenuRoom, renderSeats };\n`;
  window.eval(hooked);
  return { window, document: window.document, errors, W: window.__WIZARD__ };
}

export function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

/**
 * Render one player view and assert the hand (and optional bid/trump UI) is present.
 */
export function assertHandRenders(state, opts = {}) {
  const width = opts.width || 390;
  const label = opts.label || `r${state.current_round}-${state.phase}-seat${state.player_id}`;
  const { document, errors, W } = loadDom(width);
  const $ = (id) => document.getElementById(id);

  W.S.session = {
    game_id: state.game_id || "smoke-room",
    player_id: state.player_id,
    token: "t",
    name: (state.players || [])[state.player_id] || "P",
  };
  $("games-home")?.classList.add("hidden");
  $("game-screen")?.classList.remove("hidden");
  W.S.state = state;
  W.S.bidVal = 0;
  W.S.selected = null;
  W.renderGame();

  const handCards = Array.isArray(state.hand) ? state.hand : [];
  const expectHand = handCards.length > 0 && state.phase !== "lobby";
  const hand = $("hand");
  const handPanel = $("hand-panel");
  const bidPanel = $("bid-panel");
  const oppRail = $("opp-rail");
  const trumpPanel = $("trump-panel");

  assert(!$("g-room"), `${label}: header room button must stay removed`);

  if (expectHand) {
    assert(handPanel && !handPanel.classList.contains("hidden"), `${label}: hand panel visible`);
    assert(
      hand && hand.querySelectorAll(".pcard").length === handCards.length,
      `${label}: expected ${handCards.length} hand cards, got ${hand?.querySelectorAll(".pcard").length}`,
    );
  }

  if (state.phase !== "lobby" && (state.players || []).length > 1) {
    assert(oppRail && !oppRail.classList.contains("hidden"), `${label}: opp rail visible`);
    const pills = oppRail.querySelectorAll(".opp-pill").length;
    assert(pills === (state.players.length - 1), `${label}: opp pills ${pills}`);
  }

  const myBid = state.bids && Object.prototype.hasOwnProperty.call(state.bids, String(state.player_id))
    ? state.bids[String(state.player_id)]
    : undefined;
  const openBid = state.hook_rule || state.bidding_mode === "canadian"
    ? false
    : (state.bidding_mode === "simultaneous" || state.bidding_mode === "secret");
  const expectBid = state.phase === "bidding" && myBid === undefined
    && (openBid || state.current_player === state.player_id);
  if (expectBid) {
    assert(bidPanel && !bidPanel.classList.contains("hidden"), `${label}: bid panel visible`);
    assert(bidPanel.querySelectorAll(".bid-num").length >= 1, `${label}: bid nums`);
  }

  const expectTrump = state.phase === "waiting_trump" && state.current_player === state.player_id;
  if (expectTrump) {
    assert(trumpPanel && !trumpPanel.classList.contains("hidden"), `${label}: trump bar visible`);
    assert(trumpPanel.querySelectorAll("[data-suit]").length === 4, `${label}: trump suits`);
  }

  const renderErrs = errors.filter((e) => /wizard render:/.test(e) || /TypeError|ReferenceError/.test(e));
  assert(renderErrs.length === 0, `${label}: render errors ${renderErrs.join(" | ")}`);
  return label;
}
