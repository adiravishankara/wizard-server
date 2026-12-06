"""Full-game UI regression: every round, every seat, hand must render.

Drives a real 3-player WizardGame through all 20 rounds, snapshots each
seat's player view at bidding and playing (and waiting_trump when a Wizard
flips), then runs the jsdom app.js harness over those fixtures. Also injects
explicit no-trump / trump / Wizard-flip states so coverage does not depend
on RNG alone.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from app.core.game import WizardGame
from app.models.game import BiddingMode, Card, CardType, GamePhase
from app.services.player_view import player_state_dict

ROOT = Path(__file__).resolve().parents[1]
SMOKE = ROOT / "tests" / "test_render_game_smoke.mjs"


def _snapshot(game: WizardGame, label: str, width: int = 390) -> list[dict]:
    out = []
    for seat in range(len(game.state.players)):
        st = player_state_dict(game, seat)
        # JSON wire shape (string bid keys) — match the browser.
        out.append({
            "label": f"{label}-seat{seat}",
            "width": width,
            "state": json.loads(json.dumps(st, default=str)),
        })
    return out


def _force_flip(game: WizardGame, card: Card) -> None:
    """Replace the just-dealt trump flip with a chosen card and re-enter the phase."""
    setattr(game, "flipped_card", card)
    n = len(game.state.players)
    if card.type == CardType.WIZARD:
        game.state.trump_suit = None
        game.state.phase = GamePhase.WAITING_TRUMP
        game.state.current_player = game.state.dealer_idx
    elif card.type == CardType.JESTER:
        game.state.trump_suit = None
        game.state.phase = GamePhase.BIDDING
        game.state.current_player = (game.state.dealer_idx + 1) % n
    else:
        game.state.trump_suit = card.suit
        game.state.phase = GamePhase.BIDDING
        game.state.current_player = (game.state.dealer_idx + 1) % n
    game.state.bids = {}


def _bid_everyone(game: WizardGame) -> None:
    n = len(game.state.players)
    safety = 0
    while game.state.phase == GamePhase.BIDDING and len(game.state.bids) < n:
        safety += 1
        assert safety < 20
        pid = game.state.current_player
        forbidden = game.forbidden_dealer_bid() if pid == game.state.dealer_idx else None
        bid = 0
        if forbidden == 0:
            bid = 1 if game.state.current_round >= 1 else 0
        ok, err = game.submit_bid(pid, bid)
        assert ok, err


def _play_hand(game: WizardGame) -> None:
    safety = 0
    while game.state.phase == GamePhase.PLAYING:
        safety += 1
        assert safety < 200
        pid = game.state.current_player
        legal = game.get_legal_plays(pid)
        assert legal, f"no legal plays for seat {pid}"
        hand = game.state.hands[pid]
        idx = hand.index(legal[0])
        ok = game.play_card(pid, idx)
        assert ok, f"play failed seat={pid} idx={idx}"


def _ready_everyone(game: WizardGame) -> None:
    for pid in range(len(game.state.players)):
        game.player_ready(pid)


def build_full_game_fixtures() -> list[dict]:
    fixtures: list[dict] = []
    game = WizardGame("ui-full-smoke", BiddingMode.SEQUENTIAL)
    for name in ("Ada", "Bea", "Cal"):
        game.add_player(name)
    assert game.start_game()

    # Explicit coverage independent of RNG: Wizard / jester / suit flip at r1.
    _force_flip(game, Card(type=CardType.WIZARD))
    fixtures.extend(_snapshot(game, "forced-wizard-r1", width=390))
    fixtures.extend(_snapshot(game, "forced-wizard-r1-desktop", width=980))
    assert game.choose_trump(game.state.dealer_idx, "H")
    fixtures.extend(_snapshot(game, "forced-after-wizard-bid", width=390))

    # Reset into a jester / no-trump bidding state with hands still dealt.
    _force_flip(game, Card(type=CardType.JESTER))
    fixtures.extend(_snapshot(game, "forced-jester-no-trump", width=390))
    fixtures.extend(_snapshot(game, "forced-jester-no-trump-desktop", width=980))

    _force_flip(game, Card(suit="S", rank=9, type=CardType.REGULAR))
    fixtures.extend(_snapshot(game, "forced-suit-trump", width=390))

    # Fresh full game: every round, bidding + playing, every seat.
    game = WizardGame("ui-full-smoke-run", BiddingMode.SEQUENTIAL)
    for name in ("Ada", "Bea", "Cal"):
        game.add_player(name)
    assert game.start_game()

    for hand in range(1, 21):
        assert game.state.current_round == hand
        if game.state.phase == GamePhase.WAITING_TRUMP:
            fixtures.extend(_snapshot(game, f"r{hand}-waiting-trump"))
            assert game.choose_trump(game.state.dealer_idx, "D")
        assert game.state.phase == GamePhase.BIDDING
        fixtures.extend(_snapshot(game, f"r{hand}-bidding"))
        # Also paint from a "desktop website" phone width for round 1 and last.
        if hand in (1, 20):
            fixtures.extend(_snapshot(game, f"r{hand}-bidding-desktop", width=980))
        _bid_everyone(game)
        assert game.state.phase == GamePhase.PLAYING
        fixtures.extend(_snapshot(game, f"r{hand}-playing"))
        if hand in (1, 20):
            fixtures.extend(_snapshot(game, f"r{hand}-playing-desktop", width=980))
        _play_hand(game)
        if hand < 20:
            assert game.state.phase == GamePhase.ROUND_OVER
            _ready_everyone(game)
            assert game.state.phase in (GamePhase.BIDDING, GamePhase.WAITING_TRUMP)
        else:
            assert game.state.phase == GamePhase.GAME_OVER

    return fixtures


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_full_game_hand_renders_every_round_every_seat():
    assert SMOKE.is_file()
    fixtures = build_full_game_fixtures()
    # Sanity: we must have exercised the three flip kinds + both phases.
    labels = " ".join(f["label"] for f in fixtures)
    assert "forced-wizard" in labels
    assert "forced-jester-no-trump" in labels
    assert "forced-suit-trump" in labels
    assert any(f["state"]["phase"] == "bidding" for f in fixtures)
    assert any(f["state"]["phase"] == "playing" for f in fixtures)
    assert any(f["state"]["phase"] == "waiting_trump" for f in fixtures)
    assert any(f["state"].get("trump_suit") for f in fixtures)
    assert any(
        f["state"]["phase"] in ("bidding", "playing") and not f["state"].get("trump_suit")
        for f in fixtures
    )

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(fixtures, fh)
        fixture_path = fh.name
    try:
        result = subprocess.run(
            ["node", str(SMOKE), "--fixtures", fixture_path],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            env={**os.environ, "NODE_PATH": str(ROOT / "node_modules")},
        )
    finally:
        os.unlink(fixture_path)

    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
    assert result.returncode == 0, result.stderr or result.stdout
    # Rough size check: 20 rounds × 3 seats × 2 phases = 120, plus forced extras.
    assert len(fixtures) >= 120
