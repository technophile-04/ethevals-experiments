# Experiments

This fork of [ETH Evals](https://github.com/BuidlGuidl/ethevals) runs paired experiments: the same task, agent and grading, with one thing changed between arms.
It has one workflow, `experiment.yml`, started by hand. The upstream workflows are removed here, so nothing publishes to the board.

Each experiment is a folder with an `experiment.yaml` (agents, arms, attempts, the tool to build) and a `smoke.sh` that proves the tool works inside the task containers. No agent runs until the smoke test passes.

```sh
gh workflow run experiment.yml -f experiment=ethm -f only=audit-broadcaster-provers
```

Leave `only` out to run every trial. Re-running the failed jobs of a CI run repeats only the trials that ended in an error.
The `collect` job prints passes per arm, and each trial's checked files are its artifact.

Secrets: `CLAUDE_CODE_OAUTH_TOKEN`, `CODEX_AUTH_JSON`, `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `MAINNET_RPC_URL`, and optionally `EXA_API_KEY`. `CODEX_AUTH_JSON` expires after about ten days.
Everything here is public, trial logs included.
