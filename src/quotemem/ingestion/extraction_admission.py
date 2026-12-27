"""Mechanical admission of one extract-v12 reply and its program-owned fields.

Admission is a pure function of the reply, the unit's frozen context and the
deployment profile, so replay recomputes it exactly. It applies mechanical
rules only, in this order: the whole output, the declarations, each fact
in reply order (its groups, statement, secret and sensitivity floor, user
attestation, anchors and fields), then in-reply duplicates and the 128-fact
cap. An admitted statement without Latin prose can get one English wording before storage.

A fault of one item costs that item: a group, an anchor or a field is dropped
or masked, and a fact whose own rule fails is refused with its outcome code
(``extraction_item_invalid``, ``secret_rejected``,
``unsupported_sensitive_inference`` or ``extraction_capacity_exceeded``) and
gets no candidate row. Only a whole-output fault fails the unit.

A fact that refers to the user, through the ``user`` anchor or through the
wording the template prescribes for the user (`USER_FORMS`) or a closed
translation of it (`TRANSLATED_USER_FORMS`), stands only when the unit renders
an authenticated-self source and, for that wording, the user is among the
anchors admission keeps; otherwise it is refused ``user_unattested``, so
a statement the extractor misattributed to the user is never stored, in English
or in another language.

Under the ``no-question-support-v1`` quote grounding rule (the ``agent`` Add mode,
``extraction_policy.QUOTE_GROUNDING``) only a user message that states something grounds a
factual statement about the user: admission drops a support group whose user quotes are
only questions (`only_questions`, ``quote_question``), so "Where do I live" never stands as
the support of "The user lives in Haidian, Beijing." even beside the assistant's echo, and
a group quoting no user message (``quote_unstated``), so the assistant's reply is never the
user's word. A group quoting a tool result or a document still grounds what it reports, and
a statement that the user asked something, or whose subject is the assistant ("The
assistant booked ..."), keeps its groups.

A declaration whose name no rendered source writes keeps its descriptor and
type without the name (``name_unlocated``): its facts stay admitted
about an unnamed new entity, and the unlocated text never becomes a name.

An admitted fact carries every field the program derives: validity
from its time expression and source time, or from the date its expression only points
back at (`_refer_back`), origin and trust tier from its cited
Evidence, and security and sensitivity. Its importance inputs come from
the owner's frozen policy when its ``ProposalV2`` is built (``core/proposal.py``).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Final, Literal, cast, get_args

from quotemem.agent.cut_values import clip
from quotemem.core import forget_parts
from quotemem.core.add_read_view import EvidenceRecord
from quotemem.core.back_reference import QuotedTime, referred_time, refers_back
from quotemem.core.descriptor_repair import (
    DETERMINED,
    descriptor_change,
    exact_name_spans,
    qualified_role,
)
from quotemem.core.ended_parts import EMAIL_VALUE
from quotemem.core.entities import (
    DESCRIPTIVE,
    FORMER,
    GIVEN_KINDS,
    NAME,
    USER,
    EntityChoiceV1,
    ExistingChoiceV1,
    LocalKeyRefV1,
    MemoryKind,
    NameKind,
    NewEntityChoiceV1,
    Origin,
    ParticipantChoiceV1,
    QuoteSpanV1,
    ReasonCode,
    SensitivityBasis,
    UnresolvedChoiceV1,
    UserChoiceV1,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_bounds import (
    OUTPUT_CANONICAL_CHARS,
    PROVIDER_PROPOSAL_CANONICAL_CHARS,
)
from quotemem.core.extraction_output import (
    NEW_ENTITY_HANDLES,
    PROPER,
    UNRESOLVED_HANDLES,
    ClauseGroupV1,
    ExtractOutputV12,
    FactTimeV12,
    FactV12,
    NamingV12,
    NewEntityV12,
    SupportGroupV12,
)
from quotemem.core.extraction_records import (
    AnchorNoteV1,
    AnchorRule,
    DeclarationNoteV1,
    DeclarationRule,
    ExtractionAdmissionV2,
    ExtractionRefused,
    FactNoteV1,
    FactRule,
    FieldName,
    FieldNoteV1,
    FieldRule,
    GroupNoteV1,
    GroupRule,
    MergeV1,
    ReadRequestSentenceV1,
    ReadRequestSourceV1,
)
from quotemem.core.extraction_template_agent import NOT_SUBJECT_TYPES, OWNED_ONLY_TYPES
from quotemem.core.extraction_template_v50 import WORKFLOW_EXTRACTION_TEMPLATE_V50
from quotemem.core.forget_left import (
    has_separate_clause,
    late_ask,
    told_after,
    user_verb,
    verb_stem,
)
from quotemem.core.forget_match import (
    asked_fact,
    asking_words,
    bearer_tie,
    clauses,
    command_body,
    denials,
    direct_user_tie,
    negated,
    opposite,
    other_script,
    quoted_naming_tie,
    subject_description,
    tied_name,
    ties,
)
from quotemem.core.forget_reword import (
    change_parts,
    code_ranges,
    contrast_tail,
    denied_list,
    joint_subject,
    new_numbered_assignment,
    replaced_values,
    retired_assignment,
    reworded_statement,
    without_denied,
)
from quotemem.core.forgotten_names import gives_name, kind_of, tie_of
from quotemem.core.identity import canonical_json
from quotemem.core.judge_structure import (
    content_words,
    ended_parts,
    is_person_noun,
    repeated_predicate,
    replaced_ranges,
)
from quotemem.core.name_check import (
    CONTEXT_AFTER,
    CONTEXT_BEFORE,
    MAX_CHECK_CHARS,
    MAX_CHECK_SENTENCES,
    MAX_CONTEXT_CHARS,
    MAX_UNIT_CHECKS,
    UNAVAILABLE,
    Answer,
    CheckItem,
    Current,
    NameCheckEntryV3,
    NameChecksV3,
    Verdict,
    binds,
    refuses,
    with_annotations,
)
from quotemem.core.name_forms import name_located, name_pattern
from quotemem.core.naming_syntax import NEUTRAL_KINDS
from quotemem.core.own_name import naming_statement, own_quote, own_statement
from quotemem.core.privacy import (
    HAN_USER,
    clause_pieces,
    clause_words,
    fact_terms,
    naming_value,
    shown_terms,
    without_user,
)
from quotemem.core.proposal import Concern
from quotemem.core.quote_location import locate_quote
from quotemem.core.recall_agent import (
    FACT_TERMS,
    HAN_STOP,
    change_cue,
    content_terms,
    name_units,
    request_sentences,
    sentences,
    states_fact,
)
from quotemem.core.recall_corpora import sparse_terms
from quotemem.core.run_inputs import MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL, InputMessageV1
from quotemem.core.semantic import (
    AnchorV1,
    NoTimeExpressionV1,
    SecurityLevel,
    SourceTimeExpressionV1,
    TimeExpressionV1,
    TimeGranularity,
    TrustTier,
)
from quotemem.core.sensitivity import SensitivityClass
from quotemem.core.sensitivity_rules import (
    PROTECTED_CLASSES,
    Profile,
    classify,
    security_level,
    stored_entity_type,
)
from quotemem.core.statement import (
    MAX_ANCHORS,
    MAX_CORRECTS_TEXT_CHARS,
    MAX_DESCRIPTOR_CHARS,
    MAX_ENTITY_TYPE_CHARS,
    MAX_GROUP_QUOTES,
    MAX_GROUP_SPANS,
    MAX_KEYWORD_CHARS,
    MAX_KEYWORDS,
    MAX_MEMORY_SPANS,
    MAX_MENTION_CHARS,
    MAX_NAMING,
    MAX_QUOTE_CHARS,
    MAX_REFERENT_CANDIDATES,
    MAX_REPLY_FACTS,
    MAX_REVISES,
    MAX_SENSITIVITY_FINDINGS,
    MAX_STATEMENT_CHARS,
    MAX_SUPPORT_GROUPS,
    MAX_TIME_TEXT_CHARS,
    MAX_UNIT_FACTS,
    canonical_statement,
    entity_handle_spans,
    is_name,
    keeps_signs,
    name_norm,
    own_token,
    statement_digest,
    token_contained,
    token_seq,
    token_spans,
)
from quotemem.core.written_names import (
    fold,
    latin_words,
    name_words,
    near_either,
    near_name,
    writes_near,
    written_name,
)
from quotemem.forget_kernel.views import hanfold_text
from quotemem.ingestion.agent_provenance import (
    about_agent,
    coding_host,
    requests_agent,
    session_host,
)
from quotemem.ingestion.alias_naming import has_qualification, normalize_alias_fact
from quotemem.ingestion.boundary import contains_recognized_credential
from quotemem.ingestion.catalog import CatalogEntry
from quotemem.ingestion.context import ExtractionContext, RenderedBinding
from quotemem.ingestion.first_person import first_person
from quotemem.ingestion.forget_requests import forget_requests, is_request, request_reach
from quotemem.ingestion.name_index import spelling_variant, stated_variant
from quotemem.ingestion.resend_lexicon import asserts_personal_fact
from quotemem.ingestion.sources import RenderedSource, speaker_label
from quotemem.ingestion.temporal import resolve_time
from quotemem.service.forget_hooks import SentenceParse
from quotemem.structure.read import mentions_of, resolve_hits, structure_of
from quotemem.structure.records import ADMITTED_BASIS, NAMED_BASIS, MemoryStructureV1

REFUSALS: Final[dict[FactRule, ReasonCode]] = {
    "no_valid_group": "extraction_item_invalid",
    "statement_invalid": "extraction_item_invalid",
    "kind_invalid": "extraction_item_invalid",
    "fact_bound": "extraction_item_invalid",
    "secret": "secret_rejected",
    "sensitive_inference": "unsupported_sensitive_inference",
    "user_unattested": "extraction_item_invalid",
    "fact_count_exceeded": "extraction_capacity_exceeded",
    "naming_spelling": "extraction_item_invalid",
}
"""The outcome code of each refused fact; a refused fact has no row."""

_PRESCRIBED_USER_FORM: Final = re.compile(r'the authenticated user is "([^"]+)"')
_IMPLIED_HEALTH: Final = re.compile(r'The user likely has ([^"()]+) \(implied by: "([^"]+)"\)\.?')
"""The supplement's implied health statement; its groups are the condition it names and the
quote it copies."""
_IMPLIED_CONDITION: Final = re.compile(
    r"(?<!\w)(?:"
    # what names a condition as such
    r"conditions?|disorders?|diseases?|syndromes?|illness(?:es)?|infections?|injur(?:y|ies)"
    r"|deficienc(?:y|ies)|deficient|intoleran(?:ce|t)|allerg(?:y|ies|ic)"
    r"|(?:low|high)\s+(?:vitamin\s+\w+|iron|ferritin|b12|potassium|magnesium|calcium"
    r"|blood\s+(?:pressure|sugar)|cholesterol)"
    # mental-health states
    r"|anxiety|anxious|panic|phobias?|depress(?:ion|ive)|burn-?out|chronic\s+stress|insomnia|ptsd"
    r"|ocd|adhd|autis(?:m|tic)|bipolar|eating\s+disorder|seasonal\s+affective"
    # common conditions and symptoms the floor's terms leave out
    r"|asthma|eczema|psoriasis|acne|rosacea|migraines?|headaches?|arthritis|tendinitis|sciatica"
    r"|scoliosis|diabet(?:es|ic)|hypertension|hypothyroidism|thyroid|anaemi(?:a|c)|anemi(?:a|c)"
    r"|coeliac|celiac|ibs|irritable\s+bowel|acid\s+reflux|reflux|gerd|heartburn|ulcers?"
    r"|myopia|(?:near|far|short|long)-?sighted(?:ness)?|astigmatism|glaucoma|cataracts?"
    r"|colou?r\s*blind(?:ness)?|hearing\s+loss|tinnitus|sleep\s+apnea|(?:back|joint|neck)\s+pain"
    r"|fatigue|dyslexi(?:a|c)|epilep(?:sy|tic)|seizures?|obesity|pcos|endometriosis"
    r"|pregnan(?:t|cy)|hay\s+fever|pollen|sinusitis|lactose|gluten"
    # named injuries
    r"|sprain(?:s|ed)?|fractur(?:e|es|ed)|torn\s+(?:ligament|acl|meniscus|tendon)s?"
    r"|broken\s+(?:bone|arm|leg|wrist|ankle|foot|hand|rib)s?"
    r")(?!\w)",
    re.IGNORECASE,
)
"""Words that name a health condition in an implied statement's ``<condition>``.

The floor's health terms (``core/sensitivity_rules``) name few conditions (diabetes,
asthma, depression), so without this lexicon a grounded implied statement (anxiety,
lactose intolerance, low vitamin D, burnout) would be refused. This lexicon is read
only for the implied form, only on its condition, and only lets a condition stand that
the copied quote implies; ``a liking for galleries`` still names none."""
_IMPLIED_MARK: Final = "(implied by:"
"""The words that mark a supplement statement as an implied inference."""
_IMPLIED_EXEMPT: Final = frozenset[SensitivityClass]({"health"})
"""The one protected class an implied statement may name without a quote stating it."""


def implied_health(statement: str, quoted: Iterable[str]) -> bool:
    """Whether a statement is the supplement's implied health form copying one of its quotes.

    Args:
        statement (str): The canonical statement.
        quoted (Iterable[str]): The located quotes of the fact's support groups.

    Returns:
        bool: True when the statement reads ``The user likely has <condition> (implied
        by: "<quote>").`` and ``<quote>`` lies within one located quote.
    """
    match = _IMPLIED_HEALTH.fullmatch(statement)
    return match is not None and any(match.group(2) in quote for quote in quoted)


def _implied_grounded(
    statement: str, stated: Set[SensitivityClass], quoted: Iterable[str],
) -> bool:
    """Whether an implied health statement may stand on its quotes.

    It must name a health class, by the floor's terms or by a condition word of its
    ``<condition>`` (`_IMPLIED_CONDITION`), or it implies nothing the floor would hold
    back and is no health condition; and no quote of it may ask to forget
    (``forget_requests``): the words "Please forget that I have mild lactose intolerance"
    withdraw the condition, they never imply it.
    """
    match = _IMPLIED_HEALTH.fullmatch(statement)
    named = "health" in stated or (
        match is not None and _IMPLIED_CONDITION.search(match.group(1)) is not None
    )
    return named and not any(
        forget_requests([InputMessageV1(role="user", content=quote)]) for quote in quoted
    )


def user_forms(template: str) -> tuple[str, ...]:
    """Return the wording an extraction template prescribes for the user in statements.

    Template v50 states its rule once, in its own words: the authenticated user
    is "the user". The forms are read from the frozen template text, so the
    ``user_unattested`` guard follows exactly the user wording the extractor is
    told to write; `TRANSLATED_USER_FORMS` adds the closed translations a statement
    the extractor writes in another language uses instead.

    Args:
        template (str): The frozen extraction template text.

    Returns:
        tuple[str, ...]: The prescribed forms in template order, without repeats.

    Raises:
        ValueError: If the template prescribes no form for the user.
    """
    forms = tuple(dict.fromkeys(_PRESCRIBED_USER_FORM.findall(template)))
    if not forms:
        raise ValueError("The extraction template prescribes no wording for the user")
    return forms


USER_FORMS: Final = user_forms(WORKFLOW_EXTRACTION_TEMPLATE_V50)
"""Template v50's wording for the user (``user_unattested``): ``("the user",)``."""

TRANSLATED_USER_FORMS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType({
    "es": ("usuario", "usuaria"),
    "pt": ("usuário", "usuária", "utilizador", "utilizadora"),
    "fr": ("utilisateur", "utilisatrice"),
    "it": ("utente",),
    "de": ("nutzer", "nutzers", "nutzerin", "benutzer", "benutzers", "benutzerin",
           "anwender", "anwenders", "anwenderin"),
    "el": ("χρήστης", "χρήστρια"),
    "ru": ("пользователь", "пользовательница"),
    "ar": ("المستخدم", "المستخدمة"),
    "hi": ("उपयोगकर्ता", "यूज़र", "यूजर"),
    "hinglish": ("upayogakarta", "upyogkarta"),
    "th": ("ผู้ใช้",),
    "ko": ("사용자",),
    "ja": ("ユーザー", "ユーザ", "利用者"),
    "zh": HAN_USER,
    "tr": ("kullanıcı", "kullanıcının", "kullanıcıya", "kullanıcıyı", "kullanıcıda",
           "kullanıcıdan", "kullanıcıyla"),
    "vi": ("người dùng",),
    "id": ("pengguna",),
    "bn": ("ব্যবহারকারী", "ব্যবহারকারীর", "ব্যবহারকারীকে"),
    "ta": ("பயனர்", "பயனரின்"),
    "lo": ("ຜູ້ໃຊ້", "ຜູ້ໃຊ້ງານ"),
    "km": ("អ្នកប្រើ", "អ្នកប្រើប្រាស់"),
    "my": ("အသုံးပြုသူ",),
})
"""The closed translations of the user wording, per language.

Statements are English, but admission keeps a statement written in another
language, so a statement that names the user only as, say, "el usuario" or "用户"
must face ``user_unattested`` as "the user" does. Each form is the word that
translates "user" in a statement of that language, written as the extractor writes
it there, and is matched as a token run, never as a prefix: German and Turkish
forms are listed whole, while a Russian or Arabic word is also matched in its closed
case endings and proclitics (``пользователя``, ``للمستخدم``), the forms under which name location
locates a name (`quotemem.core.name_forms`). The table covers the privacy rule's sixteen
languages or variants (``core.privacy_words``) and attested Bengali, Tamil, Lao, Khmer and Burmese
forms. Hinglish lists Romanized Hindi words; bare English "user" is not added, so
English wording keeps the template's "the user" rule. A word for "user" elsewhere
in a statement errs toward refusing, never toward storing. The table also adds German
Anwender singular forms and Greek χρήστης/χρήστρια with their closed singular
cases. Pronouns do not identify authenticated self and remain outside this table.
"""

_USER_PATTERNS: Final = tuple(
    pattern
    for form in (*USER_FORMS, *(form for forms in TRANSLATED_USER_FORMS.values()
                                for form in forms))
    if (pattern := name_pattern(form)) is not None
)


def uses_user_wording(statement: str) -> bool:
    """Tell whether a statement uses a wording for the user.

    A form of `USER_FORMS` or of `TRANSLATED_USER_FORMS` counts when it is
    token-contained in the statement, a Russian or Arabic token also in its
    closed inflected forms (`quotemem.core.name_forms`), so ``The user's dog`` uses ``the
    user`` while ``the users`` and ``the username`` do not, and ``Rowan es el marido
    del usuario`` uses ``usuario``.

    Args:
        statement (str): A statement.

    Returns:
        bool: True when some user form is token-contained in it.
    """
    joined = "\0" + "\0".join(token_seq(statement)) + "\0"
    return any(pattern.search(joined) is not None for pattern in _USER_PATTERNS)


def refers_to_user(fact: FactV12) -> bool:
    """Tell whether a fact refers to the user (``user_unattested``).

    It does when the ``user`` handle is among its anchors (the first 8 distinct
    handles, as the anchor rows keep them) or its statement uses a wording for
    the user, the template's or a closed translation of it (`uses_user_wording`).

    Args:
        fact (FactV12): A reply fact.

    Returns:
        bool: True when the fact refers to the user.
    """
    return _user_anchored(fact) or uses_user_wording(fact.statement)


def _user_anchored(fact: FactV12) -> bool:
    return USER in list(dict.fromkeys(fact.anchors))[:MAX_ANCHORS]


_KINDS: Final = frozenset(get_args(MemoryKind))
_NAME_KINDS: Final = frozenset(get_args(NameKind))
_TIME_KINDS: Final = frozenset({"none", "absolute", "relative"})
_AMBIGUOUS: Final = "ambiguous"
_REASONS: Final = frozenset({_AMBIGUOUS, "insufficient_context"})
_CATEGORIES: Final = frozenset(get_args(SensitivityClass))
_TRUST: Final[dict[TrustTier, int]] = {"untrusted": 0, "inferred": 1, "reported": 2, "verified": 3}


@dataclass(frozen=True, slots=True)
class AdmittedNaming:
    """A naming annotation that admission kept (``ProposalV2.naming``).

    Attributes:
        anchor_index (int): The named anchor's index in the fact's anchors.
        name (str): The name as written.
        name_kind (NameKind): ``name``, ``alias`` or ``former``.
        check (Verdict | None): The accepted verdict for this exact annotation.
        check_current (Current | None): The votes' agreed current name, or ``unsure``
            if they disagree.
    """

    anchor_index: int
    name: str
    name_kind: NameKind
    check: Verdict | None = None
    check_current: Current | None = None


@dataclass(frozen=True, slots=True)
class AdmittedTime:
    """A fact's time and the validity the program anchors it to.

    Attributes:
        expression (TimeExpressionV1): The source time expression, or ``none``.
        valid_from (int | None): Start of validity in epoch milliseconds.
        valid_to (int | None): End of validity; only events have one.
        granularity (TimeGranularity): The precision of the anchored window.
        anchored_from (AnchorV1): How the window was anchored.
    """

    expression: TimeExpressionV1
    valid_from: int | None
    valid_to: int | None
    granularity: TimeGranularity
    anchored_from: AnchorV1


NO_TIME: Final = AdmittedTime(
    NoTimeExpressionV1(kind="none"), None, None, "unanchored", AnchorV1(kind="not_applicable"),
)


@dataclass(frozen=True, slots=True)
class RevisedMemory:
    """A memory a fact's ``revises`` names, resolved from its handle.

    Attributes:
        memory_id (str): The memory.
        revision_id (str): The head shown, or the earlier version for an
            ``earlier`` handle (a correction of history).
        earlier (bool): The handle named an earlier version.
    """

    memory_id: str
    revision_id: str
    earlier: bool


@dataclass(frozen=True, slots=True)
class AdmittedFact:
    """One admitted position of a reply, with every program-owned field.

    Attributes:
        position (int): Its index in the reply's facts.
        clause_start: First sibling of an independently grounded split, if any.
        statement (str): The canonical statement.
        statement_digest (str): Its digest.
        kind (MemoryKind): ``state`` or ``event``.
        anchors (tuple[EntityChoiceV1, ...]): The primary anchor first; only the
            primary may be unresolved.
        naming (tuple[AdmittedNaming, ...]): Its kept naming annotations.
        groups (tuple[tuple[QuoteSpanV1, ...], ...]): Its admitted support
            groups in reply order, each its distinct located spans in quote
            order.
        time (AdmittedTime): Its time and validity.
        keywords (tuple[str, ...]): Its canonical keywords.
        revises (tuple[RevisedMemory, ...]): The memories it may revise.
        corrects_text (str | None): The repaired assertion no memory shows.
        security_level (SecurityLevel): Its security level.
        sensitivity_classes (tuple[SensitivityClass, ...]): Sorted classes.
        sensitivity_basis (tuple[SensitivityBasis, ...]): Non-empty exactly
            when classes are.
        origin (Origin): From its cited Evidence kinds.
        trust_tier (TrustTier): The lowest tier of its cited Evidence.
        concerns (frozenset[Concern]): Admission's concerns.
        duplicate_of (int | None): The earlier position an in-reply duplicate
            merges into (``duplicate_in_reply``).
        referents (tuple[str, ...]): What the secondary anchors admission left out
            declared, in anchor order: an unresolved referent's mention, or a masked new
            entity's name. "Anna" of "Anna called the user." anchored on the user and an
            unresolved "Anna". Settlement reads a forgotten name in them
            (``statement_settlement``). Never stored.
    """

    position: int
    statement: str
    statement_digest: str
    kind: MemoryKind
    anchors: tuple[EntityChoiceV1, ...]
    naming: tuple[AdmittedNaming, ...]
    groups: tuple[tuple[QuoteSpanV1, ...], ...]
    time: AdmittedTime
    keywords: tuple[str, ...]
    revises: tuple[RevisedMemory, ...]
    corrects_text: str | None
    security_level: SecurityLevel
    sensitivity_classes: tuple[SensitivityClass, ...]
    sensitivity_basis: tuple[SensitivityBasis, ...]
    origin: Origin
    trust_tier: TrustTier
    concerns: frozenset[Concern]
    duplicate_of: int | None
    referents: tuple[str, ...]
    clause_start: int | None = None

    def translation_names(self, context: ExtractionContext) -> tuple[str, ...] | None:
        """Names to preserve in an English wording, or None when English is possible.

        A name can use any script. The rest of even a short English sentence needs Latin
        letters. Script alone cannot distinguish English from other Latin prose.
        """
        if self.statement.isascii() or self.duplicate_of is not None:
            return None
        names = {row.name for row in self.naming}
        names.update(a.name for a in self.anchors if a.kind == "new" and a.name)
        existing = {a.entity_id for a in self.anchors if a.kind == "existing"}
        names.update(row.name for entry in context.catalog.entries if entry.entity_id in existing
                     for row in entry.names)
        written = tuple(sorted(name for name in names if exact_name_spans(name, self.statement)))
        rest = _prose(self.statement, written)
        if not rest or any(unicodedata.name(c, "").startswith("LATIN ") for c in rest):
            return None
        # An imported speaker can be known only by a display label. Protect it
        # in an already needed translation without declaring it a person's name.
        primary = self.anchors[0]
        if (primary.kind == "new" and primary.entity_type == "person" and not primary.name
                and primary.descriptor not in written and len(self.spans) == 1
                and exact_name_spans(primary.descriptor, self.statement)
                == ((0, len(primary.descriptor)),)):
            span, = self.spans
            for source in context.sources:
                who = source.attribution
                if (who.speaker and who.speaker == who.metadata_speaker and not who.speaker_conflict
                        and speaker_label(who.speaker) == primary.descriptor
                        and source.rendered_bytes(
                            span.evidence_id, span.byte_start, span.byte_end) is not None):
                    return tuple(sorted((*written, primary.descriptor)))
        return written

    def translated(self, text: str, names: Sequence[str]) -> AdmittedFact | None:
        """The same fact with Latin prose and its names and figures intact, pending admission."""
        try:
            text = canonical_statement(text)
        except ValueError:
            return None
        prose = _prose(text, names)
        if (not any(c.isascii() for c in prose) or _prose(self.statement, names) in prose
                or (uses_user_wording(text) and not uses_user_wording(self.statement)
                    and not any(a.kind == "user" for a in self.anchors))
                or any(len(exact_name_spans(name, text))
                       != len(exact_name_spans(name, self.statement)) for name in names)
                or Counter(re.findall(r"\d+", text)) != Counter(re.findall(r"\d+", self.statement))
                or not keeps_signs(self.statement, text)):
            return None
        return replace(self, statement=text, statement_digest=statement_digest(text))

    @property
    def spans(self) -> tuple[QuoteSpanV1, ...]:
        """Every distinct located span of its groups, in group order."""
        unique = {span_key(span): span for group in self.groups for span in group}
        return tuple(unique.values())

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        """The Evidence parts it cites, sorted."""
        return tuple(sorted({span.evidence_id for span in self.spans}))


def _prose(text: str, names: Sequence[str]) -> str:
    """Letters outside explicitly named spans."""
    named = {i for name in names for a, b in exact_name_spans(name, text) for i in range(a, b)}
    words = "".join(c for i, c in enumerate(text) if i not in named)
    return "".join(c for c in unicodedata.normalize("NFKC", words) if c.isalpha())


@dataclass(frozen=True, slots=True)
class RefusedFact:
    """A reply position admission refused: it gets no candidate row.

    Attributes:
        position (int): Its index in the reply's facts.
        rule (FactRule): The rule that refused it.
        code (ReasonCode): Its disposition.
    """

    position: int
    rule: FactRule
    code: ReasonCode


@dataclass(frozen=True, slots=True)
class Admission:
    """The result of admitting one reply.

    Attributes:
        facts (tuple[AdmittedFact, ...]): Admitted positions in reply order,
            in-reply duplicates included.
        refused (tuple[RefusedFact, ...]): Refused positions in reply order.
        record (ExtractionAdmissionV2 | None): The admission record; None when
            admission changed nothing.
    """

    facts: tuple[AdmittedFact, ...]
    refused: tuple[RefusedFact, ...]
    record: ExtractionAdmissionV2 | None
    check_items: tuple[CheckItem, ...] = ()
    """The name checks the reply's facts need, in item order (``core/name_check.py``): what
    ``ingestion/extract`` asks the model before the admission it stores."""
    check_mismatch: bool = False
    """Whether the reply's recorded name checks are not exactly the checks it needs (missing,
    from another prompt, or for other items): `replay_admission` then reads the reply as one
    stored before the names rules held."""


def _joined(tokens: Sequence[str]) -> str:
    # No token contains NUL, so a contiguous token match is a substring match.
    return "\0" + "\0".join(tokens) + "\0"


@dataclass(frozen=True, slots=True)
class _Texts:
    """Token forms of every readable stretch of the context's sources."""

    by_source: dict[str, tuple[str, ...]]
    raw_texts: tuple[str, ...]

    @staticmethod
    def of(sources: Sequence[RenderedSource]) -> _Texts:
        raw = {source.source_id: tuple(source.readable_texts()) for source in sources}
        return _Texts(
            {source_id: tuple(_joined(token_seq(text)) for text in texts)
             for source_id, texts in raw.items()},
            tuple(text for texts in raw.values() for text in texts),
        )

    def contains(self, needle: str, source_ids: Iterable[str] | None = None) -> bool:
        """Token containment of a needle in the readable text of some source."""
        tokens = token_seq(needle)
        if not tokens:
            return False
        joined = _joined(tokens)
        ids = self.by_source if source_ids is None else source_ids
        return any(joined in text for source_id in ids for text in self.by_source[source_id])

    def locates_name(self, name: str) -> bool:
        """Whether a name occurs in some readable text, each token whole or in one of its
        closed inflected forms (`quotemem.core.name_forms`)."""
        return name_located(name, self.raw_texts)


@dataclass(slots=True)
class _Notes:
    """The admission record's notes as admission finds them."""

    declarations: list[DeclarationNoteV1] = field(default_factory=list[DeclarationNoteV1])
    facts: list[FactNoteV1] = field(default_factory=list[FactNoteV1])
    groups: list[GroupNoteV1] = field(default_factory=list[GroupNoteV1])
    anchors: list[AnchorNoteV1] = field(default_factory=list[AnchorNoteV1])
    fields: list[FieldNoteV1] = field(default_factory=list[FieldNoteV1])
    merges: list[MergeV1] = field(default_factory=list[MergeV1])

    def note_anchor(self, position: int, anchor: int, rule: AnchorRule) -> None:
        self.anchors.append(AnchorNoteV1(position=position, anchor=anchor, rule=rule))

    def note_field(
        self, position: int, name: FieldName, index: int | None, rule: FieldRule,
    ) -> None:
        self.fields.append(FieldNoteV1(position=position, field=name, index=index, rule=rule))

    def record(
        self, reply_facts: int, request_readings: list[ReadRequestSourceV1],
    ) -> ExtractionAdmissionV2 | None:
        if not any((self.declarations, self.facts, self.groups, self.anchors, self.fields,
                    self.merges, request_readings)):
            return None
        return ExtractionAdmissionV2(
            reply_facts=reply_facts,
            declarations=sorted(self.declarations, key=lambda n: (n.list, n.index, n.rule)),
            facts=sorted(self.facts, key=lambda note: note.position),
            groups=sorted(self.groups, key=lambda note: (note.position, note.group)),
            anchors=sorted(self.anchors, key=lambda n: (n.position, n.anchor, n.rule)),
            fields=sorted(self.fields, key=lambda n: (
                n.position, n.field, -1 if n.index is None else n.index, n.rule,
            )),
            merges=sorted(self.merges, key=lambda note: note.position),
            request_readings=request_readings,
        )


def _mention(text: str | None) -> str | None:
    """Return a mention cut to its bound, or None when nothing is left."""
    if text is None:
        return None
    cut = clip(text.strip(), end=MAX_MENTION_CHARS).strip()
    return cut or None


LABEL_WORDS: Final = 12
LABEL_CHARS: Final = 96
"""The bounds of a nameless new entity's descriptor as a label (`unlabelled`)."""
_LABEL_BREAKS: Final = frozenset(".;:!?\n\r。；：！？")
def not_a_subject(entity_type: str) -> bool:
    """Whether a declared type is of a kind that is never a subject under the ``agent`` entity
    rule (``core/extraction_template_agent.NOT_SUBJECTS``, the one list of it): "黄山",
    "WeChat", "the C drive", "chat records" and "a meeting" stay words in the memory, which
    Search and a forget read as text. Any other type is a subject's (a blacklist). A type of
    several words is read by its last ("mobile app" is none, "service dog" is a subject)."""
    words = fold(entity_type).replace("-", " ").split()
    return bool(words) and words[-1] in NOT_SUBJECT_TYPES


