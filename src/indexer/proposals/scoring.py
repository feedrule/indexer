"""Scoring proposals with the model trained on past reviews (training.py), to show the likely
accepts first. By default nothing is dropped (since 2026-11-28: a dropped feed was never seen, so
the model's wrong drops could not be measured); `indexer proposals --min-score` gives run.py
`scorer` to drop the feeds below a score, by hand."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date

from indexer.proposals import files
from indexer.proposals.run import Proposal
from indexer.proposals.training import ProposalModel, parse_proposals


def scorer(model: ProposalModel, today: date) -> Callable[[Sequence[Proposal], str], list[float]]:
    """The model's score of each proposal from a crawl. Each is scored on its text exactly as a
    reviewer reads it in the proposal file."""

    def score(proposals: Sequence[Proposal], crawl: str) -> list[float]:
        entries = files.render_entries(proposals, crawl, today)
        return list(model.scores([p.text for p in parse_proposals(entries)]))

    return score


def sort_by_score(
    proposals: list[Proposal], model: ProposalModel, crawl: str, today: date
) -> list[Proposal]:
    """Every proposal with its score, best first."""
    scores = scorer(model, today)(proposals, crawl)
    scored = [replace(s, score=score) for s, score in zip(proposals, scores, strict=True)]
    return sorted(scored, key=lambda s: -(s.score or 0.0))
