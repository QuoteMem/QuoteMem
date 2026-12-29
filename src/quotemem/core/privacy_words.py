"""The words of the privacy rule (``core.privacy_rule``): what stands in a value's place, and
the labels that tell one.

A person edits the words here and nowhere else. A password or a code is stated by a label, a
separator and a value (``password: x``, ``password is x``), and each language states it in its
own way (``Mi contraseña del banco es …``, ``我的银行密码是…``, ``銀行のパスワードは…``, ``Mật khẩu
ngân hàng của tôi là …``). `LANGUAGES` holds the words of the languages the sensitivity
classifier covers beside English: Spanish, Portuguese, French, Italian, German, Russian,
Arabic, Hindi and Hinglish, Thai, Korean, Japanese, Chinese, Turkish, Vietnamese and
Indonesian. English has lists of its own, as it names more kinds of secret.

A stated value is a label, at most `Language.gap` qualifier words before the separator
(``contraseña del banco es``; never across a listed clause word such as ``porque``), the
separator and the value. Where more than the label and a copula tell it, a value needs a
digit, a symbol, mixed case or quotation marks: after an English qualifier (``password for the
studio is``), after one of the `Language.tenses` (``era``, ``改成``) and beside one of the
`Language.asides` (``is now``, ``现在是``). Numbers joined by signs, a date for one, are none there:

- after a colon or an equals sign, and directly after a Latin-script copula, any token, as English
  ``password is x`` takes; a listed question word (``Mật khẩu wifi là gì?``) is not a value;
- after a copula or particle of another script, a quoted value or a run of four or more typed
  characters (ASCII, full-width letters, digits) holding a letter or a digit, unless a number
  runs into a unit (``2024年``): prose there continues in its own script
  (``パスワードは変更しました``, ``密码是多少``, ``пароль — это секрет``), a typed secret does not;
- where nothing separates the label from the value (Turkish ``Banka şifrem tulip-42``; Hindi
  and Hinglish ``password tulip-42 hai``, closed by the copula), a quoted value or a token of
  four or more characters holding a digit or a symbol: a next word alone states nothing
  (``Şifrem değişti``, ``password galat hai``);
- right after the label of a password in any language, a quoted value of eight or more typed
  characters with a letter and a digit (``the password "hunter2210"``);
- for a verification code, four to ten digits after an optional separator;
- after a label that ordinary text uses for other things (`Language.shaped`), typed characters
  after a colon, and after a copula only a run that looks like a key
  (``權杖是Excalibur的碎片``, ``金鑰是AES-256加密用的`` state none).

Quotation marks, brackets and Markdown marks may close around a label before a colon and stand
around a code (``"pin": "4821"``, ``**Contraseña:** x``). Every word matches in either case, in
its composed and decomposed forms.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

# What stands in a value's place -------------------------------------------------------------
Group = Literal["secret", "email", "phone"]
"""What a value is: a password, key, token, ID or card number, or one of the two contacts."""
MARKS: Final[Mapping[Group, str]] = MappingProxyType({
    "secret": "[redacted credential]", "email": "[redacted email]", "phone": "[redacted phone]"})
"""What is written in place of a value of each group. The assistant's prompt and the forget
code read these words."""
WITHHELD: Final = "[withheld]"
"""What replaces every run of unreadable message bytes (``core.readability``)."""
FORGOTTEN: Final = "[value]"
"""What a forgotten statement shows of its value (``store.forget_admission``)."""
MASK: Final = "█"
"""What stands for each character of a value a provider request may not show
(``providers.egress_guard``)."""
TAKEN_OUT: Final = (MARKS["secret"], WITHHELD, FORGOTTEN, "[...]")
"""What the service writes where it took words out of a text, or cut it short."""
OTHER_MARKS: Final = ("[redacted]", "[removed]")
"""What other tools write in a value's place."""
KIND_MARK: Final = "[redacted:"
"""How a mark that names the kind of its value begins (``[REDACTED:api_key]``): in stored
texts, and what other tools write."""
PLACEHOLDERS: Final[Mapping[Group, str]] = MappingProxyType({
    "secret": "[secret-", "email": "[pii-email-", "phone": "[pii-phone-"})
"""How a placeholder of a provider request begins; its number follows."""

