"""Run paired arms of ETH Evals tasks. An arm is a stock task plus declared additions.

Tasks are copied, never edited in place, and graded by their own verifiers through the stock runner.
"""
import argparse
import collections
import json
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile

import yaml

from ethevals.cli import main as ethevals
from ethevals.job_config import load_job
from ethevals.secret_check import check_output, secret_values, stage_artifact

ROOT = Path(__file__).resolve().parents[1]
# Kept out of a folder named `tasks`, which the runner's lint reserves for the repository's own.
BUILD = ROOT / "results/experiment"
# Agents that share one subscription share one GitHub matrix, which limits how many execute at once.
LANES = {"claude-code": "claude", "codex": "codex"}  # by harness; any other harness pays by API key


def load(name):
    return yaml.safe_load((ROOT / "experiments" / name / "experiment.yaml").read_text())


def trials(experiment, seed=8):
    """Every trial, in random order, with the arms of one pair side by side and taking turns to go first."""
    pairs = collections.defaultdict(list)
    for number in range(1, experiment["attempts"] + 1):
        for arm, settings in experiment["arms"].items():
            for task in settings["tasks"]:
                for agent in experiment["agents"]:
                    pairs[number, task, agent].append(arm)
    keys = list(pairs)
    random.Random(seed).shuffle(keys)
    found = []
    for turn, (number, task, agent) in enumerate(keys):
        arms = pairs[number, task, agent]
        for arm in arms[::-1] if turn % 2 else arms:
            found.append({"arm": arm, "task": task, "agent": agent, "trial": number})
    return found


def make_task(experiment, arm, task, binary, destination):
    settings = experiment["arms"][arm]
    path = destination / arm / task
    if path.exists():
        shutil.rmtree(path)
    shutil.copytree(ROOT / "tasks" / task, path, ignore=shutil.ignore_patterns("__pycache__"))
    if settings.get("add"):
        file = path / "instruction.md"
        file.write_text("\n\n".join([file.read_text().rstrip("\n"), *settings["add"]]) + "\n")
    if settings.get("install"):
        name = experiment["tool"]["name"]
        shutil.copy(binary, path / "environment" / name)
        lines = [f"COPY --chmod=755 {name} /usr/local/bin/{name}"]
        if (path / "environment/docker-compose.yaml").exists():
            lines += [f"ENV {key}={value}" for key, value in settings.get("fork_env", {}).items()]
        file = path / "environment/Dockerfile"
        text = file.read_text()
        if text.count("ENTRYPOINT []\n") != 1:
            raise ValueError(f"{file}: expected one empty ENTRYPOINT")
        file.write_text(text.replace("ENTRYPOINT []\n", "\n".join(lines) + "\nENTRYPOINT []\n"))
    return path


def job_file(experiment, destination):
    """The board's job settings, cut to this experiment's agents and with no publishing."""
    settings = yaml.safe_load((ROOT / "runner/ethevals/job.yaml").read_text())
    settings["agents"] = {key: {**settings["agents"][key], "modes": ["agent"]} for key in experiment["agents"]}
    models = {agent["model"] for agent in settings["agents"].values()}
    settings["models"] = {key: value for key, value in settings["models"].items() if key in models}
    settings["modes"] = ["agent"]
    settings.pop("hub", None)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(yaml.safe_dump(settings, sort_keys=False))
    return destination


def plan(args, experiment):
    lanes = {"claude": [], "codex": [], "api": []}
    wanted = args.only.split()
    agents = yaml.safe_load((ROOT / "runner/ethevals/job.yaml").read_text())["agents"]
    tasks = set()
    for trial in trials(experiment):
        label = "/".join(str(trial[key]) for key in ("arm", "task", "agent", "trial"))
        if not wanted or any(part in label for part in wanted):
            lanes[LANES.get(agents[trial["agent"]]["harness"], "api")].append(trial)
            tasks.add(trial["task"])
    if not tasks:
        raise ValueError("--only matches no trial")
    lines = [f"{key}={experiment['tool'][key]}" for key in ("name", "repository", "commit", "package")]
    lines.append(f"tasks={' '.join(sorted(tasks))}")
    for lane, found in lanes.items():
        print(f"{lane}: {len(found)} trials", file=sys.stderr)
        lines += [f"{lane}={json.dumps({'include': found})}", f"{lane}_count={len(found)}"]
    with open(args.github_output, "a") as file:
        file.write("\n".join(lines) + "\n")