def unowned(owner: str | None, entity_type: str) -> bool:
    """Whether a nameless declaration of a generic object type (``OWNED_ONLY_TYPES``) has no
    owner in the reply (``owner``: "the C drive", "the documents"): then it is a generic
    object, never a subject; "the user's red bike", whose owner is the user, is one."""
    words = fold(entity_type).replace("-", " ").split()
    return bool(words) and words[-1] in OWNED_ONLY_TYPES and owner is None


def unlabelled(descriptor: str) -> bool:
    """Whether a nameless new entity's descriptor is no label, under the ``agent`` template's
    entity rule (``core/extraction_template_agent``): a label is one phrase (no sentence or
    clause break) with a letter, at most `LABEL_WORDS` words and `LABEL_CHARS` characters,
    since it becomes the entity's descriptive name ("the user's neighbor")."""
    text = descriptor.strip()
    return (not text or len(text) > LABEL_CHARS or len(text.split()) > LABEL_WORDS
            or any(char in _LABEL_BREAKS for char in text)
            or not any(char.isalpha() for char in text))


@dataclass(frozen=True, slots=True)
class _Declarations:
    """The reply's declarations; ``unlabelled`` holds the handles masked
    ``descriptor_unusable`` or ``not_a_subject``, which `_anchors` never keeps as a primary
    anchor while the fact has another, and replaces by the user when the user told it."""

    new: dict[str, NewEntityChoiceV1]
    masked_new: dict[str, NewEntityV12]
    unresolved: dict[str, UnresolvedChoiceV1]
    masked_unresolved: dict[str, UnresolvedChoiceV1]
    raw_new: dict[str, NewEntityV12]
    unlabelled: frozenset[str] = frozenset()
    called: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    """Each kept new handle's names and ``called`` words, those of the declarations it joins
    (`_one_subject`) included, its own declared name first (`_naming`)."""


def _candidate(handle: str, context: ExtractionContext, new: dict[str, NewEntityChoiceV1]) -> (
    str | LocalKeyRefV1 | None
):
    if handle in new:
        return LocalKeyRefV1(local_key=new[handle].local_key)
    entry = context.catalog.entry(handle)
    return None if entry is None else entry.entity_id


def _declarations(
    reply: ExtractOutputV12, context: ExtractionContext, texts: _Texts, notes: _Notes, *,
    names_rules: bool = False,
) -> _Declarations:
    """Apply the declaration rules to the declarations.

    A valid declaration whose name no rendered source writes keeps its descriptor
    and type without the name (``name_unlocated``): the name may be a
    transliteration ("Maya" for 마야), a translation or an invention, so it never
    becomes the entity's name, while the facts that anchor the entity are kept.
    Two declarations with one ``name_norm`` stay masked (``name_shared``) even when
    the name is unlocated; under the names rules only when they also share type and
    descriptor.
    Under the ``agent`` rules (``names_rules``) a declaration of a type that is no subject's
    is masked ``not_a_subject`` (`not_a_subject`), and one left without a name whose
    descriptor is no label (`unlabelled`) ``descriptor_unusable``. Two that write one person
    two ways are one subject (`_one_subject`, ``declaration_joined``), labelled by its
    ``called`` words when its statements do not write its descriptor; one whose statements
    write none of its names, ``called`` words, descriptor or name words is masked
    ``name_unheld``: no
    subject is minted without a name or label, and its facts stay, anchored to the others.
    """
    rules: dict[int, DeclarationRule] = {}
    unlocated: set[int] = set()
    counts = Counter(declaration.handle for declaration in reply.new_entities)
    for index, declaration in enumerate(reply.new_entities):
        descriptor = declaration.descriptor.strip()
        type_text = unicodedata.normalize("NFC", declaration.type).strip()
        if declaration.handle not in NEW_ENTITY_HANDLES:
            rules[index] = "declaration_invalid"
        elif counts[declaration.handle] > 1:
            rules[index] = "declaration_repeated"
        elif (
            declaration.name is not None and not is_name(declaration.name)
            or not 1 <= len(descriptor) <= MAX_DESCRIPTOR_CHARS
            or not 1 <= len(type_text) <= MAX_ENTITY_TYPE_CHARS
        ):
            rules[index] = "declaration_invalid"
        elif declaration.name is not None and not texts.locates_name(declaration.name):
            unlocated.add(index)
    if names_rules:
        for index, declaration in enumerate(reply.new_entities):
            if index in rules:
                continue
            if not_a_subject(declaration.type) or (
                    declaration.name is None and unowned(declaration.owner, declaration.type)):
                rules[index] = "not_a_subject"
            elif (declaration.name is None or index in unlocated) and unlabelled(
                    declaration.descriptor):
                rules[index] = "descriptor_unusable"
    # Under the names rules two declarations sharing a name are one referent declared twice only
    # when they also share their type and descriptor; a cat and a colleague both named Tom
    # (mx-007) are two referents, minted apart, never masked into an unresolved Add.
    norms = [
        (index, norm if not names_rules else (norm, fold(declaration.type),
                                              fold(declaration.descriptor)))
        for index, declaration in enumerate(reply.new_entities)
        if declaration.name is not None and (norm := name_norm(declaration.name))
    ]
    shared = {norm for norm, count in Counter(norm for _, norm in norms).items() if count > 1}
    for index, norm in norms:
        if norm in shared:
            rules.setdefault(index, "name_shared")
    new: dict[str, NewEntityChoiceV1] = {}
    masked_new: dict[str, NewEntityV12] = {}
    raw_new: dict[str, NewEntityV12] = {}
    for index, declaration in enumerate(reply.new_entities):
        raw_new.setdefault(declaration.handle, declaration)
        if index in rules:
            notes.declarations.append(DeclarationNoteV1(list="new", index=index, rule=rules[index]))
            masked_new.setdefault(declaration.handle, declaration)
            continue
        if index in unlocated:
            notes.declarations.append(DeclarationNoteV1(list="new", index=index,
                                                        rule="name_unlocated"))
        new[declaration.handle] = NewEntityChoiceV1(
            kind="new", local_key=declaration.handle,
            name=None if index in unlocated else declaration.name,
            descriptor=declaration.descriptor.strip(),
            entity_type=stored_entity_type(declaration.type),
            distinct_from=_distinct(declaration, context, counts, reply.facts),
        )
    called: dict[str, tuple[str, ...]] = {}
    unheld: set[str] = set()
    if names_rules:
        index_of = {declaration.handle: index
                    for index, declaration in enumerate(reply.new_entities)}
        groups = _one_subject(reply, new)
        for handle, group in groups.items():
            raw = [reply.new_entities[index_of[member]] for member in group]
            words = tuple(dict.fromkeys(word for item in raw for word in (
                *((new[item.handle].name,) if new[item.handle].name else ()),
                *((item.called.strip(),) if item.called and is_name(item.called.strip())
                  else ())) if word))
            said = [fact for fact in reply.facts if set(fact.anchors) & set(group)]
            choice = new[handle]
            holds = [fact.statement for fact in said]
            if not any(token_contained(choice.descriptor, text) for text in holds):
                # The words the statements use label it when its descriptor is not written there.
                label = next((word for word in words if word != choice.name
                              and not unlabelled(word)
                              and any(token_contained(word, text) for text in holds)), None)
                if label is not None:
                    choice = choice.model_copy(update={"descriptor": label})
            own = {naming.name for fact in said for naming in fact.naming
                   if naming.entity in group}
            if not any(token_contained(word, text) for text in holds for word in (
                    *words, *own, choice.descriptor, *(choice.name or "").split())
                       if len(word) > 1):
                unheld.update(group)
                for member in group:
                    notes.declarations.append(DeclarationNoteV1(
                        list="new", index=index_of[member], rule="name_unheld"))
                    masked_new.setdefault(member, reply.new_entities[index_of[member]])
                continue
            for member in group:
                new[member] = choice
                called[member] = words
                if member != handle:
                    notes.declarations.append(DeclarationNoteV1(
                        list="new", index=index_of[member], rule="declaration_joined"))
        for handle in unheld:
            new.pop(handle, None)
    unresolved: dict[str, UnresolvedChoiceV1] = {}
    masked_unresolved: dict[str, UnresolvedChoiceV1] = {}
    counts = Counter(referent.handle for referent in reply.unresolved_referents)
    for index, referent in enumerate(reply.unresolved_referents):
        rule: DeclarationRule | None = None
        if referent.handle not in UNRESOLVED_HANDLES:
            rule = "declaration_invalid"
        elif counts[referent.handle] > 1:
            rule = "declaration_repeated"
        elif not 1 <= len(referent.mention.strip()) <= MAX_MENTION_CHARS:
            rule = "declaration_invalid"
        resolved = [_candidate(handle, context, new) for handle in referent.candidates]
        kept = list(dict.fromkeys(
            candidate for candidate in resolved if candidate is not None
        ))
        choice = UnresolvedChoiceV1(
            kind="unresolved", mention=_mention(referent.mention),
            reason=cast(Literal["ambiguous", "insufficient_context"], referent.reason)
            if referent.reason in _REASONS else "insufficient_context",
            candidates=kept[:MAX_REFERENT_CANDIDATES],
        )
        changed: list[DeclarationRule] = [] if rule is None else [rule]
        if rule is None and referent.reason not in _REASONS:
            changed.append("reason_unknown")
        if None in resolved or len(kept) > MAX_REFERENT_CANDIDATES:
            changed.append("candidates_dropped")
        notes.declarations.extend(
            DeclarationNoteV1(list="unresolved", index=index, rule=item) for item in changed
        )
        if rule is None:
            unresolved[referent.handle] = choice
        else:
            masked_unresolved.setdefault(referent.handle, choice.model_copy(update={
                "reason": "insufficient_context",
            }))
    return _Declarations(new, masked_new, unresolved, masked_unresolved, raw_new, frozenset({
        *(reply.new_entities[index].handle for index, rule in rules.items()
          if rule in ("descriptor_unusable", "not_a_subject")), *unheld}), called)


def _distinct(declaration: NewEntityV12, context: ExtractionContext, declared: Counter[str],
              facts: Sequence[FactV12]) -> list[str]:
    """What a declaration's ``distinct_from`` names (`NewEntityChoiceV1`): another declaration
    of the reply by its handle (the message writes both bearers), or a listed entity by its id
    when a fact anchors both, a fresh user quote gives a different spelling, or
    the same spelling has two independently stated relationships to the user.
    A longer description alone is insufficient (run6's "my mentor Sophia Taylor" beside
    Sophia). Never return the declaration itself or the user."""
    other = declaration.distinct_from
    if other is None or other == declaration.handle:
        return []
    if declared[other]:
        return [other]
    entry = context.catalog.entry(other)
    if entry is None or entry.entity_id in (None, USER):
        return []
    handle, name = declaration.handle, declaration.name
    if any({handle, other} <= set(fact.anchors) for fact in facts):
        return [entry.entity_id]
    if not name:
        return []
    introductions = [
        (fact, q.quote) for fact in facts if handle in fact.anchors
        and any(n.entity == handle and n.name == name for n in fact.naming)
        for group in fact.support_groups for q in group.quotes
        if (source := context.source(q.source_id)) is not None
        and source.fresh and source.attribution.authenticated_self
        and name in q.quote and token_contained(name, q.quote)
        and any(q.quote in text for text in source.readable_texts())]
    if not introductions:
        return []
    names = [row.name for row in entry.names]
    if all(fold(name) != fold(old) for old in names) and spelling_variant(name, names):
        return [entry.entity_id]
    # A later Add can introduce a namesake without mentioning the first
    # bearer again. Require both the explicit distinction and a direct tie
    # in the user's own words. A correction can change an existing tie.
    own = ties(declaration.descriptor)
    if name in names and len(own) == 1 and any(
            set(fact.anchors) - {USER} == {handle} and not fact.revises and not fact.corrects_text
            and quote.count(name) == 1
            and own in (direct_user_tie(quote.partition(name)[0]),
                        quoted_naming_tie(quote.partition(name)[0]))
            for fact, quote in introductions) and separate_tie(context, entry.entity_id, name, own):
        return [entry.entity_id]
    return []


def separate_tie(context: ExtractionContext, entity: str, name: str, own: frozenset[str]) -> bool:
    """Whether current memories of this bearer state only different relationships."""
    prior = {tie for memory in context.memories if memory.of_handle is None
             and set(memory.version.snapshot.anchors) - {USER} == {entity}
             and token_contained(name, memory.version.snapshot.statement)
             for tie in bearer_tie(memory.version.snapshot.statement, name)}
    return bool(prior) and own.isdisjoint(prior)


def _relation(descriptor: str, words: Iterable[str]) -> str:
    """A descriptor without the names and ``called`` words of a pair (`_one_subject`), as
    folded text: "the user's colleague" of "the user's colleague BrownKaren" and of "the user's
    colleague Karen", "用户的同事" of "用户的同事王小明"; empty when it only names."""
    text = fold(descriptor)
    for word in sorted({fold(word) for word in words if word}, key=len, reverse=True):
        text = text.replace(word, " ")
    return " ".join(text.split()).strip(" ,.;:'\"")


def _describes(one: NewEntityChoiceV1, other: NewEntityChoiceV1) -> bool:
    """Whether a declaration's descriptor or name writes another's different name: "the
    user's neighbor Joseph" of MartinezJoseph writes Joseph's, and so does the name "Karen
    Brown" Karen's, so the reply describes one person by both (run5: the model gave each its
    own name as ``called``)."""
    return (other.name is not None and one.name is not None
            and name_norm(one.name) != name_norm(other.name)
            and (token_contained(other.name, one.descriptor)
                 or token_contained(other.name, one.name)))


def _one_subject(reply: ExtractOutputV12, new: Mapping[str, NewEntityChoiceV1],
                 ) -> dict[str, tuple[str, ...]]:
    """The kept new declarations as one subject each, by its first handle (the fullest name
    first): two of one folded type are one person written two ways ("BrownKaren" called
    "Karen", and "Karen") when one's ``called`` is the other's name or ``called``, or one's
    descriptor writes the other's name (`_describes`), and their descriptors, without those
    words, say one relation or one says none (`_relation`). Two the reply says are different ones
    (``distinct_from``) never join.
    "My colleague Karen" and "my sister Karen" conflict, so they stay apart as two subjects,
    as two declarations sharing a name do (mx-007)."""
    raw = {item.handle: item for item in reply.new_entities if item.handle in new}
    handles = [handle for handle in raw if new[handle].local_key == handle]
    root = {handle: handle for handle in handles}

    def find(handle: str) -> str:
        while root[handle] != handle:
            handle = root[handle]
        return handle

    def said(handle: str) -> set[str]:
        item = raw[handle]
        return {name_norm(word) for word in (new[handle].name, item.called) if word}

    for left_at, left in enumerate(handles):
        for right in handles[left_at + 1:]:
            one, two = raw[left], raw[right]
            if right in new[left].distinct_from or left in new[right].distinct_from:
                continue
            words = {word for word in (one.name, one.called, two.name, two.called) if word}
            if fold(new[left].entity_type) != fold(new[right].entity_type) or not (
                    (one.called and name_norm(one.called) in said(right))
                    or (two.called and name_norm(two.called) in said(left))
                    or _describes(new[left], new[right]) or _describes(new[right], new[left])):
                continue
            relations = {_relation(new[handle].descriptor, words) for handle in (left, right)}
            if len(relations - {""}) <= 1:
                root[find(right)] = find(left)
    groups: dict[str, list[str]] = {}
    for handle in handles:
        groups.setdefault(find(handle), []).append(handle)
    return {members[0]: tuple(members) for members in (
        sorted(group, key=lambda handle: (-len(new[handle].name or ""), handles.index(handle)))
        for group in groups.values())}


SpanKey = tuple[str, int, int]
"""A located span as a hashable key: ``(evidence_id, byte_start, byte_end)``."""


def span_key(span: QuoteSpanV1) -> SpanKey:
    """Return the hashable key of a located span."""
    return (span.evidence_id, span.byte_start, span.byte_end)


@dataclass(frozen=True, slots=True)
class _Quote:
    source: RenderedSource
    text: str
    spans: tuple[QuoteSpanV1, ...]
    char_start: int
    char_end: int


@dataclass(frozen=True, slots=True)
class _Group:
    index: int
    quotes: tuple[_Quote, ...]
    with_request: bool = False
    cut: bool = False
    """The clauses of a quote that ask to forget were taken out of it (`_beside`)."""

    @property
    def spans(self) -> tuple[QuoteSpanV1, ...]:
        unique = {span_key(span): span for quote in self.quotes for span in quote.spans}
        return tuple(unique.values())


def _group(
    group: SupportGroupV12, context: ExtractionContext, seen: set[tuple[SpanKey, ...]],
) -> GroupRule | tuple[_Quote, ...]:
    """Locate one support group's quotes, or return the rule that drops it."""
    if len(group.quotes) > MAX_GROUP_QUOTES:
        return "span_bound"
    quotes: list[_Quote] = []
    located_here: set[tuple[SpanKey, ...]] = set()
    for quote in group.quotes:
        source = context.source(quote.source_id)
        if source is None:
            return "source_unknown"
        if not quote.quote.strip():
            return "quote_blank"
        if len(quote.quote) > MAX_QUOTE_CHARS:
            return "quote_bound"
        located = locate_quote(quote.quote, source.masked)
        if isinstance(located, str):
            return located
        keys = tuple(span_key(span) for span in located.spans)
        if keys in seen or keys in located_here:
            return "duplicate_span"
        located_here.add(keys)
        quotes.append(_Quote(source, source.text[located.char_start:located.char_end],
                             located.spans, located.char_start, located.char_end))
    if not any(quote.source.fresh for quote in quotes):
        return "no_fresh_quote"
    if len({span_key(span) for quote in quotes for span in quote.spans}) > MAX_GROUP_SPANS:
        return "span_bound"
    return tuple(quotes)


def _separate_introduction(
    fact: FactV12, quote: _Quote, first: _Quote, person: NewEntityV12,
    pet: NewEntityV12, context: ExtractionContext,
) -> tuple[FactV12, _Quote, NewEntityV12] | None:
    """A naming quote can include the entire preceding introduction.

    Keep only the independently named subject when the reply has
    inserted the other bearer as its owner. Require a unique suffix
    that starts with the animal's own role, without a possessive.
    """
    name = person.name
    if (not name or not kind_of("", person.type).person or not kind_of("", pet.type).animal
            or pet.owner != person.handle or len(fact.naming) != 1
            or fact.naming[0].entity != pet.handle or fact.naming[0].name != name
            or set(fact.anchors) != {person.handle, pet.handle}
            or quote.source != first.source or quote.char_start != first.char_start
            or not first.text.endswith(name) or quote.text.count(name) != 2):
        return None
    rest = quote.text[len(first.text):].lstrip(" ,，.。;；")
    role = pet.descriptor.removeprefix(person.descriptor + "'s ")
    prefix = person.descriptor + " " + name + "'s " + role
    if (not rest.endswith(name) or not role or role == pet.descriptor
            or not ties(role) or ties(role) != ties(rest[:-len(name)])
            or ties(rest[:1]) != ties(role) and fold(rest.split()[0]) != fold(role)
            or fold(fact.statement[:len(prefix)]) != fold(prefix)
            or fact.statement.count(name) != 2):
        return None
    group, = fact.support_groups
    part, = group.quotes
    kept = group.model_copy(update={"quotes": [part.model_copy(update={"quote": rest})]})
    located = _group(kept, context, set())
    if isinstance(located, str) or located[0].char_end != quote.char_end:
        return None
    return (fact.model_copy(update={
        "anchors": [pet.handle], "support_groups": [kept],
        "statement": "The " + role + fact.statement[len(prefix):]}), located[0],
        pet.model_copy(update={"owner": None, "descriptor": "the " + role}))


def introduced_tie(text: str, name: str, description: str) -> frozenset[str] | None:
    """One directly stated relationship in a single, unqualified naming."""
    prefix, found, rest = text.partition(name)
    own = quoted_naming_tie(prefix)
    if (not found or name in rest or not own or len(own) != 1 or own != ties(description)
            or ties(rest) or rest and not re.match(r"[,，]|[.!。！]$", rest)
            or is_question(text) or negated(text) or has_qualification(text)
            or len(request_sentences(text)) != 1):
        return None
    return own


def _introduced_as(text: str, name: str, description: str) -> bool:
    """A direct introduction in the user's own words, independent of a role vocabulary.

    The subject must introduce this name once. A predicate giving an
    already named person another role is not an introduction. Keep the
    source description when an English statement translates a Han phrase.
    """
    prefix, found, rest = text.strip().partition(name)
    if not found or name in rest:
        return False
    owner = _speaker_prefix(prefix)
    role = prefix[len(owner):].strip()
    if not owner or not role or token_contained(owner, rest):
        return False
    return (token_seq(role) == token_seq(description)
            or other_script(role, description) and "".join(token_seq(role)) == role
            or introduced_tie(text, name, description) is not None)


def _named_relationship(statement: str, names: Iterable[str]) -> tuple[str, str] | None:
    """Read the same relationship whether stated alone or in an activity's subject."""
    pair = tied_name(statement)
    if pair:
        return pair
    matches = {(role, name) for name in names
               if (role := subject_description(statement, name))
               and len(exact_name_spans(name, statement)) == 1}
    return next(iter(matches)) if len(matches) == 1 else None


def _introduced_subject(
    item: AdmittedFact, name: str, prior: set[str], role: str,
) -> AdmittedFact:
    """Replace a borrowed subject role while keeping the name and predicate intact."""
    old = subject_description(item.statement, name)
    if (not old or old not in prior or len(exact_name_spans(name, item.statement)) != 1
            or len([a for a in item.anchors if a.kind != USER]) != 1):
        return item
    prefix, _, predicate = item.statement.partition(f" {name} ")
    if not prefix.endswith(old) or ties(predicate):
        return item
    statement = prefix[:-len(old)] + role + f" {name} " + predicate
    if len(statement) > MAX_STATEMENT_CHARS:
        return item
    return replace(item, statement=statement, statement_digest=statement_digest(statement),
                   keywords=tuple(k for k in item.keywords if not token_contained(old, k)))


def _separate_stored_bearers(
    facts: list[AdmittedFact], context: ExtractionContext, reply: ExtractOutputV12,
    supports: Mapping[int, Sequence[_Group]],
) -> None:
    """Keep a new introduction apart from previously introduced namesakes.

    A catalog handle is an extraction suggestion. A different direct
    relationship needs a named subject and an authenticated introduction.
    Only facts quoting that very mention share the new local identity.
    SDK bindings and participants never borrow identity this way.
    """
    if not context.memories or context.bindings:
        return
    used = {item.handle for item in reply.new_entities}
    free = iter(key for key in NEW_ENTITY_HANDLES if key not in used)
    by_name: dict[str, set[str]] = {}
    for entry in context.catalog.entries:
        if (entry.entity_id and entry.entity_id != USER and entry.participant_key is None
                and kind_of("", entry.entity_type).person):
            for row in entry.names:
                if row.name_kind == NAME:
                    by_name.setdefault(row.name, set()).add(entry.entity_id)
    if not by_name:
        return
    for fact in tuple(facts):
        pair = _named_relationship(fact.statement, by_name)
        if not pair or fact.revises or fact.corrects_text:
            continue
        description, name = pair
        if not is_name(name) or len(description) > MAX_DESCRIPTOR_CHARS:
            continue
        raw = reply.facts[fact.position]
        if raw.revises or raw.corrects_text:
            continue
        entries = by_name.get(name)
        if not entries:
            continue
        subjects = [anchor for anchor in fact.anchors if anchor.kind != USER]
        if len(subjects) != 1:
            continue
        anchor = subjects[0]
        if isinstance(anchor, ExistingChoiceV1):
            if anchor.entity_id not in entries:
                continue
        elif isinstance(anchor, UnresolvedChoiceV1):
            # An ambiguous reference to the sole namesake can also introduce
            # someone else. Require the same independent proof below. Never
            # resolve the reference to its candidate on the strength of a name.
            if (anchor.reason != _AMBIGUOUS or anchor.mention != name
                    or len(entries) != 1 or anchor.candidates != sorted(entries)):
                continue
        elif not (isinstance(anchor, NewEntityChoiceV1) and anchor.name == name
                  and kind_of("", anchor.entity_type).person):
            continue
        prior = {tie[0] for memory in context.memories if memory.of_handle is None
                 and memory.version.snapshot.kind == fact.kind
                 and (ids := set(memory.version.anchors) - {USER})
                 and len(ids) == 1 and ids <= entries
                 and (tie := _named_relationship(memory.version.snapshot.statement, (name,)))
                 and tie[1] == name}
        if not prior or any(token_contained(old, description) or token_contained(description, old)
                            for old in prior):
            continue
        quotes = [q for group in supports[fact.position] for q in group.quotes
                  if q.source.fresh and q.source.attribution.authenticated_self
                  and token_contained(name, q.text)
                  and _introduced_as(q.text, name, description)
                  and _introduced_as(q.source.text, name, description)]
        if len(quotes) != 1:
            continue
        source = quotes[0].source
        if any(token_contained(old, source.text) or token_contained(old, fact.statement)
               for old in prior):
            continue
        own = introduced_tie(source.text, name, description)
        role = description.partition(" ")[0]
        if own and (own != ties(role) or context.catalog.truncated or len(entries) != 1
                    or not separate_tie(context, next(iter(entries)), name, own)):
            continue
        if isinstance(anchor, NewEntityChoiceV1):
            # One declaration has one set of exclusions, including on a
            # later reference that does not itself repeat the name.
            fresh = anchor.model_copy(update={
                "distinct_from": sorted(entries.union(anchor.distinct_from))})
            for i, item in enumerate(facts):
                if anchor in item.anchors:
                    facts[i] = replace(item, anchors=tuple(
                        fresh if choice == anchor else choice for choice in item.anchors))
            continue

        def cites_mention(item: AdmittedFact, source: RenderedSource = source,
                          name: str = name) -> bool:
            return all(any(q.source.source_id == source.source_id and name in q.text
                           and token_contained(name, q.text) for q in group.quotes)
                       for group in supports[item.position])

        if not cites_mention(fact):
            continue
        key = next(free, None)
        if key is None:
            return
        fresh = NewEntityChoiceV1(
            kind="new", local_key=key, name=name, entity_type="person",
            descriptor=role if own else description, distinct_from=sorted(entries))
        for i, item in enumerate(facts):
            if (anchor not in item.anchors or item.revises or item.corrects_text
                    or reply.facts[item.position].revises
                    or reply.facts[item.position].corrects_text
                    or not cites_mention(item)):
                continue
            slot = item.anchors.index(anchor)
            naming = item.naming
            if not any(row.anchor_index == slot for row in naming) and token_contained(
                    name, item.statement) and len(naming) < MAX_NAMING:
                naming = (*naming, AdmittedNaming(slot, name, NAME))
            if own:
                item = _introduced_subject(item, name, prior, role)
            facts[i] = replace(item, anchors=tuple(
                fresh if choice == anchor else choice for choice in item.anchors), naming=naming)


def _separate_bearers(reply: ExtractOutputV12, context: ExtractionContext) -> ExtractOutputV12:
    """Use the reply's independent naming quotes before admitting shared names.

    A single occurrence already assigned to one subject cannot name another
    just because the spelling occurs somewhere in the message. Conversely, a
    predicate supported by the other bearer's introduction and a repeated
    name belongs with that introduction. Never choose by proximity alone.
    """
    declared = {item.handle: item for item in reply.new_entities}
    if len(declared) != len(reply.new_entities):
        return reply
    named: dict[str, list[NewEntityV12]] = {}
    for item in declared.values():
        if item.name:
            named.setdefault(name_norm(item.name), []).append(item)
    # Unlike two people, a person and an animal already have
    # distinct types. The extraction need not link both directions.
    pairs = [(one, two) for group in named.values() if len(group) == 2
             for one, two in (group, group[::-1])
             if one.name == two.name and one.name_type == two.name_type == PROPER
             and (one.distinct_from == two.handle or
                  kind_of("", one.type).animal and kind_of("", two.type).person or
                  kind_of("", one.type).person and kind_of("", two.type).animal)]
    if not pairs:
        return reply
    facts = list(reply.facts)
    quotes: dict[int, tuple[_Quote, ...]] = {}
    for pos, fact in enumerate(facts):
        if len(fact.support_groups) != 1 or fact.revises or fact.corrects_text or fact.sensitivity:
            continue
        located = _group(fact.support_groups[0], context, set())
        if not isinstance(located, str) and all(
                q.source.fresh and q.source.attribution.authenticated_self for q in located):
            quotes[pos] = located
    for one, two in pairs:
        name = one.name
        if not name:
            continue
        introductions = {
            entry.entity: group[0] for pos, group in quotes.items() if len(group) == 1
            and group[0].text.count(name) == 1 and token_contained(name, group[0].text)
            for entry in facts[pos].naming if entry.name == name and entry.name_kind == NAME
            and set(facts[pos].anchors) - {USER} == {entry.entity}}
        if one.handle in introductions and two.handle not in introductions:
            for pos, group in quotes.items():
                if len(group) != 1:
                    continue
                separated = _separate_introduction(
                    facts[pos], group[0], introductions[one.handle], one, two, context)
                if separated:
                    facts[pos], own_quote, declared[two.handle] = separated
                    quotes[pos] = (own_quote,)
                    introductions[two.handle] = own_quote
                    break
        if (one.distinct_from == two.handle and one.type != two.type
                and two.handle in introductions
                and one.handle not in introductions and one.called
                and name not in one.called and name not in one.descriptor
                and sum(text.count(name) for source in context.sources
                        for text in source.readable_texts()) == 1):
            for pos, group in quotes.items():
                fact = facts[pos]
                if (set(fact.anchors) - {USER} != {one.handle} or len(fact.naming) != 1
                        or fact.naming[0].entity != one.handle or fact.naming[0].name != name
                        or not any(token_contained(one.called, q.text) for q in group)
                        or any(token_contained(name, q.text) for q in group)):
                    continue
                clean = reworded_statement(fact.statement, names={name: one.called}, values=[])
                if clean and token_contained(one.called, clean[0]) and name not in clean[0]:
                    declared[one.handle] = one.model_copy(update={"name": None, "name_type": None})
                    facts[pos] = fact.model_copy(update={
                        "statement": clean[0], "naming": [],
                        "keywords": [k for k in fact.keywords if not token_contained(name, k)]})
        if not {one.handle, two.handle} <= introductions.keys():
            continue
        left, right = introductions[one.handle], introductions[two.handle]
        if (left.source == right.source and left.char_end > right.char_start
                and right.char_end > left.char_start):
            continue
        roles = ties(left.text), ties(right.text)
        independent = (roles[0] and roles[1] and roles[0].isdisjoint(roles[1])
                       and roles == (ties(one.descriptor), ties(two.descriptor)))
        if one.distinct_from != two.handle and not independent:
            continue
        # For two people, the introductions themselves must distinguish
        # the relationships. A different descriptor in the reply is not enough.
        if one.type == two.type:
            direct = [direct_user_tie(q.text.partition(name)[0]) for q in (left, right)]
            if (not direct[0] or not direct[1] or not direct[0].isdisjoint(direct[1])
                    or direct != [ties(one.descriptor), ties(two.descriptor)]):
                continue
        for pos, group in quotes.items():
            fact = facts[pos]
            if fact.naming or len(group) not in (1, 2) or not group[-1].text.startswith(name):
                continue
            action = group[-1]
            if len(group) == 1:
                # A second introduction may explicitly contrast the two
                # bearers. Restore that context to a repeated subject so
                # the judge sees the complete support for the attribution.
                if (not kind_of("", one.type).animal or not kind_of("", two.type).person
                        or USER not in fact.anchors or not _states_about_speaker(action.text)
                        or not left.char_end <= right.char_start < action.char_start
                        or left.source != right.source
                        or left.source.text[left.char_end:right.char_start].strip(" ,，.。;；")
                        or not independent
                        or not any(q == (right,) and facts[i].naming
                                   and roles[0] | roles[1] <= ties(
                                       facts[i].statement) for i, q in quotes.items())):
                    continue
                first = right
            else:
                first = group[0]
            if (first.source != action.source or first.char_end > action.char_start
                    or first.source.text[first.char_end:action.char_start].strip(" ,，.。;；")
                    or action.text.count(name) != 1 or not token_contained(name, action.text)):
                continue
            for old, owner in ((one, two), (two, one)):
                prefix = old.descriptor + " " + name + " "
                if (set(fact.anchors) - {USER} != {old.handle}
                        or first != introductions[owner.handle]
                        or ties(action.text) & ties(old.descriptor)
                        or fold(fact.statement[:len(prefix)]) != fold(prefix)
                        or fact.statement.count(name) != 1 or name in owner.descriptor):
                    continue
                subject = owner.descriptor[:1].upper() + owner.descriptor[1:]
                support = fact.support_groups
                if len(group) == 1:
                    original, = support
                    source, = original.quotes
                    support = [original.model_copy(update={"quotes": [
                        source.model_copy(update={"quote": first.text}), source]})]
                facts[pos] = fact.model_copy(update={
                    "support_groups": support,
                    "anchors": [owner.handle if h == old.handle else h for h in fact.anchors],
                    "statement": subject + fact.statement[len(old.descriptor):],
                    "keywords": [k for k in fact.keywords if not token_contained(k, old.descriptor)
                                 or token_contained(k, owner.descriptor)]})
    return reply.model_copy(update={"new_entities": list(declared.values()), "facts": facts})


