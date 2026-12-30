import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from polib import POEntry

from .invalid_character_set import InvalidCharacterSetAnalyzer
from .project_rules import ProjectRules
from .protected_text import keeps_protected_text
from .stop_character_utils import strip_sentence_punct_after_close_paren
from utils.config import config_manager
from utils.logging_setup import get_logger
from utils.translations import _

logger = get_logger("translation_group")


def _locale_value_as_text(value: Any) -> str:
    """Flatten stored translation to one string; used only by :meth:`TranslationGroup.value_as_text`."""
    if isinstance(value, list):
        return "\n".join(str(x) for x in value)
    if value is None:
        return ""
    return str(value)


def _map_translation_list_strings(items: list, fn) -> list:
    """Apply ``fn`` to each string leaf; recurse into nested lists (YAML sequences)."""
    out: list = []
    for x in items:
        if isinstance(x, list):
            out.append(_map_translation_list_strings(x, fn))
        else:
            s = x if isinstance(x, str) else str(x)
            out.append(fn(s))
    return out


@dataclass
class InvalidTranslationGroupLocales:
    """Container for validation results of a single translation group."""
    missing_locales: List[str] = field(default_factory=list)
    invalid_unicode_locales: List[str] = field(default_factory=list)
    invalid_index_locales: List[str] = field(default_factory=list)
    invalid_brace_locales: List[str] = field(default_factory=list)
    invalid_leading_space_locales: List[str] = field(default_factory=list)
    invalid_newline_locales: List[str] = field(default_factory=list)
    invalid_character_set_locales: List[str] = field(default_factory=list)
    # Errors without a category of their own, see TranslationGroup.get_other_errors
    other_error_locales: List[str] = field(default_factory=list)
    other_errors: Dict[str, List[str]] = field(default_factory=dict)
    
    @property
    def has_errors(self) -> bool:
        """Check if there are any invalid translations."""
        return (len(self.missing_locales) > 0 or
                len(self.invalid_unicode_locales) > 0 or
                len(self.invalid_index_locales) > 0 or
                len(self.invalid_brace_locales) > 0 or
                len(self.invalid_leading_space_locales) > 0 or
                len(self.invalid_newline_locales) > 0 or
                len(self.invalid_character_set_locales) > 0 or
                len(self.other_error_locales) > 0)
    
    def get_total_errors(self) -> dict[str, int]:
        """Get a count of all error types."""
        return {
            'missing_translations': len(self.missing_locales),
            'invalid_unicode': len(self.invalid_unicode_locales),
            'invalid_indices': len(self.invalid_index_locales),
            'invalid_braces': len(self.invalid_brace_locales),
            'invalid_leading_spaces': len(self.invalid_leading_space_locales),
            'invalid_newlines': len(self.invalid_newline_locales),
            'invalid_character_set': len(self.invalid_character_set_locales),
            'other_errors': len(self.other_error_locales),
        }
    
    def get_invalid_locales(self) -> List[str]:
        """Get a list of all invalid locales."""
        return list(set(self.missing_locales) |
                    set(self.invalid_unicode_locales) |
                    set(self.invalid_index_locales) |
                    set(self.invalid_brace_locales) |
                    set(self.invalid_leading_space_locales) |
                    set(self.invalid_newline_locales) |
                    set(self.invalid_character_set_locales) |
                    set(self.other_error_locales))

def escape_unicode(s):
    """Convert a string to ASCII-encoded Unicode format for PO files.
    
    Args:
        s (str): The string to convert
        
    Returns:
        str: The string in ASCII-encoded Unicode format
    """
    # If the string already contains Unicode escape sequences, return as is
    if '\\u' in s or '\\U' in s:
        return s
        
    ret = []
    for c in s:
        n = ord(c)
        if n > 0x7F:
            # For characters above 0x7F, use Unicode escape sequence
            ret.append("\\u{:04x}".format(n))
        else:
            ret.append(c)
    return "".join(ret)