# The labels of English, with those of Chinese that take the same separators ------------------
LABELS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType({
    "password": ("password", "passwd", "pwd", "密码"),
    "api_key": ("api key", "access key", "access key secret", "client secret", "secret key",
                "密钥"),
    "session_token": ("session token", "auth token", "refresh token", "access token"),
})
"""The labels of each kind whose value may be any token."""
LOOSE_PASSWORDS: Final = ("password", "passwd", "passphrase", "pwd", "密码", "口令")
LOOSE_KEYS: Final = ("secret", "api key", "access key", "secret key", "access token",
                     "auth token", "private key", "client secret", "密钥", "令牌")
TOKEN: Final = "token"
LOOSE_LABELS: Final = (*LOOSE_PASSWORDS, *LOOSE_KEYS, TOKEN)
"""Labels that ordinary text also uses for other things, or inside a longer name
(``MY_API_KEY=``): their value has four characters or more, and a text that holds one is no
sign that an erased value is left (`core.privacy_rule.stated`)."""
LOOSE_COPULAS: Final = ("是", "为")
"""What states the value of a loose label beside a colon, an equals sign and ``is``."""
CODE_LABELS: Final = ("otp", "verification code", "one time password", "one time code", "验证码",
                      "pin", "pin code", "pin number", "passcode")
"""The labels of a code of four to ten digits. Ordinary text pins things too ("pin the message"),
seldom a number: a year or a weight right after the word reads like a PIN ("pin 2024 goals")."""
CHECK_NUMBER_LABELS: Final = tuple(
    name + said for name in ("cvv", "cvv2", "cvc", "cvc2") for said in ("", " code", " number"))
"""The labels of the check number of a card, three or four digits."""
SHAPED_LABELS: Final = ("passcode",)
"""Labels of a password of which ordinary text says what it is like ("a passcode is required",
"… is case-sensitive"): after ``is`` their value holds a digit or a symbol that no such word
holds."""
SCHEME: Final = "bearer"
"""What stands before the token of an authorization, in any case."""
TYPED_SCHEMES: Final = ("Token", "Basic")
"""The same as a program writes it: in small letters both are ordinary words."""

# The labels of the other languages ----------------------------------------------------------
UNITS: Final = ("年月日号號位个個次元块塊分秒点點时時字文桁歳岁歲円回件度"
                "년월일자개번원시분초살명회")
"""What a number runs into where it counts something and is no value (``2024年``)."""
Script = Literal["spaced", "compound", "attached", "unspaced"]
ValueRule = Literal["any", "typed", "marked"]


@dataclass(frozen=True, slots=True)
class Language:
    """The labels, separators and stopping words of one language (module docstring).

    Attributes:
        script (Script): How words meet. ``spaced`` labels and copulas are whole
            words; a ``compound`` label may end a longer word (German
            ``Bankpasswort``); an ``attached`` copula follows its label directly
            (Korean ``비밀번호는``); ``unspaced`` text has no word boundaries.
        passwords (tuple[str, ...]): Labels of a password.
        shaped (tuple[str, ...]): Labels of a key or a token that ordinary text uses for
            other things too: only what looks like a key is their value.
        codes (tuple[str, ...]): Labels of a verification code.
        copulas (tuple[str, ...]): Separators stating the value (``es``, ``是``, ``—``).
        tenses (tuple[str, ...]): Further links that require a shaped or quoted value.
        asides (tuple[str, ...]): Adverbs beside a link that leave what it states as it is
            (``is now``, ``现在是``), and as ``-ly`` the ending of others. Any other word there
            makes the sentence tell something else (``is in``, ``is not``, ``is valid``).
        value (ValueRule): What a copula, a closing or a bare label takes.
        gap (int): Most qualifier words (in unspaced text, characters) between a
            label and its separator.
        openers (tuple[str, ...]): The words a qualifier begins with, where another word
            after the label makes a new noun of it (``password manager``). Empty: any word.
        stops (tuple[str, ...]): Clause words a gap never crosses.
        questions (tuple[str, ...]): Question words that are never a value.
        closings (tuple[str, ...]): Verb-final copulas after a value (Hindi ``है``).
        suffixes (tuple[str, ...]): Copula suffixes after an apostrophe that a bare
            value may carry (Turkish ``tulip-42'dir``); any other suffix is prose.
        bare (bool): Whether a value may follow the label with nothing between.
    """

    script: Script
    passwords: tuple[str, ...]
    shaped: tuple[str, ...] = ()
    codes: tuple[str, ...] = ()
    copulas: tuple[str, ...] = ()
    tenses: tuple[str, ...] = ()
    asides: tuple[str, ...] = ()
    value: ValueRule = "any"
    gap: int = 0
    openers: tuple[str, ...] = ()
    stops: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    closings: tuple[str, ...] = ()
    suffixes: tuple[str, ...] = ()
    bare: bool = False