def _groups(
    position: int, fact: FactV12, context: ExtractionContext, notes: _Notes,
) -> list[_Group]:
    """Return the fact's admitted groups (group rows)."""
    kept: list[_Group] = []
    seen: set[tuple[SpanKey, ...]] = set()
    for index, group in enumerate(fact.support_groups):
        result = _group(group, context, seen)
        if isinstance(result, str):
            notes.groups.append(GroupNoteV1(position=position, group=index, rule=result))
            continue
        kept.append(_Group(index, result))
        seen.update(tuple(span_key(span) for span in quote.spans) for quote in result)
    spans: set[SpanKey] = set()
    admitted: list[_Group] = []
    for group in kept:
        keys = {span_key(span) for span in group.spans}
        if len(admitted) == MAX_SUPPORT_GROUPS or len(spans | keys) > MAX_MEMORY_SPANS:
            notes.groups.append(GroupNoteV1(position=position, group=group.index,
                                            rule="group_bound"))
            continue
        admitted.append(group)
        spans.update(keys)
    return admitted


_WH_QUESTION: Final = re.compile(
    r"^(?:who|whom|whose|what|which|where|when|why|how)"
    r"(?:\s+(?!(?:i|you|we|they|he|she|it)\b)\w+)?\s+(?:do|does|did|is|are|am|"
    r"was|were|can|could|would|should|will|shall|have|has|had|may|might)\b", re.IGNORECASE)
_YES_NO_QUESTION: Final = re.compile(
    r"^(?:do|does|did|is|are|am|was|were|can|could|would|should|will|shall|have|has|had)\s+"
    r"(?:i|you|we|they|he|she|it|my|your|our|there|this|that)\b", re.IGNORECASE)
_ZH_WHICH: Final = r"哪(?:里|儿|[个些家天年位种样座所条])"
"""A ``哪`` question word; one ending its clause with up to four characters after it (哪个
城市) asks, unless they say "any" (哪儿都去过, 哪个都行)."""
_ZH_QUESTION: Final = re.compile(
    rf"(?:吗|{_ZH_WHICH}(?:(?![都也])\w){{0,4}}|什么|谁|多少|怎么样?|怎样|如何|为什么|"
    r"几[个点岁])[呀啊]?$")
_ZH_ASKING_PARTICLE: Final = re.compile(r"[呢么嘛][呀啊]?$")
_ZH_QUESTION_WORD: Final = re.compile(rf"{_ZH_WHICH}|什么|谁|多少|怎么|为什么|几[个点岁次]")
"""A question word that, before ``呢``, ``么`` or ``嘛``, asks. 如何 and 怎样 are not among
them: they also name a skill a statement learns ("我最近在学如何做饭呢")."""
_ZH_EMBEDDED: Final = re.compile(
    r"(?:知道|想好|确定|记得|清楚|决定|明白|想想|看看|(?:学|学习|研究|教)(?=怎么|怎样|如何))")
_ZH_FREE_CHOICE: Final = re.compile(rf"(?:无论|不论|不管|随便)\w{{0,2}}?{_ZH_WHICH}")
"""A ``哪`` word meaning "any" after 无论, 不论, 不管 or 随便 ("川菜湘菜无论哪种", "随便哪家"),
with or without 都: it asks nothing."""
_CLAUSE_BREAK: Final = re.compile(r"\s*(?:[,，;；:：]|\bso\b|所以)\s*", re.IGNORECASE)
_FIRST_PERSON: Final = re.compile(r"\b(?:i|i'm|i've|i'd|me|my|mine|myself)\b|我",
                                  re.IGNORECASE)
_ASKING: Final = re.compile(
    r"\b(?:ask(?:s|ed|ing)?|wonder(?:s|ed|ing)?|want(?:s|ed)? to know|inquir(?:es|ed|ing)|"
    r"question(?:s|ed)?)\b|问|想知道|询问|好奇", re.IGNORECASE)


def _reports_question(text: str) -> bool:
    """Whether the text reports asking or wondering about something."""
    return _ASKING.search(text) is not None


def is_question(text: str) -> bool:
    """Whether a quoted sentence is a question: it ends with a question mark, opens as an
    English question (an interrogative or an auxiliary before its subject) or ends as a
    Chinese one (``吗`` or a question word, unless the question word only ends a clause a verb
    of knowing or deciding embeds: "我还没想好吃什么"; ``呢``, ``么`` or ``嘛`` only with a
    question word, as they also end a statement: "我在学日语呢")."""
    stripped = text.strip().rstrip("\"'”’)）」").strip()
    if not stripped:
        return False
    if stripped.endswith(("?", "？")):
        return True
    bare = stripped.rstrip(".。!！")
    scan = _ZH_FREE_CHOICE.sub("任", bare)
    zh = (_ZH_QUESTION.search(scan) is not None or (
        _ZH_ASKING_PARTICLE.search(scan) is not None
        and _ZH_QUESTION_WORD.search(scan) is not None))
    return bool(_WH_QUESTION.match(bare) or _YES_NO_QUESTION.match(bare)) or (
        zh and (bare.endswith(("吗", "吗呀", "吗啊")) or not _ZH_EMBEDDED.search(bare)))


def _states_about_speaker(clause: str) -> bool:
    """Whether a clause of a sentence says something of its speaker: it is in the first
    person and is no question itself ("I am vegan" in "I am vegan, so can you suggest a
    recipe?", "I am allergic to peanuts" in "You know I am allergic to peanuts, right?")."""
    bare = clause.strip().rstrip("?？")
    return bool(_FIRST_PERSON.search(bare)) and not is_question(bare)


def only_questions(texts: Iterable[str]) -> bool:
    """Whether every sentence of every quote is a question (``no-question-support-v1``): a
    question no clause of which, split at commas and "so", says something of its speaker."""
    pieces = [text[start:end] for text in texts for start, end in sentences(text)]
    return bool(pieces) and all(
        is_question(piece) and not any(
            _states_about_speaker(clause) for clause in _CLAUSE_BREAK.split(piece))
        for piece in pieces)


_ASSISTANT_SUBJECT: Final = re.compile(r"\s*(?:the\s+)?(?:ai\s+)?assistant\b", re.IGNORECASE)
"""A statement whose subject is the assistant ("The assistant booked a flight ... for the
user."): what the assistant says it did is its own report, which its reply grounds."""
_REPORTED_KINDS: Final = frozenset({"tool_result", "document"})


def _reported(quote: _Quote) -> bool:
    """Whether a quote reports a tool or a document: a ``tool`` source, or a source whose
    Evidence is a tool result or a document. The template lets such a source support a fact
    about the user ("Friday 15:00 dentist appointment"), unlike the assistant's own words."""
    return quote.source.role == "tool" or any(
        part.kind in _REPORTED_KINDS for part in quote.source.run.parts)


_YEARS = r"(?!(?:19|20)\d\d\s*[-–]\s*(?:19|20)?\d\d(?!\d))"
"""No span of years ("2019 - 2020", "2021-2023", "2019-20"): two years joined by a dash."""
_VALUE = (
    rf"(?:(?<![\w.+-]){EMAIL_VALUE.pattern}"
    r"|(?<![\w-])(?=[\w-]*[A-Za-z])(?=(?:[A-Za-z-]*\d){3})[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*"
    rf"|(?<![\w-]){_YEARS}\d[\d -]{{3,}}\d|\b(?:pin|code|number)\s+\d{{4}}\b)")
"""A value an ask names: an e-mail address, read from where its run of address characters
begins, a code of letters and three digits or more, a number of five digits or more that is no
span of years (`_YEARS`), a code or PIN of four."""
_LATER = (r"(?![^,;:]*\b(?:when|once|after|before|until|tonight|tomorrow|today|later"
          r"|this\s+(?:week(?:end)?|evening|afternoon|morning))\b)")
"""No word in the rest of a clause saying when to do it ("when you close it", "after the
merge", "tonight"): an ask about what comes later is a task, not one to the memory."""
_OLD_KIND = (
    r"(?:old|previous|former|ex-?)\s*+(?:[\w-]+\s++){0,2}?(?:number|e-?mail|address|plate"
    r"|licen[cs]e|passport|id|iban|pin|password|postcode|zip)\b"
    r"(?:\s++(?:(?:at|in|on|of|is)\s++)?(?-i:[A-Z0-9])[^,;:.!?]*?)?"
    r"(?=\s*+(?:please\b|[,;:.!?]|$))")
"""An old value of the user's by its kind, alone or with its value, that ends the ask
("previous phone number", "old licence plate KX19 BHT", "former address at 9 Linden Row").
A kind that names a thing of theirs rather than a value ("my old Gmail account", "my old
phone", "my old code") asks only with its value (`_OWN_VALUE`: "my old account 4471
2290")."""
_OWN_VALUE = (
    rf"(?:(?:my|our)\s++{_LATER}(?:{_OLD_KIND}|[^,;:]*?{_VALUE})"
    rf"|{_LATER}(?:e-?mail\s++(?:address\s++)?)?{EMAIL_VALUE.pattern})")
"""What a plain ask to delete names as the user's own: an old thing of theirs by its kind
(`_OLD_KIND`), a value of theirs (`_VALUE`), or an e-mail address; never with a word saying
when to do it (`_LATER`)."""
_OLD_VALUE = rf"{_LATER}(?:old|previous|former)\s++[^,;:]*?{_VALUE}"
"""A value told as the old one ("the old one 07700 900123"), never with a word saying when to
forget it."""
_PLAN = (
    r"(?:(?:the|our|my|this|that|next|tonight['’]?s|today['’]?s|tomorrow['’]?s"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day['’]?s?)\s+)*"
    r"(?:dinner|lunch|breakfast|brunch|meeting|meetup|party|barbecue|bbq|picnic|concert|show"
    r"|movie|film|game|match|trip|holiday|vacation|plans?|call|date|appointment|reservation"
    r"|booking|class|lesson|practice|session|walk|hike|drinks|coffee|outing|visit|interview"
    r"|tonight|tomorrow|today)"
    r"(?=\s*(?:[,.;:!?]|$)|\s+(?:tonight|today|tomorrow|this|next|on|at|with|to|in|for|later)\b)"
    r"(?![^.!?]*\b(?:told|said|mentioned|shared)\s+(?:you|it)\b)")
"""A plan or an event the user calls off ("dinner tonight", "the barbecue on Sunday", "our
trip to Rome"): "Forget dinner tonight, I'm too tired." asks no forget, unless the user names
what they told ("the dinner party story I told you"). A thing of theirs it names is no plan
("my date of birth", "my game ID 4471")."""
_HAN_PLAN = (
    r"(?:今晚|今天|明天|昨天|周[一二三四五六日末]|星期[一二三四五六日天]|这周|下周|周末|晚上)?"
    r"的?(?:聚餐|聚会|饭局|会议|开会|约会|旅行|旅游|行程|计划|安排|派对|晚饭|午饭|早饭|电影"
    r"|比赛|演出|活动)")
"""A plan or an event a Han sentence calls off ("忘掉今晚的聚餐吧")."""
_SET_ASIDE = (
    r"(?:[A-Z][\w-]*['’]s\b|(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|(?:jan|febr)uary\b"
    r"|march\b|april\b|may\b|june?\b|july?\b|august\b|(?:septem|octo|novem|decem)ber\b)")
"""What "Forget ..." sets aside rather than asks the memory to forget, when it names no value:
someone's thing ("Mia's party"), a day or a month ("Forget Tuesday.")."""
_HAN_SET_ASIDE = (r"(?:(?:这|那)(?:件|个)?(?:事情?)?|它|过去)"
                  r"(?:给)?(?:忘|删|吧|[，,。；;！!？?\s]|$)")
"""A Han object that names nothing of its own, which a Han opener sets aside: "it", "this
(matter)", "that (matter)", "the past" ("忘掉过去吧，我们重新开始。", "把这事忘了吧，...")."""
_HAN_VALUE = (r"(?:(?<![0-9A-Za-z])(?=[0-9A-Za-z]*[A-Za-z])(?=(?:[A-Za-z]*\d){3})[0-9A-Za-z]+"
              r"|\d{5,}|@)")
"""A value in Han text: a code of Latin letters and three digits or more, a number of five
digits or more, or an e-mail address ("京A88888", "13800138000"; never "2019年")."""
_HAN_OBJECT = r"(?:(?!忘|删)[^，,。；;！!？?])*?"
"""The words of a Han request's object up to its verb of forgetting or deleting."""
_HAN_OWN = rf"(?={_HAN_OBJECT}(?:我|以前|之前|原来|曾经|旧|{_HAN_VALUE}))"
"""An object of a Han ask to forget that names the user's own or former thing, or a value
("我的旧车牌", "以前的老板"): never one that names only a thing ("这周的会议纪要", "2019年")."""
_OPEN_ASK = re.compile(
    r"^\W*+(?:(?:ok(?:ay)?|so|also|and|now|please|kindly|(?:can|could|would) you)[\s,]++)*"
    rf"(?:forget\s++(?!(?:about\s+)?{_PLAN})(?:about\s++)?(?:the\s++)?"
    rf"(?={_OWN_VALUE}|{_OLD_VALUE})"
    r"|(?:delete|erase|remove|drop|wipe|scrub)\s++\S.*?(?<!\s)\s++from\s++"
    r"(?:(?:your\s++)?(?:memory|memories|records?|notes)|what\s++you\s++(?:know|remember))\b"
    rf"|(?:do\s++not|don['’]?t)\s++remember\s++(?=(?:my|our)\s++[^,;:]*?{_VALUE})"
    r"\S.*?\bany\s?(?:more|longer)\b"
    rf"|(?:delete|erase|remove|wipe|scrub)\s++(?:the\s++)?(?={_OWN_VALUE})"
    r"(?![^,;:]*\s(?:from|on|in|off|out\s+of)\s+(?:the|my|our|a|an|his|her|their|(?-i:[A-Z]))"
    r"[\w\s])"
    r"(?![^,;:]*\s(?:from|off|out\s+of)\s+"
    r"(?!(?:your\s+)?(?:memory|memories|records?|notes|what\s+you)\b)\w))"
    rf"|^\W*(?:请|麻烦你?)?你?(?:帮我)?(?:忘掉(?!了|{_HAN_PLAN}|{_HAN_SET_ASIDE}){_HAN_OWN}"
    rf"|把(?!{_HAN_SET_ASIDE}){_HAN_OWN}[^，,。；;！!？?]+?(?:给)?忘掉(?![了吗]))"
    rf"|^\W*(?:请|麻烦你?|帮我)你?(?:帮我)?把(?!{_HAN_SET_ASIDE})"
    rf"{_HAN_OWN}[^，,。；;！!？?]+?(?:给)?(?:忘了|忘记)"
    rf"|^\W*把(?!{_HAN_SET_ASIDE}){_HAN_OWN}[^，,。；;！!？?]+?(?:给)?(?:忘掉|忘了)了?吧"
    rf"|^\W*忘了(?!{_HAN_PLAN}|{_HAN_SET_ASIDE}){_HAN_OWN}[^，,。；;！!？?]+?吧", re.IGNORECASE)
"""A sentence that opens by asking the memory to forget a value or a thing of the user's own,
whatever it tells after: "forget" with a value of the user's or the old one ("forget my old
flight BA0193", "forget the old one 07700 900123"), "drop Quillon from your memory", "Don't
remember my PIN 4821 anymore.", a plain ask to delete one of the user's own values ("Remove
my old passport number 533180942 please.", not "Remove my old number from the group chat."
nor "Delete my old email jo@example.com from both accounts." nor "Delete my old account number
40071234 once you close it." nor "Delete my old Gmail account, ...", `_OWN_VALUE`), and the
Han asks to forget the user's own or former thing ("忘掉我以前的老板",
"把我以前的车牌沪A12345忘了吧"). A Han ask to delete is read only by the in-chat request
rules. A Han sentence telling what the user did is none: "把钥匙忘了，只好叫了开锁师傅"
(the user forgot the keys and called a locksmith); nor is a plan or an event the user calls off
(`_PLAN`, `_HAN_PLAN`): "Forget dinner tonight, I'm too tired.", "忘掉今晚的聚餐吧，我加班。",
nor a Han opener setting aside what names nothing (`_HAN_SET_ASIDE`):
"忘掉过去吧，我们重新开始。". A "forget" with a name, someone's value or a number alone, or a
Han ask of any other object, asks only where the user's message says nothing else
(`_ALONE_ASK`): "Forget Paris, let's do Rome instead." and "把2019年忘了吧，那年太难了。" tell
a change, not an ask."""
_NAME_RUN = (r"(?-i:(?:(?:Dr|Mr|Mrs|Ms|Mx|Prof|St|Mt)\.?\s+)?[A-Z][\w'’&.-]*"
             r"(?:\s+(?:&\s+|(?:of|de|del|da|van|von|der|la|le)\s+)?[A-Z0-9][\w'’&.-]*)*)")
"""A name: capitalized words, with a title ("Prof. Hartigan") and the small words a name
holds ("Bank of England")."""
_ALONE_ASK = re.compile(
    r"^\W*+(?:(?:ok(?:ay)?|so|also|and|now|please|kindly|(?:can|could|would) you)[\s,]++)*"
    rf"forget\s++(?:(?<=\s\s)[^,;:.!?]*?{_VALUE}"
    rf"|(?!(?:about\s+)?{_PLAN})(?:about\s++)?(?:the\s++)?"
    rf"(?:[^,;:.!?]*?{_VALUE}|(?!{_SET_ASIDE})(?:\d+[A-Za-z]?\s++)?(?>{_NAME_RUN})"
    rf"(?:\s*+,?\s*+(?:and|&|or)\s++(?:the\s++)?(?:\d+[A-Za-z]?\s++)?(?>{_NAME_RUN}))*+))"
    r"(?:\s+from\s+(?:your\s+)?(?:memory|memories|records?|notes))?(?:[\s,]+please)?\W*$"
    rf"|^\W*(?:请|麻烦你?)?你?(?:帮我)?(?:忘掉(?!了|{_HAN_PLAN}|{_HAN_SET_ASIDE})"
    rf"[^，,。；;！!？?]+?|把(?!{_HAN_SET_ASIDE})[^，,。；;！!？?]+?(?:给)?(?:忘掉|忘了吧))"
    rf"(?:吧|啊|呀)*\W*$"
    rf"|^\W*(?:请|麻烦你?|帮我)你?(?:帮我)?把(?!{_HAN_SET_ASIDE})[^，,。；;！!？?]+?(?:给)?"
    r"(?:忘了|忘记)(?:吧|啊|呀)*\W*$"
    rf"|^\W*忘了(?!{_HAN_PLAN}|{_HAN_SET_ASIDE})[^，,。；;！!？?]+?吧\W*$",
    re.IGNORECASE)
"""A sentence that is all an ask to forget a name or a value, or a Han ask to forget any
object, and says nothing after it ("forget Pemberley Analytics", "Forget Prof. Hartigan.",
"Forget 14 Rowan Terrace.", "Forget Tom's number 07700 900123.", "忘掉岚山物流",
"把衢州忘了吧"): an ask only in a message that says nothing else (`_alone`). Each name is read
once, as long as it runs, and the list of names never gives back what it read, so a long
list ("Forget A & B & C ...") is read in one pass. A Han ask to delete is no ask here
("删掉我的旧分支吧")."""
_COURTESY = re.compile(
    r"[\W_]*(?:(?:thanks?(?:\s+(?:you|a\s+lot))?|thx|cheers|please|ok(?:ay)?|谢谢|好的)[\W_]*)*",
    re.IGNORECASE)
"""Words of courtesy said beside an ask ("Thanks!")."""
_LATE_HAN_ASK = re.compile(rf"{_HAN_OWN}[^，,。；;]{{1,40}}?(?:忘掉吧?|忘了吧)\W*$")
"""A Han clause after what a sentence tells first that asks to forget the user's own or
former thing at its end ("旧的13800138000忘掉吧。"; not "巴黎忘掉吧")."""
_CLAUSE_END = re.compile(
    r"[,;:，；：]|(?<!\s)\s++(?:and|but|because|since|so)\s+|因为|所以|但是|不过")
"""Where the first clause of a sentence ends."""


def _alone(text: str) -> bool:
    """Whether a user message says nothing but asks to forget, each to the end of its sentence
    (`_ALONE_ASK`, or one `_reach` reads there), beside words of courtesy (`_COURTESY`):
    "Forget Pemberley Analytics. Thanks!", not "Forget Paris. Let's do Rome instead."."""
    pieces = [text[start:end] for start, end in request_sentences(text)]
    asked = [piece for piece in pieces if _COURTESY.fullmatch(piece) is None]
    return bool(asked) and all(
        _ALONE_ASK.match(piece) is not None or (
            (reach := _reach(piece, alone=False)) is not None
            and not piece[reach:].strip(" \t\n.!?。！？…"))
        for piece in asked)


def _reach(sentence: str, *, alone: bool | None = None) -> int | None:
    """Where the request of a sentence ends (`forget_requests.request_reach`), or, in a
    sentence that opens by asking to forget (`_OPEN_ASK`) that the request rules read as none,
    the end of its first clause, or before what it tells after a dash or in a clause of its
    own subject (`forget_left.told_after`: "Erase my old number 07700 900123 — the new one is
    07700 900456."): a request to the memory is no fact of the user's, whatever it names, and
    what the user tells after it is ("..., my new number is ..."). In a message that says
    nothing but asks (``alone``; by default, the sentence said alone, `_alone`), a sentence
    asking to forget a name, a value or a Han object (`_ALONE_ASK`) is a request to its end."""
    reach = request_reach(sentence)
    if reach is not None:
        return reach
    if _OPEN_ASK.match(sentence) is not None:
        cut = _CLAUSE_END.search(sentence)
        end = len(sentence) if cut is None else cut.start()
        told = told_after(sentence)
        return end if told is None else min(end, told)
    if _ALONE_ASK.match(sentence) is not None and (
            _alone(sentence) if alone is None else alone):
        return len(sentence)
    return None


_LONG_RUN = re.compile(r"\s{65}")
"""A run of more than 64 spaces, tabs or line breaks (`_asks`)."""


def _asks(sentence: str, *, alone: bool | None = None) -> list[tuple[int, int, bool]]:
    """Where a sentence asks to forget, each with whether the in-chat request rules read it
    (`forget_requests.request_reach`): from its start to its request's end (`_reach`, with
    ``alone``), and an ask after what it tells first (`forget_left.late_ask`) that reads as
    one (`forget_requests.request_reach`, `_OPEN_ASK`, `_LATE_HAN_ASK`): "forget the old one
    07700 900123" of "My new number is 07700 900456, forget the old one 07700 900123.". A
    sentence holding a run of more than 64 spaces (`_LONG_RUN`) is read for its opening ask
    alone."""
    found: list[tuple[int, int, bool]] = []
    read = request_reach(sentence)
    reach = read if read is not None else _reach(sentence, alone=alone)
    if reach is not None:
        found.append((0, reach, read is not None))
    late = late_ask(sentence) if _LONG_RUN.search(sentence) is None else None
    if late is not None and (reach is None or late[0] >= reach):
        asked = sentence[late[0]:]
        if request_reach(asked) is not None:
            found.append((*late, True))
        elif _OPEN_ASK.match(asked) is not None or _LATE_HAN_ASK.fullmatch(asked) is not None:
            found.append((*late, False))
    return found


def _requests_only(quote: _Quote) -> bool:
    """Whether a quote lies within the request of the forget-request sentences it meets
    (`_asks`): "忘掉阿杰", or "I lived in Shanghai" of "Please forget that I lived in
    Shanghai."; never a quote holding words outside the request, such as a clear replacement
    said with it ("I live at 27 Birch Lane now" of "Forget my old address and remember that I
    live at 27 Birch Lane now.") or what the user told before an ask ("My new number is ..."
    of "My new number is ..., forget the old one ...")."""
    text = quote.source.text
    alone = _alone(text)
    met = False
    for start, end in request_sentences(text):
        if end <= quote.char_start or quote.char_end <= start:
            continue
        if not any((not low or start + low <= quote.char_start)
                   and quote.char_end <= start + high
                   for low, high, _ in _asks(text[start:end], alone=alone)):
            return False
        met = True
    return met


_CUT_LEAD = " \t\n,;:，；：、—–-"


def _past_request(quote: _Quote, parsed: _Ranges | None = None) -> _Quote:
    """A user quote holding a forget request's words and what the user told after them in its
    sentence, cut to the latter: "because I moved to Hangzhou" of "Forget that I lived in
    Shanghai because I moved to Hangzhou." (the move quoted the whole sentence and was
    forgotten as a record of the request). The request ends where the request parse's range
    ends (``parsed``, at its replacement: "我的偶像现在是沈曼" of "忘掉林晓，我的偶像现在是沈曼");
    in a message the parse did not read, where the request rules read it to end (`_reach`).
    Any other quote is returned as it is."""
    text = quote.source.text
    alone = _alone(text)
    ranges = None if parsed is None else parsed.get(quote.source.source_id)
    for start, end in request_sentences(text):
        if end <= quote.char_start or quote.char_end <= start:
            continue
        if ranges is not None:
            for low, high in ranges:
                if start < low < end <= high and start <= quote.char_start < low < quote.char_end:
                    spans = quote.source.masked.spans(quote.char_start, low)
                    if spans is not None:
                        return _Quote(quote.source, text[quote.char_start:low], spans,
                                      quote.char_start, low)
            cut = next((high for low, high in ranges if low < end and start < high), None)
        else:
            reach = _reach(text[start:end], alone=alone)
            cut = None if reach is None else start + reach
        if cut is None or not quote.char_start < cut < quote.char_end:
            continue
        while cut < quote.char_end and text[cut] in _CUT_LEAD:
            cut += 1
        spans = quote.source.masked.spans(cut, quote.char_end) if cut < quote.char_end \
            else None
        if spans is None:
            return quote
        return _Quote(quote.source, text[cut:quote.char_end], spans, cut, quote.char_end)
    return quote


def _asks_again(clause: str) -> bool:
    """Whether a clause is a command that names nothing, so it asks for what the rest of the
    message names: "don't remember it", "不用再记着"."""
    words = hanfold_text(clause)
    command = asking_words(words)
    return bool(command) and not clause_words(words[len(command):])


def _is_command(clause: str) -> bool:
    """Whether a clause beside a request is a command of its own, whichever end its verb stands
    at: "forget everything else about Lin", "其他关于小林的事都忘掉". One that ends in such a verb
    after a subject of its own reports what was done: "我把旧账号删掉了"."""
    if _message_asks(clause) or command_body(clause) or _asks_again(clause):
        return True
    words = hanfold_text(clause)
    return not has_separate_clause(clause) and any(
        not clause_words(words[start + len(asking_words(words[start:])):])
        for start, _ in _commands(words))


def _tells(clause: str, *, follows: bool = False) -> bool:
    """Whether a clause beside a request says something of its own: it asks for nothing, and
    says more than "please" or "thanks". One that ``follows`` a clause that tells something
    needs no more: "a rug" of "I bought a lamp, and a rug" is an item of its list."""
    return states_fact(clause) and not _is_command(clause) and (
        follows or has_separate_clause(clause) or len(content_terms(clause)) >= FACT_TERMS)


def _clause_ranges(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """The clauses of a part of a source, sentence by sentence, as character ranges."""
    raw = text.encode("utf-8")
    return [(len(raw[:low].decode("utf-8")), len(raw[:high].decode("utf-8")))
            for first, last in request_sentences(text) if first < end and start < last
            for low, high in clause_pieces(text, max(first, start), min(last, end))]


def _beside(quote: _Quote, barred: Sequence[tuple[int, int]]) -> tuple[_Quote, ...]:
    """What a quote tells beside the ``barred`` words of a request, clause by clause: "I
    adopted a grey cat" of "I adopted a grey cat, so please forget my locker code.". Empty when
    no other clause tells anything."""
    runs: list[tuple[int, int]] = []
    joined = False
    for low, high in _clause_ranges(quote.source.text, quote.char_start, quote.char_end):
        if any(low < b and a < high for a, b in barred) or not _tells(
                quote.source.text[low:high], follows=joined):
            joined = False
            continue
        if joined:
            low = runs.pop()[0]
        runs.append((low, high))
        joined = True
    found: list[_Quote] = []
    for low, high in runs:
        spans = quote.source.masked.spans(low, high)
        if spans is not None:
            found.append(_Quote(quote.source, quote.source.text[low:high], spans, low, high))
    return tuple(found)


def _told_with_request(quote: _Quote) -> bool:
    """Whether a quote meets a forget-request sentence: the request, or what the user told
    with it ("I moved to 27 Birch Lane" of "Forget my old address since I moved to 27 Birch
    Lane.")."""
    text = quote.source.text
    return any(start < quote.char_end and quote.char_start < end
               and is_request(text[start:end], complete=True)
               for start, end in request_sentences(text))


def _requested(context: ExtractionContext) -> bool:
    """Whether one of the unit's fresh user messages makes a forget request that the in-chat
    request rules read (`forget_requests.is_request`)."""
    return any(source.fresh and source.attribution.authenticated_self
               and is_request(source.text, complete=True) for source in context.sources)


def _asks_to_forget(context: ExtractionContext) -> bool:
    """Whether one of the unit's fresh user messages has a sentence that asks to forget
    (`_asks`)."""
    return any(source.fresh and source.attribution.authenticated_self
               and bool(_message_asks(source.text)) for source in context.sources)


_NUMBER = re.compile(r"\d+(?:[-.]\d+)*")


type _Ranges = Mapping[str, tuple[tuple[int, int], ...]]
"""By source id, character ranges unavailable to memory proposals."""


def _asking_part(text: str, reading: SentenceParse) -> tuple[int, int]:
    """Where a settled request that points at another sentence asks: from its command up to
    where something else is told ("forget that" of "I moved to Leeds, so forget that.").
    Its whole part of the message where no rule tells them apart."""
    low, high = reading.start, reading.end
    late = late_ask(text[low:high])
    if late is not None:
        return low + late[0], low + late[1]
    start = next((first for first, last in _clause_ranges(text, low, high)
                  if command_body(text[first:last])), low)
    told = told_after(text[start:high])
    return start, high if told is None else start + told


def _marked(reading: SentenceParse) -> list[tuple[int, int]]:
    """What a settled request says to forget in its own part of the message."""
    return [(max(reading.start, a), min(reading.end, b)) for a, b in reading.asked
            if a < reading.end and reading.start < b]


def _command_words(text: str, reading: SentenceParse) -> list[tuple[int, int]]:
    """The words of a settled request that tell nothing, or none when they cannot be told from
    the rest: what it says to forget, or how it asks for what another sentence says, and each
    clause that is one more command (`_is_command`): a second target the reading did not mark
    is told by its command as little as the first."""
    found = _marked(reading)
    part = _asking_part(text, reading)
    if not found and reading.asked and part != (reading.start, reading.end):
        found = [part]
    return found and [*found, *(
        (low, high) for low, high in _clause_ranges(text, reading.start, reading.end)
        if _is_command(text[low:high]) and not any(a < high and low < b for a, b in found))]


def _news(text: str, reading: SentenceParse) -> list[tuple[int, int]]:
    """The clauses beside a settled request, in its part of the message, that tell something."""
    marks = _marked(reading)
    ask = _asking_part(text, reading)
    found: list[tuple[int, int]] = []
    follows = False
    for low, high in _clause_ranges(text, reading.start, reading.end):
        last = max((b for a, b in marks if a < high and low < b), default=None)
        if last is not None:
            # "Forget my locker (I left the gym)": what follows the words it asks for.
            rest = text[last:high].lstrip(_CUT_LEAD + "(（")
            if has_separate_clause(rest):
                found.append((high - len(rest), high))
        elif _tells(text[low:high], follows=follows) and (
                marks or not (ask[0] < high and low < ask[1])):
            found.append((low, high))
        follows = bool(found) and found[-1][1] == high
    return found


type _Ask = tuple[frozenset[str], bool]
"""What a request asks to have done (`_terms`), and whether it asks to keep no longer."""


def _terms(text: str) -> frozenset[str]:
    """The words of a text, each verb by its stem, and its adjacent pairs of Han characters."""
    return frozenset((
        *(verb_stem(word) for word in token_seq(text)
          if not own_token(word) and clause_words(word)),
        *(term for term in sparse_terms(text) if len(term) > 1 and own_token(term[0]))))


def _commands(text: str) -> list[tuple[int, _Ask]]:
    """Where a text commands what to remember, and the verb of each command: ("forget", False)
    of "please forget about", ("记着", True) of "请不要再记着"."""
    found: dict[int, tuple[int, _Ask]] = {}
    for _, start, _ in token_spans(text, original=True):
        if command := asking_words(text[start:]):
            words = [word for word in token_seq(command) if own_token(word) or clause_words(word)]
            verb = "".join(words[-2:]) if own_token(words[-1]) else words[-1]
            found[start + len(command)] = start, (_terms(verb), asked_fact(command) != command)
    return sorted(found.values(), key=lambda command: command[0])


def _asks_with(text: str, reading: SentenceParse) -> list[_Ask]:
    """How a settled request asks, without the clauses beside it that tell something (`_news`)
    and without what it says to forget: the commands it gives, or all it says where no command
    is read."""
    pieces: list[str] = []
    end = reading.start
    for low, high in sorted((*_news(text, reading), *_marked(reading))):
        pieces.append(text[end:max(end, low)])
        end = max(end, high)
    words = hanfold_text(" ".join((*pieces, text[end:reading.end])))
    return [ask for _, ask in _commands(words)] or [
        (_terms(_undenied(words)), bool(denials(words)))]


def _support_ranges(
    text: str, readings: tuple[SentenceParse, ...], statement: str | None = None,
) -> tuple[tuple[int, int], ...]:
    """A target or replacement quote alone does not assert a fact.

    Read the full command to identify a replaced name or value. For a proposed statement,
    exclude just what the settled request says to forget (`_command_words`) and an unproved
    replacement; the whole command where its words do not show that. Whether a fact told
    beside those words is the one to forget is the vote's to say (``repeat_check``).
    """
    ranges: list[tuple[int, int]] = []
    for reading in readings:
        low, high = reading.start, reading.end
        if reading.hidden:
            # The reader already cut any agreed replacement off the disputed
            # interval. A second guess here could turn its target into a fact.
            ranges.append((low, high))
            continue
        if not reading.refuses:
            if not command_body(text[low:high]):
                continue
            reach = request_reach(text[low:high])
            if reach is not None:
                high = low + reach
        stop = high
        for start, end in request_sentences(text):
            if start <= low < high < end:
                # A verbatim assertion independently accounts for the whole
                # proposed fact. This proof belongs only to that proposal,
                # never to a paraphrase of the instruction beside it.
                if reading.refuses and statement:
                    told = text[high:end]
                    if token_seq(statement) == token_seq(told):
                        break
                    # A replacement may be anaphoric. Require distinct assignments
                    # on opposite sides, never a bare value in the request.
                    old, new = _numbers(text[low:high]), _numbers(told)
                    if old and new and old.isdisjoint(new) and new == _numbers(statement):
                        break
                sentence = text[start:end]
                # The request reader also splits an unpunctuated explanation
                # ("since I moved ...") that the clause splitter leaves intact.
                cuts = (request_reach(sentence), told_after(sentence))
                if not any(cut is not None and start + cut <= high for cut in cuts):
                    high = end
                break
        words = _command_words(text, reading) if statement is not None and reading.refuses else []
        ranges.extend(words or [(low, high)])
        if words and stop < high:
            ranges.append((stop, high))
    return tuple(ranges)


def _parse_requests(context: ExtractionContext, statement: str | None = None) -> _Ranges:
    """Read both current and earlier messages from the unit's frozen reading."""
    return {source.source_id: _support_ranges(source.text, readings, statement)
            for source in context.sources
            if (readings := context.request_parses.get(source.source_id)) is not None}


def _parse_requested(quote: _Quote, ranges: _Ranges) -> bool:
    """Even one requested byte would make the instruction part of the memory's support."""
    return any(start < quote.char_end and quote.char_start < end
               for start, end in ranges.get(quote.source.source_id, ()))


def _numbers(text: str) -> set[str]:
    return {re.sub(r"\D", "", found) for found in _NUMBER.findall(text)}


_ASKED_VALUE = re.compile(
    rf"{EMAIL_VALUE.pattern}"
    r"|(?<![0-9A-Za-z-])(?=[0-9A-Za-z-]*[A-Za-z])(?=(?:[A-Za-z-]*\d){3})[A-Za-z0-9]+"
    r"(?:-[A-Za-z0-9]+)*"
    rf"|(?<![0-9A-Za-z-]){_YEARS}\d[\d -]{{3,}}\d|(?:\b(?:pin|code|number)\s+|码)\d{{4}}(?!\d)",
    re.IGNORECASE)
"""A value an ask gives, also right after Han text: an e-mail address, a code of letters and
three digits or more, a number of five digits or more that is no span of years (`_YEARS`), a
code or PIN of four ("2019", "5k", "9-5", "2021-2023" and "Room 101" are none)."""


def _ask_numbers(ask: str, read: bool) -> set[str]:
    """The numbers an ask gives: every number of one the in-chat request rules read
    (``read``), only those of its values (`_ASKED_VALUE`) of any other ("Forget 2019, it was a
    terrible year." asks no number)."""
    if read:
        return _numbers(ask)
    return {number for found in _ASKED_VALUE.finditer(ask) for number in _numbers(found.group())}


def _message_asks(text: str) -> list[tuple[str, bool]]:
    """The asks of a user message (`_asks`), each as said, with whether the in-chat request
    rules read it."""
    alone = _alone(text)
    return [(sentence[low:high], read) for start, end in request_sentences(text)
            for sentence in (text[start:end],)
            for low, high, read in _asks(sentence, alone=alone)]


def _gives_asked_number(fact: FactV12, group: _Group) -> bool:
    """Whether a fact gives a number that a forget request of its message gives
    (`_ask_numbers`) and its quotes do not: "The user's phone number is 555-9876, not
    555-1234." of "Forget my old number 555-1234, my new number is 555-9876.", quoting the new
    number alone, would keep the one the user asked to forget, and a forget's shadow names are
    words, never numbers."""
    stated = _numbers(" ".join((fact.statement, *fact.keywords))) - {
        number for quote in group.quotes for number in _numbers(quote.text)}
    return bool(stated) and any(
        stated & _ask_numbers(ask, read)
        for text in {quote.source.text for quote in group.quotes
                     if quote.source.attribution.authenticated_self}
        for ask, read in _message_asks(text))


_ASKED_CONTRAST = re.compile(
    r",?\s+(?:not|rather than|instead of|no longer)\s+(?:(?:the|a|an|at|on)\s+)?"
    r"(?P<value>[^\s,.;]*\d[^\s,.;]*(?:,\d{3}(?!\d)[^\s,.;]*)*(?:\s+\d[^\s,.;]*)*)"
    r"(?=[\s.,;]|$)", re.IGNORECASE)
"""A contrast tail naming the value the user replaced (", not 555-1234", "instead of 3pm",
", not $85,000")."""
_ASKED_FROM = re.compile(
    r"\s+from\s+(?:(?:the|a|an|at)\s+)?(?P<value>[^\s,.;]*\d[^\s,.;]*(?:\s+\d[^\s,.;]*)*)"
    r"(?=\s+to\b)", re.IGNORECASE)
"""A departure before the new value ("moved from 3pm to 4pm")."""


def _asked_numbers(context: ExtractionContext) -> set[str]:
    """The numbers the requests of the unit's fresh user messages give (`_ask_numbers`)."""
    return {number for source in context.sources
            if source.fresh and source.attribution.authenticated_self
            for ask, read in _message_asks(source.text)
            for number in _ask_numbers(ask, read)}


_ASK_LEAD = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|so|also|and|now|please|kindly|(?:can|could|would) you)[\s,]+)*"
    r"(?:forget(?:\s+all)?(?:\s+about)?|delete|erase|remove|drop|wipe|scrub)\b\s*"
    r"|^\W*(?:请|麻烦你?)?你?(?:帮我)?(?:把|忘掉|忘记|删掉|删除|忘了)", re.IGNORECASE)
