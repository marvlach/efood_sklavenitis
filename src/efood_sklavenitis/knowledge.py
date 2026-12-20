"""Knowledge base of user-taught product mappings, persisted as a JSON file.

When the agent can't find a shopping-list item, the user tells it where to
find it or what to order instead; that answer is saved here so later
sessions get it for free (it's attached to matching search results and
exposed as an MCP resource).
"""

import unicodedata
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter


class KnowledgeEntry(BaseModel):
    term: str  # how the item is written in shopping lists, e.g. "Πίττες σουβλακιών"
    instruction: str  # what the user said: where to find it / what to order instead
    product_code: str | None = None
    product_name: str | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())


_entries = TypeAdapter(list[KnowledgeEntry])


def normalize(text: str) -> str:
    """Lower-case, strip Greek accents/diaeresis, unify final sigma."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).replace("ς", "σ")


def _stems(text: str) -> set[str]:
    # Greek inflects heavily (σουβλάκια / σουβλακιών), so compare 4-letter word prefixes.
    return {w[:4] for w in normalize(text).split() if len(w) >= 3}


class KnowledgeBase:
    def __init__(self, path: Path):
        self.path = path
        self._entries: dict[str, KnowledgeEntry] = {}  # keyed by normalized term
        if path.exists():
            for e in _entries.validate_json(path.read_bytes()):
                self._entries[normalize(e.term)] = e

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(_entries.dump_json(self.all(), indent=2))
        tmp.replace(self.path)

    def all(self) -> list[KnowledgeEntry]:
        return sorted(self._entries.values(), key=lambda e: normalize(e.term))

    def upsert(self, entry: KnowledgeEntry) -> KnowledgeEntry:
        self._entries[normalize(entry.term)] = entry
        self._save()
        return entry

    def delete(self, term: str) -> bool:
        removed = self._entries.pop(normalize(term), None) is not None
        if removed:
            self._save()
        return removed

    def match(self, query: str) -> list[KnowledgeEntry]:
        """Entries sharing a word stem with the query."""
        q = _stems(query)
        return [e for e in self.all() if q & _stems(e.term)]
