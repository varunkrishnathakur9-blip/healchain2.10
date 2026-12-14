import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DEFAULT_DISPUTE_GRACE_SEC,
  DEFAULT_SCORE_REVEAL_WINDOW_SEC,
  PUBLISHER_REVEAL_WINDOW_SEC,
  getRewardTimingConfig,
} from "../scripts/rewardTiming.mjs";

test("deployment timing accepts the exact safe boundary", () => {
  assert.deepEqual(getRewardTimingConfig({
    REWARD_SCORE_REVEAL_WINDOW_SEC: String(PUBLISHER_REVEAL_WINDOW_SEC + 3600),
    REWARD_DISPUTE_GRACE_SEC: "3600",
  }), { scoreRevealWindowSec: PUBLISHER_REVEAL_WINDOW_SEC + 3600, disputeGraceSec: 3600 });
});

test("deployment timing rejects a score window below publisher window plus grace", () => {
  assert.throws(() => getRewardTimingConfig({
    REWARD_SCORE_REVEAL_WINDOW_SEC: String(PUBLISHER_REVEAL_WINDOW_SEC + 3599),
    REWARD_DISPUTE_GRACE_SEC: "3600",
  }), /at least publisher reveal window \+ dispute grace/);
});

test("deployment timing defaults maintain the required reveal period", () => {
  assert.deepEqual(getRewardTimingConfig({}), {
    scoreRevealWindowSec: DEFAULT_SCORE_REVEAL_WINDOW_SEC,
    disputeGraceSec: DEFAULT_DISPUTE_GRACE_SEC,
  });
});

test("deployment timing rejects fractional and negative values", () => {
  assert.throws(() => getRewardTimingConfig({ REWARD_SCORE_REVEAL_WINDOW_SEC: "1.5" }), /safe integer/);
  assert.throws(() => getRewardTimingConfig({ REWARD_DISPUTE_GRACE_SEC: "-1" }), /safe integer/);
});