def trial(args, experiment):
    task = make_task(experiment, args.arm, args.task, args.binary, BUILD / "arms")
    config_path = job_file(experiment, BUILD / "job.yaml")
    output, public = BUILD / "run", BUILD / "public"
    (BUILD / "no-rows.jsonl").write_text("")
    with tempfile.TemporaryDirectory(prefix="ethevals-auth-") as directory:
        # The runner reads Codex's sign-in from a file, which must stay out of the artifact.
        if auth := os.environ.pop("CODEX_AUTH_JSON", None):
            path = Path(directory) / "auth.json"
            path.touch(mode=0o600)
            path.write_text(auth)
            os.environ["CODEX_AUTH_JSON_PATH"] = str(path)
        secrets = secret_values(load_job(config_path), [task])
        try:
            return ethevals(["run", "--config", str(config_path), "--tasks", str(task), "--agents", args.agent,
                             "--modes", "agent", "--trial", str(args.trial), "--budget", "50",
                             "--rows", str(BUILD / "no-rows.jsonl"), "--redo", str(BUILD / "no-redo.json"),
                             "--output", str(output)])
        finally:
            check_output(output, secrets, require_inventory=True)
            stage_artifact(output, public)
            (public / "trial.json").write_text(json.dumps(
                {key: getattr(args, key) for key in ("arm", "task", "agent", "trial")}) + "\n")


def collect(args, experiment):
    """One row per trial, the last CI attempt winning, and a table of passes."""
    found = {}
    for file in sorted(args.artifacts.glob("*/trial.json"), key=lambda path: int(path.parent.name.split("-")[1])):
        key = json.loads(file.read_text())
        rows = [json.loads(line) for line in (file.parent / "rows.jsonl").read_text().splitlines()]
        if rows:
            found[tuple(key.values())] = {**rows[-1], **key, "folder": file.parent.name}
    (args.artifacts / "rows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in found.values()))
    arms = list(experiment["arms"])
    print("| Task | Agent | " + " | ".join(arms) + " |\n|---|---|" + "---|" * len(arms))
    for task, agent in sorted({(row["task"], row["agent"]) for row in found.values()}):
        cells = []
        for arm in arms:
            rows = [row for row in found.values() if (row["arm"], row["task"], row["agent"]) == (arm, task, agent)]
            errors = sum(row["status"] == "error" for row in rows)
            cells.append(f"{sum(row['status'] == 'passed' for row in rows)}/{len(rows)}" + (f" ({errors} errors)" if errors else "")
                         if rows else "")
        print(f"| {task} | {agent} | " + " | ".join(cells) + " |")
    print(f"\n{len(found)} of {len(trials(experiment))} trials have a row.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("experiment")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("plan")
    command.add_argument("--only", default="", help="Keep trials whose arm/task/agent/trial contains one of these words.")
    command.add_argument("--github-output", required=True)
    for name in ("make", "trial"):
        command = commands.add_parser(name)
        command.add_argument("--arm", required=True)
        command.add_argument("--task", required=True)
        command.add_argument("--binary", type=Path)
        if name == "trial":
            command.add_argument("--agent", required=True)
            command.add_argument("--trial", type=int, required=True)
    commands.add_parser("collect").add_argument("artifacts", type=Path)
    args = parser.parse_args()
    experiment = load(args.experiment)
    if args.command == "make":
        print(make_task(experiment, args.arm, args.task, args.binary, BUILD / "arms"))
        return 0
    return {"plan": plan, "trial": trial, "collect": collect}[args.command](args, experiment) or 0


if __name__ == "__main__":
    raise SystemExit(main())