"""The asking words a request opens with ("Forget ", "please forget about ", "帮我把")."""
_HAN_ASK_TAIL = re.compile(r"(?:给)?(?:忘掉|忘了|忘记|删掉|删了|删除|去掉)(?:了|吧|啊|呀)*$")
"""The Han asking words a request's object ends with ("忘了吧" of "把衢州忘了吧")."""
_NOT_NAMES = frozenset({"i", "i'm", "the", "my", "a", "an", "dr", "mr", "mrs", "ms", "mx",
                        "prof", "st"})
_ASKED_RUN = re.compile(
    r"(?<![\w'’-])(?:(?:Dr|Mr|Mrs|Ms|Mx|Prof|St)\.?\s+)?[A-Z][\w'’&-]*"
    r"(?:\s+(?:&\s+)?[A-Z][\w'’-]*)*|[\u3400-\u9fff]{2,}")
"""A name a request gives: a capitalized Latin run, with its title ("Dr. Osei"), or a Han run."""


def _name_runs(text: str) -> list[str]:
    return _ASKED_RUN.findall(text)


def _asked_names(context: ExtractionContext, parsed: _Ranges) -> set[str]:
    """The names the asks of the unit's fresh user messages give: the capitalized Latin runs
    (each with its title) and the Han runs of the first clause of a request (`_asks`), less
    its asking words ("Ironworks" of "Forget my old gym Ironworks, I train at Peak Fitness
    now.", "Rowan Terrace" of "Forget my old address 14 Rowan Terrace. I live at 9 Elm Close
    now.", "衢州" of "把衢州忘了吧" said alone); never a Han run of the user's own words
    ("我的旧车牌")."""
    found: set[str] = set()
    for source in context.sources:
        if not (source.fresh and source.attribution.authenticated_self):
            continue
        # A settled request in its own sentence can be invisible to the
        # lexical reader. Its exact range excludes the following replacement.
        asks = [asked for asked, _ in _message_asks(source.text)]
        asks.extend(source.text[start:end] for start, end in parsed.get(source.source_id, ())
                    if end < len(source.text) and _ASK_LEAD.match(source.text[start:end]))
        for asked in asks:
            cut = _CLAUSE_END.search(asked)
            body = _ASK_LEAD.sub("", asked if cut is None else asked[:cut.start()], count=1)
            for run in _name_runs(body):
                name = _HAN_ASK_TAIL.sub("", run).strip()
                if (len(name) > 1 and name.casefold() not in _NOT_NAMES
                        and not name.startswith("我")):
                    found.add(name)
    return found


def _change_values(text: str, said: str, other: str, keywords: Sequence[str]) -> bool:
    """A value stated on this side of the change only, with whole digit runs."""
    if (_numbers(text) & _numbers(said)) - _numbers(other):
        return True
    values = [*_name_runs(text), *(word for word in keywords if "@" in word)]
    return any(token_contained(word, said) and not token_contained(word, other)
               for word in values if token_contained(word, text))


def _contrast(statement: str) -> tuple[str, str] | None:
    """The remaining assertion and what it contrasts or changed from."""
    tail = contrast_tail(statement)
    if tail is not None:
        return tail
    ranges = replaced_ranges(statement)
    if len(ranges) == 1:
        start, end = ranges[0]
        if start and statement[end:].startswith(" to "):
            return statement[:start].rstrip() + statement[end:], statement[start:end]
    return None


def _dated_change(
    fact: FactV12, groups: Sequence[_Group], context: ExtractionContext, pipeline_version: str,
) -> FactV12:
    """Keep a revised assignment's date in the statement sent for review.

    The new and retired codes must occupy opposite clauses of one user quote.
    Only restore a missing qualifier that resolves on the new source clock to
    the very same period as the stored expression. Never transfer a quote,
    invent a source time or relax the judge's support and fidelity checks.
    """
    if (fact.anchors != [USER] or fact.time.kind != NO_TIME.expression.kind or fact.time.text
            or fact.naming or len(fact.revises) != 1 or len(groups) != 1
            or len(groups[0].quotes) != 1):
        return fact
    prior = context.memory(fact.revises[0])
    quote, = groups[0].quotes
    source = quote.source
    if (prior is None or prior.of_handle is not None or not source.fresh
            or not source.attribution.authenticated_self
            or context.request_parses.get(source.source_id)):
        return fact
    stored = prior.version.snapshot
    contrast = contrast_tail(fact.statement)
    if (not contrast or stored.kind != fact.kind or stored.sensitivity_classes
            or stored.valid_from is None
            or not isinstance(stored.time_expr, SourceTimeExpressionV1)):
        return fact
    current, retired = contrast
    label, sep, new = current.removesuffix(".").rpartition(" is ")
    if not sep:
        return fact
    dated, _, old = stored.statement.removesuffix(".").rpartition(sep)
    if (not label or not dated.startswith(label + " ") or not old
            or old.replace(" ", "") != retired.replace(" ", "")
            or code_ranges(new) != [(0, len(new))] or code_ranges(retired) != [(0, len(retired))]):
        return fact
    before, after = change_parts(quote.text)
    if (len(code_ranges(quote.text)) != 2 or new.replace(" ", "") == old.replace(" ", "")
            or not token_contained(new, before) or not token_contained(retired, after)):
        return fact
    qualifier = dated[len(label):].strip()
    if len(qualifier) > MAX_TIME_TEXT_CHARS:
        return fact
    expression = SourceTimeExpressionV1(kind=stored.time_expr.kind, text=qualifier)
    window = resolve_time(
        expression, source_observed_at=source.observed_at, pipeline_version=pipeline_version,
        utc_offset_minutes=source.utc_offset_minutes,
    )
    original = resolve_time(
        stored.time_expr, source_observed_at=stored.anchored_from.source_time,
        utc_offset_minutes=stored.anchored_from.utc_offset_minutes,
        pipeline_version=pipeline_version,
    )
    statement = dated + fact.statement[len(label):]
    if ((window.start, window.end) != (original.start, original.end)
            or window.validity(stored.kind) != (stored.valid_from, stored.valid_to)
            or window.granularity != stored.time_granularity
            or len(statement) > MAX_STATEMENT_CHARS):
        return fact
    return fact.model_copy(update={"statement": statement})


def _leading_change(
    fact: FactV12, groups: list[_Group], context: ExtractionContext,
) -> FactV12:
    """Keep the new assignment when its quote separately retires the old one.

    A quote may already be limited to the replacement. Look up a request
    on either side in that sentence. The judge sees just the assertion and
    its own support, even for "27390, not the old 527390".
    """
    def shortened(statement: str, removed: str = "", told: str = "") -> FactV12:
        # A secondary catalog anchor can itself identify the old person
        # even after both the statement and the support have been trimmed.
        # Keep primaries, explicit namings and anyone still mentioned.
        drop: set[str] = set()
        if removed and fact.anchors[:1] == [USER]:
            for handle in fact.anchors[1:]:
                entry = context.catalog.entry(handle)
                if entry is None or _stored_entry(entry, _choice(entry)) is None or any(
                        item.entity == handle for item in fact.naming):
                    continue
                names = [row.name for row in entry.names]
                if any(token_contained(name, removed) for name in names) and not any(
                        token_contained(name, text) for name in names
                        for text in (statement, told)):
                    drop.add(handle)
        return fact.model_copy(update={
            "statement": statement,
            "anchors": [handle for handle in fact.anchors if handle not in drop],
            "keywords": [word for word in fact.keywords
                         if token_contained(word, statement)
                         or not token_contained(word, fact.statement)],
        })

    def cut_support(quote: _Quote, start: int, end: int) -> None:
        if (len(groups) == len(groups[0].quotes) == 1
                and quote.char_start <= start < end <= quote.char_end):
            spans = quote.source.masked.spans(start, end)
            if spans is not None:
                kept = _Quote(quote.source, quote.source.text[start:end], spans, start, end)
                groups[0] = _Group(groups[0].index, (kept,))

    contrast = _contrast(fact.statement) if context.request_parses else None
    for quote in (quote for group in groups for quote in group.quotes):
        source = quote.source
        if not (source.fresh and source.attribution.authenticated_self):
            continue
        retired = retired_assignment(fact.statement, quote.text, revises=bool(fact.revises))
        if retired is not None:
            cut_support(quote, quote.char_start,
                        quote.char_start + len(change_parts(quote.text)[0]))
            return shortened(retired)
        if contrast is None:
            continue
        for request in context.request_parses.get(source.source_id, ()):
            if not (request.refuses or request.hidden):
                continue
            low, high = request.start, request.end
            head, tail = contrast
            # A field-only request can precede a separate new assertion.
            # The extractor may have copied the old number from the one
            # memory it revises. Keep only the supported new assertion when
            # the two assignments are otherwise identical.
            if (high <= quote.char_start and len(fact.revises) == 1
                    and len(groups) == len(groups[0].quotes) == 1
                    and (prior := context.memory(fact.revises[0])) is not None):
                old = prior.version.snapshot.statement
                current = _numbers(head)
                if (tail.isdecimal() and _numbers(old) == {tail} and old.count(tail) == 1
                        and len(current) == 1 and current == _numbers(quote.text)
                        and tail not in current and old.replace(tail, next(iter(current))) == head):
                    return shortened(head, tail, quote.text)
            if any(start <= quote.char_start < low < end <= high
                   for start, end in request_sentences(source.text)):
                start, end = quote.char_start, min(low, quote.char_end)
            elif any(start == low < high < quote.char_end <= end
                     for start, end in request_sentences(source.text)):
                start, end = max(high, quote.char_start), quote.char_end
                # A pending hold covers the request bytes. Give the new assertion
                # only its own support whichever side of the request it occupies.
                while start < end and source.text[start] in " ,;，；":
                    start += 1
            else:
                continue
            told = source.text[start:end]
            asked = source.text[low:high]
            if (_change_values(head, told, asked, fact.keywords)
                    and _change_values(tail, asked, told, fact.keywords)):
                cut_support(quote, start, end)
                return shortened(head, tail, told)
    return fact


def _asks_said(context: ExtractionContext, parsed: _Ranges) -> list[str]:
    """What the unit's fresh user messages ask for, in their own words."""
    return [text for source in context.sources
            if source.fresh and source.attribution.authenticated_self
            for text in (*(asked for asked, _ in _message_asks(source.text)), *(
                source.text[start:end] for start, end in parsed.get(source.source_id, ())))]


def _without_asked_values(fact: FactV12, asked: Set[str], names: Set[str] = frozenset(),
                          said: Sequence[str] = ()) -> FactV12:
    """A fact told with a forget request, without the replaced value the request gives where
    the fact names it only to contrast the new one: "The user's phone number is 555-9876."
    of "The user's phone number is 555-9876, not 555-1234." for "Forget my old number
    555-1234, my new number is 555-9876.", and without the keywords showing it. A fact naming
    a number anywhere else keeps it, and `_gives_asked_number` refuses it (fail closed). A name
    the request gives (``names``) that the fact names as replaced (`forget_reword.
    replaced_values`: in a contrast tail, a clause naming it as no longer the case before what
    holds now, or a place left for another) leaves with its phrase, as a rewording of a
    forgotten memory takes it out (`forget_reword.reworded_statement`), the fact saying all it
    says besides: "The user trains at Peak Fitness now." of "The user trains at Peak Fitness
    now, not Ironworks." or of "The user no longer trains at Ironworks and now trains at Peak
    Fitness." for "Forget my old gym Ironworks, ...". A fact naming it otherwise ("The user's
    sister trains at Ironworks."), or one no such rewording can say without it, is kept as it
    is. The names go first, so a contrast naming an asked name leaves whole with the number
    it opens with ("not 14 Rowan Terrace"). A contrast that denies several things ("not Thai,
    Mexican, and vegetarian restaurants") leaves whole when the request (``said``) names them
    all; else it stays as it is: the rest of the list must not lose its "not"."""
    if not asked and not names:
        return fact
    denied = denied_list(fact.statement)
    if denied is not None:
        gone = {*denied.asked_of(said), *(
            member for member in denied.members if _numbers(member) & asked
            or any(token_contained(name, member) for name in names))}
        if len(denied.asked_of(said)) == len(denied.members):
            return fact.model_copy(update={
                "statement": without_denied(fact.statement, denied),
                "keywords": [word for word in fact.keywords if not any(
                    token_contained(word, member) for member in denied.members)]})
        if gone:
            return fact

    def asked_value(match: re.Match[str]) -> str:
        found = _numbers(match["value"])
        return "" if found and found <= asked else match.group()

    statement = fact.statement
    replaced = replaced_values(statement, sorted(names)) if names else []
    reworded = reworded_statement(statement, names={}, values=replaced) if replaced else None
    if reworded is not None:
        statement = reworded[0]
    statement = _ASKED_FROM.sub(asked_value, _ASKED_CONTRAST.sub(asked_value, statement))
    keywords = [word for word in fact.keywords if not _numbers(word) & asked
                and not (reworded is not None and any(token_contained(value, word)
                                                      for value in replaced))]
    if statement == fact.statement and keywords == fact.keywords:
        return fact
    return fact.model_copy(update={"statement": statement, "keywords": keywords})


def _lost_beside(groups: Sequence[_Group], context: ExtractionContext) -> bool:
    """Whether a fact that may not rest on its quotes is named in the Add's report.

    A fact that records only a request is no memory, and no item refused: its quotes lie in
    the request's own part of the message and tell nothing beside it (`_news`). A command that
    no reader called a request has no forget to answer it, so what quotes it is named.
    """
    for quote in (quote for group in groups for quote in group.quotes
                  if quote.source.fresh and quote.source.attribution.authenticated_self):
        rows = context.request_parses.get(quote.source.source_id, ())
        text = quote.source.text
        # One quote can span several requests. Only whitespace may separate them.
        through = quote.char_start
        for row in sorted(rows, key=lambda part: part.start):
            if not (row.refuses or row.hidden) or row.end <= quote.char_start:
                continue
            if row.start >= quote.char_end:
                break
            if text[through:row.start].strip() or row.refuses and any(
                    low < quote.char_end and quote.char_start < high
                    for low, high in _news(text, row)):
                return True
            through = max(through, row.end)
        if rows and text[through:quote.char_end].strip():
            return True
    return False


def _outside_target(
    group: _Group, statement: str, readings: Mapping[str, tuple[SentenceParse, ...]],
) -> list[str]:
    """Return the group's independent evidence, or none if the claim needs the target."""
    targets: list[str] = []
    outside: list[str] = []
    for quote in group.quotes:
        text = quote.source.text
        start, end = quote.char_start, quote.char_end
        if quote.source.attribution.authenticated_self:
            rows = readings.get(quote.source.source_id, ())
            # A direct command's opening verb alone asserts nothing about its object.
            for row in rows:
                if row.refuses and row.start <= start < end <= row.end:
                    body = command_body(text[row.start:row.end])
                    if body:
                        start = max(start, text.rindex(body, row.start, row.end))
            for low, high in sorted(span for row in rows for span in row.asked):
                if low < end and start < high:
                    outside.append(text[start:low])
                    targets.append(text[max(start, low):min(end, high)])
                    start = high
        outside.append(text[start:end])
    if not targets:
        return [piece for piece in outside if piece.strip()]
    rest = clause_words(" ".join(outside))
    if not rest and len(group.quotes) == 1 and token_seq(group.quotes[0].text) == token_seq(
            statement):
        # As in _support_ranges, the user's own assertion is evidence for
        # exactly itself. Preserve it for the forget votes. A paraphrase or
        # a changed polarity has no such proof.
        return [group.quotes[0].text]
    if not rest or (clause_words(statement) & clause_words(" ".join(targets))) - rest:
        return []
    return outside


def _current_assertion(
    claim: str, prior: str, requested: frozenset[str], evidence: Sequence[str],
) -> str:
    """Scope a historical aside to the prior value when checking the new assertion.

    Only the polarity check sees this projection. The judge and forget votes
    must still see the complete proposed revision, including any unresolved
    reference to the previous value.
    """
    before, _, rest = fold(claim).partition("(")
    aside, end, after = rest.partition(")")
    marker, _, value = aside.strip().partition(" ")
    if (not end or "(" in aside or ")" in after or not ended_parts(marker)
            or not token_contained(value, prior) or not clause_words(value) <= requested
            or negated(claim) or negated(prior) or ended_parts(prior)):
        return claim
    current = before.rstrip() + " " + after.lstrip()
    if ended_parts(current):
        return claim
    old = content_words(value)
    held = content_words(prior)
    field = content_words(before)
    new = content_words(current) - field
    if (not field or not old or not new or old & field or held != field | old
            or new & held):
        return claim
    if any(not negated(piece) and not ended_parts(piece) and not is_question(piece)
           and (field | new <= content_words(piece) or (
               other_script(before, piece) and all(token_contained(w, piece) for w in new)))
           for piece in evidence):
        return current
    return claim


def _separate_change(
    body: str, evidence: Sequence[str], requests: Sequence[str], context: ExtractionContext,
) -> bool:
    """Check a separately quoted replacement against the current fact it changes.

    A destination or other shared detail can come from the existing fact. A
    switch may also name its starting point. A partially asked denial stays
    whole for the forget votes, since cutting one member changes its meaning.
    """
    if len(evidence) != 1 or _reports_question(body):
        return False
    source, = evidence
    if negated(source) or ended_parts(source) or is_question(source):
        return False
    current = body
    denied = denied_list(body)
    displaced = ended_parts(body, displaced=True) if denied is None else []
    if denied is not None:
        if denied.end != len(body) or not denied.asked_of(requests):
            return False
        current = without_denied(body, denied)
    elif displaced:
        ranges = replaced_ranges(body)
        if len(ranges) != 1 or len(displaced) != 1 or negated(body):
            return False
        start, end = ranges[0]
        current = body[:start] + body[end:]
    if negated(current) or ended_parts(current) or len(clauses(current, min_terms=0)) != 1:
        return False
    stated = clause_words(source)
    fresh = clause_words(current)
    shared = (clause_words(body) - stated) & clause_words(" ".join(requests))
    if not shared or not fresh & stated or (denied is not None and not fresh <= stated):
        return False
    targets = [clause_words(request) for request in requests]
    for memory in context.memories:
        if memory.of_handle is not None:
            continue
        prior = memory.version.snapshot.statement
        held = clause_words(prior)
        if not shared <= held or not any(held <= target for target in targets):
            continue
        if denied is not None and not held - shared <= fresh:
            continue
        if displaced and not token_contained(displaced[0], prior):
            continue
        if (held - fresh and fresh - held and fresh - held <= stated
                and not negated(prior) and not ended_parts(prior)
                and content_words(current) - content_words(prior)):
            return True
    return False


type _Said = Literal["yes", "no", "unread"]
"""Whether the quotes' own words show a claim; ``unread`` when only a reader can tell."""


def _undenied(claim: str) -> str:
    """A claim without the words that deny it ("no longer", "不")."""
    for start, end in reversed(denials(claim)):
        claim = claim[:start] + " " + claim[end:]
    return claim


def _own_verb(part: str) -> frozenset[str]:
    """What a part of a statement says the user does: "want" of "the user no longer wants a
    dog", "希望" of "用户希望买一辆车". A part without a subject goes on about the user."""
    words = token_seq(_undenied(without_user(part)))
    first = next((index for index, word in enumerate(words) if clause_words(word)), len(words))
    if words[first:] and own_token(words[first]):
        return _terms("".join(words[first:first + 2]))
    return _terms(user_verb(part) or user_verb("the user " + part) or "")


def _told_back(claim: str, asks: Sequence[_Ask], given: frozenset[str]) -> bool:
    """Whether a part of a statement is the request told back: it speaks of what the request
    asks to have done, denied as there, and shows nothing the person told (``given``). "Wants
    this no longer remembered" is "please stop remembering" told back; "has trouble remembering
    names" denies nothing. What the user does himself is no request either: "often forgets
    names" beside "please forget"."""
    part = hanfold_text(claim)
    told = _terms(_undenied(part)) - _own_verb(part)
    commands, denied = _commands(part), denials(part)
    kept_no_longer = commands[0][1][1] if commands and not (
        denied and denied[0][0] < commands[0][0]) else bool(denied)
    return not told & given and any(
        act and against == kept_no_longer and 2 * len(told & act) >= len(act)
        for act, against in asks)


def _claim_supported(claim: str, evidence: Sequence[str], requested: frozenset[str]) -> _Said:
    """A request cannot supply a denial, a change of state or a report of itself."""
    words = clause_words(claim)
    if not words:
        return "yes"
    if _reports_question(claim) and not any(map(_reports_question, evidence)):
        return "no"
    text = "; ".join(evidence)
    translated = other_script(claim, text)
    if not translated and words <= requested:
        return "no"
    # An ending can be expressed as a negation or a change of state. Bind it
    # to the same assertion: a denial elsewhere in the quote proves nothing.
    if not (negated(claim) or ended_parts(claim)):
        return "no" if not translated and opposite(claim, text) else "yes"
    subject = {word for word in words if not negated(word)}
    if not translated and subject & requested:
        return "no"
    shared = subject & clause_words(text)
    ended = [piece for piece in evidence if negated(piece) or ended_parts(piece)]
    if any(translated or shared and shared <= clause_words(piece) for piece in ended):
        return "yes"
    if translated:
        return "unread"
    # That something ended can be told without a word for it ("the car is gone"). A clause
    # tells the opposite when it says no more than what the claim calls ended ("I use the
    # basement" of "The user stopped using the basement."), or says all of it of the person
    # ("why assume I own a boat" of "The user does not own a boat."). A part too short to be
    # a fact ("Ben" of "Ben and I split up") says neither.
    known = set(map(verb_stem, words))
    lasting = set(map(verb_stem, clause_words(_undenied(claim))))
    for piece in evidence:
        said = set(map(verb_stem, clause_words(piece)))
        if piece not in ended and said and clauses(piece) and (
                said <= known or _FIRST_PERSON.search(piece) and lasting <= said):
            return "no"
    return "unread"


def _joint_ending(body: str, text: str) -> bool:
    """The same two people share one predicate on each side, in either statement order."""
    if (not negated(body) or negated(text) or ended_parts(text)
            or is_question(text) or len(request_sentences(text)) != 1):
        return False
    named = joint_subject(body)
    if named is None:
        return False
    who, join, rest = text.partition(" and ")
    return bool(join and user_verb(rest) and repeated_predicate(named, who, None))