def unescape_unicode(s):
    """Convert an ASCII-encoded Unicode string back to regular Unicode.
    
    Args:
        s (str): The ASCII-encoded Unicode string to convert
        
    Returns:
        str: The string in regular Unicode format
    """
    try:
        # Split the string into parts, handling each escape sequence separately
        parts = []
        current = 0
        while current < len(s):
            if s[current:current+2] == '\\u': # NOTE: this will only be run on longer unicode sequences
                # Found a Unicode escape sequence
                hex_str = s[current+2:current+6]
                if len(hex_str) == 4:  # Valid hex sequence
                    try:
                        # Convert hex to integer and then to character
                        char = chr(int(hex_str, 16))
                        parts.append(char)
                        current += 6
                        continue
                    except ValueError:
                        pass
            # If we get here, either no escape sequence or invalid one
            parts.append(s[current])
            current += 1
        return ''.join(parts)
    except Exception as e:
        logger.warning(f"Error unescaping string: {e}")
        # print() reaches the status pane when this runs inside a TranslationWorker task.
        print(_("Error unescaping string: {0}").format(e))
        return s


def with_outer_whitespace_of(original: str, text: str) -> str:
    """*text* with the spaces and newlines that *original* starts and ends with.

    Unchanged if either of them has nothing but whitespace.
    """
    core = original.strip()
    if not core or not text.strip():
        return text
    start = original.index(core)
    return original[:start] + text.strip() + original[start + len(core):]


class TranslationKey:
    """Immutable key for a translation entry (context + msgid). Used so the same msgid
    with different context are distinct. Hashable for use as dict key.
    """
    __slots__ = ('context', 'msgid')

    def __init__(self, msgid: str, *, context: str = ''):
        self.msgid = msgid
        self.context = (context or '').strip()

    def __hash__(self):
        return hash((self.context, self.msgid))

    def __eq__(self, other):
        if not isinstance(other, TranslationKey):
            return NotImplemented
        return self.context == other.context and self.msgid == other.msgid

    def __str__(self):
        if self.context:
            return f"{self.context} | {self.msgid}"
        return self.msgid

    def copy(self) -> 'TranslationKey':
        """Return a new TranslationKey with the same msgid and context."""
        return TranslationKey(self.msgid, context=self.context)

    @classmethod
    def from_entry(cls, entry: POEntry) -> 'TranslationKey':
        """Build a TranslationKey from a polib POEntry."""
        context = (getattr(entry, 'msgctxt', None) or '').strip()
        return cls(entry.msgid, context=context)


# `{0}`, `{name}`, `{0!r}`, `{0:.2f}`, `{0:%d.%m.%Y}` and Java's `{0,number}`. The format must be
# a known one, so that braces around ordinary text (`{key: value}`) are not taken for a placeholder.
_BRACE_PLACEHOLDER = (
    r"\{([0-9]+|[A-Za-z_][A-Za-z0-9_]*)"
    r"(![rsa](?=[:}]))?"
    r"(:(?:[^{}]?[<>=^])?[+\-]?#?0?[0-9]*[,_]?(?:\.[0-9]+)?[bcdeEfFgGnosxX%]?"
    r"|:[^{}]*%[A-Za-z][^{}]*"
    r"|\s*,\s*(?:number|date|time|choice)\b[^{}]*)?\}"
)
_UNESCAPED_BRACE_PLACEHOLDER = r"(?<!\{)" + _BRACE_PLACEHOLDER + r"(?!\})"


def _brace_placeholder_format(field_name: str, conversion: str, spec: str) -> str:
    """Comparable form of a placeholder with conversion or format; empty if it has neither.

    Date patterns and Java format styles can differ by language, so only their kind is kept.
    """
    if re.search(r"%[A-Za-z]", spec):
        spec = ":date"
    elif "," in spec and not spec.startswith(":"):
        spec = "," + re.search(r"[a-z]+", spec).group()
    return f"{field_name}{conversion}{spec}" if conversion or spec else ""


def _printf_type(conversion: str) -> str:
    """``i`` and ``u`` print the same as ``d``."""
    return re.sub(r"[iu]$", "d", conversion)


def _drop_repeated_placeholders(text: str) -> str:
    """Keep only the first use of each brace placeholder, so repeating one leaves bracket counts equal."""
    seen = set()

    def _first_only(match):
        if match.group() in seen:
            return ""
        seen.add(match.group())
        return match.group()

    return re.sub(_UNESCAPED_BRACE_PLACEHOLDER, _first_only, text)


