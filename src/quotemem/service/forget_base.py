"""What the parts of forget by statement read from one another: a type-only base."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
    from types import MappingProxyType
    from typing import Any

    from quotemem.api.memory_forget import (
        ForgetStatementAffectedV1,
        ForgetStatementCandidateRefV1,
        ForgetStatementOutcomeV1,
        ForgetStatementTargetV1,
        MemoryForgetStatementRequestV1,
    )
    from quotemem.core.controls import (
        ForgetHandledEntryV1,
        ForgetKeptPlanV1,
        HandledInChat,
        HandledStatement,
    )
    from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
    from quotemem.core.forget_pick import Send
    from quotemem.core.forget_state import ForgetRewordV1, ForgetSeedV1
    from quotemem.core.identity import ContentBindingDigest
    from quotemem.core.query import ScopeV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_person import PersonRecord, ToldSentence
    from quotemem.service.forget_statement import (
        ChatForgetOutcome,
        MemorySentences,
        TargetState,
        Within,
        _Asked,
        _AskedPerson,
        _Candidate,
        _Entry,
        _Judged,
        _Link,
        _PlanRecord,
        _Ran,
        _Since,
        _Stone,
    )
    from quotemem.store.forget_run import ForgetOwner
    from quotemem.store.writer import Writer

    class StatementForgetBase:
        """What one part of `StatementForget` uses from another (type checking only)."""

        _clock: Callable[[], int]
        _owner: ForgetOwner
        _writer: Writer

        def _confirmed(self, scope: ScopeV1, statements: Sequence[str], nominees: Sequence[str],
                       sender: Send) -> tuple[set[str], int] | None:
            ...

        def _names(self, scope: ScopeV1, memory_ids: Sequence[str], *,
                   ties: bool = False, aliases: bool = False, every: bool = False,
                   person: _AskedPerson | None = None) -> frozenset[tuple[str, str]]:
            ...

        def _sentence_scope(self, scope: ScopeV1, rows: Iterable[_Candidate],
                            ) -> frozenset[tuple[str, int, int]]:
            ...

        def _shared(self, scope: ScopeV1, memory_ids: Sequence[str],
                    person: _AskedPerson) -> dict[str, frozenset[str]]:
            ...

        def _whole_of(self, scope: ScopeV1, statements: Sequence[str],
                   ) -> tuple[list[_Candidate], frozenset[str]]:
            ...

        def _held_due(self, scope: ScopeV1, statements: Sequence[str], resolved: Set[str], *,
                      recorded: Set[str] | None = None,
                      ) -> tuple[frozenset[str], list[_Candidate]]:
            ...

        @staticmethod
        def _people(heads: Mapping[str, MemorySnapshotV2]) -> tuple[
                dict[str, frozenset[str]], dict[str, frozenset[str]]]:
            ...

        @staticmethod
        def _apart_from(held: Mapping[str, _Link],
                        gone: Set[str]) -> frozenset[str]:
            ...

        def _held_apart(self, scope: ScopeV1, entities: Collection[str],
                        ) -> dict[str, _Link]:
            ...

        def _ambiguous(self, scope: ScopeV1) -> frozenset[str]:
            ...

        def _forgotten_names(self, scope: ScopeV1, given: Set[tuple[str, str]],
                             found: Set[tuple[str, str]], *, uncertain: bool,
                             within: Within | None = None) -> frozenset[tuple[str, str]]:
            ...

        def _tie_words(self, scope: ScopeV1, targets: Sequence[str],
                       ) -> dict[str, frozenset[str]]:
            ...

        def _hidden_by_words(self, scope: ScopeV1, statements: Sequence[str]) -> set[str]:
            ...

        def _hidden_by(
            self, scope: ScopeV1, forgotten: Sequence[tuple[str, Sequence[str]]], *,
            asked: Set[ContentBindingDigest] = frozenset(), left: Sequence[str] = (),
            seed: str | None = None, skip: Set[str] = frozenset(), gone: Set[str] = frozenset(),
            stamped: bool = False,
        ) -> list[_Candidate]:
            ...

        def _heads(self, scope: ScopeV1, memory_ids: Sequence[str]) -> dict[str, MemorySnapshotV2]:
            ...

        def _pick_sender(self, *, once: bool = False) -> Send:
            ...

        def _kept_plan(self, scope: ScopeV1, plan: ContentBindingDigest) -> list[ForgetKeptPlanV1]:
            ...

        def _asked_key(self, scope: ScopeV1, asked: _Asked) -> str:
            ...

        def _entry(self, scope: ScopeV1, *, key: str | None = None,
                   asked: _Asked | None = None) -> ForgetHandledEntryV1 | None:
            ...

        def _record_handled(
            self, scope: ScopeV1, key: str, *, statement_seq: int | None = None,
            chat_seq: int | None = None, statement: HandledStatement | None = None,
            in_chat: HandledInChat | None = None, asked: _Asked | None = None,
            forgotten: int = 0,
            withheld: int = 0,
        ) -> None:
            ...

        def _planned(self, scope: ScopeV1, plan: ContentBindingDigest) -> _PlanRecord:
            ...

        def _witnesses(self, scope: ScopeV1, past: Collection[str] = (), *,
                       later: Collection[str] = ()) -> dict[str, frozenset[str]]:
            ...

        def _record_kept(
            self, scope: ScopeV1, start: int, *, plan: ContentBindingDigest | None = None,
            memories: Set[str] = frozenset(), judged: Sequence[_Judged] = (),
            cover: Sequence[QuoteSpanV1] = (), ours: Set[str] | None = None,
            held: Mapping[str, Sequence[tuple[int, int]]] | None = None, write: bool = True,
        ) -> tuple[frozenset[str], frozenset[str]]:
            ...

        def shadow_times(self, scope: ScopeV1) -> dict[str, int]:
            ...

        def _hidden(self, scope: ScopeV1, memory_ids: Set[str], ours: Set[str], kept: Set[str],
                    held: Mapping[str, Sequence[tuple[int, int]]] | None = None,
                    gone: Set[str] = frozenset(), prior: Mapping[str, int] | None = None,
                    since: int | None = None, asked: Set[str] = frozenset()) -> set[str]:
            ...

        def _people_taken(self, bound: Set[str],
                          planned: Mapping[str, MemorySnapshotV2]) -> frozenset[str]:
            ...

        def _open_renames(self, scope: ScopeV1, asked: Set[str]) -> set[str]:
            ...

        def _person_records(self, scope: ScopeV1) -> dict[str, PersonRecord]:
            ...

        def _people_named(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                          entities: Set[str], spans: Sequence[QuoteSpanV1]) -> frozenset[str]:
            ...

        def _unrecorded_name(self, scope: ScopeV1, statement: str) -> str | None:
            ...

        def _unrecorded_spans(self, scope: ScopeV1, statement: str) -> list[QuoteSpanV1]:
            ...

        def _told_sentences(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                            whole: Set[str], raw: str | None = None) -> list[ToldSentence]:
            ...

        def _told_left(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                       people: Set[str], told: Sequence[ToldSentence]) -> list[str]:
            ...

        def _person_left(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                         whole: Set[str], named: Set[str]) -> bool:
            ...

        def _kind(self, entity: str) -> str | None:
            ...

        def _name_token_spans(self, scope: ScopeV1, targets: Sequence[str],
                              names: Set[tuple[str, str]], sessions: Set[str],
                              within: Within | None = None) -> list[QuoteSpanV1]:
            ...

        def _sessions(self, scope: ScopeV1, rows: Iterable[_Candidate], session_id: str,
                      ) -> frozenset[str]:
            ...

        def _quote_pieces(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
            ...

        def _quote_texts(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
            ...

        def _commit_seq(self) -> int:
            ...

        def _forget_spans(
            self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
            spans: Sequence[QuoteSpanV1], *, statement: str | None = None,
            intent: str | None = None, seed: ForgetSeedV1 | None = None,
            enforces: int | None = None, rewordings: Sequence[ForgetRewordV1] = (),
            naming: ForgetSeedV1 | None = None,
        ) -> ForgetStatementOutcomeV1:
            ...

        def _complete(self) -> bool:
            ...

        def memory_sentences(self, scope: ScopeV1, memory_ids: Sequence[str],
                             chain: Sequence[str] = ()) -> MemorySentences:
            ...

        def _memory_plan(self, intent_key: str) -> ContentBindingDigest:
            ...

        def _entries(self, written: Sequence[_Candidate],
                     parts: Iterable[Mapping[str, object]]) -> list[_Entry]:
            ...

        def _stored_since(
            self, scope: ScopeV1, since: _Since, *, skip: Mapping[str, str] = MappingProxyType({}),
            own_request: str | None = None,
        ) -> tuple[list[_Candidate], list[dict[str, Any]]]:
            ...

        def _swept(
            self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
            session_id: str, since: _Since, stones: Sequence[_Stone],
            skip: Mapping[str, str] = MappingProxyType({}), own_request: str | None = None,
        ) -> tuple[ChatForgetOutcome | None, list[QuoteSpanV1], list[_Entry]]:
            ...

        def _stones(self, scope: ScopeV1, times: Mapping[str, int]) -> list[_Stone]:
            ...

        def _ran_stones(self, ran: _Ran) -> dict[str, int]:
            ...

        def _request_tag(self, scope: ScopeV1, key: str) -> ContentBindingDigest:
            ...

        def _withheld_now(self, spans: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
            ...

        def _epoch(self, scope: ScopeV1) -> int:
            ...

        def _prepared_claim_spans(
            self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, record: _PlanRecord,
        ) -> list[QuoteSpanV1]:
            ...

        def _plan_words(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                        record: _PlanRecord | None) -> ForgetSeedV1 | None:
            ...

        def _plan_text(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                       record: _PlanRecord | None) -> str | None:
            ...

        @staticmethod
        def _naming_seed(words: str | None, told: Sequence[str],
                         vector: Callable[[], ForgetSeedV1 | None]) -> ForgetSeedV1 | None:
            ...

        @staticmethod
        def _readable(part: Mapping[str, object]) -> Iterator[tuple[QuoteSpanV1, str]]:
            ...

        def _rows(self, scope: ScopeV1, memory_ids: Sequence[str]) -> list[_Candidate]:
            ...

        def _current_heads(self, scope: ScopeV1) -> dict[str, MemorySnapshotV2]:
            ...

        def _memories(self, scope: ScopeV1, *, after: int | None = None,
                      past: bool = False) -> list[_Candidate]:
            ...

        def _forget_withheld(
            self, span: QuoteSpanV1, cover: Mapping[str, Sequence[tuple[int, int]]] | None = None,
        ) -> bool:
            ...

        def _cascade(
            self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], session_id: str,
            cover: Sequence[QuoteSpanV1], *, enforces: int | None = None,
            allowed: Set[str] | None = None, names: Set[tuple[str, str]] = frozenset(),
            ties: Mapping[str, frozenset[str]] | None = None, told: Sequence[str] | None = None,
            within: Within | None = None,
            requests: Sequence[str] | None = None, residue: Set[str] | None = None,
            modifier: bool = False, asked: bool = False, sentences: Sequence[QuoteSpanV1] = (),
            rewordings: Sequence[ForgetRewordV1] = (),
        ) -> int:
            ...

        def _binding(
            self, scope: ScopeV1, grant: PrincipalGrant, client_session_id: str, request_id: str,
            targets: Sequence[ForgetStatementTargetV1],
            candidates: Sequence[ForgetStatementCandidateRefV1], erase_epoch: int, expires_at: int,
            *, spans: Sequence[QuoteSpanV1] = (), span_intent: str | None = None,
            bundled: Sequence[str] = (), statement: str | None = None,
        ) -> ContentBindingDigest:
            ...

        def _lost(
            self, scope: ScopeV1, before: Set[str], kept: Set[str], hidden: Set[str] = frozenset(),
            wordings: Sequence[ForgetRewordV1] = (),
        ) -> tuple[set[str], list[ForgetStatementAffectedV1]]:
            ...

        def _wordings(self, scope: ScopeV1, plan: ContentBindingDigest,
                      record: _PlanRecord) -> tuple[ForgetRewordV1, ...]:
            ...

        def _forget(
            self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
            target: ForgetStatementTargetV1, *, restating: Sequence[QuoteSpanV1] = (),
            seed: ForgetSeedV1 | None = None, enforces: int | None = None,
            allowed: Set[str] = frozenset(), listed: Set[str] | None = None,
            support_only: bool = False, modifier: bool = False,
            rewordings: Sequence[ForgetRewordV1] = (),
            asked: Set[ContentBindingDigest] = frozenset(), name_asked: bool = False,
            naming: ForgetSeedV1 | None = None,
        ) -> ForgetStatementOutcomeV1:
            ...

        def _state(
            self, scope: ScopeV1, target: ForgetStatementTargetV1,
        ) -> tuple[TargetState, str, str]:
            ...

        def _check_unchanged(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1) -> None:
            ...
else:

    class StatementForgetBase:
        """What one part of `StatementForget` uses from another (type checking only)."""