def _independent_claim(
    fact: FactV12, original: Sequence[_Group], support: Sequence[str], parsed: _Ranges,
    context: ExtractionContext, *, model_review: bool,
) -> tuple[FactV12, bool] | None:
    """Keep what the person told in a sentence of its own without the instruction beside it.

    A request can name its target in another sentence. A proposed fact that repeats
    that target needs support for the rest of its claim outside the request. The part only
    the instruction supports goes: it shows what the request says to forget and nothing the
    person told. A last part that is the request told back (`_told_back`), or that neither of
    them gives in its words ("but has asked that this be dropped"), goes too. Between other
    parts such words can be news in a paraphrase, and a cut there is reported nowhere: a
    request told back refuses the fact, which the Add reports, and what the request names is
    read in adjacent pairs of Han characters (`fact_terms`), since a single one meets other
    words by chance ("养宠物" beside "忘掉我的储物柜"). When a part that stays is said in other
    words or another language, or is a change of state that no word of the quotes shows, the
    support judge reads the remainder against its own quotes alone.

    Returns:
        The fact and whether the support judge must read it; None when no clean cut exists.
    """
    sources = {q.source.source_id: q.source.text for group in original for q in group.quotes
               if q.source.attribution.authenticated_self}
    requests = [text[low:high] for key, text in sources.items()
                for low, high in parsed.get(key, ())]
    if not requests:
        return fact, False
    cited = any(_parse_requested(q, parsed) for g in original for q in g.quotes)
    body = fact.statement.rstrip(".。")
    claims = clauses(body, min_terms=0)
    evidence = [piece for text in support for start, stop in request_sentences(text)
                for piece in clauses(text[start:stop], min_terms=0)]
    # A joint subject cannot stand as a positive assertion or survive a cut on its own.
    joint = (len(claims) == len(evidence) == 2 and len(support) == 1
             and _joint_ending(body, support[0]))
    if joint:
        claims, evidence = (body,), [support[0]]
    quotes = " ".join(support)
    words = clause_words(quotes)
    told = [clause_words(claim) for claim in claims]
    names = " ".join(text for text in requests if not _asks_again(text))
    asked, shown = clause_words(names) - words, fact_terms(names) - shown_terms(quotes)
    readings = [(text, row) for key, text in sources.items()
                for row in context.request_parses.get(key, ())]
    targets = " ".join(text[low:high] for text, row in readings for low, high in row.asked)
    said = _terms(hanfold_text(quotes))
    given = said - _terms(hanfold_text(targets)) - HAN_STOP
    asks = [(act - said, against) for text, row in readings if row.refuses
            for act, against in _asks_with(text, row)]
    asking = frozenset[str]().union(*(act for act, _ in asks))
    back = {index for index, claim in enumerate(claims) if _told_back(claim, asks, given)}
    named = {index for index, found in enumerate(told) if found & asked and not found & words
             and (index in (0, len(told) - 1) or shown & shown_terms(claims[index]))}
    gone = named | back if cited else set[int]()
    # A request cannot support a trailing denial. Drop it as a unit only when
    # each clause names a target and a separate assertion supports the head.
    contrast = (cited and not fact.naming and len(claims) > 1 and negated(claims[1])
                and all(found & asked for found in told[1:])
                and bool(told[0]) and not negated(claims[0]) and not ended_parts(claims[0])
                and not any(negated(piece) or ended_parts(piece) for piece in support)
                and any(told[0] <= clause_words(piece) and not is_question(piece)
                        and len(clauses(piece, min_terms=0)) == 1
                        and user_verb(claims[0]) == user_verb(piece)
                        for piece in support))
    if contrast:
        gone.update(range(1, len(claims)))
        fact = fact.model_copy(update={"revises": [], "corrects_text": None})
    if cited and any(told[:-1]) and not gone and 2 * len(told[-1] & words) < len(told[-1]):
        gone.add(len(told) - 1)
    if gone and (fact.naming or 0 in gone or not any(
            found for index, found in enumerate(told) if index not in gone)):
        return None
    if gone and not contrast and (denied_list(body) is not None
                                  or min(gone - named, default=len(told)) < len(told) - 1):
        return None
    prior = context.memory(fact.revises[0]) if cited and len(fact.revises) == 1 else None
    separate = (not cited and any(found & asked for found in told)
                and _separate_change(body, evidence, requests, context))
    unread = False
    kept_text, end = "", 0
    for index, claim in enumerate(claims):
        start, end = end, body.index(claim, end) + len(claim)
        if index not in gone:
            if prior is not None and prior.of_handle is None:
                claim = _current_assertion(claim, prior.version.snapshot.statement, asked, evidence)
            said = "yes" if separate else _claim_supported(claim, evidence, asked)
            if said == "no" or (joint and said == "unread" and not model_review):
                return None
            unread = unread or said == "unread"
            kept_text += body[start:end]
    # Local review assumes support. After removing an instruction, a claim in the
    # same script must share something with the news beyond the requested words.
    if (cited and not model_review and not other_script(kept_text, quotes)
            and not _terms(hanfold_text(kept_text)) & given):
        return None
    excluded = asked | (clause_words(targets) - words)
    return fact.model_copy(update={
        "statement": kept_text + fact.statement[len(body):],
        "keywords": [word for word in fact.keywords
                     if not clause_words(word) & excluded and (not gone or
                         token_contained(word, kept_text) or token_contained(word, quotes))],
    }), unread or not separate and any(
        (cited and not found <= words)
        or bool(found & asked or _terms(_undenied(hanfold_text(claims[index]))) & asking)
        for index, found in enumerate(told) if index not in gone)


def _asserted_support(group: _Group, parsed: _Ranges) -> _Group:
    """Review a mixed group against the assertion alone.

    Support within one group is conjunctive. An instruction left in that group
    would make an independent assertion unreadable even on clarification. Use
    only settled request intervals, also available at admission replay. The
    reduced group still has to pass grounding and the ordinary source judge.
    """
    quotes = tuple(q for q in group.quotes
                   if not (q.source.attribution.authenticated_self and _parse_requested(q, parsed)))
    if len(quotes) != len(group.quotes) and any(
            q.source.attribution.authenticated_self and _user_states(q)
            and not any(a < q.char_end and q.char_start < b
                        for a, b in parsed.get(q.source.source_id, ())) for q in quotes):
        return _Group(group.index, quotes, with_request=True)
    return group


def _quotes_prior_request(quote: _Quote) -> bool:
    """A previous turn's command is context, never support for a later answer.

    Only fresh messages receive a request parse in this unit. Read the older
    source with the same request boundaries used for unparsed user quotes.
    A separate assertion in that source remains eligible.
    """
    if quote.source.fresh or not quote.source.attribution.authenticated_self:
        return False
    text = quote.source.text
    alone = _alone(text)
    for start, end in request_sentences(text):
        if start >= quote.char_end or quote.char_start >= end:
            continue
        sentence = text[start:end]
        asks = _asks(sentence, alone=alone)
        if not asks and command_body(sentence):
            return True
        if any(start + low < quote.char_end and quote.char_start < start + high
               for low, high, _ in asks):
            return True
    return False


def _request_grounded(
    position: int, fact: FactV12, groups: list[_Group], notes: _Notes, *, asking: bool,
    requested: bool, commands: _Ranges, parsed: _Ranges | None = None,
    replayed: frozenset[tuple[int, int]] = frozenset(),
) -> list[_Group]:
    """``no-question-support-v1``: an Add asking to forget (``asking``) states no memory by
    its request. A group whose user quotes all lie within forget-request
    sentences' requests, or, when the in-chat request rules read the request (``requested``),
    that quotes no user message, only the assistant's reply to it ("好的，已经忘掉了。"), is
    dropped ``quote_request``, whatever the fact says: "The user
    asked to forget 阿杰." of "忘掉阿杰", "The user withdrew the user's previous car from
    memory.", or a correction read off "forget that I lived in Shanghai", would keep or
    change what the user asked to forget. A group quoting a tool result or a document, or a
    user sentence that states something, stands, and so does the assistant's reply to a turn
    whose asks only `_asks` reads, for which the service runs no forget of its own.

    A request, unsettled sentence or answer excludes every intersecting quote, whatever the
    proposed fact's type. An independent assertion can stand on its own. A replay
    uses the same recorded ranges and group decisions."""
    kept: list[_Group] = []
    seen: set[tuple[SpanKey, ...]] = set()
    for group in groups:
        # A support group is conjunctive. Do not attach a hidden instruction
        # to a readable head via a same-fact or supplement decision, even
        # when the fresh turn makes no request. Other groups stand alone.
        if any((_parse_requested(q, parsed) if parsed and q.source.source_id in parsed
                else _quotes_prior_request(q)) for q in group.quotes
               if not q.source.fresh and q.source.attribution.authenticated_self):
            notes.groups.append(GroupNoteV1(position=position, group=group.index,
                                            rule="quote_request"))
            continue
        if not asking:
            kept.append(group)
            continue
        # Only the end of the command can start a separate assertion. Cutting at a
        # target inside it could ground a paraphrase on the command's last words.
        quotes = tuple(
            _past_request(quote, commands) if quote.source.attribution.authenticated_self
            else quote for quote in group.quotes)
        apart = [_beside(quote, parsed.get(quote.source.source_id, ()))
                 if parsed and quote.source.attribution.authenticated_self
                 and _parse_requested(quote, parsed) else () for quote in quotes]
        cut = tuple(part for quote, parts in zip(quotes, apart, strict=True)
                    for part in parts or (quote,))
        group = _Group(group.index, cut, with_request=True, cut=True) if (
            any(apart) and len(cut) <= MAX_GROUP_QUOTES) else _Group(group.index, quotes)
        if parsed and len(group.quotes) > 1:
            group = _asserted_support(group, parsed)
        # Reapply the fresh-source invariant after stripping instructions.
        # A fragment in context cannot supply the assertion on its own.
        if not any(quote.source.fresh for quote in group.quotes):
            notes.groups.append(GroupNoteV1(position=position, group=group.index,
                                            rule="quote_request"))
            continue
        keys = tuple(sorted(span_key(span) for span in group.spans))
        if keys in seen:
            notes.groups.append(GroupNoteV1(position=position, group=group.index,
                                            rule="duplicate_span"))
            continue
        seen.add(keys)
        own = [quote for quote in group.quotes if quote.source.attribution.authenticated_self]
        by_parse = (position, group.index) in replayed or (
            parsed is not None and any(_parse_requested(quote, parsed) for quote in own))
        # Asking to delete one item and keep another does not assert a
        # negative about the deleted item. Require support in the surviving
        # clause itself for a proposed negative contrast.
        if (not by_parse and parsed and len(own) == len(group.quotes) == 1
                and (contrast := contrast_tail(fact.statement)) is not None
                and negated(fact.statement) and not negated(contrast[0])):
            quote = own[0]
            by_parse = not negated(quote.text) and any(
                start <= low < high <= quote.char_start < quote.char_end <= end
                for low, high in parsed.get(quote.source.source_id, ())
                for start, end in request_sentences(quote.source.text))
        if not by_parse and not _gives_asked_number(fact, group) and (
                any(_reported(quote) for quote in group.quotes) or (not own and not requested)
                or not all(_parse_requested(quote, parsed)
                           if parsed is not None and quote.source.source_id in parsed
                           else _requests_only(quote) for quote in own)):
            kept.append(group)
            continue
        notes.groups.append(GroupNoteV1(position=position, group=group.index,
                                        rule="quote_request"))
    return kept


def _speaker_fact(fact: FactV12, context: ExtractionContext) -> FactV12:
    """Remove a listener added to the named speaker's own assertion.

    A user question can supply context for an answer. It cannot attest a claim about
    the user. Keep the ordinary grounding rules for any such wording or binding.
    """
    if (len(fact.anchors) != 2 or fact.anchors[1] != USER or fact.anchors[0] == USER
            or fact.naming or fact.revises or fact.corrects_text
            or uses_user_wording(fact.statement)):
        return fact
    speaker = context.catalog.entry(fact.anchors[0])
    if speaker is None or speaker.entity_type != "person":
        return fact
    names = (*speaker.speaker_names, *(row.name for row in speaker.names + speaker.labels))
    if not any(token_contained(name, fact.statement) for name in names):
        return fact
    owner = context.catalog.entry(USER)
    if owner is not None and any(
            token_contained(name, fact.statement)
            for name in (*owner.speaker_names, *(row.name for row in owner.names + owner.labels))):
        return fact
    groups = _groups(0, fact, context, _Notes())
    if not groups or len(groups) != len(fact.support_groups):
        return fact
    for group in groups:
        own = [q.text for q in group.quotes if q.source.attribution.authenticated_self]
        if own and not only_questions(own):
            return fact
        if not any(q.source.fresh and not q.source.attribution.speaker_conflict
                   and (q.source.attribution.participant_key == speaker.participant_key
                        if q.source.attribution.participant_key is not None
                        else q.source.role == MESSAGE_ROLE_ASSISTANT)
                   and (_states_about_speaker(q.text) or any(
                       token_contained(name, q.text) for name in names) and not is_question(q.text))
                   for q in group.quotes):
            return fact
    return fact.model_copy(update={"anchors": fact.anchors[:1]})


def speaker_assertion(
    statement: str, sentence: str, quote: str, name: str, mark: str,
) -> str | None:
    """Replace an anonymous subject only on a complete first-person predicate."""
    pieces = [part for part in _CLAUSE_BREAK.split(sentence.rstrip(".!")) if part]
    if not pieces or not all(part.startswith("I ") for part in pieces):
        return None
    claims: set[str] = set()
    for part in pieces:
        if part not in quote:
            continue
        predicate = part[2:]
        first, _, rest = predicate.partition(" ")
        claim = statement.removesuffix(".")
        if claim.endswith(" " + predicate):
            subject = claim[:-len(predicate)].strip()
        elif rest and claim.endswith(f" {first}s {rest}"):
            subject = claim[:-len(predicate) - 1].strip()
            if not repeated_predicate(statement, part, subject):
                continue
        else:
            continue
        if subject != name:
            marked = mark and subject.endswith(" " + mark)
            words = subject[:-len(mark)].strip() if marked else subject
            if (unlabelled(subject) or not re.fullmatch(r"[A-Za-z][a-z ]+", words)
                    or not DETERMINED.fullmatch(words.partition(" ")[0] + " ")
                    or ties(words) or negated(words)
                    or not marked and not any(is_person_noun(w) for w in token_seq(words))):
                continue
        claims.add(name + statement[len(subject):])
    return next(iter(claims)) if len(claims) == 1 else None


def _joined_parts(text: str, pieces: Sequence[str], starts: Sequence[int]) -> tuple[str, ...]:
    """Preserve every character between fragments of one object or predicate."""
    cursor = 0
    spans: list[tuple[int, int]] = []
    for piece in pieces:
        offset = text.index(piece, cursor)
        cursor = offset + len(piece)
        spans.append((offset, cursor))
    return tuple(text[spans[i][0]:spans[j - 1][1]]
                 for i, j in zip(starts, (*starts[1:], len(pieces)), strict=True))


def _speaker_prefix(text: str) -> str:
    """First-person wording that starts at the first byte of the cited phrase."""
    match = _FIRST_PERSON.match(text)
    return match.group() if match else ""


def _grounded_predicate(
    claim: str, subject: str, text: str, span: QuoteSpanV1, bearer: str,
) -> bool:
    """Require distinct subject and predicate bytes on both sides before review.

    Each child is an independent proposal. There are no memory or revision ids
    yet. The evidence id and byte offsets come from the ordinary quote locator.
    """
    lead = _speaker_prefix(text)
    if not lead or max(len(claim), len(text)) > forget_parts.MAX_PHRASE:
        return False
    predicate = claim[len(subject):].strip()
    said = text[len(lead):].strip()
    if not predicate or not said:
        return False
    source = forget_parts.Source("", "", bearer, claim, ((span, text),))
    row = forget_parts.ReadingV1(id="c", parts=[
        forget_parts.PhraseV1(kind="bearer", text=claim[:len(subject)], q=0,
                              quoted=lead, value="", quoted_value="", required=True),
        forget_parts.PhraseV1(kind="relation", text=predicate, q=0, quoted=said,
                              value="", quoted_value="", required=True),
    ])
    (parts,) = forget_parts.ground(((row.id, source),), forget_parts.ForgetPartsReplyV1(rows=[row]))
    return len(parts.parts) == 2


def _continuation(
    fact: FactV12, claims: Sequence[str], quotes: Sequence[str], subject: str,
) -> str | None:
    """Find a final, independently reviewable predicate after one personal assertion.

    The speaker can occur inside a clause with its own time, or be shared by
    two actions. In either case require the actual wording on both sides. The
    judge sees the original sentence and each child's own contiguous quote.
    """
    if not quotes[0].startswith("I "):
        return None
    text = quotes[-1].rstrip(".")
    claim = claims[-1].rstrip(".")
    when = fact.time.text
    if when and text.startswith(when + " ") and " my " in text:
        # Keep the clause's subject. Prepending "the user" would change it.
        if (text.count(" my ") == 1 and " is " in text[len(when):]
                and text.replace(" my ", f" {subject}'s ") == claim):
            return claim[:1].upper() + claim[1:]
        return None
    if (len(quotes) != 2 or fact.kind != "event" or when or text != claim
            or not fact.support_groups[0].quotes[0].quote.startswith(quotes[0] + " and ")):
        return None
    # A participle followed by a noun may be another object ("canned soup").
    # Require both a recognized finite predicate and its own determiner.
    words = text.split()
    if (len(words) < 3 or not words[0].endswith("ed")
            or fold(words[1]) != "the" or not asserts_personal_fact("I " + text)):
        return None
    return claims[0][:len(subject)] + " " + claim


def _split_fact(
    fact: FactV12, context: ExtractionContext, *, model_review: bool,
) -> list[FactV12]:
    """Align independent predicates to consecutive, unambiguous source ranges.

    Never manufacture evidence from a paraphrase or copy a shared qualifier to
    just one clause. Unclear boundaries stay together for ordinary review.
    """
    if (len(fact.support_groups) != 1 or not fact.support_groups[0].quotes
            or len(fact.anchors) != 1 or fact.naming or fact.sensitivity
            or len(fact.revises) > 1):
        return [fact]
    claims = clauses(fact.statement.removesuffix("。"), min_terms=0)
    if (not 2 <= len(claims) <= MAX_UNIT_FACTS or any(not claim for claim in claims)
            or len(canonical_json(fact)) > PROVIDER_PROPOSAL_CANONICAL_CHARS):
        return [fact]
    located = _group(fact.support_groups[0], context, set())
    if isinstance(located, str):
        return [fact]
    parent = located[0]
    if (any(is_question(q.text) or not q.source.fresh or has_qualification(q.source.text)
            or q.source.attribution.speaker_conflict
            or q.source.attribution != parent.source.attribution for q in located)
            or any(item.refuses or item.hidden for q in located
                   for item in context.request_parses.get(q.source.source_id, ()))
            or any(contains_recognized_credential(text.encode("utf-8"))
                   for text in (fact.statement, *fact.keywords, *(q.text for q in located)))):
        return [fact]
    quotes = (clauses(parent.text.removesuffix("。"), min_terms=0) if len(located) == 1
              else tuple(q.text for q in located))
    if len(claims) != len(quotes) or any(not part for part in quotes):
        return [fact]
    revision = bool(fact.revises or fact.corrects_text)
    entry = context.catalog.entry(fact.anchors[0])
    if entry is None:
        return [fact]
    user = entry.kind == USER
    subjects = (USER_FORMS if user else
                (*entry.speaker_names, *(row.name for row in entry.names + entry.labels)))
    subject = next((name for name in subjects if name and
                    fold(claims[0][:len(name)]) == fold(name)), None)
    # A condition on either side can govern both clauses. Even a condition
    # outside the extracted span stays visible when we check the source.
    if (not subject or has_qualification(fact.statement)
            or user != parent.source.attribution.authenticated_self):
        return [fact]
    continuation = None
    if not revision:
        # A separator in a list of objects belongs to that list. Only
        # another explicit subject in the evidence opens a new assertion.
        # The single-character subjects are I and 我. A possessive or
        # object pronoun can introduce another object in the same list.
        starts = [0] + [i for i, part in enumerate(quotes[1:], 1)
                        if len(_speaker_prefix(part)) == 1]
        if (len(starts) < 2 and model_review and user and len(located) == 1
                and parent.text.rstrip(".") == parent.source.text.rstrip(".")):
            continuation = _continuation(fact, claims, quotes, subject)
            if continuation:
                starts.append(len(quotes) - 1)
        if len(starts) < 2:
            return [fact]
        if len(starts) != len(claims):
            if len(located) != 1:
                return [fact]
            claims = _joined_parts(fact.statement, claims, starts)
            quotes = _joined_parts(parent.text, quotes, starts)
    # Only a time stated verbatim on one side of both boundaries belongs to
    # that side. A shared, paraphrased or inconsistent time stays with the parent.
    untimed = FactTimeV12(kind=NO_TIME.expression.kind, text=None)
    timed = None
    if fact.time != untimed:
        when = fact.time.text
        if not when or fact.time.kind == untimed.kind or fact.time.kind not in _TIME_KINDS:
            return [fact]
        ids = [i for i, part in enumerate(claims) if token_contained(when, part)]
        if len(ids) != 1 or ids != [i for i, part in enumerate(quotes)
                                    if token_contained(when, part)]:
            return [fact]
        timed = ids[0]
    # For a translated revision the whole new number binds the second
    # claim. Never copy its revision target to the introductory event.
    if revision and (any(q.source is not parent.source for q in located)
                     or not user or not fact.revises or timed is not None or len(claims) != 2
                     or not claims[0][len(subject):].startswith(" ")
                     or not _speaker_prefix(quotes[0])
                     or _numbers(claims[0]) or _numbers(quotes[0])
                     or not new_numbered_assignment(claims[1], quotes[0], quotes[1])):
        return [fact]
    children: list[FactV12] = []
    cursors: dict[str, int] = {}
    for index, (claim, text) in enumerate(zip(claims, quotes, strict=True)):
        bound = parent if len(located) == 1 else located[index]
        source_id = bound.source.source_id
        span = locate_quote(text, bound.source.masked)
        earliest = max(cursors.get(source_id, 0), bound.char_start)
        if (isinstance(span, str) or span.char_start < earliest
                or span.char_end > bound.char_end or is_question(text)):
            return [fact]
        cursors[source_id] = span.char_end
        if not revision and len(span.spans) != 1:
            return [fact]
        if continuation and index:
            claim = continuation
        elif index:
            lead = claims[0][:len(subject)]
            claim = (lead + claim[len(subject):] if fold(claim[:len(subject)]) == fold(subject)
                     else lead + " " + claim)
        if not revision and not (continuation and index):
            if not _grounded_predicate(
                    claim, subject, text, span.spans[0], fact.anchors[0]):
                return [fact]
            if not repeated_predicate(claim, text, subject):
                if not model_review or not user or _numbers(claim) != _numbers(text):
                    return [fact]
                # Across turns, the extractor already separated the evidence.
                # A shared object alone cannot identify the action. Require
                # both its opening predicate and a distinct quoted detail.
                if not other_script(subject, text[:1]):
                    predicate = token_seq(claim[len(subject):])[:1]
                    if (len(located) == 1 or not predicate
                            or predicate != token_seq(text[len(_speaker_prefix(text)):])[:1]
                            or not any(token_contained(word, claim) and token_contained(word, text)
                                       and sum(token_contained(word, q) for q in quotes) == 1
                                       for word in fact.keywords)):
                        return [fact]
        child = fact.support_groups[0].quotes[0].model_copy(
            update={"quote": text, "source_id": source_id})
        children.append(fact.model_copy(update={
            "statement": claim.rstrip(".") + ".",
            "revises": fact.revises if index else [],
            "corrects_text": fact.corrects_text if index else None,
            "time": fact.time if timed == index else untimed,
            "support_groups": [SupportGroupV12(quotes=[child])],
            "keywords": [word for word in fact.keywords if token_contained(word, text)],
        }))
    return children


def split_proposals(
    reply: ExtractOutputV12, context: ExtractionContext, *, agent: bool = True,
    model_review: bool = False,
) -> ExtractOutputV12:
    """Give each grounded clause its own position before name checks and admission.

    Args:
        reply: The extraction before any recorded checks.
        agent: Apply the agent's speaker repair before splitting.
        model_review: Permit paraphrases and translations only under model review.
        context: The same source view used for admission.

    Returns:
        A bounded reply for persistence and replay. Keep the original if expansion
        would displace a later fact or exceed a wire bound.
    """
    if len(reply.facts) >= MAX_UNIT_FACTS or reply.name_checks or reply.clause_groups:
        return reply
    facts: list[FactV12] = []
    groups: list[ClauseGroupV1] = []
    for index, fact in enumerate(reply.facts[:reply.supplement_from], start=1):
        source = _speaker_fact(fact, context) if agent else fact
        start = len(facts)
        facts.extend(_split_fact(source, context, model_review=model_review))
        if len(facts) > start + 1 and not fact.revises:
            groups.append(ClauseGroupV1(start=start, stop=len(facts)))
        if len(facts) + len(reply.facts) - index > MAX_UNIT_FACTS:
            return reply
    first = reply.supplement_from
    rollup = reply.rollup_from
    if first is not None:
        if rollup is not None:
            rollup += len(facts) - first
        tail = reply.facts[first:]
        first = len(facts)
        facts.extend(tail)
    if facts == reply.facts:
        return reply
    result = reply.model_copy(update={"facts": facts, "supplement_from": first,
                                      "rollup_from": rollup, "clause_groups": groups})
    return result if len(canonical_json(result)) <= OUTPUT_CANONICAL_CHARS else reply


def _question_grounded(
    position: int, fact: FactV12, groups: list[_Group], notes: _Notes,
) -> list[_Group]:
    """``no-question-support-v1``: a factual statement about the user drops each group in
    which no quote of a user message states something and no quote reports a tool or a
    document (`_reported`); one that the user asked, or whose subject is the assistant
    (`_ASSISTANT_SUBJECT`), keeps them.

    A group whose user quotes are only questions is dropped ``quote_question``, whatever
    other quotes it holds: an end-to-end test grounded "The user lives in Hangzhou" on
    the user's "我住在哪个城市？" and the assistant's echo "你住在杭州", so the user's
    question and the assistant's own reply stood as the user's words. A group quoting no
    authenticated-self message at all, only the assistant's or another speaker's
    text, is dropped ``quote_unstated``: what the assistant said stays Evidence, readable and
    searchable as the assistant's, but never stands as the user's statement. A tool result or
    a document still grounds what it reports beside the user's question (an example:
    "周五有什么安排？" and the calendar's "Friday 15:00 dentist appointment")."""
    if (not refers_to_user(fact) or _reports_question(fact.statement)
            or _ASSISTANT_SUBJECT.match(fact.statement)):
        return groups
    kept: list[_Group] = []
    for group in groups:
        if any(_reported(quote) for quote in group.quotes):
            kept.append(group)
            continue
        own = [quote.text for quote in group.quotes
               if quote.source.attribution.authenticated_self]
        rule: GroupRule | None = (
            "quote_unstated" if not own else "quote_question" if only_questions(own) else None)
        if rule is not None:
            notes.groups.append(GroupNoteV1(position=position, group=group.index, rule=rule))
        else:
            kept.append(group)
    return kept


def _user_states(quote: _Quote) -> bool:
    """Whether a user quote lies in a clause of its message that states something, being
    no question and asking the agent nothing (`agent_provenance.requests_agent`). Clauses
    are read whole, so "Sasha is in Oslo" quoted from "Can you check whether Sasha is in
    Oslo?" states nothing, and "lq-codex 服务器" from "帮我连一下 lq-codex 服务器" asks."""
    text = quote.source.text
    for start, end in sentences(text):
        if end <= quote.char_start or start >= quote.char_end:
            continue
        cursor = start
        for piece in _CLAUSE_BREAK.split(text[start:end]):
            low = text.find(piece, cursor, end) if piece else cursor
            low = cursor if low < 0 else low
            high = low + len(piece)
            cursor = high
            if (piece.strip() and high > quote.char_start and low < quote.char_end
                    and not requests_agent(piece) and not is_question(piece)):
                return True
    return False


def _agents_words(quote: _Quote) -> bool:
    """Whether a quote in an AI agent's session is the agent's or a tool's: the assistant's or
    a tool's words, or a tool result or a document."""
    return (not quote.source.attribution.authenticated_self
            and (quote.source.role in (MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL)
                 or _reported(quote)))


def _cut(texts: Iterable[str]) -> tuple[list[str], list[str]]:
    """The sentences of some quotes that are questions, and the others."""
    asked: list[str] = []
    stated: list[str] = []
    for text in texts:
        for start, end in sentences(text):
            (asked if is_question(text[start:end]) else stated).append(text[start:end])
    return asked, stated


def _rests_on_agent(group: _Group, statement: str) -> bool:
    """Whether a memory rests on what an AI agent or a tool said (`_agents_words`) rather than
    on the question that somebody's words answer.

    The agent's words alone carry nothing, not even as a question ("Did you know Max moved to
    Porto?"). Beside other words, a quote that ends in a question may state something before it:
    the memory rests on that when it takes a word from there that neither the questions nor the
    other words hold. "Max moved to Porto. Shall I look for flats?" and "Yes, please." tell
    nothing of Max; "Congratulations! Which city are you moving to?" and "Porto." tell of the
    move. A quote that only reports carries nothing either, so there what the user states
    (`_user_states`) must hold every word of the memory by itself."""
    agent = [quote for quote in group.quotes if _agents_words(quote)]
    others = [quote for quote in group.quotes if not _agents_words(quote)]
    if not agent or not others:
        return bool(agent)
    told = clause_words(statement)
    if not all(is_question(quote.text) for quote in agent):
        own = _cut([quote.text for quote in others if _user_states(quote)])[1]
        return not told or not told <= clause_words(" ".join(own))
    asked, stated = _cut([quote.text for quote in agent])
    return bool((told & clause_words(" ".join(stated))) - clause_words(
        " ".join([*asked, *(quote.text for quote in others)])))


def _personal_anchors(fact: FactV12, context: ExtractionContext,
                      declarations: _Declarations) -> bool:
    """Whether a fact's own anchors make it personal memory in a coding host's session.

    It is when an anchor other than the user is a person or an animal (its declared or
    stored type, `forgotten_names.kind_of`): "Adrian moved to Oslo last month.". Otherwise
    the user must be an anchor, and each other anchor personal: an entity already in the
    catalog, or a new one the reply declares as the user's (``owner``, "my red bike"). A
    new thing nobody owns ("A server is named lq-codex.", "The staging server is down.")
    is the work's, and so is a fact with neither the user nor a person or animal."""
    users = False
    others = True
    for handle in fact.anchors:
        if handle == USER:
            users = True
            continue
        new = declarations.raw_new.get(handle)
        if new is not None:
            kind = kind_of(new.descriptor, new.type)
            owned = new.owner == USER
        else:
            entry = context.catalog.entry(handle)
            if entry is None:
                others = False
                continue
            kind = kind_of("", entry.entity_type)
            owned = True
        if kind.person or kind.animal:
            return True
        others = others and owned
    return users and others


def _supported_detail(statement: str, groups: Sequence[_Group], context: ExtractionContext,
                      parsed: _Ranges) -> _Said:
    """Check a forgotten owner or name against the quotes. An action attributed to the
    user needs a source that does not assign it to someone else. A fact cannot fill
    a gap like "there" with a name known only from a forgotten fact
    ("no"). A name in the other script than the quotes ("Hangzhou" of a Chinese message) is
    "unread": their words cannot show whether they give it.

    A whole name counts, never a fragment shared with another place, and no date or word
    that merely opens a sentence. What the extractor could read supports it: the quotes, this
    unit's messages outside a request, the names of the catalog and the selected memories.
    """
    if not context.forgotten:
        return "yes"
    # The late-message check uses this module's question test.
    from quotemem.ingestion.late_message import assigned_to_user

    if all(q.source.role == "user" and assigned_to_user(
            context.forgotten, statement, q.source.text, q.char_start, q.char_end)
           for group in groups for q in group.quotes):
        return "no"

    def named(text: str) -> set[frozenset[str]]:
        given = {fold(word) for word in name_words(text)}
        return {unit for unit in name_units(text) if unit & given}

    names = named(statement)
    if not names:
        return "yes"
    names &= {unit for text in context.forgotten for unit in named(text)}
    if not names:
        return "yes"
    readable = [q.text for group in groups for q in group.quotes]
    for source in context.sources:
        if source.fresh and source.role not in (MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL):
            start = 0
            for low, high in sorted(parsed.get(source.source_id, ())):
                readable.append(source.text[start:low])
                start = max(start, high)
            readable.append(source.text[start:])
    for entry in context.catalog.entries:
        readable.extend((*entry.speaker_names, *(row.name for row in entry.names + entry.labels)))
    readable.extend(memory.version.snapshot.statement for memory in context.memories)
    words = [set(sparse_terms(text)) for text in readable]
    lacking = [name for name in names if not any(name <= found for found in words)]
    quoted = " ".join(q.text for group in groups for q in group.quotes)
    if not lacking:
        return "yes"
    return "unread" if all(other_script(" ".join(name), quoted) for name in lacking) else "no"


def _agent_grounded(
    position: int, fact: FactV12, groups: list[_Group], context: ExtractionContext,
    declarations: _Declarations, notes: _Notes,
) -> list[_Group]:
    """``agent-provenance-v1`` (`quotemem.ingestion.agent_provenance`): in an AI agent's
    session (``<host>:<session>``), drop each group that rests on what the agent or a tool
    said (`_rests_on_agent`); the agent's question beside the user's answer still stands.

    In a coding host's session the talk is about the work: a fact stands only when its own
    anchors make it personal (`_personal_anchors`), and each group also needs a user quote
    whose clause states something (`_user_states`). A fact about a server, a build or a
    repository is dropped, and so is every group of a statement about the agent or the
    host (`agent_provenance.about_agent`). Each dropped group is noted ``quote_unstated``: what
    the agent said, and the user's requests to it, stay Evidence, readable as such, but
    never stand as a memory. Any other session is left as it was."""
    host = session_host(context.unit.session_id)
    if host is None:
        return groups
    coding = coding_host(host)
    work = coding and (about_agent(fact.statement)
                       or not _personal_anchors(fact, context, declarations))
    kept: list[_Group] = []
    for group in groups:
        if work or _rests_on_agent(group, fact.statement) or (coding and not any(
                quote.source.attribution.authenticated_self and _user_states(quote)
                for quote in group.quotes)):
            notes.groups.append(GroupNoteV1(position=position, group=group.index,
                                            rule="quote_unstated"))
        else:
            kept.append(group)
    return kept

