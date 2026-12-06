/**
 * jsdom smoke for app.js renderGame.
 *   node tests/test_render_game_smoke.mjs
 *   node tests/test_render_game_smoke.mjs --fixtures /tmp/states.json
 */
import fs from "node:fs";
import { assert, assertHandRenders, loadDom } from "./render_smoke_lib.mjs";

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

const fixtureArg = process.argv.indexOf("--fixtures");
if (fixtureArg >= 0) {
  const path = process.argv[fixtureArg + 1];
  const fixtures = JSON.parse(fs.readFileSync(path, "utf8"));
  let failed = 0;
  let ok = 0;
  const seen = { trump: false, no_trump: false, wizard: false, bidding: false, playing: false };
  for (const fix of fixtures) {
    try {
      assertHandRenders(fix.state, {
        label: fix.label,
        width: fix.width || 390,
      });
      ok += 1;
      const st = fix.state;
      if (st.phase === "bidding") seen.bidding = true;
      if (st.phase === "playing") seen.playing = true;
      if (st.phase === "waiting_trump") seen.wizard = true;
      if (st.trump_suit) seen.trump = true;
      if (st.phase !== "waiting_trump" && !st.trump_suit && st.phase !== "lobby") seen.no_trump = true;
    } catch (err) {
      failed += 1;
      console.error(`FAIL ${fix.label}: ${err.message}`);
    }
  }
  console.log(`fixtures: ${ok} ok, ${failed} failed (of ${fixtures.length})`);
  console.log(`coverage: ${JSON.stringify(seen)}`);
  if (failed || !seen.bidding || !seen.playing || !seen.wizard || !seen.trump || !seen.no_trump) {
    if (!seen.bidding || !seen.playing || !seen.wizard || !seen.trump || !seen.no_trump) {
      console.error("missing required coverage flags", seen);
    }
    process.exit(1);
  }
  process.exit(0);
}

const scenarios = [
  { name: "r1 bidding no trump", state: baseState(), width: 390 },
  {
    name: "r1 bidding with trump",
    state: baseState({
      trump_suit: "S",
      flip: { kind: "suit", card: { type: "regular", suit: "S", rank: 7 }, suit: "S" },
    }),
  },
  {
    name: "r1 bidding hook forbidden",
    state: baseState({ hook_rule: true, forbidden_bid: 0, dealer_idx: 0, current_player: 0 }),
  },
  {
    name: "r1 playing no trump",
    state: baseState({
      phase: "playing",
      current_player: 0,
      bids: { "0": 0, "1": 1, "2": 0 },
      legal_moves: [0],
    }),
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
  },
  {
    name: "wizard flip chooser",
    state: baseState({
      phase: "waiting_trump",
      current_player: 0,
      dealer_idx: 0,
      flip: { kind: "wizard", card: { type: "wizard" }, suit: null },
    }),
  },
  { name: "r1 bidding desktop-width", state: baseState(), width: 980 },
];

let failed = 0;
for (const sc of scenarios) {
  try {
    assertHandRenders(sc.state, { label: sc.name, width: sc.width || 390 });
    console.log(`ok  ${sc.name}`);
  } catch (err) {
    failed += 1;
    console.error(`FAIL ${sc.name}: ${err.message}`);
  }
}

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
