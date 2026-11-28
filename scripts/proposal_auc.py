"""How well the proposal filter's scores ranked a reviewed proposal file: the AUC of each feed's
`score` against its `accept`, over every feed in the file (`learn: false` ones count as rejected,
as they are). Each score was written by `indexer proposals` before the review, from a model that
never saw the file, so this is a held-out measure.

    uv run python scripts/proposal_auc.py proposals/data/proposals/202611/28-161818.yaml [...]

Standalone: needs only PyYAML, imports nothing from indexer.
"""

import sys
from pathlib import Path

import yaml


def auc(accepted: list[float], rejected: list[float]) -> float:
    """The chance that an accepted feed scores above a rejected one (ties count half)."""
    wins = sum((a > r) + 0.5 * (a == r) for a in accepted for r in rejected)
    return wins / (len(accepted) * len(rejected))


def main(paths: list[str]) -> int:
    if not paths:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    status = 0
    for path in paths:
        feeds = [d for d in yaml.safe_load_all(Path(path).read_bytes()) if isinstance(d, dict)]
        scored = [f for f in feeds if isinstance(f.get("score"), int | float)]
        accepted = [float(f["score"]) for f in scored if f.get("accept") is True]
        rejected = [float(f["score"]) for f in scored if f.get("accept") is not True]
        unlearned = sum(f.get("learn") is False for f in scored)
        if not accepted or not rejected:
            print(f"{path}: needs both accepted and rejected feeds with a score", file=sys.stderr)
            status = 1
            continue
        print(
            f"{path}: AUC {auc(accepted, rejected):.3f} over {len(scored)} feeds"
            f" ({len(accepted)} accepted, {len(rejected)} rejected, {unlearned} learn: false;"
            f" {len(feeds) - len(scored)} without a score)"
        )
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