def _secret(fact: FactV12, declarations: _Declarations) -> bool:
    """Whether a recognized credential appears in what the fact would store:
    its statement, keywords, naming names, ``corrects_text`` (its proposal keeps it) or
    an anchored declaration."""
    texts = [fact.statement, *fact.keywords, *(naming.name for naming in fact.naming)]
    if fact.corrects_text is not None:
        texts.append(fact.corrects_text)
    for handle in fact.anchors:
        declaration = declarations.raw_new.get(handle)
        if declaration is not None:
            texts.extend(
                text for text in (declaration.name, declaration.descriptor, declaration.type)
                if text is not None
            )
    return any(contains_recognized_credential(text.encode("utf-8")) for text in texts)


def _credentials_finding(fact: FactV12) -> bool:
    """Whether a finding of the model, valid or not, says ``credentials``.

    The extractor recognizes a credential in any language; the signatures of
    `contains_recognized_credential` cover only listed forms.
    """
    return any(finding.category == "credentials" for finding in fact.sensitivity)


def _user_unattested(
    fact: FactV12, statement: str, groups: Sequence[_Group], context: ExtractionContext,
) -> bool:
    """``user_unattested``: the fact refers to the user, who does not support it.

    A fact refers to the user when the ``user`` handle is among its anchors (the
    first 8 distinct handles, as the anchor rows keep them) or its statement
    uses a wording for the user (`uses_user_wording`). It is refused when
    no rendered source of the unit is authenticated self, or when its
    statement uses that wording and no admitted group quotes an authenticated-self
    source: the user never said it. With such a quote the wording is the
    user's own, and the fact keeps the anchors the extraction gave it, the user among
    them or not: a fact about someone the user names by their tie to the user ("the
    user's cousin") is about that person. A ``user`` anchor of a statement without
    that wording in a unit that has a self source keeps the ``self_not_proven``
    degradation.
    """
    anchored = _user_anchored(fact)
    worded = uses_user_wording(statement)
    if not anchored and not worded:
        return False
    if not any(source.attribution.authenticated_self for source in context.sources):
        return True
    return worded and not _self_proven(groups)


def _self_proven(groups: Sequence[_Group]) -> bool:
    return any(
        quote.source.attribution.authenticated_self for group in groups for quote in group.quotes
    )


def _choice(entry: CatalogEntry) -> EntityChoiceV1:
    if entry.kind == USER:
        return UserChoiceV1(kind="user")
    if entry.participant_key is not None and entry.route in ("participant", "label"):
        return ParticipantChoiceV1(
            kind="participant", participant_key=entry.participant_key, entity_id=entry.entity_id,
        )
    if entry.entity_id is None:
        raise ValueError("A catalog entity without an id is a participant")
    return ExistingChoiceV1(
        kind="existing", entity_id=entry.entity_id,
        via="sdk" if entry.route == "sdk" else "catalog",
    )


def _speaker_candidates(
    mention: str | None, context: ExtractionContext,
) -> list[str | LocalKeyRefV1]:
    """Catalog entities whose names or speaker names equal a mention (``self_not_proven``)."""
    if mention is None or not (norm := name_norm(mention)):
        return []
    found: list[str | LocalKeyRefV1] = [
        entry.entity_id for entry in context.catalog.entries
        if entry.entity_id is not None and (
            any(row.name_norm == norm for row in entry.names)
            or any(name_norm(name) == norm for name in entry.speaker_names)
        )
    ]
    return found[:MAX_REFERENT_CANDIDATES]


@dataclass(frozen=True, slots=True)
class _Anchors:
    choices: tuple[EntityChoiceV1, ...]
    handles: tuple[str | None, ...]
    referents: tuple[str, ...] = ()


def _referent(handle: str, declarations: _Declarations) -> str | None:
    """What a secondary anchor that admission leaves out declared: an unresolved referent's
    mention, or a masked new entity's name or description, as `_degraded` reads them for a
    primary."""
    found = declarations.unresolved.get(handle) or declarations.masked_unresolved.get(handle)
    if found is not None:
        return found.mention
    declaration = declarations.masked_new.get(handle) or declarations.raw_new.get(handle)
    if declaration is None:
        return None
    return _mention(declaration.name) or _mention(declaration.descriptor)


def _anchors(
    position: int, fact: FactV12, groups: Sequence[_Group], context: ExtractionContext,
    declarations: _Declarations, notes: _Notes, *, names_rules: bool = False,
) -> _Anchors:
    """Resolve the fact's anchors (anchor rows, identity checks).

    An unresolved primary whose mention writes a name (`written_name`: "Jhon", "Bela", "jhon";
    no pronoun, description or Han name) that one of its candidates bears, or spells a letter
    or two off (`_held_apart`), is kept as written (reason ``as_written``, anchor note
    ``as_written``): review stores the fact on an entity of its own, never on a stored one with
    a similar name.
    """
    seen: set[str] = set()
    slots: list[tuple[int, str]] = []
    for index, handle in enumerate(fact.anchors):
        if handle in seen:
            notes.note_anchor(position, index, "duplicate")
        elif len(slots) == MAX_ANCHORS:
            notes.note_anchor(position, index, "anchor_bound")
        else:
            seen.add(handle)
            slots.append((index, handle))

    def has_label(handle: str) -> bool:
        entity = declarations.new[handle]
        if entity.name is not None or token_contained(entity.descriptor, fact.statement):
            return True
        # A descriptive declaration can still give a name. Require the
        # naming, declaration and user's own evidence to agree on it.
        if len(fact.naming) != 1:
            return False
        entry, = fact.naming
        return (entry.entity == handle and entry.name_kind == NAME
                and declarations.raw_new[handle].called == entry.name and is_name(entry.name)
                and token_contained(entry.name, fact.statement)
                and token_contained(entry.name, entity.descriptor)
                and name_located(
                    entry.name, [q.text for group in groups for q in group.quotes
                                 if q.source.attribution.authenticated_self]))

    # A masked or unlabelled subject goes last when the fact has another
    # anchor, where it is dropped as any masked secondary.
    bare = declarations.unlabelled | {
        handle for _, handle in slots if names_rules and handle in declarations.new
        and not has_label(handle)}
    if any(handle not in bare for _, handle in slots):
        slots = [*(slot for slot in slots if slot[1] not in bare),
                 *(slot for slot in slots if slot[1] in bare)]
    elif names_rules and slots and _self_proven(groups):
        # Only things that are no subject ("The user climbed 黄山." anchored to the mountain
        # alone): the fact is the user's, who told it, and the things stay words in it.
        referents: list[str] = []
        for index, handle in slots:
            notes.note_anchor(position, index, "declaration_invalid")
            if (referent := _referent(handle, declarations)) is not None:
                referents.append(referent)
        return _Anchors((UserChoiceV1(kind="user"),), (USER,), tuple(dict.fromkeys(referents)))
    if not slots:
        # A fact without any anchor degrades like an unknown primary handle.
        notes.note_anchor(position, 0, "handle_unknown")
        return _Anchors((_degraded("handle_unknown", "", groups, context, declarations),), (None,))
    proven = _self_proven(groups)
    choices: list[EntityChoiceV1] = []
    handles: list[str | None] = []
    referents: list[str] = []
    for slot, (index, handle) in enumerate(slots):
        primary = slot == 0
        rule: AnchorRule | None = None
        choice: EntityChoiceV1 | None = None
        entry = context.catalog.entry(handle)
        if handle in bare and handle in declarations.new:
            rule = "declaration_invalid"
        elif handle in declarations.new:
            choice = declarations.new[handle]
        elif handle in declarations.unresolved:
            choice = declarations.unresolved[handle]
            rule = None if primary else "secondary_unresolved"
            if primary and (written := _written_apart(choice, context)) is not None:
                # The mention keeps only the name when its first name word is another
                # ("meine Katze Maxx": "Maxx", not the noun "Katze"), so every later reading of
                # it (``written_names.written_name``) finds that name.
                update: dict[str, object] = {"reason": "as_written"}
                if written_name(choice.mention) != written:
                    update["mention"] = written
                choice = choice.model_copy(update=update)
                notes.note_anchor(position, index, "as_written")
        elif handle in declarations.masked_new or handle in declarations.masked_unresolved:
            rule = "declaration_invalid"
        elif handle in NEW_ENTITY_HANDLES or handle in UNRESOLVED_HANDLES:
            rule = "declaration_missing"
        elif entry is None:
            rule = "handle_unknown"
        elif entry.kind == USER and not proven:
            rule = "self_not_proven"
        else:
            choice = _choice(entry)
        if rule is not None and not primary:
            notes.note_anchor(position, index, rule)
            if (referent := _referent(handle, declarations)) is not None:
                referents.append(referent)
            continue
        if rule is not None:
            notes.note_anchor(position, index, rule)
            choice = _degraded(rule, handle, groups, context, declarations)
            handle = None
        assert choice is not None
        choices.append(choice)
        handles.append(handle)
    conflict = _binding_conflict(groups, context, choices)
    if conflict is not None and choices[0].kind != "unresolved":
        notes.note_anchor(position, slots[0][0], "anchor_conflict")
        choices[0], handles[0] = conflict, None
    return _Anchors(tuple(choices), tuple(handles), tuple(dict.fromkeys(referents)))


def _written_apart(choice: UnresolvedChoiceV1, context: ExtractionContext) -> str | None:
    """The name an unresolved mention writes that keeps it as written (`_held_apart`), or None:
    the mention's name (``written_name``) when a candidate bears it or spells it a letter or two
    off, else the first other capitalised name word of the mention that does ("meine Katze
    Maxx" beside the cat Max: German writes the noun "Katze" capitalised too)."""
    first = written_name(choice.mention)
    for word in dict.fromkeys((first, *name_words(choice.mention or ""))):
        if word is not None and _held_apart(choice, word, context):
            return word
    return None


def _held_apart(choice: UnresolvedChoiceV1, written: str, context: ExtractionContext) -> bool:
    """Whether an unresolved mention that writes the name ``written`` is kept as written: one
    of its candidates is a stored entity the catalog lists with a name that ``written`` is, or
    spells a letter or two off (`writes_near`: "Jhon" for John, "John" between two Johns): one
    of its readable or former names, or a name its context quotes bind to that entity
    (`_known_words`: "John" of "John is a chef.").

    That candidate is the one the fact is held apart from, and the proposal records its id and
    the mention: a forget of everything about it, by a name, a tie or ``written``, reaches the
    fact through them (``service/forget_statement``'s ``_held_due``). A mention without
    such a candidate is refused ``identity_unresolved`` before review, as in the other modes.
    """
    for candidate in choice.candidates:
        if not isinstance(candidate, str) or candidate == USER:
            continue
        handle = context.catalog.handle_of(candidate)
        entry = None if handle is None else context.catalog.entry(handle)
        if entry is None or entry.kind == USER:
            continue
        _names, words, told = _known_words(entry, context)
        if writes_near(written, words | told | _former(entry)[1]):
            return True
    return False


def _first_person_self(anchors: _Anchors, groups: Sequence[_Group]) -> _Anchors:
    """Admit an unresolved first-person primary as the user (``user-role-v1``).

    Only when the mention is a singular first-person form, every quote lies in the
    authenticated user's own turns and no other anchor already names the user: then
    "我" can only be that user (``first_person.first_person``).
    """
    primary = anchors.choices[0]
    if not isinstance(primary, UnresolvedChoiceV1) or not first_person(primary.mention):
        return anchors
    quotes = [quote for group in groups for quote in group.quotes]
    if not quotes or not all(quote.source.attribution.authenticated_self for quote in quotes):
        return anchors
    if any(isinstance(choice, UserChoiceV1) for choice in anchors.choices[1:]):
        return anchors
    return _Anchors((UserChoiceV1(kind="user"), *anchors.choices[1:]), anchors.handles,
                    anchors.referents)


def _degraded(
    rule: AnchorRule, handle: str, groups: Sequence[_Group], context: ExtractionContext,
    declarations: _Declarations,
) -> UnresolvedChoiceV1:
    """The unresolved primary a failed anchor rule leaves."""
    if rule == "self_not_proven":
        attribution = groups[0].quotes[0].source.attribution
        mention = _mention(attribution.label or attribution.metadata_speaker)
        return UnresolvedChoiceV1(
            kind="unresolved", mention=mention, reason="insufficient_context",
            candidates=list(_speaker_candidates(mention, context)),
        )
    if rule == "declaration_invalid" and handle in declarations.masked_unresolved:
        return declarations.masked_unresolved[handle]
    if rule == "declaration_invalid":
        declaration = declarations.masked_new.get(handle) or declarations.raw_new[handle]
        return UnresolvedChoiceV1(
            kind="unresolved",
            mention=_mention(declaration.name) or _mention(declaration.descriptor),
            reason="insufficient_context", candidates=[],
        )
    return UnresolvedChoiceV1(
        kind="unresolved", mention=None, reason="insufficient_context", candidates=[],
    )


def _binding_conflict(
    groups: Sequence[_Group], context: ExtractionContext, choices: Sequence[EntityChoiceV1],
) -> UnresolvedChoiceV1 | None:
    """A quoted SDK binding whose entity the fact does not anchor."""
    anchored = {
        choice.entity_id for choice in choices
        if isinstance(choice, ExistingChoiceV1 | ParticipantChoiceV1) and choice.entity_id
    }
    conflicts: list[RenderedBinding] = []
    for group in groups:
        for quote in group.quotes:
            for span in quote.spans:
                conflicts.extend(
                    binding for binding in context.bindings
                    if binding.evidence_id == span.evidence_id
                    and binding.byte_start < span.byte_end and span.byte_start < binding.byte_end
                    and binding.entity_id not in anchored
                )
    if not conflicts:
        return None
    candidates: list[str | LocalKeyRefV1] = list(dict.fromkeys(
        binding.entity_id for binding in conflicts
    ))
    return UnresolvedChoiceV1(
        kind="unresolved", mention=_mention(conflicts[0].text), reason="insufficient_context",
        candidates=candidates[:MAX_REFERENT_CANDIDATES],
    )


def _time(
    position: int, fact: FactV12, memory_kind: MemoryKind, groups: Sequence[_Group],
    texts: _Texts, notes: _Notes, pipeline_version: str,
) -> tuple[AdmittedTime, bool]:
    """Apply the time rows and anchor validity; also return whether it was masked."""
    kind, text = fact.time.kind, fact.time.text
    if kind not in _TIME_KINDS or (kind == "none") != (text is None) or text is not None and (
        not text.strip() or len(text) > MAX_TIME_TEXT_CHARS
    ):
        notes.note_field(position, "time", None, "time_inconsistent")
        return NO_TIME, True
    if text is None:
        return NO_TIME, False
    cited = {
        quote.source.source_id: quote.source for group in groups for quote in group.quotes
    }
    anchoring = next(
        (source for source in cited.values() if texts.contains(text, (source.source_id,))), None,
    )
    if anchoring is None:
        notes.note_field(position, "time", None, "time_unlocated")
        return NO_TIME, True
    expression = SourceTimeExpressionV1(
        kind=cast(Literal["absolute", "relative"], kind), text=text.strip(),
    )
    window = resolve_time(
        expression, source_observed_at=anchoring.observed_at, pipeline_version=pipeline_version,
        utc_offset_minutes=anchoring.utc_offset_minutes,
    )
    valid_from, valid_to = window.validity(memory_kind)
    return AdmittedTime(
        expression, valid_from, valid_to, window.granularity, window.anchored_from,
    ), False


def _refer_back(
    admitted: Sequence[AdmittedFact], facts: Sequence[FactV12],
    located: Mapping[int, Sequence[_Group]], sources: Sequence[RenderedSource],
    pipeline_version: str,
) -> list[AdmittedFact]:
    """Date the facts whose time words only point back at another fact's (`referred_time`).

    The expression stays as the model gave it. Every fact of the reply has its own time
    first, so their order does not matter. A time the reply gives a fact that is not
    admitted, or that was masked, counts as read (`QuotedTime.shown`): it can only leave
    the reference unanchored. So does a reference quoted from several sources.

    Args:
        admitted: The admitted facts.
        facts: Every fact of the reply, by position.
        located: Each position's support groups: the admitted ones of an admitted fact, the
            located ones of any other.
        sources: The context's sources.
        pipeline_version: As for `resolve_time`.
    """
    def undated(fact: AdmittedFact) -> bool:
        return fact.time.granularity == "unanchored" and refers_back(fact.time.expression)

    if not any(undated(fact) for fact in admitted):
        return list(admitted)
    shown = {fact.position: fact.time.expression for fact in admitted}
    read: dict[str, list[QuotedTime]] = {}
    own: dict[int, list[tuple[RenderedSource, QuotedTime]]] = {}
    for position, fact in enumerate(facts):
        expression = shown.get(position)
        recorded = isinstance(expression, SourceTimeExpressionV1)
        if not isinstance(expression, SourceTimeExpressionV1):
            text = (fact.time.text or "").strip()
            if not 0 < len(text) <= MAX_TIME_TEXT_CHARS:
                continue
            expression = SourceTimeExpressionV1(
                kind="absolute" if fact.time.kind == "absolute" else "relative", text=text)
        ranges: dict[str, list[tuple[int, int]]] = {}
        for quote in (quote for group in located.get(position, ()) for quote in group.quotes):
            ranges.setdefault(quote.source.source_id, []).append(
                (quote.char_start, quote.char_end))
        for source in sources:
            if ranges and source.source_id not in ranges:
                continue
            time = QuotedTime(expression, tuple(ranges.get(source.source_id, [])), recorded)
            read.setdefault(source.source_id, []).append(time)
            own.setdefault(position, []).append((source, time))
    dated: list[AdmittedFact] = []
    for fact in admitted:
        if undated(fact):
            quoted = own.get(fact.position, ())
            window = None
            if len(quoted) == 1:
                (source, time), = quoted
                window = referred_time(
                    time, read[source.source_id], source.text,
                    [(part.rendered_char_start, part.rendered_char_end)
                     for part in source.masked.segments],
                    source_observed_at=source.observed_at, pipeline_version=pipeline_version,
                    utc_offset_minutes=source.utc_offset_minutes,
                )
            fact = replace(fact, time=replace(
                fact.time, anchored_from=AnchorV1(kind="unanchored", reference_undated=True),
            ) if window is None else AdmittedTime(
                fact.time.expression, *window.validity(fact.kind), window.granularity,
                window.anchored_from,
            ))
        dated.append(fact)
    return dated


def _own_words(name: str, statement: str, groups: Sequence[_Group]) -> bool:
    """Whether a name a fact gives the user is the user's to give: every support group
    writes it in a message the authenticated user wrote, and the statement gives it to the
    user, not to a group, an animal or a thing of the user's (`tie_of`'s subject). What
    someone else calls the user in their own message ("Hey, Noor!") names no one here, and
    neither does a name that stands alone in its clause (``own_name.own_quote``)."""
    tied = tie_of(statement)
    if tied is not None and name_norm(tied[0]) == name_norm(name) and tied[1] != "the user":
        return False
    return bool(groups) and all(any(
        quote.source.attribution.authenticated_self and name_located(name, [quote.text])
        and own_quote(quote.source.text, quote.char_start, quote.char_end, name)
        for quote in group.quotes) for group in groups)


def _self_named(statement: str, groups: Sequence[_Group]) -> str | None:
    """The name a statement gives the user and nothing else (``own_name.own_statement``),
    when the user's own messages write it in every support group (`_own_words`): "Noor" of
    "The user is named Noor." quoted from the user's "My name is Noor"; None for any other
    fact. The extraction wrote the statement; nothing here reads the message for a name."""
    tied = tie_of(statement)
    if tied is None or not own_statement(statement, tied[0]):
        return None
    return tied[0] if _own_words(tied[0], statement, groups) else None


def _own_naming(anchors: _Anchors, naming: Sequence[tuple[int, AdmittedNaming]]) -> (
        tuple[int, AdmittedNaming] | None):
    """The one name a fact about the user alone gives the user, with its index; None for any
    other fact. The extraction may label the new spelling of a correction ``former``; the
    name check reads which of the two names holds, so that label counts here too."""
    if anchors.handles != (USER,) or anchors.choices[0].kind != USER or len(naming) != 1:
        return None
    index, admitted = naming[0]
    return (index, admitted) if admitted.name_kind in (NAME, FORMER) else None


def _own_record(context: ExtractionContext, handle: str) -> str | None:
    """The name a context memory gives the user when it is a current record of the user's
    own name and nothing else (``own_name.own_statement``, about the user alone, one given
    name); None for any other memory."""
    memory = context.memory(handle)
    if memory is None or memory.origin == "earlier":
        return None
    snapshot = memory.version.snapshot
    given = [row for row in snapshot.naming if row.name_kind in GIVEN_KINDS]
    if (snapshot.anchors != (USER,) or len(given) != 1 or given[0].entity_id != USER
            or not own_statement(snapshot.statement, given[0].name)):
        return None
    return given[0].name


def _own_correction(
    position: int, fact: FactV12, statement: str, anchors: _Anchors,
    naming: Sequence[tuple[int, AdmittedNaming]], groups: Sequence[_Group],
    context: ExtractionContext,
) -> CheckItem | None:
    """The name check of a correction of the user's own name, else None.

    The fact gives the user one name (`_own_naming`; `_naming` kept it only for the user's
    own words) and its ``revises`` names exactly one stored memory, a current one that is
    the user's own naming of another name (``own_name.own_statement``, its one given name
    the user's). The check asks the two votes whether the new spelling renames the stored
    one; nothing but their certain ``renames`` ends the stored name (`admit`)."""
    own = _own_naming(anchors, naming)
    handles = list(dict.fromkeys(fact.revises))
    if own is None or len(handles) != 1:
        return None
    index, admitted = own
    # Only a fact that states nothing but the name is a correction of it: a fact that says
    # more ("The user, Noor, moved to Berlin.") is kept as it is, beside the stored name.
    if not names_only(statement, admitted.name):
        return None
    old = _own_record(context, handles[0])
    if (old is None or name_norm(old) == name_norm(admitted.name)
            or not _own_words(admitted.name, fact.statement, groups)):
        return None
    sentences, around = _said(groups)
    return CheckItem(position=position, slot=0, source="naming", index=index, handle=USER,
                     spelling=admitted.name, current=(old,), kind="person",
                     sentences=sentences, context=around)


def _naming(
    position: int, fact: FactV12, statement: str, anchors: _Anchors, groups: Sequence[_Group],
    context: ExtractionContext, notes: _Notes,
    proper: Mapping[str, tuple[str, ...]] | None = None, *, self_identity: bool = False,
) -> tuple[tuple[tuple[int, AdmittedNaming], ...], bool]:
    """Apply the naming rows; also return whether an annotation was masked. Each kept
    annotation comes with its index in the reply's ``naming``.

    ``proper`` (an ``agent`` release, `admit`) maps each new declaration the reply tags
    ``name_type`` proper to its names and ``called`` words (`_Declarations.called`): a fact
    anchoring it that gives it no name of its own gets the first its statement holds and a
    quote writes, as the reply had annotated it (an index past the reply's ``naming``): the
    checks a reply's annotation passes. So a proper name the extraction gave only in the
    declaration ("Karen"), or the "Lisa" its statements call a JacksonLisa, is a given name
    for review, the name checks, the catalog and forget alike.

    Under ``self_identity`` a name of the user is the user's own to give: an annotation on
    the user is kept only for a name the user's own messages write (`_own_words`), and a
    fact that is the user's own statement of their name (`_self_named`) gets the annotation
    when the reply gave none. That memory, with its quote and name row, is the record of the
    user's own name: a correction revises it and a forget takes it as any other."""
    quoted = [quote.text for group in groups for quote in group.quotes]
    kept: list[tuple[int, AdmittedNaming]] = []
    seen: set[tuple[int, str, str]] = set()
    for index, naming in enumerate(fact.naming):
        slot = next((
            slot for slot, handle in enumerate(anchors.handles)
            if handle == naming.entity and anchors.choices[slot].kind != "unresolved"
        ), None)
        in_quotes = name_located(naming.name, quoted)
        rule: FieldRule | None = None
        if index >= MAX_NAMING:
            rule = "naming_bound"
        elif naming.name_kind not in _NAME_KINDS or not is_name(naming.name):
            rule = "naming_invalid"
        elif slot is None:
            rule = "naming_not_anchor"
        elif not token_contained(naming.name, statement):
            rule = "naming_not_in_statement"
        elif naming.name_kind != "former" and not in_quotes:
            rule = "naming_unquoted"
        elif (self_identity and anchors.choices[slot].kind == USER
              and naming.name_kind in GIVEN_KINDS
              and not _own_words(naming.name, statement, groups)):
            rule = "naming_unquoted"
        elif naming.name_kind == "former" and not in_quotes and not _live_name(
            naming.name, naming.entity, context,
        ):
            rule = "naming_former_unknown"
        elif (slot, name_norm(naming.name), naming.name_kind) in seen:
            rule = "naming_duplicate"
        if rule is not None or slot is None:
            notes.note_field(position, "naming", index, rule or "naming_not_anchor")
            continue
        seen.add((slot, name_norm(naming.name), naming.name_kind))
        kept.append((index, AdmittedNaming(slot, naming.name, cast(NameKind, naming.name_kind))))
    masked = len(kept) < len(fact.naming)
    if (self_identity and anchors.handles == (USER,) and anchors.choices[0].kind == USER
            and not kept and (own := _self_named(statement, groups)) is not None):
        kept.append((len(fact.naming), AdmittedNaming(0, own, NAME)))
    named = {admitted.anchor_index for _index, admitted in kept}
    for slot, handle in enumerate(anchors.handles):
        name = next((word for word in (() if handle is None or proper is None else proper.get(
            handle, ())) if is_name(word) and token_contained(word, statement)
            and name_located(word, quoted)), None)
        if name is None or slot in named:
            continue
        if len(kept) == MAX_NAMING:
            masked = True  # The bound of the reply's own annotations holds for these too.
            break
        kept.append((len(fact.naming) + slot, AdmittedNaming(slot, name, "name")))
    return tuple(kept), masked


def _quoted_names(entry: CatalogEntry, context: ExtractionContext) -> tuple[str, ...]:
    """Name words bound to this bearer in both the statement and its evidence."""
    if entry.entity_id is None:
        return ()
    found: dict[str, None] = {}
    for handle in entry.memories:
        memory = context.memory(handle)
        if memory is None:
            continue
        snapshot = memory.version.snapshot
        structure = structure_of(snapshot)
        if not isinstance(structure, MemoryStructureV1):
            continue
        for mention in mentions_of(structure, entry.entity_id):
            if (mention.basis in (ADMITTED_BASIS, NAMED_BASIS)
                    and resolve_hits(snapshot, mention.quotes)):
                for start, end in mention.statement:
                    for word in name_words(snapshot.statement[start:end]):
                        found[word] = None
    return tuple(found)


def _known_words(entry: CatalogEntry, context: ExtractionContext,
                 ) -> tuple[set[str], set[str], set[str]]:
    """A stored entity's names as the unit shows them: its readable names (``name`` and
    ``alias``) as whole folded names, their folded words, and the name words of the context
    memories whose quotes identify it by that name (`_quoted_names`)."""
    names = {row.name for row in entry.names if row.name_kind in ("name", "alias")}
    words = {fold(word) for name in names for word in latin_words(name)}
    told = {fold(word) for word in _quoted_names(entry, context)}
    return {name_norm(name) for name in names}, words, told


def _former(entry: CatalogEntry) -> tuple[set[str], set[str]]:
    """A stored entity's former names (``former``) as whole folded names and their folded
    words ("Max" of a cat renamed Maxx)."""
    names = {row.name for row in entry.names if row.name_kind == "former"}
    return {name_norm(name) for name in names}, {
        fold(word) for name in names for word in latin_words(name)}


def _given_names(reply: ExtractOutputV12) -> dict[str, frozenset[str]]:
    """By handle, the folded name words a reply gives someone: the name of each new entity it
    declares, and every name its facts' naming annotations give, whether admission keeps them
    or not."""
    found: dict[str, set[str]] = {}
    for declaration in reply.new_entities:
        if declaration.name is not None:
            found.setdefault(declaration.handle, set()).update(
                fold(word) for word in latin_words(declaration.name))
    for fact in reply.facts:
        for naming in fact.naming:
            found.setdefault(naming.entity, set()).update(
                fold(word) for word in latin_words(naming.name))
    return {handle: frozenset(words) for handle, words in found.items()}


def _others(slot: int, anchors: _Anchors, context: ExtractionContext,
            given: Mapping[str, frozenset[str]]) -> set[str]:
    """The folded name words a fact or its reply gives someone else the fact is about than the
    one at ``slot``, which no check reads as a spelling of that one's name.

    They are the name words of the fact's other anchors: a stored one's readable and former
    names, a new one's name, the name an unresolved mention writes, and that of a mention
    admission left out (`_Anchors.referents`); and every name the reply gives one of those other
    anchors anywhere in it (`_given_names`: "Cristina" of "her colleague Cristina" beside a
    friend Christina, "Hannah" of "Hanna's sister Hannah", when the fact is about the colleague
    or the sister too). A name the reply gives only someone the fact is not about counts not:
    "Hannah is visiting next week." anchored to the friend Hanna alone is checked, whoever the
    reply calls Hannah. The words a stored one's memories write never count: they name whoever
    those memories mention."""
    others = {handle for other, handle in enumerate(anchors.handles)
              if other != slot and handle is not None}
    found: set[str] = set()
    for other, (choice, handle) in enumerate(zip(anchors.choices, anchors.handles, strict=True)):
        if other == slot:
            continue
        entry = None if handle is None else context.catalog.entry(handle)
        if entry is not None:
            _readable, words, _told = _known_words(entry, context)
            found |= words | _former(entry)[1]
        elif isinstance(choice, NewEntityChoiceV1) and choice.name is not None:
            found |= {fold(word) for word in latin_words(choice.name)}
        elif isinstance(choice, UnresolvedChoiceV1) and (
                written := written_name(choice.mention)) is not None:
            found.add(fold(written))
    for mention in anchors.referents:
        if (written := written_name(mention)) is not None:
            found.add(fold(written))
    for handle, words in given.items():
        if handle in others:
            found |= words
    return found


def _stored_slot(anchors: _Anchors, slot: int, context: ExtractionContext) -> CatalogEntry | None:
    """The catalog entity a slot binds: a stored person, animal or thing the extraction chose
    from the catalog, never the user, a participant, a new or an unresolved one."""
    choice, handle = anchors.choices[slot], anchors.handles[slot]
    return None if handle is None else _stored_entry(context.catalog.entry(handle), choice)


def _stored_entry(entry: CatalogEntry | None, choice: EntityChoiceV1) -> CatalogEntry | None:
    """The catalog entry when ``choice`` takes it as a stored entity from the catalog."""
    if entry is None or not isinstance(choice, ExistingChoiceV1) or choice.via != "catalog":
        return None
    return entry if entry.kind == "entity" else None


def _current(entry: CatalogEntry, context: ExtractionContext, spelling: str,
             names: Set[str]) -> tuple[str, ...]:
    """What a check shows as a stored one's name: its readable names, else the name words its
    context memories write that ``spelling`` is near."""
    readable = [row.name for row in entry.names if row.name_kind in ("name", "alias")]
    if readable:
        return tuple(dict.fromkeys(readable))
    near = {fold(word) for word in latin_words(spelling)}
    found: dict[str, str] = {}
    for word in _quoted_names(entry, context):
        folded = fold(word)
        if folded in names and any(
                near_name(other, folded) or near_name(folded, other) or near_either(
                    other, folded) for other in near):
            found.setdefault(folded, word)
    return tuple(found.values())


