"""Chunking: a post's text as named groups of pieces, to be embedded (`embeddings`) and then
given a role by name when the topics are voted (`voting`).

    chunk_post("Rust 2.0 is out. It is fast. Yes.")
    # -> {"title": ["Rust 2.0 is out."], "post": ["It is fast."], "opening": ["Rust 2.0 is ..."]}

Another chunker may return any groups: only the roles used with it must know their names.
"""

import re

MIN_WORDS = 3  # shorter sentences ("Here they are.") carry no topic
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# Group name -> its texts.
type Chunks = dict[str, list[str]]


def sentences(text: str) -> list[str]:
    """A post's text as sentences: the first (its title) whatever its length, then those of at
    least MIN_WORDS words, whitespace collapsed."""
    parts = [p for p in SENTENCE_END.split(" ".join(text.split())) if p]
    return parts[:1] + [p for p in parts[1:] if len(p.split()) >= MIN_WORDS]


def chunk_post(text: str) -> Chunks:
    """A post's text (its title, then its description) as:

    title    its first sentence (the rest of a title of several sentences is in `post`)
    post     its other sentences
    opening  the whole text as one piece; the model reads only its start (`MAX_TOKENS`)
    """
    parts = sentences(text)
    return {
        "title": parts[:1],
        "post": parts[1:],
        "opening": [" ".join(text.split())][: len(parts)],
    }
