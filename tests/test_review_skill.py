"""The review-proposal skill's reviewer agent: the review prompt, and nothing but Read."""

from pathlib import Path

import yaml

from indexer.proposals.review import REVIEW_PROMPT

AGENT = Path(".claude/agents/proposal-reviewer.md")
SKILL = Path(".claude/skills/review-proposal/SKILL.md")


def test_the_reviewer_agent_has_the_review_prompt_and_only_read() -> None:
    _, front, body = AGENT.read_text("utf-8").split("---\n", 2)
    meta = yaml.safe_load(front)
    assert meta["tools"] == "Read" and meta["model"] == "haiku" and meta["omitClaudeMd"] is True
    # Edited the prompt? Copy it into the agent file, between the front matter and "## Here".
    assert body.startswith(REVIEW_PROMPT.read_text("utf-8")), f"{AGENT}: not the current prompt"


def test_the_skill_names_the_agent_and_the_steps() -> None:
    text = SKILL.read_text("utf-8")
    assert "proposal-reviewer" in text
    for step in ("--prepare first", "--apply first", "--prepare second", "--apply second"):
        assert step in text