def _said(groups: Sequence[_Group]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The user's own sentences a fact quotes, and the sentences just around them.

    Only quotes from a fresh source the authenticated user wrote count. The sentences are the
    ranges of the source's readable text (`request_sentences`) that overlap a quote, each once,
    in source order: at most `MAX_CHECK_SENTENCES` and `MAX_CHECK_CHARS` characters. The context
    is the `CONTEXT_BEFORE` sentences of the same source just before the first of them and the
    `CONTEXT_AFTER` just after the last, at most `MAX_CONTEXT_CHARS` characters. A sentence
    longer than what is left is cut, never dropped."""
    by_source: dict[str, tuple[RenderedSource, list[tuple[int, int]]]] = {}
    quoted: set[tuple[str, int, int]] = set()
    for group in groups:
        for quote in group.quotes:
            source = quote.source
            if not (source.fresh and source.attribution.authenticated_self):
                continue
            if source.source_id not in by_source:
                by_source[source.source_id] = (source, [
                    (start + low, start + high) for start, end in source.readable_ranges()
                    for low, high in request_sentences(source.text[start:end])])
            quoted |= {(source.source_id, low, high)
                       for low, high in by_source[source.source_id][1]
                       if low < quote.char_end and quote.char_start < high}
    if not quoted:
        return (), ()
    order = sorted(by_source, key=lambda source_id: int(source_id[1:]))
    chosen = sorted(quoted, key=lambda key: (order.index(key[0]), key[1]))

    def cut(keys: Iterable[tuple[str, int, int]], count: int, limit: int) -> tuple[str, ...]:
        texts: list[str] = []
        left = limit
        for source_id, low, high in list(keys)[:count]:
            piece = clip(by_source[source_id][0].text[low:high], end=left)
            if not piece:
                break
            texts.append(piece)
            left -= len(piece)
        return tuple(texts)

    first, last = chosen[0], chosen[-1]
    before = [(first[0], low, high) for low, high in by_source[first[0]][1]
              if high <= first[1] and (first[0], low, high) not in quoted][-CONTEXT_BEFORE:]
    after = [(last[0], low, high) for low, high in by_source[last[0]][1]
             if low >= last[2] and (last[0], low, high) not in quoted][:CONTEXT_AFTER]
    around = sorted({*before, *after}, key=lambda key: (order.index(key[0]), key[1]))
    return (cut(chosen, MAX_CHECK_SENTENCES, MAX_CHECK_CHARS),
            cut(around, CONTEXT_BEFORE + CONTEXT_AFTER, MAX_CONTEXT_CHARS))


def _check_items(
    position: int, statement: str, anchors: _Anchors,
    naming: Sequence[tuple[int, AdmittedNaming]], groups: Sequence[_Group],
    context: ExtractionContext, given: Mapping[str, frozenset[str]],
) -> list[CheckItem]:
    """The name checks a fact needs (``core/name_check.py``), in item order.

    A check has a slot bound to a stored catalog entity (`_stored_slot`). Its names are the
    entity's readable-name words, or with none its confirmed quoted names (`_known_words`).
    A naming annotation of the slot that is none of the entity's readable
    names and has a word that is none of those words but differs from one of them by a letter
    or two (``written_names.near_name``, either way) is a ``naming`` check, unless it gives as
    a former name one the entity already has as a former name; then each name word the
    statement writes (``written_names.name_words``) that spells one of those words a letter or
    two off (``written_names.near_either``: no pet form, no common given name) is a
    ``written`` check, unless it is one of the entity's names or former names, or the name of
    someone else the fact is about (`_others`: another anchor's name, a new one's name, a name
    the reply gives another anchor). Each spelling of a slot is checked once; an annotation
    goes first. A whole variant both quoted and written can supply a final check after the
    Latin words. ``given`` is `_given_names` of the reply."""
    items: list[CheckItem] = []
    seen: set[tuple[int, str]] = set()
    said: tuple[tuple[str, ...], tuple[str, ...]] | None = None

    def add(slot: int, source: Literal["naming", "written"], index: int, entry: CatalogEntry,
            spelling: str, names: Set[str]) -> None:
        nonlocal said
        if said is None:
            said = _said(groups)
        seen.add((slot, fold(spelling)))
        items.append(CheckItem(
            position=position, slot=slot, source=source, index=index, handle=entry.handle,
            spelling=spelling, current=_current(entry, context, spelling, names),
            kind=entry.entity_type, sentences=said[0], context=said[1]))

    for index, admitted in naming:
        entry = _stored_slot(anchors, admitted.anchor_index, context)
        if entry is None or (admitted.anchor_index, fold(admitted.name)) in seen:
            continue
        readable, words, told = _known_words(entry, context)
        known = words or told
        new = [fold(word) for word in latin_words(admitted.name)]
        if (name_norm(admitted.name) in readable or (
                admitted.name_kind == FORMER and name_norm(admitted.name) in _former(entry)[0])):
            continue
        if spelling_variant(admitted.name, (row.name for row in entry.names)) or any(
                near_name(word, other) or near_name(other, word)
                for word in new if word not in known for other in known):
            add(admitted.anchor_index, "naming", index, entry, admitted.name, known)
    written = list(dict.fromkeys(name_words(statement)))
    for slot in range(len(anchors.choices)):
        entry = _stored_slot(anchors, slot, context)
        if entry is None:
            continue
        _readable, words, told = _known_words(entry, context)
        known = words or told
        excluded = known | _former(entry)[1] | _others(slot, anchors, context, given)
        for index, word in enumerate(written):
            folded = fold(word)
            if (slot, folded) in seen or folded in excluded:
                continue
            # A name inferred from an earlier quote also needs a written
            # counterpart in this fact. Capitalisation of a summary is not one.
            if not words and not any(token_contained(word, q.text)
                                     for group in groups for q in group.quotes):
                continue
            if any(near_either(folded, other) for other in known):
                add(slot, "written", index, entry, word, known)
        # A catalog binding can bypass new-entity nomination. Offer the quoted spelling
        # to the same check only when no other named anchor could account for it.
        if slot == 0 and not anchors.referents and all(
                handle == USER for handle in anchors.handles[1:]):
            variant = stated_variant(
                statement, (row.name for row in entry.names),
                (q.text for group in groups for q in group.quotes
                 if q.source.fresh and q.source.attribution.authenticated_self))
            if variant and len(written) < MAX_REPLY_FACTS and (slot, fold(variant)) not in seen:
                add(slot, "written", len(written), entry, variant, known)
    return items


_REFERS: Final[Answer] = ("mention", "high")
"""A check certain the user only refers to the stored one by the spelling."""


def _offered(statement: str, anchors: _Anchors, groups: Sequence[_Group],
             context: ExtractionContext) -> _Anchors | None:
    """The anchors of a fact about the user alone with one stored entity added that the fact
    may mean by a near spelling of its name, else None.

    The extraction may write a stored one's name a letter or two off and anchor the fact to the
    user alone ("Mjke lent the user his drill." beside the friend Mike), so no check ever reads
    the spelling and the fact is tied to no one. A fact whose anchors are all the user and whose
    statement writes a capitalised name word (`name_words`) that the user's own quoted sentences
    write too, that is no word of any name the catalog lists (a stored one's names, the name
    words its memories write, a speaker's names) and that spells the names of exactly one stored
    catalog entity a letter or two off (``written_names.near_either``), offers that entity as a
    further anchor. The name check then reads the spelling as for any anchor (`_check_items`),
    and `_kept_offer` keeps or drops the offer by its answer. A statement that states nothing but
    the spelling as a name (`names_only`) offers nothing."""
    if not anchors.handles or any(
            handle != USER for handle in anchors.handles) or len(anchors.handles) >= MAX_ANCHORS:
        return None
    quoted = [quote.text for group in groups for quote in group.quotes
              if quote.source.fresh and quote.source.attribution.authenticated_self]
    listed: set[str] = set()
    stored: list[tuple[CatalogEntry, EntityChoiceV1, set[str]]] = []
    for entry in context.catalog.entries:
        _readable, words, told = _known_words(entry, context)
        listed |= words | told | _former(entry)[1] | {
            fold(word) for name in entry.speaker_names for word in latin_words(name)}
        choice = _choice(entry)
        if _stored_entry(entry, choice) is not None:
            stored.append((entry, choice, words or told))
    spellings = [fold(word) for word in dict.fromkeys(name_words(statement))
                 if fold(word) not in listed and not names_only(statement, word)
                 and any(token_contained(word, text) for text in quoted)]
    near = [(entry, choice) for entry, choice, known in stored
            if any(near_either(spelling, other) for spelling in spellings for other in known)]
    if len(near) != 1:
        return None
    ((entry, choice),) = near
    return _Anchors((*anchors.choices, choice), (*anchors.handles, entry.handle),
                    anchors.referents)


def _kept_offer(anchors: _Anchors, items: Sequence[CheckItem],
                checks: Mapping[tuple[int, int, str, int], NameCheckEntryV3],
                ) -> tuple[_Anchors, list[CheckItem]]:
    """The anchors and checks of a fact with an offered entity (`_offered`, the last anchor)
    after its check. The extraction gave the spelling to no one, so the offer stays only when
    every check of it is certain the spelling means that one: a binding answer
    (``name_check.binds``), which keeps the fact with them (`_name_checks`), or a certain
    ``mention``, which keeps it apart from them, as written, linked to them. Any other answer,
    an unsure one or a failed call included, takes the offer back with its checks: the fact
    stays the user's alone, as extracted ("The user studied in Lyon." beside a friend Leon)."""
    slot = len(anchors.handles) - 1
    offered = [item for item in items if item.slot == slot]
    rest = [item for item in items if item.slot != slot]

    def means(item: CheckItem) -> bool:
        entry = checks.get(item.key)
        answer = entry.answer if entry is not None else UNAVAILABLE
        return answer == _REFERS or binds(*answer, item.source, alias=False, former=False)

    if offered and all(means(item) for item in offered):
        return anchors, list(items)
    return _Anchors(anchors.choices[:slot], anchors.handles[:slot], anchors.referents), rest


def _quoted_correction(item: CheckItem, statement: str, groups: Sequence[_Group]) -> bool:
    """Do a fresh user quote and the statement agree about the change?"""
    change = descriptor_change(statement)
    if (change and change.new == item.spelling and change.old in item.current
            and (change.naming or names_only(statement, change.new))):
        old_name = change.old
    elif (len(item.current) == 1 and change_cue(statement)
          and names_only(statement, item.spelling) and token_contained(item.current[0], statement)):
        old_name = item.current[0]
    else:
        return False
    for group in groups:
        for quote in group.quotes:
            if not (quote.source.fresh and quote.source.attribution.authenticated_self):
                continue
            text = quote.text
            new = exact_name_spans(item.spelling, text)
            old = exact_name_spans(old_name, text)
            if len(new) != 1 or len(old) != 1:
                continue
            if new[0][1] <= old[0][0]:
                if not negated(text[:new[0][0]]) and negated(text[new[0][1]:old[0][0]]):
                    return True
            elif (old[0][1] <= new[0][0] and change_cue(statement) and not negated(text)
                  and gives_name(text[old[0][1]:], item.spelling, initial=True)):
                return True
    return False


def _name_checks(
    position: int, fact: FactV12, statement: str, anchors: _Anchors,
    naming: Sequence[tuple[int, AdmittedNaming]], items: Sequence[CheckItem],
    checks: Mapping[tuple[int, int, str, int], NameCheckEntryV3], notes: _Notes,
    context: ExtractionContext, given: Mapping[str, frozenset[str]], groups: Sequence[_Group],
) -> tuple[_Anchors, tuple[AdmittedNaming, ...]] | None:
    """Apply a fact's name checks (`_check_items`) by their answers; None refuses the fact.

    An answer is the two votes' (``core/name_check.combine``): certain only when both votes give
    one verdict, certain; a ``renames`` or ``past_name`` vote whose own current name says the
    names the other way round is unsure (``core/name_check.directed``), and so is such an answer
    that the extraction's own annotations of the slot say the other way round
    (``core/name_check.with_annotations``: the spelling given as a former name beside
    ``renames``; the spelling given as a name or a nickname, or the stored name as a former
    one, beside ``past_name``). A reversed former label can go to review if the user quote,
    statement and both votes agree on the correction (`_quoted_correction`).
    A slot with a check stays bound to its stored entity only when
    one of its checks binds (``core/name_check.binds``: a certain ``renames``; a certain
    ``also_called`` of a name the statement writes or that the extraction gave as a nickname;
    a certain ``past_name`` of a name the statement writes or that the extraction gave as a
    former name). An annotation a check covers is kept on a certain ``renames``, as a nickname
    on a certain ``also_called`` and as a former name on a certain ``past_name``; every other one
    is dropped (``naming_spelling``), so a spelling renames no one and never becomes a former
    name the check did not read as one. A slot that stays bound while one of its checked
    annotations is dropped, or while no check binds it (a fact that names that one as stored,
    below), also drops the annotations giving as a former name a name its entity bears now
    (``naming_spelling``): without a new name they would end the name it has.
    A slot no check binds is never kept, whichever of the fact's anchors it is. A fact that
    states nothing but the checked name of that very one (`names_only`) is refused when its
    check is certain the user gave the name as no name that one has or had
    (``core/name_check.refuses``: both votes ``mention``, or both ``other``, certain), never on a
    certain ``past_name``, and never when the name is someone else's: one of the fact's naming
    annotations gives it to another of its anchors, the reply gives it to anyone else, the
    statement gives it to someone of theirs ("Hanna's sister is named Hannah.", `_of_another`),
    or both votes are certain the name is no name of theirs (``other``) and the statement gives
    it to someone of anyone but the user ("The user's neighbor's kitten is named Maxx." beside
    the cat Max, `_owned_elsewhere`).
    A fact that states more than the name, writes one of the stored one's current names as
    stored, and whose checks of the slot all read their spellings as no name of theirs
    (``other`` or ``mention``, certain or not) stays bound without the spellings' annotations,
    unless the extraction gives one of those spellings to that one as a name or a nickname.
    Any other fact is stored on an entity of its own, held apart from the stored one (an
    unresolved mention kept ``as_written`` whose one candidate is that entity, as written; its
    slot's annotations are dropped)."""
    if not items:
        return anchors, tuple(admitted for _index, admitted in naming)
    by_spelling = {(item.slot, fold(item.spelling)): item for item in items}

    def kinds(kind: str) -> set[tuple[int, str]]:
        return {(admitted.anchor_index, fold(admitted.name)) for _index, admitted in naming
                if admitted.name_kind == kind}

    aliased, formers = kinds("alias"), kinds(FORMER)
    named = {(admitted.anchor_index, fold(admitted.name)) for _index, admitted in naming}

    def answer(item: CheckItem) -> Answer:
        # The extraction's own annotations of the slot, admitted or not: an answer that reads
        # the names the other way round from them is unsure (``name_check.with_annotations``).
        own = anchors.handles[item.slot]
        rows = [(name_norm(row.name), row.name_kind) for row in fact.naming if row.entity == own]
        stored = {name_norm(name) for name in item.current}
        entry = checks.get(item.key)
        # A reversed former label need not split a correction. Keep the
        # binding for review only if both votes and the quoted denial agree.
        if (entry and entry.answer == ("renames", "high") and item.source == "naming"
                and (item.slot, fold(item.spelling)) in formers
                and _quoted_correction(item, statement, groups)):
            return entry.answer
        return with_annotations(entry.answer if entry is not None else UNAVAILABLE,
                                {kind for name, kind in rows if name == name_norm(item.spelling)},
                                {kind for name, kind in rows if name in stored})

    def names_another(item: CheckItem) -> bool:
        return any(spelling == fold(item.spelling) and slot != item.slot
                   for slot, spelling in named)

    def given_elsewhere(item: CheckItem) -> bool:
        words = {fold(word) for word in latin_words(item.spelling)}
        own = anchors.handles[item.slot]
        return bool(words) and any(words <= found for handle, found in given.items()
                                   if handle != own)

    def refused(item: CheckItem) -> bool:
        if (not names_only(statement, item.spelling) or names_another(item)
                or given_elsewhere(item) or _of_another(statement, item.spelling, item.current)):
            return False
        verdict, confidence = answer(item)
        if confidence == "high" and (verdict == "past_name" or (
                verdict == "other" and _owned_elsewhere(statement, item.spelling))):
            return False
        return refuses(verdict, confidence)

    def named_as_stored(slot: int) -> bool:
        # The fact writes one of the stored one's current names as it is stored, and every
        # check of the slot reads its spelling as no name of theirs, nor does the extraction give
        # it to them as a name or a nickname: the fact is about them, with the spelling's
        # annotations dropped ("The vet's form has Max's name as Maxx.").
        found = [item for item in items if item.slot == slot]
        own = anchors.handles[slot]
        for item in found:
            if answer(item)[0] not in ("other", "mention") or names_only(
                    statement, item.spelling) or any(
                        row.entity == own and row.name_kind in GIVEN_KINDS
                        and name_norm(row.name) == name_norm(item.spelling)
                        for row in fact.naming):
                return False
        return any(token_contained(name, statement) for item in found for name in item.current)

    slots = {item.slot for item in items}
    bound = {item.slot for item in items if binds(
        *answer(item), item.source, alias=(item.slot, fold(item.spelling)) in aliased,
        former=(item.slot, fold(item.spelling)) in formers)}
    for slot in sorted(slots - bound):
        if any(refused(item) for item in items if item.slot == slot):
            return None
    staying = {slot for slot in slots - bound if named_as_stored(slot)}
    apart = sorted(slots - bound - staying)
    kept: list[tuple[int, AdmittedNaming]] = []
    dropped: set[int] = set()
    for index, admitted in naming:
        item = by_spelling.get((admitted.anchor_index, fold(admitted.name)))
        if item is not None:
            verdict, confidence = answer(item)
            if confidence == "high" and admitted.anchor_index not in apart and (
                    verdict == "renames"
                    or (verdict == "also_called" and admitted.name_kind == "alias")
                    or (verdict == "past_name" and admitted.name_kind == FORMER)):
                if item.source == "naming" and item.index == index and (
                    entry := checks.get(item.key)
                ) is not None:
                    currents: set[Current] = {
                        vote.current for vote in entry.votes if vote.current is not None
                    }
                    current: Current = next(iter(currents)) if len(currents) == 1 else "unsure"
                    admitted = replace(admitted, check=verdict, check_current=current)
                    # A reversed former label reaches here only on agreement
                    # between the quote, the statement and both name checks.
                    # Carry the directed pair into fidelity review together.
                    if verdict == "renames" and admitted.name_kind == FORMER:
                        admitted = replace(admitted, name_kind=NAME)
                        if len(naming) == 1 and len(item.current) == 1:
                            old = AdmittedNaming(item.slot, item.current[0], FORMER)
                            kept.extend(((index, admitted), (index, old)))
                            continue
                kept.append((index, admitted))
            else:
                notes.note_field(position, "naming", index, "naming_spelling")
                dropped.add(admitted.anchor_index)
            continue
        if admitted.anchor_index in apart:
            # The entity of its own the slot becomes has no name.
            notes.note_field(position, "naming", index, "naming_not_anchor")
            continue
        kept.append((index, admitted))
    bearing = {slot: {row.name_norm for row in entry.names if row.name_kind in GIVEN_KINDS}
               for slot in (dropped | staying) - set(apart)
               if (entry := _stored_slot(anchors, slot, context)) is not None}
    for index, admitted in list(kept):
        if admitted.name_kind == FORMER and name_norm(admitted.name) in bearing.get(
                admitted.anchor_index, set[str]()):
            # "Maxx, not Max" with "Maxx" dropped: "Max" as a former name would end the name
            # the stored one has with nothing in its place.
            notes.note_field(position, "naming", index, "naming_spelling")
            kept.remove((index, admitted))
    if not apart:
        return anchors, tuple(admitted for _index, admitted in kept)
    choices = list(anchors.choices)
    for slot in apart:
        choice = choices[slot]
        assert isinstance(choice, ExistingChoiceV1)
        spelling = next(item.spelling for item in items if item.slot == slot)
        choices[slot] = UnresolvedChoiceV1(kind="unresolved", mention=spelling, reason="as_written",
                                           candidates=[choice.entity_id])
        if (handle := cast(str, anchors.handles[slot])) in fact.anchors:
            # An offered anchor (`_offered`) has no index among the reply's anchors.
            notes.note_anchor(position, fact.anchors.index(handle), "as_written")
    return _Anchors(tuple(choices), anchors.handles, anchors.referents), tuple(
        admitted for _index, admitted in kept)


_ONLY_TAIL: Final = (r"(?:\s+now)?(?:\s*[,，]?\s*\(?(?:not|rather\s+than|instead\s+of|不是|不叫)\s*"
                     r"[\"'“‘]?[^\s,.;:!?)，。]+[\"'”’]?\)?)?\s*[.!。！]?")
_ONLY_NAMES: Final = (
    r"(?P<who>[^,;，；]+?)\s+(?:is|was|are|were)\s+(?:(?:also|actually|really|now|in\s+fact)\s+)?"
    r"(?:named|called|nicknamed|spelled|spelt|known\s+as|referred\s+to\s+as)\s+"
    r"[\"'“‘]?{w}[\"'”’]?" + _ONLY_TAIL,
    r"(?P<who>[^,;，；]+?)['’]s?\s+(?:(?:real|actual|correct|new|full)\s+)?name\s+is\s+"
    r"(?:(?:actually|really|now|also)\s+)?[\"'“‘]?{w}[\"'”’]?" + _ONLY_TAIL,
    r"(?P<who>[^,;，；]+?)\s+(?:goes|go)\s+by\s+[\"'“‘]?{w}[\"'”’]?" + _ONLY_TAIL,
    r"(?P<who>[^,;，；]+?)\s+is\s+{w}" + _ONLY_TAIL,
    r"(?P<who>[^,;，；]*?)(?:叫|名叫|叫做|名字是|名字叫|名为|改名为|改名叫|改叫)\s*{w}"
    + _ONLY_TAIL,
)
"""Statements that state nothing but a name ``{w}`` of someone (`names_only`)."""
_CLAUSE_WORDS: Final = re.compile(r"\b(?:and|who|which|that|but|because|after|before|when)\b",
                                  re.IGNORECASE)


def names_only(statement: str, name: str) -> bool:
    """Whether a statement states nothing but ``name`` as someone's name: "The user's cat is
    named Maxx, not Max.", "The user's cat Max is also called Maxx.", "Maxx is the user's
    cat." (`tied_name`, `naming_value`), "用户的猫叫Maxx。"; not "The user's brother Tom, also
    called Tommy, got promoted.", whose fact is more than the name."""
    tied = tied_name(statement)
    values = (tied[1] if tied else None, naming_value(statement))
    if any(value and name_norm(value) == name_norm(name) for value in values) or qualified_role(
            statement, name):
        return True
    escaped = r"\s+".join(re.escape(word) for word in name.split())
    bounded = rf"(?<![A-Za-zß-ɏ]){escaped}(?![A-Za-zß-ɏ])"
    for pattern in _ONLY_NAMES:
        match = re.fullmatch(pattern.format(w=bounded), statement.strip(), re.IGNORECASE)
        if match is not None and _CLAUSE_WORDS.search(match["who"]) is None:
            return True
    return False


_LATIN_OWNER: Final = (r"(?<![A-Za-zß-ɏ])(?:{owners})['’]s?\s+"
                       r"(?!(?:[^\W\d_]+\s+){{0,2}}?(?:nick)?names?\b)[^\W\d_]")
_HAN_OWNER: Final = r"(?:{owners})\s*的(?![^\W\d_]{{0,2}}?(?:名字|名|号|称))[^\W\d_]"
"""A possessive whose owner is one of ``{owners}`` and that ties someone to them ("Hanna's
sister", "Hanna的妹妹"); not one that gives a name ("Max's name", "Max's real name", "Max的名字",
"Max的小名")."""


def _of_another(statement: str, name: str, current: Sequence[str]) -> bool:
    """Whether a statement giving ``name`` ties it to someone through the one checked: a
    possessive whose owner is one of that one's current names (``current``) or a word of one
    ("The user's friend Hanna's sister is named Hannah.", "Hanna的妹妹叫Hannah。", "Max's
    littermate is called Maxx." give the name to Hanna's sister or Max's littermate). A
    possessive of anyone else ties no one: "The user's family's dog is named Maxx.",
    "用户家的狗叫Maxx。" and "用户养的狗叫Maxx。" give Maxx to the dog. Such a statement is never
    refused for the one it is anchored to."""
    owners = {owner for found in current for owner in (found, *latin_words(found))
              if owner.strip() and fold(owner) != fold(name)}
    if not owners:
        return False
    alternation = "|".join(re.escape(owner) for owner in sorted(owners, key=len, reverse=True))
    bounded = rf"(?<![A-Za-zß-ɏ]){re.escape(name)}(?![A-Za-zß-ɏ])"
    rest = re.sub(bounded, " ", statement, flags=re.IGNORECASE)
    pattern = "|".join((_LATIN_OWNER.format(owners=alternation),
                        _HAN_OWNER.format(owners=alternation)))
    return re.search(pattern, rest, re.IGNORECASE) is not None


_USER_POSSESSIVE: Final = re.compile(r"\b(?:the\s+)?user['’]s\b|\bmy\b|用户的|我的",
                                     re.IGNORECASE)
"""The user's own possessive ("The user's cat", "用户的猫")."""
_RELATION: Final = re.compile(
    r"[^\W\d_]['’]s?\s+(?!(?:[^\W\d_]+\s+){0,2}?(?:nick)?names?\b)[^\W\d_]"
    r"|的(?![^\W\d_]{0,2}?(?:名字|名|号|称))[^\W\d_]", re.IGNORECASE)
"""A possessive that ties someone to another one ("the neighbor's kitten", "Hanna的妹妹"); not
one that gives a name ("Max's name", "the cat's real name", "猫的名字", "猫的小名")."""


def _owned_elsewhere(statement: str, name: str) -> bool:
    """Whether a statement giving ``name`` gives it to someone of anyone but the user, through
    a possessive other than the user's own: "The user's neighbor's kitten is named Maxx." gives
    Maxx to the neighbor's kitten; "The user's cat is named Maxx." and "The user's cat's name is
    Maxx." give it to the cat. Read only when both votes of the check are certain the name is
    none the stored one has or had (``other``)."""
    bounded = rf"(?<![A-Za-zß-ɏ]){re.escape(name)}(?![A-Za-zß-ɏ])"
    rest = _USER_POSSESSIVE.sub(" ", re.sub(bounded, " ", statement, flags=re.IGNORECASE))
    return _RELATION.search(rest) is not None


def _live_name(name: str, handle: str, context: ExtractionContext) -> bool:
    entry = context.catalog.entry(handle)
    return entry is not None and any(row.name_norm == name_norm(name) for row in entry.names)


def _alias_fact(
    fact: FactV12, naming: Sequence[AdmittedNaming], anchors: _Anchors,
    groups: Sequence[_Group], context: ExtractionContext,
) -> FactV12 | None:
    """Give the fact only admitted anchors/names and already located source quotes."""
    names: dict[str, list[str]] = {}
    validated: list[NamingV12] = []
    for slot, handle in enumerate(anchors.handles):
        if handle is None or anchors.choices[slot].kind == "unresolved":
            continue
        entry = context.catalog.entry(handle)
        names[handle] = [] if entry is None else [
            *(row.name for row in entry.names), *entry.speaker_names,
        ]
        choice = anchors.choices[slot]
        if isinstance(choice, NewEntityChoiceV1) and choice.name is not None:
            names[handle].append(choice.name)
        if handle == USER:
            names[handle].extend(("I", "my", "the user"))
        for item in naming:
            if item.anchor_index == slot:
                validated.append(NamingV12(
                    entity=handle, name=item.name, name_kind=item.name_kind,
                ))
        # A model-invented former annotation cannot become a readable former
        # name. A source-written subject can still ground the alias's anchor
        # when the minimal quote omitted that subject and the declaration used
        # the nickname instead (the original field refusal remains recorded).
        names[handle].extend(
            item.name for item in fact.naming
            if isinstance(choice, NewEntityChoiceV1)
            and item.entity == handle and item.name_kind == "former" and is_name(item.name)
            and token_contained(item.name, fact.statement)
            and name_located(item.name, [quote.source.text
                                        for group in groups for quote in group.quotes])
        )
    return normalize_alias_fact(
        fact.model_copy(update={"naming": validated}), names=names,
        quoted=[(quote.source.masked, quote.char_start, quote.char_end)
                for group in groups for quote in group.quotes],
    )


def _revises(position: int, fact: FactV12, context: ExtractionContext, notes: _Notes) -> (
    tuple[RevisedMemory, ...]
):
    kept: list[RevisedMemory] = []
    seen: set[str] = set()
    for index, handle in enumerate(fact.revises):
        memory = context.memory(handle)
        if memory is None:
            notes.note_field(position, "revises", index, "revises_unknown")
        elif handle in seen:
            notes.note_field(position, "revises", index, "revises_duplicate")
        elif len(kept) == MAX_REVISES:
            notes.note_field(position, "revises", index, "revises_bound")
        else:
            seen.add(handle)
            kept.append(RevisedMemory(
                memory.memory_id, memory.version.revision_id, memory.origin == "earlier",
            ))
    return tuple(kept)


def _corrects_text(position: int, fact: FactV12, notes: _Notes) -> str | None:
    if fact.corrects_text is None:
        return None
    text = " ".join(unicodedata.normalize("NFC", fact.corrects_text).split())
    if not 1 <= len(text) <= MAX_CORRECTS_TEXT_CHARS:
        notes.note_field(position, "corrects_text", None, "corrects_text_invalid")
        return None
    return text


def _keywords(position: int, fact: FactV12, notes: _Notes) -> tuple[str, ...]:
    kept: dict[str, str] = {}
    for index, keyword in enumerate(fact.keywords):
        text = keyword.strip()
        if not 1 <= len(text) <= MAX_KEYWORD_CHARS or not any(char.isalnum() for char in text):
            notes.note_field(position, "keywords", index, "keyword_invalid")
            continue
        key = unicodedata.normalize("NFKC", text).casefold()
        if key in kept:
            continue
        if len(kept) == MAX_KEYWORDS:
            notes.note_field(position, "keywords", index, "keyword_bound")
            continue
        kept[key] = text
    return tuple(kept.values())


_SOURCE_SCRIPT_RESERVE: Final = 8


def _source_script_keywords(
    keywords: tuple[str, ...], anchors: tuple[EntityChoiceV1, ...],
    declarations: _Declarations, groups: Sequence[_Group],
) -> tuple[str, ...]:
    """Keep quote terms searchable when admission dropped an unlocated declared name.

    No term identifies or names an entity. Only the fact's admitted, located
    quotes contribute non-Latin terms from Search's own tokenizer. Shorter
    quotes come first. When model keywords occupy the eight reserved slots,
    multi-character terms precede single characters within each quote; otherwise
    the source term order is unchanged. Up to eight source-only terms reserve
    room within the existing keyword bound. Model terms also present in those
    quotes take priority over other model terms, retaining their original relative
    order. A credential-bearing
    quote contributes nothing.
    """
    if not any(
        choice.kind == "new" and choice.name is None
        and declarations.raw_new[choice.local_key].name is not None
        for choice in anchors
    ):
        return keywords
    model = {unicodedata.normalize("NFKC", word).casefold(): word for word in keywords}
    quoted_terms: dict[str, str] = {}
    quoted = sorted((quote.text for group in groups for quote in group.quotes), key=len)
    prioritize = len(model) > MAX_KEYWORDS - _SOURCE_SCRIPT_RESERVE
    for text in quoted:
        if contains_recognized_credential(text.encode("utf-8")):
            continue
        terms = sparse_terms(text)
        if prioritize:
            terms = tuple(sorted(terms, key=lambda word: len(word) == 1))
        for term in terms:
            if len(term) <= MAX_KEYWORD_CHARS and any(
                char.isalpha() and "LATIN" not in unicodedata.name(char, "") for char in term
            ):
                quoted_terms.setdefault(term, term)
            if len(quoted_terms) == MAX_KEYWORDS:
                break
        if len(quoted_terms) == MAX_KEYWORDS:
            break
    generated = [term for term in quoted_terms if term not in model]
    reserved = min(_SOURCE_SCRIPT_RESERVE, len(generated))
    model_limit = MAX_KEYWORDS - reserved
    prioritized = [key for key in model if key in quoted_terms]
    prioritized.extend(key for key in model if key not in quoted_terms)
    selected = set(prioritized[:model_limit])
    kept = {key: word for key, word in model.items() if key in selected}
    for term in generated:
        if len(kept) == MAX_KEYWORDS:
            break
        kept[term] = term
    return tuple(kept.values())


@dataclass(frozen=True, slots=True)
class _Findings:
    """The model's sensitivity findings: valid ones and dropped indices."""

    categories: frozenset[SensitivityClass]
    quotes: tuple[str, ...]
    invalid: tuple[int, ...]


def _findings(fact: FactV12) -> _Findings:
    """Keep valid findings; an invalid one is dropped and forces ``restricted``."""
    categories: set[SensitivityClass] = set()
    quotes: list[str] = []
    invalid: list[int] = []
    for index, finding in enumerate(fact.sensitivity):
        if (
            index >= MAX_SENSITIVITY_FINDINGS or finding.category not in _CATEGORIES
            or not finding.quote.strip() or len(finding.quote) > MAX_QUOTE_CHARS
        ):
            invalid.append(index)
            continue
        categories.add(cast(SensitivityClass, finding.category))
        quotes.append(finding.quote)
    return _Findings(frozenset(categories), tuple(quotes), tuple(invalid))


def _evidence(context: ExtractionContext) -> dict[str, EvidenceRecord]:
    return {
        part.object_id: part for source in context.sources for part in source.run.parts
    }


def _origin(kinds: set[str]) -> Origin:
    """The fact's origin: all cited Evidence tool results or all documents, else inference."""
    if kinds == {"tool_result"}:
        return "tool_output"
    if kinds == {"document"}:
        return "external_document"
    return "agent_inference"


_NAMING_FORM = re.compile(r"^(?P<descriptor>[^,;:]+?) is (?:named|called) "
                          r"(?P<name>[^,.;:]+)\.$")
"""A naming fact's statement: ``<descriptor> is named <name>.``"""
_RESTATED_FORM = re.compile(r"^(?P<name>[^,.;:]+?) is (?P<descriptor>[^,;:]+)\.$")
"""A statement that only gives a named entity a descriptor: ``<name> is <descriptor>.``"""


def _naming_restatement_key(fact: AdmittedFact, descriptor: str, name: str) -> str:
    """The identity a naming fact shares with the restatement of its descriptor."""
    return canonical_json([
        name_norm(descriptor), name_norm(name), fact.kind,
        sorted(canonical_json(choice.model_dump(mode="json")) for choice in fact.anchors),
        sorted((memory.memory_id, memory.revision_id) for memory in fact.revises),
        fact.corrects_text,
    ])


def _naming_key(fact: AdmittedFact) -> str | None:
    """The key of a naming fact whose statement gives its one name after its descriptor."""
    match = _NAMING_FORM.match(fact.statement)
    if match is None or [name_norm(naming.name) for naming in fact.naming
                         if naming.name_kind == "name"] != [name_norm(match["name"])]:
        return None
    return _naming_restatement_key(fact, match["descriptor"], match["name"])


def _restatement_key(fact: AdmittedFact) -> str | None:
    """The key of a fact without naming that only says the named entity is the descriptor
    a naming fact names it by (``<name> is <descriptor>.``)."""
    match = None if (fact.naming or fact.time.expression.kind != "none"
                     or "time_unlocated" in fact.concerns) else (
        _RESTATED_FORM.match(fact.statement)
    )
    return None if match is None else _naming_restatement_key(
        fact, match["descriptor"], match["name"])


def _duplicate_key(fact: AdmittedFact) -> str:
    """The ``duplicate_in_reply`` identity: everything but the support."""
    return canonical_json([
        fact.statement_digest, fact.kind, fact.anchors[0].model_dump(mode="json"),
        sorted(canonical_json(choice.model_dump(mode="json")) for choice in fact.anchors[1:]),
        sorted((memory.memory_id, memory.revision_id) for memory in fact.revises),
        fact.corrects_text,
    ])


def _handle_name(handle: str, context: ExtractionContext, texts: _Texts,
                 declarations: _Declarations, reply: ExtractOutputV12) -> str | None:
    """Read an issued reference using the same names and evidence the extractor saw."""
    entry = context.catalog.entry(handle)
    if entry is not None:
        names = {row.name for row in entry.names if row.name_kind == NAME}
        if not names:
            names = set(entry.speaker_names) or {row.name for row in entry.labels}
        if len(names) == 1:
            return next(iter(names))
        # When the catalog gives conflicting names, a linked statement
        # can still identify its subject. Require the entity's own label
        # both in that statement and in the readable sources. Never infer
        # a name from the first capitalized word or the catalog order.
        labels = {row.name for key in entry.memories
                  if (memory := context.memory(key)) is not None
                  and memory.version.anchors == (entry.entity_id,)
                  for row in memory.version.snapshot.naming
                  if row.entity_id == entry.entity_id and row.name_kind == DESCRIPTIVE
                  and texts.contains(row.name)}
        if len(labels) == 1:
            return next(iter(labels))
        if not names:
            names = {row.name for row in entry.names if row.name_kind in GIVEN_KINDS}
            if len(names) == 1:
                return next(iter(names))
    elif (choice := declarations.new.get(handle)) is not None:
        if choice.name:
            return choice.name
    else:
        return None
    # The extractor can give a previously unnamed entity its name in
    # this same reply. Require a located naming quote.
    given = {n.name for item in reply.facts if handle in item.anchors
             for n in item.naming if n.entity == handle and n.name_kind in GIVEN_KINDS
             and is_name(n.name) and (token_contained(n.name, item.statement) or any(
                 m.group() == handle for m in entity_handle_spans(item.statement)))
             if any(name_located(n.name, [q.text for q in group.quotes])
                    for group in _groups(0, item, context, _Notes()))}
    return next(iter(given)) if len(given) == 1 else None


def _resolve_handles(fact: FactV12, groups: Sequence[_Group], issued: Set[str],
                     name_of: Callable[[str], str | None]) -> FactV12 | None:
    """Resolve references in the fact's public text. A quoted code is literal.

    Work on a copy so the raw provider reply and its binding stay exact.
    The ordinary admission rules still check the resulting names, lengths,
    sensitivity, time and source support.
    """
    fields = [fact.statement, *fact.keywords, *(n.name for n in fact.naming),
              fact.time.text or "", fact.corrects_text or ""]
    found = {m.group() for text in fields for m in entity_handle_spans(text)} & issued
    if not found:
        return fact
    literal = {m.group() for group in groups for quote in group.quotes
               for m in entity_handle_spans(quote.text)}
    names: dict[str, str] = {}
    for handle in sorted(found - literal):
        name = name_of(handle)
        if not name or any(m.group() in issued for m in entity_handle_spans(name)):
            return None
        names[handle] = name
    if not names:
        return fact

    def render(text: str) -> str:
        pieces: list[str] = []
        start = 0
        for match in entity_handle_spans(text):
            if match.group() in names:
                pieces.extend((text[start:match.start()], names[match.group()]))
                start = match.end()
        return "".join((*pieces, text[start:]))

    return fact.model_copy(update={
        "statement": render(fact.statement), "keywords": [render(k) for k in fact.keywords],
        "naming": [n.model_copy(update={"name": render(n.name)}) for n in fact.naming],
        "time": fact.time.model_copy(update={"text": fact.time.text and render(fact.time.text)}),
        "corrects_text": fact.corrects_text and render(fact.corrects_text),
    })


def admit(
    reply: ExtractOutputV12, context: ExtractionContext, profile: Profile, *,
    pipeline_version: str, implied_health_rule: bool = False, self_identity: bool = False,
    question_support_rule: bool = False, plain_corrections: bool = False,
    names_rules: bool = False, model_review: bool = True,
    replayed_requests: frozenset[tuple[int, int]] = frozenset(),
) -> Admission:
    """Admit one structurally valid extract-v12 reply against its frozen context.

    Args:
        reply (ExtractOutputV12): The verbatim reply, already decoded.
        context (ExtractionContext): The unit's frozen context.
        profile (Profile): ``product`` refuses facts with credentials and stores
            every memory ``restricted``; ``bench`` admits them ``restricted``.
        pipeline_version (str): The owner policy's extraction pipeline, which
            anchors each fact's time expression (``resolve_time``).
        implied_health_rule (bool): The owner policy's supplement rule asks for implied
            health statements (``IMPLIED_HEALTH_RULES``). A supplement fact in that form
            (`implied_health`) must then name a health class and quote no forget
            request, and it may name a health class that only its copied quote
            implies; it is stored with origin ``implied_health``. Any other supplement
            statement marked "(implied by:" is refused. The extraction call's own
            facts keep the floor whatever they say.
        self_identity (bool): The owner policy has the ``user-role-v1`` self-identity rule
            (``core/extraction_policy.SelfIdentityRule``): an unresolved primary whose mention is
            a singular first-person form and whose every quote lies in the authenticated
            user's own turns is admitted as the user.
        question_support_rule (bool): The owner policy's quote grounding rule is
            ``no-question-support-v1`` (`_question_grounded`).
        model_review: Whether a reader can check a paraphrase against a reduced quote.
        plain_corrections (bool): The owner policy is an ``agent`` release
            (``extraction_policy.agent_release``): an admitted fact keeps no
            ``corrects_text``. A plugin batch states the value it replaces in its own
            sources, so the extractor's ``corrects_text`` names no memory; the fact then
            waited ``correction_target_unresolved``, lost its review to an
            ``external_only`` fault, or was refused ``source_fidelity_incomplete`` for an
            earlier value its quote does not state: five Adds of sixteen lost "The user
            lives in Xiamen now.". ``revises`` still names the stored
            memories a correction changes, and the judge still relates the fact to every
            head nomination issues.
        names_rules (bool): The owner policy is an ``agent`` release whose names rules hold
            (``extraction_policy.agent_release``): a new entity of a type that is no
            subject's (`not_a_subject`), or a nameless one whose descriptor is no label
            (`unlabelled`), is masked: a fact keeps its other anchors, the first of them
            primary, or the user who told it. The spelling rules hold in every mode: a fact
            that gives a stored one a name a letter or two off one of its names, or writes
            their name that way, needs a name check (`_check_items`, listed in
            ``check_items``), and the reply's recorded votes (``ExtractOutputV12.name_checks``)
            decide whether the name is kept,
            whether the fact stays with that stored one, is refused, or is kept apart from
            them (`_name_checks`); a check the reply records no answer for is
            ``unavailable``, and records that are not exactly the checks the reply needs set
            ``check_mismatch``. An unresolved primary that writes a name one of its candidates
            bears, or spells a letter or two off, is kept as written (`_anchors`,
            `_held_apart`). Issued handles in text are resolved under either policy.
        replayed_requests (frozenset[tuple[int, int]]): The (position, group) pairs a stored
            record dropped as a request, which a replay drops again: the request parse that
            dropped them (``ExtractionContext.request_parses``) is not asked again.

    Returns:
        Admission: The admitted and refused positions and the admission record.

    Raises:
        ExtractionRefused: ``no_fresh_source`` when the reply has facts but the
            context renders no fresh source.
        ValueError: If a fact's time is resolved under a pipeline that is not current.
    """
    if reply.facts and not any(source.fresh for source in context.sources):
        raise ExtractionRefused("no_fresh_source", "Extraction reply has facts but no fresh source")
    notes = _Notes()
    texts = _Texts.of(context.sources)
    if names_rules:
        reply = _separate_bearers(reply, context)
    declarations = _declarations(reply, context, texts, notes, names_rules=names_rules)
    # A declared name the reply tags proper is a given name (`_naming`); agent releases only.
    proper = {handle: declarations.called[handle] for handle in declarations.new
              if names_rules and declarations.called.get(handle)
              and declarations.raw_new[handle].name_type == PROPER}
    evidence = _evidence(context)
    located: dict[int, Sequence[_Group]] = {}
    supports: dict[int, Sequence[_Group]] = {}
    admitted: list[AdmittedFact] = []
    refused: list[RefusedFact] = []
    start = reply.supplement_from
    rollup = len(reply.facts) if reply.rollup_from is None else reply.rollup_from
    implied: set[int] = set()

    def refuse(position: int, rule: FactRule) -> None:
        notes.facts.append(FactNoteV1(position=position, rule=rule))
        refused.append(RefusedFact(position, rule, REFUSALS[rule]))

    items: list[CheckItem] = []
    checks, recorded = _recorded_checks(reply)
    given = _given_names(reply)
    issued = {e.handle for e in context.catalog.entries} | {
        e.handle for e in (*reply.new_entities, *reply.unresolved_referents)}
    resolved: dict[str, str | None] = {}

    def name_of(handle: str) -> str | None:
        if handle not in resolved:
            resolved[handle] = _handle_name(handle, context, texts, declarations, reply)
        return resolved[handle]

    requested = question_support_rule and _requested(context)
    asking = requested or (question_support_rule and _asks_to_forget(context))
    parsed = _parse_requests(context)
    # A recorded request is not support in any mode, even one that permits questions.
    parse_asking = any(parsed.values()) or bool(replayed_requests)
    asked = _asked_numbers(context) if asking else set[str]()
    if parse_asking:
        # A settled request may follow the correction and lack a lexical request cue.
        for source in context.sources:
            if source.fresh and source.attribution.authenticated_self:
                for low, high in parsed.get(source.source_id, ()):
                    if any(start < low < end <= high
                           for start, end in request_sentences(source.text)):
                        asked.update(_numbers(source.text[low:high]))
    asked_names = _asked_names(context, parsed) if asking or parse_asking else set[str]()
    asks_said = _asks_said(context, parsed) if asked or asked_names else []
    starts = {position: split.start for split in reply.clause_groups
              for position in range(split.start, split.stop)}
    for position, fact in enumerate(reply.facts):
        groups = located[position] = _groups(position, fact, context, notes)
        if question_support_rule:
            fact = _dated_change(fact, groups, context, pipeline_version)
            fact = _leading_change(fact, groups, context)
        fact = _without_asked_values(fact, asked, asked_names, asks_said)
        if not fact.statement.strip():
            refuse(position, "statement_invalid")
            continue
        ranges = _parse_requests(context, fact.statement) if parse_asking else parsed
        if question_support_rule or parse_asking:
            grounded = _request_grounded(position, fact, groups, notes,
                                         asking=asking or parse_asking, requested=requested,
                                         commands=parsed, parsed=ranges, replayed=replayed_requests)
            if groups and not grounded:
                if _lost_beside(groups, context):
                    refuse(position, "no_valid_group")
                continue
            if grounded and ranges:
                # A different support group may still stand on its own.
                support: list[str] = []
                independent: list[_Group] = []
                for group in grounded:
                    if outside := _outside_target(group, fact.statement, context.request_parses):
                        independent.append(group)
                        support.extend(outside)
                    else:
                        notes.groups.append(GroupNoteV1(position=position, group=group.index,
                                                        rule="quote_request"))
                grounded = independent
                if not grounded:
                    if _lost_beside(groups, context):
                        refuse(position, "no_valid_group")
                    continue
                claim = _independent_claim(fact, groups, support, ranges, context,
                                           model_review=model_review)
                if claim is not None and any(group.cut for group in grounded) and not (
                        clause_words(claim[0].statement) <= clause_words(" ".join(support))):
                    # Only a reader can tell that the words left of its quote give the fact.
                    claim = claim[0], True
                if claim is None or (claim[1] and not question_support_rule):
                    # What the person told is not saved, and the Add says so. Its sentence
                    # stays readable. Only the agent policy sends a claim to the judge.
                    notes.groups.extend(GroupNoteV1(position=position, group=g.index,
                                                    rule="quote_request") for g in grounded)
                    refuse(position, "no_valid_group")
                    continue
                fact, judged = claim
                if judged:
                    starts.setdefault(position, position)
            groups = (_question_grounded(position, fact, grounded, notes)
                      if question_support_rule else grounded)
        if groups:
            groups = _agent_grounded(position, fact, groups, context, declarations, notes)
            if not groups:
                # An AI agent's report or a request to it: no memory, and no item refused.
                continue
        if not groups:
            refuse(position, "no_valid_group")
            continue
        rendered = _resolve_handles(fact, groups, issued, name_of)
        if rendered is None:
            refuse(position, "statement_invalid")
            continue
        fact = rendered
        detail = _supported_detail(fact.statement, groups, context, ranges)
        if detail == "no" or (detail == "unread" and not question_support_rule):
            notes.groups.extend(GroupNoteV1(position=position, group=group.index,
                                            rule="quote_unstated") for group in groups)
            refuse(position, "no_valid_group")
            continue
        if detail == "unread":
            starts.setdefault(position, position)
        try:
            statement = canonical_statement(fact.statement)
        except ValueError:
            refuse(position, "statement_invalid")
            continue
        if fact.kind not in _KINDS:
            refuse(position, "kind_invalid")
            continue
        kind = cast(MemoryKind, fact.kind)
        if len(canonical_json(fact)) > PROVIDER_PROPOSAL_CANONICAL_CHARS:
            refuse(position, "fact_bound")
            continue
        secret = _secret(fact, declarations)
        if profile == "product" and (secret or _credentials_finding(fact)):
            refuse(position, "secret")
            continue
        findings = _findings(fact)
        quoted = [quote.text for group in groups for quote in group.quotes]
        statement_classes = classify([statement])
        stated = statement_classes & PROTECTED_CLASSES
        sourced = classify(quoted) | classify(
            quote for quote in findings.quotes if texts.contains(quote)
        )
        if (implied_health_rule and start is not None and start <= position < rollup
                and _IMPLIED_MARK in statement):
            # Only a grounded implied health statement stands; any other "implied by"
            # inference of the supplement (a preference read off a forget request) is none.
            if not (implied_health(statement, quoted)
                    and _implied_grounded(statement, stated, quoted)):
                refuse(position, "sensitive_inference")
                continue
            implied.add(position)
            stated -= _IMPLIED_EXEMPT
        if not stated <= sourced:
            refuse(position, "sensitive_inference")
            continue
        if _user_unattested(fact, statement, groups, context):
            refuse(position, "user_unattested")
            continue
        for index in findings.invalid:
            notes.note_field(position, "sensitivity", index, "sensitivity_invalid")
        if secret:
            notes.note_field(position, "sensitivity", None, "secret")
        anchors = _anchors(position, fact, groups, context, declarations, notes,
                           names_rules=names_rules)
        if self_identity:
            anchors = _first_person_self(anchors, groups)
        offer = _offered(statement, anchors, groups, context)
        if offer is not None:
            anchors = offer
        annotated, naming_masked = _naming(position, fact, statement, anchors, groups, context,
                                           notes, proper, self_identity=self_identity)
        naming = tuple(admitted for _index, admitted in annotated)
        # In every mode a near spelling of a stored one's name renames, names or binds only by
        # the name check's answer (`_check_items`, `_name_checks`).
        found = _check_items(position, statement, anchors, annotated, groups, context, given)
        items.extend(found)
        # A correction of the user's own name has a check of its own: only the two votes'
        # certain "renames" ends the stored name. Any other answer, or none, keeps both.
        own_check = _own_correction(position, fact, statement, anchors, annotated, groups,
                                    context) if self_identity else None
        if own_check is not None:
            items.append(own_check)
        voted = None if own_check is None else checks.get(own_check.key)
        renamed = voted is not None and own_check is not None and binds(
            *voted.answer, own_check.source, alias=False, former=False)
        if offer is not None:
            anchors, found = _kept_offer(anchors, found, checks)
        checked = _name_checks(position, fact, statement, anchors, annotated, found, checks,
                               notes, context, given, groups)
        if checked is None:
            refuse(position, "naming_spelling")
            continue
        anchors, naming = checked
        naming_masked = naming_masked or len(naming) < len(annotated)
        if renamed and own_check is not None:
            # The corrected name is stored in the naming frame, with the user's quote as its
            # source: the spelling it replaces stays in no current statement.
            statement = canonical_statement(naming_statement(own_check.spelling))
            fact = fact.model_copy(update={"statement": statement, "kind": "state"})
            kind = "state"
            agreed: set[Current] = {vote.current for vote in voted.votes
                                    if vote.current is not None} if voted is not None else set()
            naming = (AdmittedNaming(
                0, own_check.spelling, NAME, check="renames",
                check_current=next(iter(agreed)) if len(agreed) == 1 else "unsure"),)
            statement_classes = classify([statement])
        alias = _alias_fact(fact, naming, anchors, groups, context)
        if alias is not None:
            try:
                alias_statement = canonical_statement(alias.statement)
            except ValueError:
                refuse(position, "statement_invalid")
                continue
            alias_secret = _secret(alias, declarations)
            if profile == "product" and (alias_secret or _credentials_finding(alias)):
                refuse(position, "secret")
                continue
            alias_classes = classify([alias_statement])
            if not alias_classes & PROTECTED_CLASSES <= sourced:
                refuse(position, "sensitive_inference")
                continue
            if _user_unattested(alias, alias_statement, groups, context):
                refuse(position, "user_unattested")
                continue
            if alias_secret and not secret:
                notes.note_field(position, "sensitivity", None, "secret")
            secret = secret or alias_secret
            for name in ("statement", "kind", "naming", "corrects_text"):
                if getattr(alias, name) != getattr(fact, name):
                    notes.note_field(position, cast(FieldName, name), None, "alias_normalized")
            fact = alias
            statement = alias_statement
            statement_classes = alias_classes
            kind = "state"
            slot = anchors.handles.index(fact.naming[0].entity)
            normalized = AdmittedNaming(slot, fact.naming[0].name, "alias")
            naming = (next((item for item in naming if item.check is not None
                            and item.anchor_index == slot and item.name == normalized.name
                            and item.name_kind == "alias"), normalized),)
        time, time_masked = _time(
            position, fact, kind, groups, texts, notes, pipeline_version,
        )
        # An implied statement is a health condition, whatever the floor's terms name.
        implied_class = _IMPLIED_EXEMPT if position in implied else frozenset[SensitivityClass]()
        classes = tuple(sorted(
            classify([statement, *quoted]) | findings.categories | implied_class
        ))
        cited = [evidence[span.evidence_id] for group in groups for span in group.spans]
        concerns: set[Concern] = set()
        if time_masked:
            concerns.add("time_unlocated")
        if naming_masked:
            concerns.add("naming_masked")
        if context.catalog.truncated and any(choice.kind == "new" for choice in anchors.choices):
            concerns.add("catalog_truncated")
        forced = secret or bool(findings.invalid)
        # A fact told with a forget request is a new fact, never a correction of a stored one:
        # the request turn changes nothing the forget left, and what it asks
        # to forget is the forget's to take, not a revision's to end.
        told = any(group.with_request for group in groups) or (
            asking and any(_told_with_request(quote) for group in groups
                           for quote in group.quotes
                           if quote.source.attribution.authenticated_self))
        supports[position] = groups
        admitted.append(AdmittedFact(
            position=position,
            statement=statement,
            statement_digest=statement_digest(statement),
            kind=kind,
            anchors=anchors.choices,
            naming=naming,
            groups=tuple(group.spans for group in groups),
            time=time,
            keywords=_source_script_keywords(
                _keywords(position, fact, notes), anchors.choices, declarations, groups,
            ),
            revises=() if told else _revises(position, fact, context, notes),
            corrects_text=None if plain_corrections or told
            else _corrects_text(position, fact, notes),
            security_level=security_level(
                profile, statement_classes | findings.categories | implied_class, forced=forced,
            ),
            sensitivity_classes=classes,
            sensitivity_basis=("policy_classification",) if classes else (),
            origin=_origin({part.kind for part in cited}),
            trust_tier=min((part.trust_tier for part in cited), key=_TRUST.__getitem__),
            concerns=frozenset(concerns),
            duplicate_of=None,
            referents=anchors.referents, clause_start=starts.get(position),
        ))
    admitted = _refer_back(admitted, reply.facts, {**located, **supports}, context.sources,
                           pipeline_version)
    fresh = {part.object_id for source in context.sources if source.fresh
             for part in source.run.parts}
    if names_rules:
        _separate_stored_bearers(admitted, context, reply, supports)
    facts = _merge_and_cap(_bare_naming(admitted, evidence, fresh), notes, refuse)
    if start is not None:
        # The supplement call's facts, and the session rollup after them, carry their
        # own origin, whatever they cite; an implied health statement its own, so Search
        # reads it as an ordinary memory.
        facts = [
            replace(fact, origin="session_rollup") if fact.position >= rollup
            else replace(fact, origin="implied_health") if fact.position in implied
            else replace(fact, origin="extraction_supplement") if fact.position >= start
            else fact for fact in facts
        ]
    refused.sort(key=lambda item: item.position)
    mismatch = bool(items) and recorded != _expected_checks(items)
    readings = [
        ReadRequestSourceV1(source_id=source_id, sentences=[
            ReadRequestSentenceV1(
                start=reading.start, end=reading.end,
                refuses=reading.refuses, hidden=reading.hidden,
                asked=[[low, high] for low, high in reading.asked],
            ) for reading in sentences
        ])
        for source_id, sentences in sorted(context.request_parses.items())
    ] if question_support_rule or parse_asking else []
    return Admission(tuple(facts), tuple(refused), notes.record(len(reply.facts), readings),
                     check_items=tuple(items), check_mismatch=mismatch)


def _recorded_checks(reply: ExtractOutputV12) -> tuple[
        dict[tuple[int, int, str, int], NameCheckEntryV3],
        tuple[tuple[tuple[int, int, str, int], ...], int] | None]:
    """Index this reply's checks by key and return their order and overflow count.

    Earlier prompt records supply no checks, so a reply that needs them sets
    ``check_mismatch``.
    """
    checks = reply.name_checks
    if not isinstance(checks, NameChecksV3):
        return {}, None
    return ({entry.key: entry for entry in checks.items},
            (tuple(entry.key for entry in checks.items), checks.beyond))


def _expected_checks(items: Sequence[CheckItem]) -> tuple[
        tuple[tuple[int, int, str, int], ...], int]:
    """The checks a reply must record for ``items``: the first `MAX_UNIT_CHECKS` and the count
    past them, which are ``unavailable`` by rule."""
    return (tuple(item.key for item in items[:MAX_UNIT_CHECKS]),
            max(0, len(items) - MAX_UNIT_CHECKS))


def _merge_and_cap(
    admitted: Sequence[AdmittedFact], notes: _Notes, refuse: Callable[[int, FactRule], None],
) -> list[AdmittedFact]:
    """Merge in-reply duplicates and refuse facts beyond the cap, in reply order.

    A fact equal to an earlier kept fact (statement digest, primary anchor,
    secondary anchors, kind, ``revises`` and ``corrects_text``; an event must
    also share a located span) is a duplicate of it and counts against no cap.
    Every other fact beyond the first 128 is refused.
    """
    kept: list[AdmittedFact] = []
    representatives: dict[str, list[AdmittedFact]] = {}
    count: int = 0
    for fact in admitted:
        key = _duplicate_key(fact)
        spans = {span_key(span) for span in fact.spans}
        primary = next((
            earlier for earlier in representatives.get(key, ())
            if fact.kind == "state" or spans & {span_key(span) for span in earlier.spans}
        ), None)
        if primary is not None:
            notes.merges.append(MergeV1(position=fact.position, primary=primary.position))
            kept.append(replace(fact, duplicate_of=primary.position))
            continue
        if count == MAX_UNIT_FACTS:
            refuse(fact.position, "fact_count_exceeded")
            continue
        count += 1
        representatives.setdefault(key, []).append(fact)
        kept.append(fact)
    return kept


def _name_groups(
    fact: AdmittedFact, name: str, evidence: Mapping[str, EvidenceRecord],
    fresh: Set[str],
) -> tuple[tuple[QuoteSpanV1, ...], ...]:
    """Locate only whole, literally written names inside this fact's admitted support.

    An inflected or normalized-only occurrence keeps the original fact: a bare-name
    keeper must quote the name itself, rather than an occupation or relationship.
    """
    pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)")
    groups: list[tuple[QuoteSpanV1, ...]] = []
    for group in fact.groups:
        names: dict[tuple[str, int, int], QuoteSpanV1] = {}
        for span in group:
            part = evidence[span.evidence_id]
            text = part.text.encode()[
                span.byte_start - part.byte_start:span.byte_end - part.byte_start
            ].decode()
            for match in pattern.finditer(text):
                start = span.byte_start + len(text[:match.start()].encode())
                located = QuoteSpanV1(evidence_id=span.evidence_id, byte_start=start,
                                      byte_end=start + len(name.encode()))
                names[span_key(located)] = located
        if names and any(span.evidence_id in fresh for span in names.values()):
            groups.append(tuple(names.values()))
    return tuple(groups)


def _bare_naming(
    admitted: Sequence[AdmittedFact], evidence: Mapping[str, EvidenceRecord],
    fresh: Set[str],
) -> list[AdmittedFact]:
    """A naming fact whose descriptor another fact of the reply restates gives only the name.

    ``<descriptor> is named <name>.`` beside ``<name> is <descriptor>.`` with the same
    anchors, kind, ``revises`` and ``corrects_text`` states the relationship twice.
    The naming fact of a new entity becomes ``A <neutral kind> is named <name>.``
    only for a neutral declared type. It anchors only that
    entity and quotes only its name, while the relationship keeps its original support.
    This is the genuine bare-name keeper: forgetting the relationship withholds
    its words without hiding the name that binds later mentions to its tombstones.
    """
    restated = {key for fact in admitted if (key := _restatement_key(fact)) is not None}
    found: list[AdmittedFact] = []
    for fact in admitted:
        key = _naming_key(fact)
        names = [naming for naming in fact.naming if naming.name_kind == "name"]
        anchor = fact.anchors[names[0].anchor_index] if key is not None else None
        if (key is None or key not in restated or not isinstance(anchor, NewEntityChoiceV1)
                or len(fact.naming) != 1 or fact.kind != "state"
                or fact.time.expression.kind != "none"
                or "time_unlocated" in fact.concerns
                or fact.revises or fact.corrects_text is not None
                or anchor.entity_type not in NEUTRAL_KINDS):
            found.append(fact)
            continue
        groups = _name_groups(fact, names[0].name, evidence, fresh)
        if not groups:
            found.append(fact)
            continue
        kind = anchor.entity_type
        article = "An" if kind[:1].lower() in "aeiou" else "A"
        try:
            statement = canonical_statement(f"{article} {kind} is named {names[0].name}.")
        except ValueError:
            found.append(fact)
            continue
        cited = [evidence[span.evidence_id] for group in groups for span in group]
        trust: TrustTier = min((part.trust_tier for part in cited), key=_TRUST.__getitem__)
        found.append(replace(
            fact, statement=statement, statement_digest=statement_digest(statement),
            anchors=(anchor,), naming=(replace(names[0], anchor_index=0),),
            groups=groups, keywords=(),
            origin=_origin({part.kind for part in cited}), trust_tier=trust,
        ))
    return found


def with_recorded_request_reading(
    context: ExtractionContext, record: ExtractionAdmissionV2 | None,
) -> ExtractionContext:
    """Locate the immutable reading against the reply's frozen source map."""
    if record is None or not record.request_readings:
        return context
    sources = {source.source_id: source for source in context.sources
               if source.attribution.authenticated_self}
    requests: dict[str, tuple[SentenceParse, ...]] = {}
    for source_reading in record.request_readings:
        source_id = source_reading.source_id
        source = sources.get(source_id)
        if source_id in requests or source is None or any(
            end > len(source.text) for sentence in source_reading.sentences
            for end in (sentence.end, *(high for _, high in sentence.asked))
        ):
            raise QuoteMemError("binding_mismatch", "A request reading names another source")
        requests[source_id] = tuple(
            SentenceParse(sentence.start, sentence.end,
                          refuses=sentence.refuses, hidden=sentence.hidden,
                          asked=tuple((low, high) for low, high in sentence.asked))
            for sentence in source_reading.sentences
        )
    return replace(context, request_parses=requests)


def replay_admission(
    reply: ExtractOutputV12, context: ExtractionContext, profile: Profile,
    stored: ExtractionAdmissionV2 | None, *, pipeline_version: str,
    implied_health_rule: bool = False, self_identity: bool = False,
    question_support_rule: bool = False, plain_corrections: bool = False,
    names_rules: bool = False, model_review: bool = True,
) -> Admission:
    """Recompute the admission of a stored reply and require its stored record.

    A recorded check is read, never asked again; a reply whose recorded checks are not
    exactly the checks it needs (``check_mismatch``, as for checks an earlier prompt
    recorded) is refused like a record that differs.

    Args:
        reply (ExtractOutputV12): The stored verbatim reply.
        context (ExtractionContext): The unit's frozen context.
        profile (Profile): The deployment profile the reply was admitted under.
        stored (ExtractionAdmissionV2 | None): The record stored beside it.
        pipeline_version (str): The owner policy's extraction pipeline.
        implied_health_rule (bool): The owner policy's supplement rule asks for
            implied health statements (``admit``).
        self_identity (bool): The owner policy's ``user-role-v1`` rule (``admit``).
        question_support_rule (bool): The owner policy's quote grounding rule is
            ``no-question-support-v1`` (``admit``).
        plain_corrections (bool): The owner policy is an ``agent`` release (``admit``).
        names_rules (bool): The owner policy's names rules hold (``admit``).
        model_review: Whether the frozen review can check a paraphrase.

    Returns:
        Admission: The recomputed admission.

    Raises:
        QuoteMemError: ``binding_mismatch`` when the recomputed record differs.
    """
    if stored is not None and stored.request_readings:
        context = with_recorded_request_reading(context, stored)
    admission = admit(
        reply, context, profile, pipeline_version=pipeline_version,
        implied_health_rule=implied_health_rule, self_identity=self_identity,
        question_support_rule=question_support_rule, plain_corrections=plain_corrections,
        names_rules=names_rules, model_review=model_review,
    )
    if admission.record != stored and stored is not None and question_support_rule:
        # A reply admitted with the request parse dropped some groups as requests; the replay
        # drops the same ones without asking the parse again.
        replayed = frozenset((note.position, note.group) for note in stored.groups
                             if note.rule == "quote_request")
        if replayed:
            admission = admit(
                reply, context, profile, pipeline_version=pipeline_version,
                implied_health_rule=implied_health_rule, self_identity=self_identity,
                question_support_rule=question_support_rule,
                plain_corrections=plain_corrections, names_rules=names_rules,
                model_review=model_review, replayed_requests=replayed,
            )
    if admission.record != stored or admission.check_mismatch:
        raise QuoteMemError("binding_mismatch", "Admission replay computed a different record")
    return admission
