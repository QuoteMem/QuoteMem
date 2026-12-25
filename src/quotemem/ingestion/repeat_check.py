"""A review round's facts are read against what the user asked to forget before they are stored.

Only a reader can tell that other words state a forgotten fact, so it is put to a vote. So is a
fact told in the sentence of a request of its own Add ("Forget my locker code, it is 4471."):
it is the thing to forget, or news beside it. The vote runs once the judge's verdicts are in and
before the round commits: a fact the user asked to forget is not readable while its vote waits,
and an old one never ends the fact that holds now.

- The provider is out: the owner pauses here, as at any other stage, and nothing of its Adds
  shows until the vote is answered.
- The provider answers others and not this vote: after ``UNREAD_TRIES`` tries of its own the
  vote counts as a yes for what restates the forgotten words or shows their value, and as a no
  for what only shares a word with them.

The round leaves out a fact with a yes and withholds the clauses that told it, in the same
commit. Each is offered to the person, who decides: with a yes nothing the person said is lost
in silence, and no repeat stays readable without their decision. The person is asked nothing
about a fact that their own request covers: it is refused, and its words stay with the request.
A sentence that only its own vote names is cut and offered the same way once every fact is
written, before the owner is done and its Adds show. The check after the Add
(``service.forget_rescan``) takes the answers given here as they are.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from quotemem.core.entities import PositionKey, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.query import ScopeV1
from quotemem.ingestion.extract import RequestRanges
from quotemem.ingestion.review_round import RoundCommitInputsV1, RoundPreparationV1
from quotemem.ingestion.unread import Unanswered
from quotemem.providers.attempts import provider_attempts
from quotemem.providers.contracts import StructuredInferenceProvider


@dataclass(frozen=True, slots=True)
class ToldSentenceV1:
    """Words of an Add that tell a forgotten fact, and no refused fact rests on them.

    Attributes:
        span: Where they lie.
        offer: The digest of the words that offers them to the person for one decision; None
            for a reply, and for what tells nothing to decide on.
        echoes: The tombstone of the fact that a reply tells.
    """

    span: QuoteSpanV1
    offer: str | None = None
    echoes: str | None = None


@dataclass(frozen=True, slots=True)
class Told:
    """What a vote on a round's facts came to.

    Attributes:
        repeats: Each fact that states a forgotten one, with the words its refusal withholds.
        rests: Each other fact that quotes some of those words too, with the words it keeps for
            such a quote.
        sentences: What goes of the Adds' sentences, when the vote is asked about no fact.
    """

    repeats: Mapping[PositionKey, tuple[QuoteSpanV1, ...]] = field(
        default_factory=dict[PositionKey, tuple[QuoteSpanV1, ...]])
    rests: Mapping[PositionKey, Mapping[QuoteSpanV1, tuple[QuoteSpanV1, ...]]] = field(
        default_factory=dict[PositionKey, Mapping[QuoteSpanV1, tuple[QuoteSpanV1, ...]]])
    sentences: tuple[ToldSentenceV1, ...] = ()


@dataclass(frozen=True, slots=True)
class NewFactV1:
    """A fact a round is about to write.

    Attributes:
        position_key: Its position.
        statement: What it states.
        vector: The statement's embedding.
        space: The embedding's space.
        quote_spans: The spans its written support groups quote.
        support_groups: Those groups, as indices into ``quote_spans``.
        told_again: The tombstones the judge found the user told again after their forget.
        asked: What the requests ask to forget whose part of its message the fact was told in.
    """

    position_key: PositionKey
    statement: str
    vector: tuple[float, ...]
    space: str
    quote_spans: tuple[QuoteSpanV1, ...]
    support_groups: tuple[tuple[int, ...], ...]
    told_again: frozenset[str]
    asked: tuple[str, ...] = ()


class RepeatCheck(Protocol):
    """The vote on what states a forgotten fact again (``service.forget_rescan``)."""

    def __call__(
        self, scope: ScopeV1, adds: Sequence[str], facts: Sequence[NewFactV1],
        provider: StructuredInferenceProvider, *, sentences: bool, refused: Callable[[], bool],
    ) -> Told:
        """The facts that state a forgotten one, and what the others keep.

        Args:
            scope: The user.
            adds: The request ids of the owner's Adds.
            facts: The facts about to be written.
            provider: The provider the readings are asked of.
            sentences: Ask about the sentences of the Adds too.
            refused: Whether the provider answers others and did not give the missing readings.

        Raises:
            QuoteMemError: ``provider_unavailable`` while missing readings could still decide.
        """
        ...


def new_facts(
    prepared: RoundPreparationV1, inputs: RoundCommitInputsV1,
    request_ranges: Mapping[tuple[str, int], RequestRanges],
) -> list[NewFactV1]:
    """The facts a round's plan writes, in the plan's order, each with what the requests beside
    its quotes ask for (``request_ranges``, by owner and unit)."""
    found: list[NewFactV1] = []
    for key, member in inputs.members.items():
        write = member.resolution.write
        if write is None:
            continue
        source = prepared.member(key).loaded.member
        spans = {_place(span): span for group in write.groups for span in group}
        index = {place: position for position, place in enumerate(sorted(spans))}
        read = request_ranges.get(key[:2], {})
        asked = {words: None for evidence, start, end in index if evidence in read
                 for (low, high), words in read[evidence].asked.items()
                 if low < end and start < high}
        found.append(NewFactV1(
            key, source.statement, source.vector, source.embedding_space,
            tuple(spans[place] for place in index),
            tuple(tuple(index[_place(span)] for span in group) for group in write.groups),
            member.fence.told_again, tuple(asked)))
    return found


def ask(
    check: RepeatCheck, scope: ScopeV1, adds: Sequence[str], facts: Sequence[NewFactV1],
    provider: StructuredInferenceProvider, *, sentences: bool, authorize: Callable[[], None],
) -> Told:
    """Put a round's facts to the vote.

    Args:
        check: The vote.
        scope: The user.
        adds: The request ids of the owner's Adds.
        facts: What the round is about to write.
        provider: The owner's watched provider.
        sentences: Ask about the sentences of the Adds too.
        authorize: Rechecks the owner before every send.

    Raises:
        ProviderError: The vote is not answered yet; the owner pauses.
    """
    heard = Unanswered(provider)
    try:
        with provider_attempts(authorize):
            return check(scope, adds, facts, heard, sentences=sentences,
                         refused=lambda: not heard.failure().waits)
    except QuoteMemError as error:
        if error.code != "provider_unavailable":
            raise
    raise heard.failure()


def _place(span: QuoteSpanV1) -> tuple[str, int, int]:
    return span.evidence_id, span.byte_start, span.byte_end


__all__ = ["NewFactV1", "RepeatCheck", "Told", "ToldSentenceV1", "ask", "new_facts"]
