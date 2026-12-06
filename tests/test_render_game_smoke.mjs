/**
 * jsdom smoke: round-1 game states must paint hand + bid/opp UI.
 * Run: node tests/test_render_game_smoke.mjs
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "app/static/index.html"), "utf8");
const jsSource = fs.readFileSync(path.join(root, "app/static/app.js"), "utf8");

function baseState(overrides = {}) {
  return {
    game_id: "stood-poise-civil",
    player_id: 0,
    players: ["homeboy", "Dryham", "blue"],
    scores: [0, 0, 0],
    phase: "bidding",
    current_round: 1,
    current_player: 0,
    dealer_idx: 0,
    trump_suit: null,
    hand: [{ type: "regular", suit: "H", rank: 10 }],
    legal_moves: [],
    bids: {},
    trick_wins: [0, 0, 0],
    current_trick: [],
    hand_counts: [1, 1, 1],
    bidding_mode: "sequential",
    hook_rule: false,
    forbidden_bid: null,
    history: [],
    ready: [],
    flip: { kind: "jester", card: { type: "jester" }, suit: null },
    flow: { stage: null },
    round_pause: false,
    trick_complete: false,
    ...overrides,
  };
}

const scenarios = [
  {
    name: "r1 bidding no trump",
    state: baseState(),
    expectBid: true,
  },
  {
    name: "r1 bidding with trump",
    state: baseState({
      trump_suit: "S",
      flip: { kind: "suit", card: { type: "regular", suit: "S", rank: 7 }, suit: "S" },
    }),
    expectBid: true,
  },
  {
    name: "r1 bidding hook forbidden",
    state: baseState({ hook_rule: true, forbidden_bid: 0, dealer_idx: 0, current_player: 0 }),
    expectBid: true,
  },
  {
    name: "r1 playing no trump",
    state: baseState({
      phase: "playing",
      current_player: 0,
      bids: { "0": 0, "1": 1, "2": 0 },
      legal_moves: [0],
    }),
    expectBid: false,
  },
  {
    name: "r1 playing with trump",
    state: baseState({
      phase: "playing",
      trump_suit: "D",
      current_player: 0,
      bids: { "0": 1, "1": 0, "2": 0 },
      legal_moves: [0],
      flip: { kind: "suit", card: { type: "regular", suit: "D", rank: 4 }, suit: "D" },
    }),
    expectBid: false,
  },
  {
    name: "r1 bidding desktop-width viewport",
    state: baseState(),
    expectBid: true,
    width: 980,
  },
];

function loadDom(width = 390) {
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
    distinctHues: (xs) => xs.map((_, i) => i * 40),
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

  // Expose internals for assertions (app.js uses const / function scope).
  const hooked = `${jsSource}\n;globalThis.__WIZARD__ = { S, renderGame, syncMenuRoom, renderSeats };\n`;
  window.eval(hooked);
  return { window, document: window.document, errors, W: window.__WIZARD__ };
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

let failed = 0;
for (const sc of scenarios) {
  try {
    const { window, document, errors, W } = loadDom(sc.width || 390);
    const $ = (id) => document.getElementById(id);
    W.S.session = {
      game_id: "stood-poise-civil",
      player_id: 0,
      token: "t",
      name: "homeboy",
    };
    $("games-home")?.classList.add("hidden");
    $("game-screen")?.classList.remove("hidden");
    W.S.state = sc.state;
    W.S.bidVal = 0;
    W.S.selected = null;
    W.renderGame();

    const hand = $("hand");
    const handPanel = $("hand-panel");
    const bidPanel = $("bid-panel");
    const oppRail = $("opp-rail");
    const gRoom = $("g-room");
    const menuRoom = $("menu-room");
    const menuCode = $("menu-room-code");
    const trump = $("g-trump");

    assert(!gRoom, `${sc.name}: header room button must be removed`);
    assert(handPanel && !handPanel.classList.contains("hidden"), `${sc.name}: hand panel visible`);
    assert(hand && hand.querySelectorAll(".pcard").length >= 1, `${sc.name}: hand cards rendered`);
    assert(oppRail && !oppRail.classList.contains("hidden"), `${sc.name}: opp rail visible`);
    assert(oppRail.querySelectorAll(".opp-pill").length >= 2, `${sc.name}: opponent pills rendered`);
    if (sc.expectBid) {
      assert(bidPanel && !bidPanel.classList.contains("hidden"), `${sc.name}: bid panel visible`);
      assert(bidPanel.querySelectorAll(".bid-num").length >= 2, `${sc.name}: bid numbers rendered`);
    } else {
      assert(bidPanel && bidPanel.classList.contains("hidden"), `${sc.name}: bid panel hidden while playing`);
    }
    if (sc.state.trump_suit) {
      assert(trump && /Trump/.test(trump.textContent || trump.innerHTML), `${sc.name}: trump chip`);
    } else if (sc.state.phase !== "waiting_trump") {
      assert(trump && /No trump/i.test(trump.textContent || ""), `${sc.name}: no-trump chip`);
    }
    W.syncMenuRoom();
    assert(menuRoom && !menuRoom.classList.contains("hidden"), `${sc.name}: menu room section`);
    assert(menuCode && menuCode.textContent === "stood-poise-civil", `${sc.name}: menu room code`);
    assert($("menu-copy-code"), `${sc.name}: copy code button`);

    const renderErrs = errors.filter((e) => /wizard render:/.test(e) || /TypeError|ReferenceError/.test(e));
    assert(renderErrs.length === 0, `${sc.name}: render errors ${renderErrs.join(" | ")}`);
    console.log(`ok  ${sc.name}`);
  } catch (err) {
    failed += 1;
    console.error(`FAIL ${sc.name}: ${err.message}`);
  }
}

// Defensive: a seat throw must not blank the hand/bid.
try {
  const { document, errors, W } = loadDom(980);
  const realGet = document.getElementById.bind(document);
  const $ = (id) => realGet(id);
  W.S.session = { game_id: "stood-poise-civil", player_id: 0, token: "t", name: "homeboy" };
  $("game-screen")?.classList.remove("hidden");
  W.S.state = baseState();
  document.getElementById = (id) => {
    if (id === "seats") {
      return {
        get innerHTML() { return ""; },
        set innerHTML(_v) { throw new Error("boom seats"); },
      };
    }
    return realGet(id);
  };
  W.renderGame();
  document.getElementById = realGet;
  assert(!$("hand-panel").classList.contains("hidden"), "defensive: hand survives seat throw");
  assert($("hand").querySelectorAll(".pcard").length >= 1, "defensive: hand cards after seat throw");
  assert(!$("bid-panel").classList.contains("hidden"), "defensive: bid survives seat throw");
  assert(errors.some((e) => /wizard render:seats/.test(e)), "defensive: seats error logged");
  console.log("ok  defensive seat failure isolation");
} catch (err) {
  failed += 1;
  console.error(`FAIL defensive isolation: ${err.message}`);
}

if (failed) {
  console.error(`\n${failed} failure(s)`);
  process.exit(1);
}
console.log(`\n${scenarios.length + 1} smoke checks passed`);
