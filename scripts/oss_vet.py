"""OSS repo vetting: the GitHub API checks done by hand before registering a repo.

For each repo it reads license, age, activity and archive state, then gives a verdict:
    PASS     permissive license, not archived, old enough -> fine to register
    DEFER    passes, but younger than MIN_AGE_DAYS -> a human decides on access scope
    REVIEW   license could not be classified -> read the LICENSE file yourself
    REJECT   archived, no license, copyleft, or extra non-commercial terms
    ALREADY  upstream already in wiki/oss-tools-registry.json

It cannot judge whether a tool needs broad access (computer use, inbox, browser) or
whether it is useful to you; those stay human calls.

Usage:
    python scripts/oss_vet.py elie222/rakazo https://github.com/elie222/inbox-zero
    python scripts/oss_vet.py --json owner/repo
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "wiki" / "oss-tools-registry.json"

MIN_AGE_DAYS = 180  # n8n-io/nod (2.5 mo) and rakazo (4 mo) were deferred as too new
STALE_DAYS = 365  # warning only: a reading list can be old and still useful

PERMISSIVE = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD", "Unlicense", "MPL-2.0", "CC0-1.0"}
COPYLEFT = {"AGPL-3.0", "GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0", "SSPL-1.0", "EUPL-1.2"}
# Extra terms bolted onto a license (inbox-zero's "COMMERCIAL MONETIZATION RESTRICTION").
# Avoid phrases that appear in standard license bodies: Apache and GPL both say
# "additional terms", and GPL says "noncommercially" - see the fixtures in the tests.
RESTRICTIVE_TERMS = re.compile(
    r"commons clause|non-?commercial\b|monetization restriction|business source license|CC[- ]BY-NC",
    re.IGNORECASE,
)

# Written as instructions so the output tells the next agent what to do.
FIX = {
    "PASS": "Shallow-clone to D:/navakanth001/tools, add a registry entry, run scripts/oss_doctor.py, log it in wiki/log.md.",
    "DEFER": "Repo is new. Register only if it does not need broad access (computer/browser/inbox); otherwise log it as deferred.",
    "REVIEW": "Read the LICENSE file and decide by hand; record the reason in wiki/log.md.",
    "REJECT": "Do not register. Log the rejection reason in wiki/log.md.",
    "ALREADY": "Nothing to do; it is already in wiki/oss-tools-registry.json.",
}


@dataclass
class Facts:
    repo: str
    spdx: str | None  # None = no license at all
    license_text: str
    created_at: datetime
    pushed_at: datetime
    archived: bool
    stars: int


@dataclass
class Verdict:
    repo: str
    verdict: str
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fix: str = ""


def parse_target(text: str) -> str:
    """Accept owner/repo or any github.com URL; return owner/repo."""
    m = re.search(r"(?:github\.com[/:])?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", text.strip())
    if not m:
        raise ValueError(f"not a GitHub repo: {text!r}")
    return f"{m.group(1)}/{m.group(2)}"


def classify(f: Facts, now: datetime, registered: set[str]) -> Verdict:
    v = Verdict(f.repo, "PASS")
    age = (now - f.created_at).days
    idle = (now - f.pushed_at).days
    if idle > STALE_DAYS:
        v.warnings.append(f"no push in {idle} days")

    if f.repo.lower() in registered:
        v.verdict, v.reasons = "ALREADY", ["upstream already registered"]
    elif f.archived:
        v.verdict, v.reasons = "REJECT", ["archived"]
    elif f.spdx is None:
        v.verdict, v.reasons = "REJECT", ["no license (all rights reserved)"]
    elif f.spdx in COPYLEFT:
        v.verdict, v.reasons = "REJECT", [f"copyleft license {f.spdx}"]
    elif RESTRICTIVE_TERMS.search(f.license_text):
        v.verdict, v.reasons = "REJECT", [f"license {f.spdx} has extra restrictive terms"]
    elif f.spdx not in PERMISSIVE:
        v.verdict, v.reasons = "REVIEW", [f"license {f.spdx} not auto-classified"]
    elif age < MIN_AGE_DAYS:
        v.verdict, v.reasons = "DEFER", [f"only {age} days old"]
    else:
        v.reasons = [f"{f.spdx}, {age} days old, {f.stars} stars"]
    v.fix = FIX[v.verdict]
    return v


def _gh(path: str) -> dict | None:
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        if "Not Found" in r.stdout + r.stderr:
            return None
        raise RuntimeError(f"gh api {path} failed: {r.stderr.strip()}")
    return json.loads(r.stdout)


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def fetch(repo: str) -> Facts:
    meta = _gh(f"repos/{repo}")
    if meta is None:
        raise RuntimeError(f"{repo}: repo not found")
    lic = _gh(f"repos/{repo}/license")
    text = base64.b64decode(lic["content"]).decode("utf-8", "replace") if lic else ""
    return Facts(
        repo=meta["full_name"],
        spdx=lic["license"]["spdx_id"] if lic else None,
        license_text=text,
        created_at=_ts(meta["created_at"]),
        pushed_at=_ts(meta["pushed_at"]),
        archived=meta["archived"],
        stars=meta["stargazers_count"],
    )


def registered_upstreams() -> set[str]:
    tools = json.loads(REGISTRY.read_text(encoding="utf-8"))["tools"]
    return {t["upstream"].lower() for t in tools if t.get("upstream")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repos", nargs="+", help="owner/repo or GitHub URL")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    now, registered = datetime.now(timezone.utc), registered_upstreams()
    results = []
    for target in args.repos:
        try:
            results.append(classify(fetch(parse_target(target)), now, registered))
        except (ValueError, RuntimeError) as e:
            results.append(Verdict(target, "ERROR", [str(e)], fix="Check the name, or run `gh auth status`."))

    if args.json:
        print(json.dumps([asdict(r) for r in results], indent=2))
    else:
        for r in results:
            print(f"{r.verdict:<8} {r.repo:<40} {'; '.join(r.reasons + r.warnings)}")
            print(f"         -> {r.fix}")
    return 1 if any(r.verdict == "ERROR" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