@dataclass(frozen=True)
class PlaceholderSignature:
    """Normalized interpolation token signature for translation compatibility checks."""

    indexed: tuple[int, ...] = ()
    brace_named: tuple[str, ...] = ()
    ruby_named: tuple[str, ...] = ()
    printf_named: tuple[str, ...] = ()
    printf_positional_count: int = 0
    ruby_interpolation: tuple[str, ...] = ()
    has_malformed_ruby_named: bool = False
    # Brace placeholders with a conversion or format, e.g. "0!r" or "0:.2f".
    brace_formats: tuple[str, ...] = ()
    # Name and format of printf_named, e.g. ("total", ".2f").
    printf_named_formats: tuple[tuple[str, str], ...] = ()
    # Conversion letters in text order; these placeholders are filled by position.
    printf_positional_types: tuple[str, ...] = ()

    @classmethod
    def from_text(cls, text: str | None) -> "PlaceholderSignature":
        """Build a signature from a translation string."""
        if not text:
            return cls()

        # Strict `%{name}` tokens for i18n interpolation.
        ruby_named_matches = re.findall(r"%\{([A-Za-z_][A-Za-z0-9_]*)\}", text)
        ruby_named = tuple(sorted(ruby_named_matches))

        # Any `%{...}` form; if strict and loose counts differ, syntax is malformed.
        loose_ruby_named_matches = re.findall(r"%\{([^}]*)\}", text)
        has_malformed_ruby_named = len(loose_ruby_named_matches) != len(ruby_named_matches)

        # Handle escaped braces so they do not get treated as placeholders.
        unescaped = text.replace("{{", "").replace("}}", "")
        brace_matches = re.findall(_BRACE_PLACEHOLDER, unescaped)
        indexed = tuple(sorted(int(name) for name, _conv, _spec in brace_matches if name.isdigit()))
        brace_named = tuple(sorted(name for name, _conv, _spec in brace_matches if not name.isdigit()))
        brace_formats = tuple(sorted(filter(None, (_brace_placeholder_format(*m) for m in brace_matches))))

        # Use real printf conversion letters and ensure the token does not spill
        # into an adjacent word (e.g. "100% de" must not count as "%d").
        # Note: the flag class intentionally excludes a bare space. A literal space flag
        # (e.g. "% d") is valid C printf syntax, but in translated prose "<number> % <word>"
        # is extremely common, and short one-letter words that happen to be printf conversion
        # letters (Portuguese "o" = "the", Italian/Portuguese "e" = "and", ...) would otherwise
        # be misparsed as "%o"/"%e" placeholders.
        printf_named_pattern = r"%\(([A-Za-z_][A-Za-z0-9_]*)\)([#0\-+]?(?:\d+)?(?:\.\d+)?[diouxXeEfFgGcrs])(?![A-Za-z0-9_])"
        printf_positional_pattern = r"(?<!%)%[#0\-+]?(?:\d+)?(?:\.\d+)?([diouxXeEfFgGcrs])(?![A-Za-z0-9_])"
        printf_named_formats = tuple(sorted(
            (name, _printf_type(fmt)) for name, fmt in re.findall(printf_named_pattern, text)
        ))
        printf_named = tuple(name for name, _fmt in printf_named_formats)
        # The `%d` in `{0:%d.%m.%Y}` belongs to the brace placeholder.
        text_without_braces = re.sub(_BRACE_PLACEHOLDER, " ", text)
        printf_positional_types = tuple(
            _printf_type(t) for t in re.findall(printf_positional_pattern, text_without_braces)
        )

        # `#{...}` is Ruby code interpolation (usually invalid for i18n YAML values).
        ruby_interpolation = tuple(sorted(re.findall(r"#\{([A-Za-z_][A-Za-z0-9_]*)\}", text)))

        return cls(
            indexed=indexed,
            brace_named=brace_named,
            ruby_named=ruby_named,
            printf_named=printf_named,
            printf_positional_count=len(printf_positional_types),
            ruby_interpolation=ruby_interpolation,
            has_malformed_ruby_named=has_malformed_ruby_named,
            brace_formats=brace_formats,
            printf_named_formats=printf_named_formats,
            printf_positional_types=printf_positional_types,
        )

    def matches(self, reference: "PlaceholderSignature") -> bool:
        """Check placeholder/token compatibility with a reference signature.

        Placeholders with a number or name may be repeated. Printf placeholders without a
        name must agree in number, order and type.
        """
        return (
            set(self.indexed) == set(reference.indexed) and
            set(self.ruby_named) == set(reference.ruby_named) and
            set(self.brace_named) == set(reference.brace_named) and
            set(self.brace_formats) == set(reference.brace_formats) and
            set(self.printf_named_formats) == set(reference.printf_named_formats) and
            self.printf_positional_types == reference.printf_positional_types
        )

    def is_invalid_for(self, reference: "PlaceholderSignature") -> bool:
        """Return True when this signature is invalid versus a reference translation."""
        return (
            self.has_malformed_ruby_named or
            bool(self.ruby_interpolation) or
            not self.matches(reference)
        )



