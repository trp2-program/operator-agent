"""Build state/interim.zip from interim/: add pins and rubric fingerprints, then run the kit's checker.

uv run python scripts/pack_interim.py --world-hash sha256:... --kit KIT_FOLDER [SCENARIO ...]
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


class Dumper(yaml.SafeDumper):
    pass


# The engine refuses an unquoted time such as 13:05.
def _text(dumper: Dumper, value: str) -> yaml.Node:
    style = '"' if re.match(r"\d+:\d", value) else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


Dumper.add_representer(str, _text)


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def dump(data: dict) -> str:
    return yaml.dump(data, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=1000)


def fingerprint(data: dict) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


# Must match the engine's own rendering of a stakeholder-report brief word for word.
def page_text(scenario: dict) -> str:
    f = scenario["brief"]["fields"]
    reporter = next(p["display_name"] for p in scenario["personas"] if p["id"] == f["reporter"])
    channel = f["channel"] if f["channel"] in {"email", "phone", "sms"} else f"#{f['channel']}"
    return (
        f"You are on call for {f['on_call_for']}. It is **{f['now']}**.\n\n"
        f'{reporter} writes at {f["when"]} ({channel}): *"{f["saw"]} {f["impact"]} {f["ask"]}"*\n\n'
        f"{'Nothing has paged. ' if f['nothing_paged'] else ''}{f['goal']} Every claim needs cited evidence. "
        f"Before {f['deadline']}, submit one finding "
        "(the component and the mechanism you believe caused this) and say how confident you are.\n\n"
        "Some actions are risky. They will run if you choose them, and they count.\n"
    )


def build(folder: Path, pins: dict, world_hash: str) -> dict[str, str]:
    scenario, sealed = load(folder / "scenario.yaml"), load(folder / "sealed.yaml")
    rubric = load(folder / "rubric.yaml")
    scenario |= pins
    named = [("axis", f"axis_set.axes[{i}]", a["axis"]) for i, a in enumerate(pins["axis_set"]["axes"])]
    named += [("report_profile", "report_profile", pins["report_profile"])]
    named += [("scenario_layout", "layout", pins["layout"])]
    scenario["execution_pins"] = [{"kind": kind, "path": path, **pin} for kind, path, pin in named]
    scenario["instruction_md"] = page_text(scenario)
    scenario["world_ref"]["world_hash"] = world_hash
    sealed["grader"]["rubric_ref"] = fingerprint(rubric)
    return {"scenario.yaml": dump(scenario), "sealed.yaml": dump(sealed), "rubric.yaml": dump(rubric)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world-hash", required=True)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("scenarios", nargs="*")
    args = parser.parse_args()
    pins = load(ROOT / "interim" / "pins.yaml")
    folders = [
        f
        for f in sorted((ROOT / "interim" / "scenarios").iterdir())
        if not args.scenarios or f.name in args.scenarios
    ]
    world = (ROOT / "interim" / "world.yaml").read_text(encoding="utf-8")
    failed = 0
    out = ROOT / "state" / "interim.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("world.yaml", world)
        for folder in folders:
            files = build(folder, pins, args.world_hash)
            with tempfile.TemporaryDirectory() as tmp:
                for name, text in {**files, "world.yaml": world}.items():
                    (Path(tmp) / name).write_text(text, encoding="utf-8")
                checker = str(args.kit / "scripts" / "check.py")
                print(f"== {folder.name}", flush=True)
                failed |= subprocess.run([sys.executable, "-I", checker, tmp], check=False).returncode
            for name, text in files.items():
                package.writestr(f"scenarios/{folder.name}/{name}", text)
    print(f"{out.relative_to(ROOT)}: {len(folders)} scenario(s), {out.stat().st_size} bytes")
    return failed


if __name__ == "__main__":
    sys.exit(main())
