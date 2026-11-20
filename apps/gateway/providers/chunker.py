import re
from collections.abc import AsyncIterator

# Punctuation definitions
STRONG_TERMINATORS = {".", "?", "!", "।", "॥", "\n"}
WEAK_TERMINATORS = {",", ";", ":"}
ALL_PUNCTUATION = STRONG_TERMINATORS | WEAK_TERMINATORS

# Regex to detect decimal numbers like "3.14" or "10.5"
DECIMAL_REGEX = re.compile(r"\b\d+\.\d+\b")


class TTSClauseChunker:
    """
    Splits a real-time stream of text tokens into natural, synthesizable clauses for TTS.

    Handles:
    - Strong terminals: '.', '?', '!', Indic danda '।', double danda '॥', and newlines.
    - Weak delimiters: ',', ';', ':'.
    - Tiny fragment prevention: avoids yielding 1-2 word fragments on weak delimiters.
    - Preserves numbers with decimal points (e.g. 3.14).
    - Max character safety break: yields at word boundaries if no punctuation occurs.
    """

    def __init__(
        self,
        min_chars_strong: int = 6,
        min_chars_weak: int = 24,
        max_chars_fallback: int = 120,
    ):
        self.min_chars_strong = min_chars_strong
        self.min_chars_weak = min_chars_weak
        self.max_chars_fallback = max_chars_fallback
        self.buffer = ""

    def process_token(self, token: str) -> list[str]:
        """
        Incorporate a new token into the buffer and return any ready clauses.
        """
        self.buffer += token
        clauses: list[str] = []

        while True:
            clause = self._extract_clause()
            if clause:
                clauses.append(clause)
            else:
                break

        return clauses

    def flush(self) -> list[str]:
        """
        Flush any remaining text in the buffer at the end of the generation.
        """
        remaining = self.buffer.strip()
        self.buffer = ""
        if remaining:
            return [remaining]
        return []

    async def chunk_stream(self, token_stream: AsyncIterator[str]) -> AsyncIterator[str]:
        """
        Asynchronously chunks a stream of token deltas into clauses.
        """
        async for token in token_stream:
            for clause in self.process_token(token):
                yield clause
        for clause in self.flush():
            yield clause

    def _extract_clause(self) -> str | None:
        """
        Scans self.buffer for the earliest valid split point.
        """
        buf_len = len(self.buffer)
        if buf_len == 0:
            return None

        # Look for the first valid punctuation split point
        for i, char in enumerate(self.buffer):
            if char in STRONG_TERMINATORS:
                # Check for decimal number exception: e.g. "3.14"
                if char == "." and i > 0 and (i + 1) < buf_len:
                    if self.buffer[i - 1].isdigit() and self.buffer[i + 1].isdigit():
                        continue  # Decimal point, not sentence end

                # Candidate clause up to i + 1
                candidate = self.buffer[: i + 1].strip()
                if len(candidate) >= self.min_chars_strong:
                    self.buffer = self.buffer[i + 1 :].lstrip()
                    return candidate

            elif char in WEAK_TERMINATORS:
                candidate = self.buffer[: i + 1].strip()
                # For weak punctuation like comma, enforce higher min characters to avoid fragments
                if len(candidate) >= self.min_chars_weak:
                    self.buffer = self.buffer[i + 1 :].lstrip()
                    return candidate

        # Fallback: buffer is growing too large without punctuation
        if buf_len >= self.max_chars_fallback:
            # Find the last whitespace before max_chars_fallback
            split_idx = self.buffer.rfind(" ", self.min_chars_weak, self.max_chars_fallback)
            if split_idx != -1:
                candidate = self.buffer[:split_idx].strip()
                self.buffer = self.buffer[split_idx + 1 :].lstrip()
                if candidate:
                    return candidate

        return None
