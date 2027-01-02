"""Chunking: a post as named groups of texts, to be embedded (`embedding`) and then given a role by
name when the topics are voted (`voting`).

    chunk_post(Post("It's here. Rust 2.0", "It is fast. Yes."))
    # -> {"title": ["It's here. Rust 2.0."], "post": ["It is fast."],
    #     "opening": ["It's here. Rust 2.0. It is fast. Yes."]}

Another chunker may return any groups: only the roles used with it must know their names.
"""

import re
from typing import NamedTuple

MIN_WORDS = 3  # shorter sentences ("Here they are.") carry no topic
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# Group name -> its texts.
type Chunks = dict[str, list[str]]


class Post(NamedTuple):
    """A post's plain texts, empty if it has none."""

    title: str = ""
    description: str = ""

    @property
    def text(self) -> str:
        """Both as one text, the title as its first sentence."""
        title, description = self.title.strip(), self.description.strip()
        return f"{title}. {description}" if title and description else title or description


def sentences(text: str) -> list[str]:
    """The sentences of at least MIN_WORDS words, whitespace collapsed."""
    parts = SENTENCE_END.split(" ".join(text.split()))
    return [part for part in parts if len(part.split()) >= MIN_WORDS]


def chunk_post(post: Post) -> Chunks:
    """A post as:

    title    its title, whole, whatever its length
    post     the sentences of its description
    opening  both as one text; the model reads only its start (`minilm.MAX_TOKENS`)
    """
    title, opening = " ".join(post.title.split()), " ".join(post.text.split())
    if title and title != opening:
        title += "."  # a sentence, as it is in the opening
    return {
        "title": [title] if title else [],
        "post": sentences(post.description),
        "opening": [opening] if opening else [],
    }
