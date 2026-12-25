"""What the parts of forget by statement read from one another: a type-only base."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
    from types import MappingProxyType
    from typing import Any

    from quotemem.api.bench_service import SearchOperation
    from quotemem.api.memory_forget import (
        ForgetStatementAffectedV1,
        ForgetStatementCandidateRefV1,
        ForgetStatementEarlierV1,
        ForgetStatementOutcomeV1,
        ForgetStatementTargetV1,
        MemoryForgetStatementRequestV1,
    )
    from quotemem.core.controls import (
        ForgetAddEntryV1,
        ForgetAddPartV1,
        ForgetDetailV1,
        ForgetHandledEntryV1,
        ForgetKeptPlanV1,
        ForgetNameProtectionV1,
        ForgetPlanWordsV1,
        ForgetRewordPlanV1,
        HandledInChat,
        HandledStatement,
    )
    from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1
    from quotemem.core.forget_consent import ConsentV1
    from quotemem.core.forget_detail import DetailRequest
    from quotemem.core.forget_match import Exclusion
    from quotemem.core.forget_outcome import Requested
    from quotemem.core.forget_pick import ForgetPickV1, Send
    from quotemem.core.forget_reword import MAX_REWORDINGS
    from quotemem.core.forget_state import ForgetRewordV1, ForgetSeedV1
    from quotemem.core.identity import ContentBindingDigest
    from quotemem.core.inference import InferenceBindingV1, ReasoningEffort
    from quotemem.core.query import ScopeV1
    from quotemem.core.readability import Readability
    from quotemem.core.relearn import Forgotten, Told
    from quotemem.core.technical_types import ContentDigest
    from quotemem.decide.book import KeptBook
    from quotemem.decide.typed_call import Send as RetoldSend
    from quotemem.forget.past import PastSupport
    from quotemem.forget.request_record import LeftV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.providers.contracts import StructuredInferenceProvider
    from quotemem.service.forget_after import CarriedOut, Found
    from quotemem.service.forget_chat import _ChatItems
    from quotemem.service.forget_core import ForgetCore
    from quotemem.service.forget_enforce import Enforced
    from quotemem.service.forget_hooks import AskedWords, ReadRequest, RemainRef
    from quotemem.service.forget_parts import BoundWish
    from quotemem.service.forget_person import PersonRecord, ToldSentence
    from quotemem.service.forget_rows import StoreRows
    from quotemem.service.forget_statement import (
        ChatForgetOutcome,
        ChatForgetRequest,
        MemorySentences,
        Reading,
        TargetState,
        Within,
        _Asked,
        _AskedPerson,
        _Candidate,
        _DeclinedCut,
        _Entry,
        _Judged,
        _Link,
        _Phrase,
        _Picked,
        _PlanRecord,
        _ProjectedCut,
        _Ran,
        _Since,
        _Stone,
    )
    from quotemem.service.forget_told import Reach
    from quotemem.store.forget_ledger import (
        ForgetPlanV2,
        ForgetTurnCoordinate,
        ForgetTurnRequestsV1,
    )
    from quotemem.store.forget_run import ForgetOwner, ForgottenFact
    from quotemem.store.writer import Writer

    class StatementForgetBase:
        """What one part of `StatementForget` uses from another (type checking only)."""

        _clock: Callable[[], int]
        _owner: ForgetOwner
        _writer: Writer
        _search: SearchOperation | None
        _provider: StructuredInferenceProvider | None
        _wording_cache: dict[tuple[str, str], tuple[ForgetRewordV1, ...]]
        _core: ForgetCore | None
        _acts: ForgetCore
        _candidate_rows: StoreRows
        _reach: Reach | None
        _command: tuple[str, str] | None
        source_before: int | None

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

        def _heads(self, scope: ScopeV1, memory_ids: Sequence[str]) -> dict[str, MemorySnapshotV2]:
            ...

        def _pick_sender(self, *, once: bool = False,
                         provider: StructuredInferenceProvider | None = None) -> Send:
            ...

        def _kept_plan(
            self, scope: ScopeV1, plan: ContentBindingDigest, *, accepted_at: int | None = None,
        ) -> list[ForgetKeptPlanV1]:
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
            request_key: ContentDigest | None = None, open_plan: bool = True,
        ) -> None:
            ...

        def _planned(
            self, scope: ScopeV1, plan: ContentBindingDigest, *, accepted_at: int | None = None,
        ) -> _PlanRecord:
            ...

        def _witnesses(self, scope: ScopeV1, past: Collection[str] = (), *,
                       later: Collection[str] = ()) -> dict[str, frozenset[str]]:
            ...

        def _record_kept(
            self, scope: ScopeV1, start: int, *, plan: ContentBindingDigest | None = None,
            accepted_at: int | None = None, **judged: object,
        ) -> None:
            ...

        def _still_whole(self, scope: ScopeV1, people: Set[str],
                         kept: Iterable[str]) -> frozenset[str]:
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
                         whole: Set[str], named: Set[str]) -> list[LeftV1]:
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

        def _single_field(
            self, scope: ScopeV1, statement: str, row: _Candidate,
            spans: Sequence[QuoteSpanV1] | None = None,
        ) -> bool:
            ...

        def _read_messages(self, act: CarriedOut) -> Found:
            ...

        def _quote_texts(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
            ...

        def _commit_seq(self) -> int:
            ...

        def _readings(self) -> KeptBook:
            ...

        def _retold_sender(self, sender: Send) -> RetoldSend:
            ...

        def _forget_spans(
            self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
            spans: Sequence[QuoteSpanV1], *, statement: str | None = None,
            intent: str | None = None, seed: ForgetSeedV1 | None = None,
            enforces: int | None = None, rewordings: Sequence[ForgetRewordV1] = (),
            naming: ForgetSeedV1 | None = None,
        ) -> ForgetStatementOutcomeV1:
            ...

        def memory_sentences(self, scope: ScopeV1, memory_ids: Sequence[str],
                             chain: Sequence[str] = ()) -> MemorySentences:
            ...

        def _memory_plan(self, intent_key: str) -> ContentBindingDigest:
            ...

        def _entries(self, written: Sequence[_Candidate], parts: Iterable[Mapping[str, object]], *,
                     arrived: bool = False, rests: bool = False) -> list[_Entry]:
            ...

        def _stored_since(
            self, scope: ScopeV1, since: _Since, *, skip: Mapping[str, str] = MappingProxyType({}),
            own_request: str | None = None,
        ) -> tuple[list[_Candidate], list[dict[str, Any]]]:
            ...

        def _swept(
            self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
            since: _Since, stones: Sequence[_Stone], asked_at: int,
            skip: Mapping[str, str] = MappingProxyType({}), own_request: str | None = None,
            by_id_from: int | None = None, request: str | None = None,
            handled: str | None = None,
        ) -> tuple[Enforced, list[_Entry]]:
            ...

        def _stones(self, scope: ScopeV1, times: Mapping[str, int]) -> list[_Stone]:
            ...

        def _ran_stones(self, ran: _Ran) -> dict[str, int]:
            ...

        def _request_tag(self, scope: ScopeV1, key: str) -> ContentBindingDigest:
            ...

        def _confirmed_stones(self, scope: ScopeV1, key: str) -> set[str]:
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
                        record: _PlanRecord) -> ForgetSeedV1 | None:
            ...

        def _plan_text(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                       record: _PlanRecord) -> str | None:
            ...

        @staticmethod
        def _naming_seed(words: str | None, told: Sequence[str],
                         vector: Callable[[], ForgetSeedV1 | None]) -> ForgetSeedV1 | None:
            ...

        @classmethod
        def _readable(cls, part: Mapping[str, object]) -> Iterator[tuple[QuoteSpanV1, str]]:
            ...

        def _rows(self, scope: ScopeV1, memory_ids: Sequence[str]) -> list[_Candidate]:
            ...

        def _current_heads(self, scope: ScopeV1) -> dict[str, MemorySnapshotV2]:
            ...

        def _memories(self, scope: ScopeV1, *, after: int | None = None,
                      past: bool = False) -> list[_Candidate]:
            ...

        def _all_memories(self, scope: ScopeV1, *, after: int | None = None,
                      past: bool = False) -> list[_Candidate]:
            ...

        def _forget_withheld(
            self, span: QuoteSpanV1, cover: Mapping[str, Sequence[tuple[int, int]]] | None = None,
        ) -> bool:
            ...

        def _binding(
            self, scope: ScopeV1, grant: PrincipalGrant, client_session_id: str, request_id: str,
            targets: Sequence[ForgetStatementTargetV1],
            candidates: Sequence[ForgetStatementCandidateRefV1], erase_epoch: int, expires_at: int,
            *, spans: Sequence[QuoteSpanV1] = (), span_intent: str | None = None,
            bundled: Sequence[str] = (), statement: str | None = None,
        ) -> ContentBindingDigest:
            ...

        def _leftovers(self, scope: ScopeV1, cover: Sequence[QuoteSpanV1],
                       names: Set[tuple[str, str]] = frozenset(),
                       ties: Mapping[str, frozenset[str]] | None = None,
                       told: Sequence[str] | None = None,
                       within: Within | None = None,
                       requests: Sequence[str] | None = None,
                       residue: Set[str] | None = None,
                       modifier: bool = False,
                       sentences: Sequence[QuoteSpanV1] = (),
                       participants: Set[str] = frozenset()) -> list[_Candidate]:
            ...

        def _lost(
            self, scope: ScopeV1, before: Set[str], kept: Set[str],
            wordings: Sequence[ForgetRewordV1 | ForgetRewordPlanV1] = (),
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
            naming: ForgetSeedV1 | None = None, consent: ConsentV1 | None = None,
            companions: Sequence[ForgetStatementTargetV1] = (),
        ) -> ForgetStatementOutcomeV1:
            ...

        def _state(
            self, scope: ScopeV1, target: ForgetStatementTargetV1,
        ) -> tuple[TargetState, str, str]:
            ...

        def _check_unchanged(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1) -> None:
            ...

        def _permits(self, scope: ScopeV1, ids: Set[str], spans: Sequence[QuoteSpanV1]) -> bool:
            ...

        def _marks(self, scope: ScopeV1) -> tuple[int, int]:
            ...

        def listed_memories(
            self, scope: ScopeV1, original: str, parsed: str) -> tuple[str, ...]:
            ...

        def _listed_targets(
            self, statement: str, rows: Sequence[_Candidate],
        ) -> set[str]:
            ...

        def selected_parts(
            self, scope: ScopeV1, expected: Mapping[str, str], *,
            request: str | None = None, reading: ReadRequest | None = None,
            declined: set[str] | None = None, focus: tuple[str, str, bool] | None = None,
            conflicts: list[list[str]] | None = None, part_context: str | None = None,
            sole: set[str] | None = None, undivided: dict[str, list[str]] | None = None,
            message: str | None = None,
        ) -> tuple[BoundWish | None, int]:
            ...

        def _names_person(self, scope: ScopeV1, words: str) -> bool:
            ...

        def _active_parts(self, scope: ScopeV1) -> list[dict[str, Any]]:
            ...

        def _opening_spans(
            self, scope: ScopeV1, session_id: str, entry: ForgetAddEntryV1, position: int,
            admitted: str | None = None,
        ) -> list[QuoteSpanV1] | None:
            ...

        def _assignment_spans(
            self, scope: ScopeV1, session_id: str, request_id: str | None,
            parts: Sequence[ForgetAddPartV1], original: str, values: Sequence[str],
        ) -> list[QuoteSpanV1]:
            ...

        def _request_sources(
            self, scope: ScopeV1, session_id: str, request_id: str,
            parts: Sequence[ForgetAddPartV1], selected: Sequence[AskedWords] | None = None,
        ) -> list[QuoteSpanV1]:
            ...

        def _own_request_spans(
            self, scope: ScopeV1, session_id: str, key: str | None,
            turn: ForgetTurnCoordinate, *, request_id: str | None = None,
            issued: ForgetTurnRequestsV1 | None = None, defer_shared: bool = False,
        ) -> list[QuoteSpanV1]:
            ...

        def _promoted(self, scope: ScopeV1, targets: dict[str, _Candidate],
                      spans: Sequence[QuoteSpanV1], seed: ForgetSeedV1 | None = None,
                      about: Sequence[str] = (), bundled: Set[str] = frozenset(),
                      allowed: Set[str] = frozenset()) -> list[str]:
            ...

        def _nominations(
            self, scope: ScopeV1, trial: Mapping[str, _Candidate], spans: Sequence[QuoteSpanV1],
            seed: ForgetSeedV1 | None = None, *, bundled: Set[str] = frozenset(),
            words: Sequence[str] = (),
        ) -> list[str]:
            ...

        def _forgotten_facts(
            self, targets: Iterable[_Candidate], judged: Sequence[_Judged],
        ) -> list[tuple[str, list[str]]]:
            ...

        def _residuals(
            self, scope: ScopeV1, forgotten: Sequence[tuple[str, Sequence[str]]], *,
            skip: Set[str], taken: Set[str], judged: Sequence[_Judged], sender: Send,
            ruled: Collection[str] = (), partial: Set[tuple[str, int, int]] = frozenset(),
        ) -> tuple[list[_Candidate], list[QuoteSpanV1], int, set[tuple[str, int, int]]] | None:
            ...

        def _ruled(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                   spans: Sequence[QuoteSpanV1], bundled: Set[str],
                   words: Sequence[str]) -> set[str]:
            ...

        def _affected(
            self, scope: ScopeV1, targets: Sequence[str], spans: Sequence[QuoteSpanV1],
            seed: ForgetSeedV1 | None, promoted: Sequence[str] = (), *,
            bundled: Set[str] = frozenset(), words: Sequence[str] = (),
            allowed: Set[str] = frozenset(), names: Set[tuple[str, str]] = frozenset(),
            uncertain: bool = False, tie_names: bool = False, aliases: bool = False,
            within: Within | None = None, rewordings: Sequence[ForgetRewordV1] = (),
            asked: Set[ContentBindingDigest] = frozenset(), own_names: bool = True,
        ) -> tuple[list[ForgetStatementAffectedV1], list[str], list[ForgetRewordV1],
                   tuple[QuoteSpanV1, ...]]:
            ...

        def _namesake_plans(
            self, scope: ScopeV1, targets: Set[str],
        ) -> dict[str, ForgetRewordPlanV1 | None]:
            ...

        def _beside_wordings(
            self, scope: ScopeV1, taken: Collection[_Candidate], rows: Collection[_Candidate],
        ) -> tuple[list[ForgetRewordV1], list[QuoteSpanV1], int]:
            ...

        def _ended_change(
            self, scope: ScopeV1, request: str, rows: Sequence[_Candidate],
            selected: Set[str], *, direct: str | None = None,
            extra: Sequence[QuoteSpanV1] = (), blocked: set[str] | None = None,
            partial: Set[str] = frozenset(),
            own: Callable[[str], Sequence[QuoteSpanV1]] | None = None,
        ) -> tuple[_ProjectedCut, _Candidate | None, int] | None:
            ...

        def _preview_cut(
            self, scope: ScopeV1, statement: str, candidates: Sequence[_Candidate],
            planned_ids: Set[str], spans: Sequence[QuoteSpanV1], *,
            whole: bool, phrase: _Phrase | None, asks: bool, pick: ForgetPickV1 | None,
            wordings: Mapping[str, ForgetRewordV1], unqualified: bool, bound: BoundWish | None,
            prior: Sequence[ForgetStatementAffectedV1] = (), literal: bool = False,
        ) -> tuple[_ProjectedCut | _DeclinedCut | None, int]:
            ...

        def _target_wordings(
            self, scope: ScopeV1, statement: str, targets: Mapping[str, _Candidate],
            names: Set[tuple[str, str]], sources: Sequence[str], context: Sequence[str],
            sender: Send, *, ties: bool, detail: DetailRequest | None, own_names: bool,
            sentences: bool, still_tells: set[str],
        ) -> tuple[dict[str, ForgetRewordV1], dict[str, list[QuoteSpanV1]], int, int]:
            ...

        def _left_wordings(
            self, scope: ScopeV1, statement: str, rest: Sequence[str], names: Set[tuple[str, str]],
            sources: Sequence[str], context: Sequence[str], sender: Send, *, ties: bool,
            keep: Set[str], detail: DetailRequest | None, own_names: bool,
            quoted: Sequence[QuoteSpanV1], still_tells: set[str],
        ) -> tuple[dict[str, ForgetRewordV1], dict[str, list[QuoteSpanV1]], int, int]:
            ...

        def _coordinated_plans(
            self, scope: ScopeV1, statement: str, names: Set[tuple[str, str]],
            holders: Sequence[str], *, limit: int = MAX_REWORDINGS,
            beside: Mapping[str, frozenset[str]] = MappingProxyType({}),
        ) -> dict[str, ForgetRewordPlanV1]:
            ...

        def _embedded(self, scope: ScopeV1, plans: Mapping[str, ForgetRewordPlanV1],
                      ) -> tuple[dict[str, ForgetRewordV1], int]:
            ...

        def _name_parts(self, row: _Candidate, names: Set[str]) -> list[QuoteSpanV1]:
            ...

        def _kind_names(self, scope: ScopeV1, statements: Sequence[str],
                        memory_ids: Sequence[str]) -> frozenset[tuple[str, str]]:
            ...

        def _asked_names(self, scope: ScopeV1, memory_ids: Sequence[str],
                         statements: Sequence[str]) -> frozenset[tuple[str, str]]:
            ...

        def _with_whose_name(
            self, scope: ScopeV1, words: str, pick: ForgetPickV1, rows: Sequence[_Candidate],
        ) -> tuple[ForgetPickV1, frozenset[str]]:
            ...

        def _referent_namers(self, scope: ScopeV1, statements: Sequence[str], *,
                             grounded_name: str | None = None,
                             ) -> tuple[list[_Candidate], frozenset[tuple[str, str]], bool, Within]:
            ...

        def _home_quotes(self, scope: ScopeV1) -> list[QuoteSpanV1]:
            ...

        def _current_values(self, scope: ScopeV1, statements: Sequence[str],
                            targets: Mapping[str, _Candidate], old_ids: Set[str]) -> set[str]:
            ...

        def choices(self, scope: ScopeV1, statement: str) -> list[str]:
            ...

        def _choice_edit(
            self, scope: ScopeV1, text: str, memory_id: str, revision_id: str,
        ) -> tuple[_ProjectedCut, _Candidate | None] | None:
            ...

        def people_apart(
            self, scope: ScopeV1, statement: str, *, whole: bool) -> tuple[str, ...]:
            ...

        def choice_named(self, scope: ScopeV1, statement: str, *, limit: int = 5) -> dict[str, str]:
            ...

        def _alternatives(
            self, scope: ScopeV1, statement: str, reading: ReadRequest | None, *,
            whole: bool = False,
        ) -> tuple[list[_Candidate], list[_Candidate]]:
            ...

        def _has_grounded_old_car(
            self, scope: ScopeV1, asked: str, current: Sequence[_Candidate],
        ) -> bool:
            ...

        def _without_successors(self, scope: ScopeV1, targets: dict[str, _Candidate]) -> bool:
            ...

        def _correction_revisions(
            self, row: _Candidate, read: Readability,
        ) -> tuple[MemorySnapshotV2, MemorySnapshotV2, str, str] | None:
            ...

        def _former_assignment(self, scope: ScopeV1, row: _Candidate) -> _Candidate | None:
            ...

        def _bound_past(
            self, scope: ScopeV1, asked: str, targets: Mapping[str, _Candidate],
            candidates: Sequence[_Candidate], sender: Send,
        ) -> tuple[list[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]], int]:
            ...

        def _effect_support(
            self, scope: ScopeV1, detail: DetailRequest | None,
            candidates: Sequence[_Candidate], judged: Sequence[_Judged],
        ) -> list[tuple[QuoteSpanV1, tuple[QuoteSpanV1, ...], ForgetRewordPlanV1]]:
            ...

        def _given_up_clauses(self, scope: ScopeV1, statements: Sequence[str],
                              targets: Mapping[str, _Candidate], spans: Sequence[QuoteSpanV1],
                              ) -> list[QuoteSpanV1]:
            ...

        def _kept_homes(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                        statements: Sequence[str], words: Sequence[str]) -> set[str]:
            ...

        def _old_values(
            self, scope: ScopeV1, asked: Sequence[tuple[str, Sequence[_Candidate], str]],
            sender: Send,
        ) -> tuple[list[_Candidate], int, list[_Candidate]]:
            ...

        def _specific_home(
            self, targets: Mapping[str, _Candidate], broad: list[_Candidate],
        ) -> list[_Candidate]:
            ...

        def _predecessors(self, scope: ScopeV1, row: _Candidate,
                          past: Sequence[_Candidate]) -> list[_Candidate]:
            ...

        def _now(self, row: _Candidate) -> bool:
            ...

        def _old_clauses(self, scope: ScopeV1, holding: Sequence[_Candidate], asked: str,
                         sender: Send) -> tuple[list[QuoteSpanV1], list[_Judged], int]:
            ...

        def _replaced(self, scope: ScopeV1, rows: Sequence[_Candidate]) -> list[_Candidate]:
            ...

        def _as_they_stand(
            self, scope: ScopeV1, rows: Sequence[_Candidate],
        ) -> list[_Candidate]:
            ...

        def _pick_statements(self, scope: ScopeV1, rows: Sequence[_Candidate], *,
                             all_of: str | None = None) -> list[str]:
            ...

        def _held_with(self, scope: ScopeV1, taken: Collection[str], *,
                       heads: Mapping[str, MemorySnapshotV2] | None = None,
                       held: Mapping[str, _Link] | None = None,
                       ) -> list[_Candidate]:
            ...

        def _other_namers(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                          given: Set[tuple[str, str]]) -> list[str]:
            ...

        def _rivals(self, scope: ScopeV1, names: Set[tuple[str, str]]) -> frozenset[str]:
            ...

        def _unnamed_picks(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                           picks: Set[str], given: Set[tuple[str, str]],
                           statements: Sequence[str], *, name_read: bool = False) -> list[str]:
            ...

        def _name_holders(self, scope: ScopeV1, names: Set[tuple[str, str]],
                          cover: Sequence[QuoteSpanV1] = (),
                          ties: Mapping[str, frozenset[str]] | None = None,
                          skip: Set[str] = frozenset(),
                          within: Within | None = None) -> list[_Candidate]:
            ...

        def _name_readers(self, scope: ScopeV1, names: Set[tuple[str, str]],
                          cover: Sequence[QuoteSpanV1] = (),
                          ties: Mapping[str, frozenset[str]] | None = None,
                          skip: Set[str] = frozenset(),
                          within: Within | None = None,
                          ) -> tuple[list[_Candidate], list[_Candidate]]:
            ...

        def _value_token_spans(self, scope: ScopeV1, values: Sequence[str]) -> list[QuoteSpanV1]:
            ...

        def _clause_roles(
            self, statement: str, picked: Mapping[int, _Candidate], sender: Send,
        ) -> tuple[dict[int, list[str]], int]:
            ...

        def _phrase(self, statement: str) -> tuple[_Phrase | None, int]:
            ...

        def _phrases(self, statements: Sequence[str]) -> tuple[list[_Phrase], int]:
            ...

        @staticmethod
        def _bundle_seed(statement: str, phrase: _Phrase | None) -> ForgetSeedV1 | None:
            ...

        @staticmethod
        def _nearest(rows: Sequence[_Candidate], phrase: _Phrase,
                     floor: float | None = None) -> list[_Candidate]:
            ...

        def _hits(self, scope: ScopeV1, user_id: str, query: str, top_k: int) -> list[str]:
            ...

        def _matched(
            self, scope: ScopeV1, hit_ids: Sequence[str], phrase: _Phrase | None,
            current: Sequence[_Candidate], *, words: str, after: int | None = None,
            beyond: list[_Candidate] | None = None, seen_revisions: frozenset[str] = frozenset(),
        ) -> tuple[list[_Candidate], int, int]:
            ...

        def _whole_sender(self, sender: Send, whole: bool) -> Send:
            ...

        def _created_by(self, scope: ScopeV1, request_id: str) -> set[str]:
            ...

        def _told_new(self, span: QuoteSpanV1) -> bool:
            ...

        def _replacements(self, scope: ScopeV1, request_id: str) -> set[str]:
            ...

        def _add_assertions(
            self, scope: ScopeV1, session: str, add_id: str | None,
            parts: Sequence[ForgetAddPartV1] | None = None,
        ) -> Iterator[tuple[_Candidate, QuoteSpanV1, str, set[str]]]:
            ...

        def lost_assertions(
            self, scope: ScopeV1, witnesses: Mapping[str, Sequence[QuoteSpanV1]],
        ) -> list[str]:
            ...

        def _add_wordings(
            self, scope: ScopeV1, session: str, add_id: str | None,
            targets: Set[str], existing: Mapping[str, ForgetRewordV1],
            parts: Sequence[ForgetAddPartV1] | None = None,
        ) -> tuple[dict[str, ForgetRewordV1], int]:
            ...

        def _outside_kept(
            self, spans: list[QuoteSpanV1], wordings: Mapping[str, ForgetRewordV1],
        ) -> list[QuoteSpanV1]:
            ...

        def _distinct_head(
            self, statement: str, targets: Mapping[str, _Candidate],
            candidates: Sequence[_Candidate], binding: str | tuple[str, int], start: int, end: int,
        ) -> frozenset[ContentBindingDigest]:
            ...

        def _bound_replacements(
            self, targets: Iterable[_Candidate], binding: str | tuple[str, int],
            start: int, end: int, asked: Set[str],
        ) -> set[str]:
            ...

        def _record_add(
            self, scope: ScopeV1, request_id: str | None, requests: Sequence[ChatForgetRequest],
            taken: int, parts: Sequence[ForgetAddPartV1] = (), *, only_new: bool = False,
            question: ForgetDetailV1 | None = None, answered: ForgetDetailV1 | None = None,
        ) -> tuple[list[ChatForgetRequest], int]:
            ...

        def _modifier(self, words: Sequence[str]) -> bool:
            ...

        def _past(self, scope: ScopeV1, memory_ids: Set[str]) -> set[str]:
            ...

        def _detail_binding(
            self, scope: ScopeV1, session: str, request: str, rows: Mapping[str, _Candidate],
        ) -> ContentBindingDigest:
            ...

        def _detail_limit(
            self, scope: ScopeV1, session_id: str, rows: Iterable[_Candidate],
        ) -> ForgetDetailV1:
            ...

        def open_details(
            self, scope: ScopeV1, session_id: str, request_id: str | None = None,
        ) -> dict[str, str] | None:
            ...

        def _seed(
            self, scope: ScopeV1, statement: str, spans: Sequence[QuoteSpanV1],
            phrase: _Phrase | None,
        ) -> ForgetSeedV1:
            ...

        def _asking(self, asked: Sequence[AskedWords]) -> StatementForgetBase:
            ...

        def _chat_forget(
            self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
            session_id: str, statements: Sequence[str], request_id: str | None = None,
            items: _ChatItems | None = None,
            tags: Sequence[tuple[ContentBindingDigest, ...]] = (),
            asked: Sequence[AskedWords] = (), answer_turn: str | None = None,
        ) -> ChatForgetOutcome:
            ...

        def _requoted_names(
            self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], skip: Collection[str], *,
            requote: bool, apply: bool = True,
        ) -> tuple[list[QuoteSpanV1], dict[str, ForgetRewordV1]]:
            ...

        def _facts(self, spans: Sequence[QuoteSpanV1]) -> set[tuple[str, int, int]]:
            ...

        def _complete_picks(
            self, scope: ScopeV1, statements: Sequence[str], targets: Mapping[str, _Candidate],
            summaries: Set[str], sender: Send, *, phrases: Sequence[_Phrase] = (),
            veto: Callable[[str, str], Exclusion | None] | None = None,
            skip: Mapping[tuple[str, int, int], bool] = ..., after: int | None = None,
            told_after: Forgotten | None = None, memory_picks: bool = True,
            against_request: bool = False,
            partial: dict[str, _Candidate] | None = None,
            dependent: Mapping[str, str] | None = None,
            own: tuple[str | None, Sequence[ForgetAddPartV1]] | None = None,
            reading: Reading = "on", settled: Sequence[QuoteSpanV1] = (),
        ) -> _Picked:
            ...

        def _id_restatements(
            self, scope: ScopeV1, targets: Sequence[MemorySnapshotV2 | _Stone], taken: Set[str],
            spans: Sequence[QuoteSpanV1], judged: Sequence[_Judged], *, clauses: bool = False,
        ) -> MemorySentences:
            ...

        def _naming_sentences(self, scope: ScopeV1, words: Sequence[str], *,
                              forgotten: Sequence[str] = ()) -> list[QuoteSpanV1]:
            ...

        def _target_texts(self, targets: Mapping[str, _Candidate]) -> list[str]:
            ...

        def _echoed(self, scope: ScopeV1, statements: Sequence[str],
                    targets: Mapping[str, _Candidate], bundles: Set[str]) -> list[str]:
            ...

        def _echoes(self, scope: ScopeV1, withheld: Sequence[QuoteSpanV1],
                    values: Sequence[str], *, sources: Iterable[_Candidate]) -> list[QuoteSpanV1]:
            ...

        def _quoted_request(self, span: QuoteSpanV1) -> bool:
            ...

        def enforce_add(
            self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
            request_id: str,
        ) -> Enforced:
            ...

        def enforce_own_words(
            self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
            request_id: str,
        ) -> None:
            ...

        def went_beside(
            self, scope: ScopeV1, record_id: str, words: str, *, remembered: bool = ...,
        ) -> _Stone | None:
            ...

        def _bare_residue(
            self, scope: ScopeV1, current: Sequence[_Candidate], named: Set[str],
            gone: Sequence[str], spans: Sequence[QuoteSpanV1], requests: Sequence[str],
        ) -> list[_Candidate]:
            ...

        def _verified_sequences(self, plan: ForgetPlanV2, *, plugin: bool = False) -> set[int]:
            ...

        def _tolds(self, row: _Candidate, *, arrived: bool = False) -> list[Told | None]:
            ...

        def _request_records(self, scope: ScopeV1, statements: Sequence[str]) -> list[_Candidate]:
            ...

        def _naming(self, scope: ScopeV1, words: Sequence[str], targets: Mapping[str, _Candidate],
                    subjects: Set[str] = frozenset({USER}),
                    ) -> list[_Candidate]:
            ...

        def _naming_subjects(
            self, scope: ScopeV1, targets: Mapping[str, _Candidate],
        ) -> frozenset[str]:
            ...

        def _subjects(self, scope: ScopeV1, memory_ids: Sequence[str]) -> dict[str, str]:
            ...

        def _current_statement_keys(self, scope: ScopeV1) -> set[str]:
            ...

        def _quoted(self, scope: ScopeV1, quotes: Sequence[QuoteSpanV1]) -> list[str]:
            ...

        def _tombstones(self, scope: ScopeV1) -> list[_Stone]:
            ...

        def _near(self, stone: _Stone) -> Callable[[str], bool] | None:
            ...

        def _tombstone_facts(self, scope: ScopeV1) -> list[ForgottenFact]:
            ...

        def _cascade(
            self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], session_id: str,
            cover: Sequence[QuoteSpanV1], *, enforces: int | None = None,
            allowed: Set[str] | None = None, names: Set[tuple[str, str]] = frozenset(),
            ties: Mapping[str, frozenset[str]] | None = None, told: Sequence[str] | None = None,
            within: Within | None = None,
            requests: Sequence[str] | None = None, residue: Set[str] | None = None,
            modifier: bool = False, asked: bool = False, sentences: Sequence[QuoteSpanV1] = (),
            rewordings: Sequence[ForgetRewordV1] = (), participants: Set[str] = frozenset(),
            agreed: Mapping[str, str] = MappingProxyType({}),
        ) -> int:
            ...

        def _restating(
            self, statements: Sequence[str], summaries: Sequence[_Candidate], sender: Send,
        ) -> tuple[set[str], int]:
            ...

        def _summaries(self, scope: ScopeV1) -> list[_Candidate]:
            ...

        def _overviews(self, scope: ScopeV1) -> list[_Candidate]:
            ...

        def _withdraw(self, scope: ScopeV1, memory_ids: Set[str]) -> int:
            ...

        def _mark(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1]) -> int:
            ...

        def _no_requests(self, scope: ScopeV1, rows: Iterable[_Candidate]) -> list[_Candidate]:
            ...

        def _candidates(self, scope: ScopeV1, hit_ids: Sequence[str], *, limit: bool = True,
                        ) -> tuple[list[_Candidate], int]:
            ...

        def _judge_binding(self) -> InferenceBindingV1:
            ...

        def _sender(self, effort: ReasoningEffort) -> Send:
            ...

        def _asked_records(self, scope: ScopeV1, whole: Set[str],
                           named: Set[str]) -> list[QuoteSpanV1]:
            ...

        @staticmethod
        def _asked_spellings(statement: str) -> set[str]:
            ...

        def _bound_mailbox(
            self, digests: Set[ContentBindingDigest], target: _Candidate,
        ) -> str | None:
            ...

        def _earlier(self, scope: ScopeV1, key: str | None = None, *,
                     asked: _Asked | None = None) -> ForgetStatementEarlierV1 | None:
            ...

        def _handled_key(self, scope: ScopeV1, session_id: str, statement: str) -> str:
            ...

        def _held_left(self, scope: ScopeV1, before: Mapping[str, MemorySnapshotV2],
                       after: Mapping[str, MemorySnapshotV2] | None = None) -> list[_Candidate]:
            ...

        def _held_offered(self, scope: ScopeV1, statements: Sequence[str], due: Set[str],
                          known: Collection[str]) -> list[_Candidate]:
            ...

        def _keep_plan(self, scope: ScopeV1, entry: ForgetKeptPlanV1) -> None:
            ...

        def _namesake_left(
            self, scope: ScopeV1, names: Set[tuple[str, str]], ties: Mapping[str, frozenset[str]],
        ) -> tuple[RemainRef, ...]:
            ...

        def _naming_source(self, scope: ScopeV1, rows: Iterable[_Candidate],
                           statements: Sequence[str]) -> list[QuoteSpanV1]:
            ...

        def _person(self, entity: str) -> bool:
            ...

        def _person_spans(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                          entities: Set[str]) -> list[QuoteSpanV1]:
            ...

        def _possible_people(
            self, scope: ScopeV1, bound: Set[str], targets: set[str], *, naming: bool,
        ) -> dict[str, str]:
            ...

        def _remember_kept(
            self, scope: ScopeV1, plan: ContentBindingDigest, expires_at: int, memories: Set[str],
            judged: Sequence[_Judged], *, listed: Set[str] = frozenset(),
            past: Set[str] = frozenset(), allowed: Set[str] = frozenset(), nickname: bool = False,
            residue: Set[str] = frozenset(), modifier: bool = False, name_or_all: bool = False,
            whole: bool = False,
            rewordings: Sequence[ForgetRewordPlanV1] = (),
            asked: Set[ContentBindingDigest] = frozenset(), name_asked: bool = False,
            named: Set[ContentBindingDigest] = frozenset(),
            told: Set[ContentBindingDigest] = frozenset(), read_seq: int | None = None,
            stones: Set[ContentBindingDigest] = frozenset(), bound_people: Set[str] = frozenset(),
            held_due: Set[str] = frozenset(),
            words: ForgetPlanWordsV1 | None = None, cut: bool = False,
            name_protection: ForgetNameProtectionV1 | None = None,
            unchecked_sentences: int = 0,
            part_marked: Set[str] = frozenset(), disclosed: Set[str] = frozenset(),
            standing: Set[str] = frozenset(),
            write: bool = True, parts: BoundWish | None = None, record: str | None = None,
        ) -> ForgetKeptPlanV1:
            ...

        def _requested_values(
            self, words: str | None, before: Callable[[], Sequence[_Candidate]],
        ) -> Requested | None:
            ...

        def _span_remains(
            self, scope: ScopeV1, asked: str | None, spans: Sequence[QuoteSpanV1],
            rows: Sequence[_Candidate],
        ) -> tuple[RemainRef, ...] | None:
            ...

        def _spelling_evidence(
            self, scope: ScopeV1, names: Set[str], corrections: Set[str], *,
            unmatched: bool = False,
        ) -> dict[str, list[str]]:
            ...

        def _told_rest(self, told: Sequence[ToldSentence],
                       gone: Set[str]) -> tuple[list[QuoteSpanV1], list[str]]:
            ...

        def _unheld(self, span: QuoteSpanV1, *, whole: bool = False) -> bool:
            ...

        def _unwithheld(self, spans: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
            ...

        def _with_records(
            self, scope: ScopeV1, statements: Sequence[str], rows: Sequence[_Candidate],
            resolved: frozenset[str],
        ) -> tuple[list[_Candidate], frozenset[str], frozenset[str]]:
            ...

        def _wording_namers(self, scope: ScopeV1, wordings: Sequence[ForgetRewordV1]) -> list[str]:
            ...

        def _written_match(self, entity: str) -> list[str]:
            ...

        def match_key(self, scope: ScopeV1, session: str, plan: str, memory: str,
                      ) -> ContentBindingDigest:
            ...

        def readable_spellings(
            self, scope: ScopeV1, statement: str, *, unmatched: bool = False,
        ) -> list[str]:
            ...
else:

    class StatementForgetBase:
        """What one part of `StatementForget` uses from another (type checking only)."""


def plain[T](value: T) -> T:
    """The value itself, for a condition inside one of the long methods.

    The strict type check follows every bare name in a condition along every path of its method,
    which took 18 minutes for one of them. It follows no call.
    """
    return value
