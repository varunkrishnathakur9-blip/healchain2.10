export const PUBLISHER_REVEAL_WINDOW_SEC = 86_400;
export const DEFAULT_DISPUTE_GRACE_SEC = 86_400;
export const DEFAULT_SCORE_REVEAL_WINDOW_SEC = 172_800;

export function getRewardTimingConfig(env = process.env) {
  const rawScore = env.REWARD_SCORE_REVEAL_WINDOW_SEC;
  const rawGrace = env.REWARD_DISPUTE_GRACE_SEC;
  let score = rawScore === undefined ? DEFAULT_SCORE_REVEAL_WINDOW_SEC : Number(rawScore);
  let grace = rawGrace === undefined ? DEFAULT_DISPUTE_GRACE_SEC : Number(rawGrace);
  if (!Number.isSafeInteger(score) || score < 0 || !Number.isSafeInteger(grace) || grace < 0) {
    throw new Error("Reward reveal and dispute windows must be non-negative safe integer seconds");
  }
  if (grace === 0) grace = DEFAULT_DISPUTE_GRACE_SEC;
  if (score === 0) score = PUBLISHER_REVEAL_WINDOW_SEC + grace;
  if (score < PUBLISHER_REVEAL_WINDOW_SEC + grace) {
    throw new Error("REWARD_SCORE_REVEAL_WINDOW_SEC must be at least publisher reveal window + dispute grace");
  }
  return { scoreRevealWindowSec: score, disputeGraceSec: grace };
}