class TranslationGroup():
    def __init__(self, msgid, is_in_base=False, usage_comment=None, tcomment=None, context=None,
                 context_is_bundle=False):
        self.key = TranslationKey(msgid, context=context or '')
        self.values = {}
        # Locales whose translation is marked in the file as not confirmed (gettext's "fuzzy")
        self.fuzzy_locales: Set[str] = set()
        # The removed message that this one probably was before its source text was changed
        self.former: Optional['TranslationGroup'] = None
        # Java and JavaScript managers store the resource bundle in the key's context, where
        # gettext has the msgctxt that tells apart different meanings of one text.
        self.context_is_bundle = context_is_bundle
        # Whether the message has gettext plural forms. They are not in ``values``, so it looks
        # untranslated, and a text entered for it is not written.
        self.has_plural = False
        self.is_in_base = is_in_base
        self.usage_comment = usage_comment
        self.tcomment = tcomment
        self.occurrences = []  # Add occurrences field to store file references
        self.default_locale = config_manager.get('translation.default_locale', 'en')
        # From the project's rules file; set when the project is loaded
        self.project_rules = ProjectRules()

    @classmethod
    def from_polib_entry(cls, entry: POEntry, is_in_base=False):
        """Create a TranslationGroup from a polib.pofile entry.
        
        Args:
            entry (polib.POEntry): The polib entry to create from
            is_in_base (bool): Whether this translation is in the base set
            
        Returns:
            TranslationGroup: A new TranslationGroup instance
        """
        context = (entry.msgctxt or '').strip() if getattr(entry, 'msgctxt', None) is not None else ''
        group = cls(entry.msgid, is_in_base=is_in_base, context=context or None)
        group.has_plural = bool(entry.msgid_plural)
        
        # Handle comments
        if entry.comment:
            group.usage_comment = str(entry.comment)
        if entry.tcomment:
            group.tcomment = str(entry.tcomment)
            
        # Handle occurrences (file references)
        if entry.occurrences:
            group.occurrences = list(entry.occurrences)
            
        return group

    @property
    def message_context(self) -> str:
        """The gettext ``msgctxt``; empty if there is none."""
        return "" if self.context_is_bundle else self.key.context

    def add_translation(self, locale, msgstr):
        """Set the translation. A new text counts as confirmed; the same text stays unconfirmed."""
        if not self.is_unconfirmed(locale, msgstr):
            self.fuzzy_locales.discard(locale)
        self.values[locale] = msgstr

    def get_former_translation(self, locale) -> str:
        """The former message's translation, as a suggestion while this one has none; else empty."""
        if (
            self.former is None or locale == self.default_locale
            or self.value_as_text(self.values.get(locale)).strip()
        ):
            return ""
        text = self.value_as_text(self.former.values.get(locale))
        return text if text.strip() else ""

    def is_unconfirmed(self, locale, text) -> bool:
        """Whether *text* is the locale's translation, in either Unicode form, and not confirmed."""
        return locale in self.fuzzy_locales and unescape_unicode(
            self.value_as_text(text)
        ) == self.get_translation_unescaped_as_text(locale)
    
    def get_translation(self, locale, fail_on_key_error=False):
        try:
            return self.values[locale]
        except KeyError as e:
            if fail_on_key_error:
               raise e
            if locale == self.default_locale:
                return self.key.msgid
            return ""

    def get_source_text(self, default_locale) -> tuple[str, str]:
        """Text to translate from and the locale it is in.

        Prefers the default locale, then ``en``. The key itself is used when either of them has
        no entry at all. The text is empty when there is nothing to translate from.
        """
        for locale in (default_locale, "en"):
            text = self.value_as_text(self.values.get(locale))
            if text:
                return text, locale
        if default_locale not in self.values or "en" not in self.values:
            return self.key.msgid, default_locale
        return "", default_locale

    def get_translation_escaped(self, locale, fail_on_key_error=False):
        translation = self.get_translation(locale, fail_on_key_error)
        if isinstance(translation, list):
            return _map_translation_list_strings(translation, escape_unicode)
        return escape_unicode(translation)

    def get_translation_unescaped(self, locale, fail_on_key_error=False):
        translation = self.get_translation(locale, fail_on_key_error)
        if isinstance(translation, list):
            return _map_translation_list_strings(translation, unescape_unicode)
        return unescape_unicode(translation)

    @staticmethod
    def value_as_text(stored: Any) -> str:
        """Flatten a stored translation (str or list of lines, possibly nested) to one string."""
        return _locale_value_as_text(stored)

    def get_translation_as_text(self, locale, fail_on_key_error=False) -> str:
        return self.value_as_text(self.get_translation(locale, fail_on_key_error))

    def get_translation_escaped_as_text(self, locale, fail_on_key_error=False) -> str:
        return self.value_as_text(self.get_translation_escaped(locale, fail_on_key_error))

    def get_translation_unescaped_as_text(self, locale, fail_on_key_error=False) -> str:
        return self.value_as_text(self.get_translation_unescaped(locale, fail_on_key_error))

    def _is_missing(self, locale) -> bool:
        """Whether the locale has no translation. A catalog can list it with an empty text."""
        if locale not in self.values:
            return True
        value = self.values[locale]
        if isinstance(value, list):
            return len(value) == 0
        return not str(value).strip()

    def get_missing_locales(self, expected_locales):
        return [locale for locale in expected_locales if self._is_missing(locale)]

    def _translations_to_compare(self) -> List[tuple[str, Any]]:
        """Locale and value of each translation to compare with the default locale's text.

        Missing translations are left out: they are reported as missing only.
        """
        return [
            (locale, value) for locale, value in self.values.items()
            if locale != self.default_locale and not self._is_missing(locale)
        ]

    def get_encoded_unicode_locales(self):
        """Get locales that have non-ASCII characters encoded in UTF-8.
        
        Returns:
            list: List of locales with non-ASCII characters
        """
        encoded_unicode_locales = []
        for locale, translation in self.values.items():
            text = self.value_as_text(translation)
            if re.search("[^\x00-\x7F]+", text):
                encoded_unicode_locales.append(locale)
        return encoded_unicode_locales

    def get_invalid_escaped_unicode_locales(self):
        """Check for locales that have escaped Unicode sequences (\\uXXXX) which is invalid in UTF-8 context.
        
        Returns:
            list: List of locales with escaped Unicode sequences
        """
        invalid_unicode_locales = []
        for locale, translation in self.values.items():
            if "\\u" in self.value_as_text(translation):
                invalid_unicode_locales.append(locale)
        return invalid_unicode_locales

    def get_invalid_encoded_unicode_locales(self):
        """Check for locales that have non-ASCII characters that aren't properly encoded in UTF-8.
        
        Returns:
            list: List of locales with invalid Unicode characters
        """
        invalid_unicode_locales = []
        for locale, translation in self.values.items():
            text = self.value_as_text(translation)
            # Check for non-ASCII characters that aren't properly encoded
            if any(ord(c) > 127 for c in text):
                # Check if the character is a valid UTF-8 character
                try:
                    # Try to encode and decode to verify it's valid UTF-8
                    text.encode('utf-8').decode('utf-8')
                except UnicodeError:
                    invalid_unicode_locales.append(locale)
        return invalid_unicode_locales

    def get_invalid_unicode_locales(self):
        return list(set(self.get_invalid_escaped_unicode_locales()) | set(self.get_invalid_encoded_unicode_locales()))

    def get_invalid_index_locales(self):
        """Check interpolation/token placeholder compatibility against default locale.

        Historically this validated only `{0}` indices, but now also checks named and
        printf-style placeholders to catch runtime interpolation mismatches.
        """
        invalid_index_locales = []
        default_translation = self.get_translation_as_text(self.default_locale)
        default_signature = PlaceholderSignature.from_text(default_translation)

        for locale, translation in self._translations_to_compare():
            this_signature = PlaceholderSignature.from_text(self.value_as_text(translation))
            if this_signature.is_invalid_for(default_signature):
                invalid_index_locales.append(locale)

        return invalid_index_locales

    def get_invalid_brace_locales(self):
        """Check for mismatched structural brackets across locales.

        ``[]``, ``<>``, ``{}``: open/close counts must match the default locale. A repeated
        placeholder (``{0} … {0}``) counts once.

        ``()``: usually **balance-only** (open count equals close count) so translators may add or
        drop parentheticals for tone. Exception: when the default **or** the locale string is a
        *full-string parenthetical* (trimmed text starts with ``(``/（, balanced counts, and the
        closing ``)``/） either ends the string or is followed only by sentence punctuation such as
        ``.`` *outside* the paren—e.g. ``(….)`` vs ``(…).``), the other side must match—otherwise the
        locale is invalid.
        """
        invalid_brace_locales = []
        default_translation = self.get_translation_as_text(self.default_locale)

        brace_pairs = [
            ('(', (')', '\uff09')),
            ('[', ']'),
            ('<', '>'),
            ('{', '}'),
        ]

        def _brace_pair_counts(text: str, open_brace: str, close_brace) -> tuple[int, int]:
            """Return (open_count, close_count) for one structural pair.

            For ``(``, ``)`` counts include full-width （ U+FF08 / ） U+FF09 so CJK typography
            matches ASCII.
            """
            if open_brace == '(':
                opens = text.count('(') + text.count('\uff08')
            else:
                opens = text.count(open_brace)
            if isinstance(close_brace, tuple):
                closes = sum(text.count(c) for c in close_brace)
            else:
                closes = text.count(close_brace)
            return opens, closes

        def _is_fully_wrapped_parenthetical(s: str, open_count: int, close_count: int) -> bool:
            """True when the string is a full parenthetical, including ``(...).`` (stop outside ``)``)."""
            t = (s or "").strip()
            if open_count == 0:
                return False
            if len(t) < 2:
                return False
            if t[0] not in ('(', '\uff08'):
                return False
            u = strip_sentence_punct_after_close_paren(t)
            if len(u) < 2:
                return False
            if u[-1] not in (')', '\uff09'):
                return False
            return open_count == close_count and open_count >= 1

        default_counts = {}
        open_paren_count = -1
        close_paren_count = -1
        for open_brace, close_brace in brace_pairs:
            default_counts[open_brace] = _brace_pair_counts(
                _drop_repeated_placeholders(default_translation), open_brace, close_brace
            )
            if open_brace == '(':
                open_paren_count = default_counts[open_brace][0]
                close_paren_count = default_counts[open_brace][1]

        if open_paren_count > 0:
            default_full_paren = _is_fully_wrapped_parenthetical(default_translation, open_paren_count, close_paren_count)
        else:
            default_full_paren = False

        for locale, translation in self._translations_to_compare():
            loc_full_paren = False
            text = _drop_repeated_placeholders(self.value_as_text(translation))

            for open_brace, close_brace in brace_pairs:
                open_count, close_count = _brace_pair_counts(text, open_brace, close_brace)

                if open_brace == '(':
                    loc_full_paren = _is_fully_wrapped_parenthetical(text, open_count, close_count)
                    if open_count != close_count:
                        invalid_brace_locales.append(locale)
                        break
                    continue

                default_open, default_close = default_counts[open_brace]
                if open_count != default_open or close_count != default_close:
                    invalid_brace_locales.append(locale)
                    break
            else:
                if default_full_paren != loc_full_paren:
                    invalid_brace_locales.append(locale)

        return invalid_brace_locales

    def get_invalid_leading_space_locales(self):
        """Check if leading and trailing spaces match the default locale.
        
        Returns:
            list: List of locales with mismatched leading or trailing spaces compared to default locale
        """
        invalid_space_locales = []
        default_translation = self.get_translation_as_text(self.default_locale)
        
        # Get default locale space counts
        default_leading_spaces = len(default_translation) - len(default_translation.lstrip())
        default_trailing_spaces = len(default_translation) - len(default_translation.rstrip())
        
        for locale, translation in self._translations_to_compare():
            text = self.value_as_text(translation)
            # Get this locale's space counts
            leading_spaces = len(text) - len(text.lstrip())
            trailing_spaces = len(text) - len(text.rstrip())
            
            # Check if either leading or trailing spaces don't match default
            if (leading_spaces != default_leading_spaces or 
                trailing_spaces != default_trailing_spaces):
                invalid_space_locales.append(locale)
                
        return invalid_space_locales

    def get_invalid_newline_locales(self):
        """Check if newline characters match the default locale.
        
        Returns:
            list: List of locales with mismatched newline characters compared to default locale
        """
        invalid_newline_locales = []
        default_translation = self.get_translation_as_text(self.default_locale)
        
        # Count explicit newlines in default
        default_explicit_newlines = default_translation.count('\\n')
        default_encoded_newlines = default_translation.count('\n')
        
        for locale, translation in self._translations_to_compare():
            text = self.value_as_text(translation)
            # Count newlines in this locale
            explicit_newlines = text.count('\\n')
            encoded_newlines = text.count('\n')
            
            # Check if counts match default locale
            if explicit_newlines != default_explicit_newlines or encoded_newlines != default_encoded_newlines:
                invalid_newline_locales.append(locale)
                
        return invalid_newline_locales

    def get_invalid_character_set_locales(
        self,
        threshold_percentage=40,
        ignore_patterns: tuple[str, ...] = tuple(),
    ):
        """Get locales whose text script profile mismatches locale expectations.

        Args:
            threshold_percentage (int): Percentage threshold used by character-set checks.

        Returns:
            list: Locales flagged by character-set mismatch rules.
        """
        threshold = max(0, min(100, int(threshold_percentage))) / 100.0
        values_as_text = {loc: self.value_as_text(v) for loc, v in self.values.items()}
        return InvalidCharacterSetAnalyzer.find_invalid_locales(
            values_as_text,
            threshold,
            ignore_patterns=(*ignore_patterns, *(p.pattern for p in self.project_rules.protected_patterns)),
            default_locale=self.default_locale,
        )

    def get_other_errors(self) -> Dict[str, List[str]]:
        """Check ids of the errors without a category of their own, by locale.

        ``protected_text``: an option, command, file name or other protected text was changed.
        ``escaped_quotes``: a literal ``\\"`` that the original does not have.
        ``foreign_letters``: see :meth:`InvalidCharacterSetAnalyzer.has_foreign_letters`.
        ``fuzzy``: marked in the file as not confirmed.
        """
        original = self.get_translation_as_text(self.default_locale)
        errors: Dict[str, List[str]] = {}
        for locale, value in self.values.items():
            text = self.value_as_text(value)
            if locale == self.default_locale or not text.strip():
                continue
            found = []
            if not keeps_protected_text(original, text, self.project_rules.protected_patterns):
                found.append("protected_text")
            if '\\"' in text and '\\"' not in (original or self.key.msgid):
                found.append("escaped_quotes")
            if InvalidCharacterSetAnalyzer.has_foreign_letters(locale, text, original or self.key.msgid):
                found.append("foreign_letters")
            if locale in self.fuzzy_locales:
                found.append("fuzzy")
            if found:
                errors[locale] = found
        return errors

    def get_other_error_locales(self) -> List[str]:
        return list(self.get_other_errors())

    # Backward-compat alias for existing callers while naming migrates.
    def get_invalid_non_latin_locales_for_latin_locales(
        self, threshold_percentage=40, ignore_patterns: tuple[str, ...] = tuple()
    ):
        return self.get_invalid_character_set_locales(threshold_percentage, ignore_patterns)

    def collect_quality_review_findings(
        self,
        default_locale: str,
        locales: List[str],
        excluded_msgids: Set[str],
        latin_ignore_patterns: tuple[str, ...] = tuple(),
        use_builtin_exclusions: bool = True,
        rules: ProjectRules = ProjectRules(),
    ) -> list:
        """Run advisory quality checks for this group (see :mod:`i18n.translation_quality_review`)."""
        from i18n.translation_quality_review import collect_findings_for_group

        if self.key.msgid in excluded_msgids:
            return []
        return collect_findings_for_group(
            self,
            default_locale,
            locales,
            latin_ignore_patterns=latin_ignore_patterns,
            use_builtin_exclusions=use_builtin_exclusions,
            rules=rules,
        )

    def has_translation_changes(self, other: 'TranslationGroup') -> bool:
        """Compare this translation group with another to check if translations have changed.
        
        This method compares the actual translation values, ignoring metadata like
        occurrences, comments, etc. Only changes to the actual translation strings
        are considered meaningful changes.
        
        Args:
            other (TranslationGroup): The other translation group to compare with
            
        Returns:
            bool: True if any translation values have changed, False otherwise
        """
        # Check if the key is the same
        if self.key != other.key:
            return True

        # Get all unique locales from both groups
        all_locales = set(self.values.keys()) | set(other.values.keys())
        
        # Compare translation values for each locale
        for locale in all_locales:
            self_translation = self.get_translation(locale)
            other_translation = other.get_translation(locale)
            
            if self_translation != other_translation:
                return True
        
        return False

    def fix_ensure_encoded_unicode(self, invalid_locales):
        for locale in self.values:
            if locale in invalid_locales and isinstance(self.values[locale], str):
                self.values[locale] = unescape_unicode(self.values[locale])

    def fix_leading_and_trailing_spaces(self, invalid_locales) -> bool:
        """Give the translations of ``invalid_locales`` the outer whitespace of the original.

        Returns whether anything changed.
        """
        original = self.get_translation_as_text(self.default_locale)
        fixed = False
        for locale, translation in self.values.items():
            if locale not in invalid_locales or locale == self.default_locale or not isinstance(translation, str):
                continue
            candidate = with_outer_whitespace_of(original, translation)
            if candidate != translation:
                self.values[locale] = candidate
                fixed = True
        return fixed

    def fix_invalid_explicit_newlines(self, default_locale=None):
        """Replace a literal ``\\n`` in translations with a newline where the original has newlines.

        A literal ``\\n`` can be intended (``C:\\new``), so a translation is changed only if the
        original has no literal ``\\n`` and the result has as many newlines as the original.
        The default locale's own value is never changed.

        Args:
            default_locale (str, optional): The project's default locale. Defaults to the
                                            globally configured one.
        """
        default_locale = default_locale or self.default_locale
        original = self.value_as_text(self.values.get(default_locale)) or self.key.msgid
        if "\\n" in original:
            return False

        fixed = False
        for locale, translation in self.values.items():
            if locale == default_locale or not isinstance(translation, str) or "\\n" not in translation:
                continue
            candidate = translation.replace("\\n", "\n")
            if candidate.count("\n") == original.count("\n"):
                self.values[locale] = candidate
                fixed = True

        return fixed

    def get_invalid_translations(
        self,
        locales,
        ignore_patterns: tuple[str, ...] = tuple(),
    ) -> InvalidTranslationGroupLocales:
        """Get all invalid translation locales for this group.
        
        Returns:
            InvalidTranslationGroupLocales: Container with all types of invalid translations
        """
        invalid_locales = InvalidTranslationGroupLocales()
        invalid_locales.missing_locales = self.get_missing_locales(locales)
        invalid_locales.invalid_unicode_locales = self.get_invalid_unicode_locales()
        invalid_locales.invalid_index_locales = self.get_invalid_index_locales()
        invalid_locales.invalid_brace_locales = self.get_invalid_brace_locales()
        invalid_locales.invalid_leading_space_locales = self.get_invalid_leading_space_locales()
        invalid_locales.invalid_newline_locales = self.get_invalid_newline_locales()
        invalid_locales.invalid_character_set_locales = self.get_invalid_character_set_locales(
            ignore_patterns=ignore_patterns
        )
        invalid_locales.other_errors = self.get_other_errors()
        invalid_locales.other_error_locales = list(invalid_locales.other_errors)
        return invalid_locales