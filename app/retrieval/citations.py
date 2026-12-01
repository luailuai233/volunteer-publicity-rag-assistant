"""Keep source identifiers in structured citations, not answer prose."""

from __future__ import annotations

import re

_INLINE_CHUNK_ID = re.compile(r"\s*\[[^\[\]\n]*_[0-9a-f]{8}_[0-9]{2}\]", re.I)


def strip_inline_chunk_citations(answer: str) -> str:
    return _INLINE_CHUNK_ID.sub("", answer)