DETERMINERS: Final = ("my", "your", "his", "her", "our", "their", "the")
SOURCE: Final = "from"
ENGLISH: Final = Language(
    "spaced", passwords=(*LOOSE_PASSWORDS, *SHAPED_LABELS), gap=5,
    copulas=("is",),
    tenses=("was", "were", "will be", "has been", "had been", "used to be",
            "would be", "would have been", "will have been", "has become", "became",
            "is set to", "was set to", "changed to", "has changed to", "was changed to"),
    asides=("now", "still", "again", "always", "just", "-ly"),
    openers=("for", "of", "at", "to", "on", "in", SOURCE, "with", "that", "which",
             "I", "we", "you", "he", "she", "they", *DETERMINERS),
    stops=("and", "but", "or", "when", "if", "because", "while", "although", "so"),
)
CHANGE: Final = ("set", "setting", "change", "changes", "changed", "changing",
                 "reset", "resetting")
TARGET: Final = "to"
"""A verb before the label and its preposition after it state a new value."""

LANGUAGES: Final[Mapping[str, Language]] = MappingProxyType({
    # Spanish, and Spanish mixed with English ("Mi bank password es …").
    "es": Language(
        "spaced",
        passwords=("contraseña", "contrasena", "clave de acceso", "clave secreta", "password"),
        codes=("código de verificación", "codigo de verificacion", "código de confirmación",
               "codigo de confirmacion", "código otp", "codigo otp"),
        copulas=("es",), tenses=("era", "fue", "será", "ha sido"), gap=5,
        asides=("ahora", "ya", "siempre", "-mente"),
        stops=("porque", "pero", "aunque", "si", "cuando", "mientras", "pues", "sino"),
        questions=("cuál", "cual", "qué", "que"),
    ),
    "pt": Language(
        "spaced",
        passwords=("senha", "palavra-passe", "palavra passe", "password"),
        codes=("código de verificação", "codigo de verificacao", "código de confirmação",
               "codigo de confirmacao", "código otp", "codigo otp"),
        copulas=("é",), tenses=("era", "foi", "será"), gap=5,
        asides=("agora", "já", "sempre", "-mente"),
        stops=("porque", "mas", "embora", "se", "quando", "enquanto", "pois"),
        questions=("qual", "que"),
    ),
    "fr": Language(
        "spaced",
        passwords=("mot de passe", "mot-de-passe", "mdp", "password"),
        codes=("code de vérification", "code de verification", "code de confirmation",
               "code otp", "code à usage unique"),
        copulas=("est", "c'est", "c’est", ", c'est", ", c’est"), gap=5,
        tenses=("était", "a été", "sera", "c'était", "c’était"),
        asides=("maintenant", "désormais", "toujours", "-ment"),
        stops=("parce", "mais", "car", "si", "quand", "lorsque", "puisque", "sinon"),
        questions=("quoi", "quel", "quelle"),
    ),
    "it": Language(
        "spaced",
        passwords=("password", "parola d'ordine", "parola d’ordine"),
        codes=("codice di verifica", "codice di conferma", "codice otp"),
        copulas=("è", "e'"), tenses=("era", "fu", "è stata", "sarà"), gap=4,
        asides=("ora", "adesso", "sempre", "-mente"),
        stops=("perché", "perche", "ma", "però", "se", "quando", "mentre"),
        questions=("quale", "cosa", "che"),
    ),
    "de": Language(
        "compound",
        passwords=("passwort", "kennwort"),
        codes=("bestätigungscode", "bestaetigungscode", "verifizierungscode",
               "verifikationscode", "einmalcode"),
        copulas=("ist", "lautet", "heißt", "heisst"), gap=4,
        tenses=("war", "lautete", "hieß", "hiess", "wird sein", "ist gewesen"),
        asides=("jetzt", "nun", "wieder", "aktuell"),
        stops=("dass", "weil", "aber", "wenn", "ob", "obwohl", "sondern", "denn"),
        questions=("was", "welches"),
    ),
    "ru": Language(
        "spaced",
        passwords=("пароль",),
        codes=("код подтверждения", "код проверки", "проверочный код", "одноразовый код"),
        copulas=("—", "–", "-", "это", "— это", "– это", "- это"), value="typed", gap=4,
        stops=("потому", "но", "если", "когда", "хотя", "а"),
    ),
    "ar": Language(
        "spaced",
        passwords=("كلمة المرور", "كلمة مرور", "كلمة السر", "كلمه المرور", "كلمه مرور",
                   "كلمه السر", "الرقم السري", "الرمز السري", "باسورد", "الباسورد"),
        codes=("رمز التحقق", "رمز التأكيد", "رمز التفعيل", "كود التحقق", "كود التفعيل"),
        copulas=("هي", "هو"), value="typed", gap=4,
        stops=("لأن", "لكن", "ولكن", "إذا", "عندما"),
    ),
    "hi": Language(
        "spaced",
        passwords=("पासवर्ड", "पास्वर्ड", "password"),
        codes=("ओटीपी", "सत्यापन कोड", "वेरिफिकेशन कोड"),
        value="typed", closings=("है", "हैं", "था", "थी"),
    ),
    # Romanized Hindi with English labels ("Mera bank password tulip-42 hai").
    "hinglish": Language(
        "spaced", passwords=("password",), value="marked", closings=("hai", "hain", "tha", "thi"),
    ),
    "th": Language(
        "unspaced",
        passwords=("รหัสผ่าน", "พาสเวิร์ด"),
        codes=("รหัสยืนยัน", "รหัส otp", "รหัสotp", "โอทีพี"),
        copulas=("คือ", "เป็น"), value="typed", gap=24,
    ),
    "ko": Language(
        "attached",
        passwords=("비밀번호", "비밀 번호", "비번", "패스워드", "암호"),
        codes=("인증번호", "인증 번호", "인증코드", "인증 코드", "확인코드", "확인 코드"),
        copulas=("는", "은", "가", "이"), value="typed",
    ),
    "ja": Language(
        "unspaced",
        passwords=("パスワード", "ﾊﾟｽﾜｰﾄﾞ", "暗証番号", "パスコード"),
        codes=("認証コード", "確認コード", "認証番号", "確認番号", "ワンタイムパスワード",
               "ワンタイムコード"),
        copulas=("は", "って"), value="typed",
    ),
    "zh": Language(
        "unspaced",
        passwords=("密码", "密碼", "口令"), shaped=("金鑰", "密鑰", "權杖"),
        codes=("验证码", "驗證碼", "校验码", "校驗碼", "动态码", "動態碼"),
        copulas=("是", "为", "為", "就是"),
        tenses=tuple(verb + to + done for to in "成为為" for done in ("", "了") for verb in (
            "改", "更改", "修改", "换", "換", "设", "設", "设置", "設置", "设定", "設定")),
        asides=("现在", "現在", "目前", "以前", "之前", "曾经", "曾經", "原来", "原來", "已经",
                "已經", "一直", "应该", "應該", "好像"),
        value="typed",
    ),
    "tr": Language(
        "spaced",
        passwords=("şifre", "şifrem", "şifren", "şifresi", "şifremiz", "şifreniz", "parola",
                   "parolam", "parolan", "parolası", "parolamız", "parolanız", "sifre", "sifrem",
                   "sifresi", "sifreniz"),
        codes=("doğrulama kodu", "dogrulama kodu", "doğrulama kodunuz", "onay kodu",
               "onay kodunuz"),
        value="marked", gap=2, bare=True,
        suffixes=("dir", "dır", "dur", "dür", "tir", "tır", "tur", "tür"),
    ),
    "vi": Language(
        "spaced",
        passwords=("mật khẩu", "mat khau", "password"),
        codes=("mã xác minh", "mã xác thực", "mã xác nhận", "mã otp", "ma xac minh",
               "ma xac thuc", "ma xac nhan", "ma otp"),
        copulas=("là", "la"), gap=7,
        stops=("nhưng", "nhung", "vì", "nếu", "neu", "khi", "tuy", "rằng", "rang"),
        questions=("gì", "gi", "nào", "nao", "bao"),
    ),
    "id": Language(
        "spaced",
        passwords=("kata sandi", "katasandi", "password"),
        codes=("kode verifikasi", "kode otp", "kode konfirmasi"),
        copulas=("adalah", "ialah", "yaitu", "yakni"), gap=4,
        stops=("karena", "tetapi", "tapi", "jika", "kalau", "ketika", "walaupun", "meskipun"),
        questions=("apa",),
    ),
})
