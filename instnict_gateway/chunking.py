from __future__ import annotations


def part_prefix(index: int, total: int) -> str:
    """Instruction put in front of part `index` (1-based) of `total`."""
    if index >= total:
        return f"Part {total} of {total}. This was the last part ({total} of {total}). Now do the whole task using all the parts.\n\n"
    return f"Part {index} of {total}. Do not answer or do anything yet, just reply OK. Wait for the last part.\n\n"


def _cut(text: str, pos: int, cap: int) -> int:
    """End index of the piece starting at `pos` with at most `cap` characters; prefers a paragraph, line or word boundary."""
    end = min(pos + cap, len(text))
    if end >= len(text):
        return end
    floor = pos + max(1, cap * 7 // 10)
    for sep in ("\n\n", "\n", " "):
        at = text.rfind(sep, floor, end)
        if at != -1:
            return at + len(sep)
    return end


def _try_split(text: str, max_chars: int, total: int) -> list[str] | None:
    """Split `text` into exactly `total` bodies that fit with their prefixes, or None."""
    pieces: list[str] = []
    pos = 0
    for index in range(1, total + 1):
        cap = max_chars - len(part_prefix(index, total))
        if cap < 1 or pos >= len(text):
            return None
        end = len(text) if index == total and len(text) - pos <= cap else _cut(text, pos, cap)
        pieces.append(text[pos:end])
        pos = end
    return pieces if pos >= len(text) else None


def split_prompt(text: str, max_chars: int, max_parts: int) -> list[str] | None:
    """Split a long prompt into prefixed parts of at most `max_chars` each.

    Returns a one-item list (unchanged text) when it already fits, and None
    when it would need more than `max_parts` parts.
    The bodies, without their prefixes, concatenate back to `text` exactly.
    """
    if len(text) <= max_chars:
        return [text]
    for total in range(2, max(2, max_parts) + 1):
        if total > max_parts:
            break
        bodies = _try_split(text, max_chars, total)
        if bodies is not None:
            return [part_prefix(i, total) + body for i, body in enumerate(bodies, 1)]
    return None
