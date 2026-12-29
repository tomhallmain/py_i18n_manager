from enum import Enum
import os
from typing import Optional

from utils.config import config_manager
from utils.translations import _


class AppInfo(Enum):
    SERVICE_NAME = "MyPersonalApplicationsService"
    APP_IDENTIFIER = "py_i18n_manager"


class Globals:
    HOME = os.path.expanduser("~")
    DEFAULT_WORKFLOW = config_manager.get("default_workflow", "audit")
    SKIP_CONFIRMATIONS = config_manager.get("skip_confirmations", False)

class WorkflowType(Enum):
    AUDIT = "audit"
    OVERWRITE_PO_FILES = "overwrite_po_files"
    OVERWRITE_MO_FILES = "overwrite_mo_files"

class Language(Enum):
    PYTHON = "Python"

class ProjectType(Enum):
    """Enum for different project types that support internationalization."""
    PYTHON = "python"
    RUBY = "ruby"
    JAVA = "java"
    JAVASCRIPT = "javascript"
    
    def get_display_name(self) -> str:
        """Get the display name for this project type.
        
        Returns:
            str: The display name
        """
        if self == ProjectType.PYTHON:
            return _("Python")
        elif self == ProjectType.RUBY:
            return _("Ruby")
        elif self == ProjectType.JAVA:
            return _("Java")
        elif self == ProjectType.JAVASCRIPT:
            return _("JavaScript")
        return self.value
    
    @classmethod
    def from_display_name(cls, display_name: str) -> 'ProjectType':
        """Get the enum value from a display name.
        
        Args:
            display_name: The display name to match
            
        Returns:
            ProjectType: The matching enum value
        """
        if display_name == _("Python"):
            return cls.PYTHON
        elif display_name == _("Ruby"):
            return cls.RUBY
        elif display_name == _("Java"):
            return cls.JAVA
        elif display_name == _("JavaScript"):
            return cls.JAVASCRIPT
        raise ValueError(f"Unknown project type: {display_name}")

class SourceExcerptMode(str, Enum):
    """When source code around a message goes along with an LLM translation request."""
    LOCAL_ONLY = "local_only"  # only to a server on this computer
    ALWAYS = "always"
    NEVER = "never"

    @classmethod
    def from_value(cls, value) -> 'SourceExcerptMode':
        """Mode for a stored value: LOCAL_ONLY if none is stored, NEVER if it is not recognized."""
        if value is None:
            return cls.LOCAL_ONLY
        try:
            return cls(value)
        except ValueError:
            return cls.NEVER


class LLMTranslationMode(str, Enum):
    """How "Translate All (LLM)" batches requests.

    PER_LOCALE issues one LLM request per (key, locale) pair - the original behavior, which
    works better with small/local models that are less reliable at following structured
    multi-value output instructions.

    PER_KEY_ALL_LOCALES issues one LLM request per key, asking for every missing locale's
    translation at once. This is much faster (far fewer requests) but needs a model that
    reliably returns a JSON object covering multiple locales in one response.
    """
    PER_LOCALE = "per_locale"
    PER_KEY_ALL_LOCALES = "per_key_all_locales"

    def get_display_name(self) -> str:
        """Get the display name for this mode.

        Returns:
            str: The display name
        """
        if self == LLMTranslationMode.PER_LOCALE:
            return _("One locale at a time")
        elif self == LLMTranslationMode.PER_KEY_ALL_LOCALES:
            return _("All locales for a key at once")
        return self.value

    @classmethod
    def from_value(cls, value, default: Optional['LLMTranslationMode'] = None) -> 'LLMTranslationMode':
        """Coerce a raw string (e.g. loaded from settings) into a mode, tolerating bad/missing values.

        Args:
            value: A LLMTranslationMode, its string value, or an unrecognized/None value
            default: Mode to fall back to; defaults to PER_LOCALE if not given

        Returns:
            LLMTranslationMode: The matching mode, or the default/fallback
        """
        if isinstance(value, cls):
            return value
        try:
            return cls(value)
        except (ValueError, TypeError):
            return default if default is not None else cls.PER_LOCALE


class TranslationStatus(Enum):
    """Enum for different translation status types."""
    MISSING = "Missing"
    INVALID_UNICODE = "Invalid Unicode"
    INVALID_INDICES = "Invalid Indices"
    INVALID_BRACES = "Invalid Braces"
    INVALID_LEADING_SPACE = "Invalid Leading Space"
    INVALID_NEWLINE = "Invalid Newline"
    INVALID_CHARACTER_SET = "Invalid Character Set"
    OTHER_ERRORS = "Other Errors"

    def get_translated_value(self) -> str:
        """Get the translated value for this status.
        
        Returns:
            str: The translated value
        """
        if self == TranslationStatus.MISSING:
            return _("Missing")
        elif self == TranslationStatus.INVALID_UNICODE:
            return _("Invalid Unicode")
        elif self == TranslationStatus.INVALID_INDICES:
            return _("Invalid Indices")
        elif self == TranslationStatus.INVALID_BRACES:
            return _("Invalid Braces")
        elif self == TranslationStatus.INVALID_LEADING_SPACE:
            return _("Invalid Leading Space")
        elif self == TranslationStatus.INVALID_NEWLINE:
            return _("Invalid Newline")
        elif self == TranslationStatus.INVALID_CHARACTER_SET:
            return _("Invalid Character Set")
        elif self == TranslationStatus.OTHER_ERRORS:
            return _("Other Errors")
        return self.value

    @classmethod
    def from_translated_value(cls, translated_value: str) -> 'TranslationStatus':
        """Get the enum value from a translated string.
        
        Args:
            translated_value: The translated string to match
            
        Returns:
            TranslationStatus: The matching enum value
        """
        if translated_value == _("Missing"):
            return cls.MISSING
        elif translated_value == _("Invalid Unicode"):
            return cls.INVALID_UNICODE
        elif translated_value == _("Invalid Indices"):
            return cls.INVALID_INDICES
        elif translated_value == _("Invalid Braces"):
            return cls.INVALID_BRACES
        elif translated_value == _("Invalid Leading Space"):
            return cls.INVALID_LEADING_SPACE
        elif translated_value == _("Invalid Newline"):
            return cls.INVALID_NEWLINE
        elif translated_value == _("Invalid Character Set"):
            return cls.INVALID_CHARACTER_SET
        elif translated_value == _("Other Errors"):
            return cls.OTHER_ERRORS
        raise ValueError(f"Unknown translation status: {translated_value}")

class TranslationFilter(Enum):
    """Enum for translation filter options."""
    ALL = "All"
    MISSING = "Missing"
    INVALID_UNICODE = "Invalid Unicode"
    INVALID_INDICES = "Invalid Indices"
    INVALID_BRACES = "Invalid Braces"
    INVALID_LEADING_SPACE = "Invalid Leading Space"
    INVALID_NEWLINE = "Invalid Newline"
    INVALID_CHARACTER_SET = "Invalid Character Set"
    OTHER_ERRORS = "Other Errors"

    def get_translated_value(self) -> str:
        """Get the translated value for this filter.
        
        Returns:
            str: The translated value
        """
        if self == TranslationFilter.ALL:
            return _("All")
        elif self == TranslationFilter.MISSING:
            return _("Missing")
        elif self == TranslationFilter.INVALID_UNICODE:
            return _("Invalid Unicode")
        elif self == TranslationFilter.INVALID_INDICES:
            return _("Invalid Indices")
        elif self == TranslationFilter.INVALID_BRACES:
            return _("Invalid Braces")
        elif self == TranslationFilter.INVALID_LEADING_SPACE:
            return _("Invalid Leading Space")
        elif self == TranslationFilter.INVALID_NEWLINE:
            return _("Invalid Newline")
        elif self == TranslationFilter.INVALID_CHARACTER_SET:
            return _("Invalid Character Set")
        elif self == TranslationFilter.OTHER_ERRORS:
            return _("Other Errors")
        return self.value

    @classmethod
    def from_translated_value(cls, translated_value: str) -> 'TranslationFilter':
        """Get the enum value from a translated string.
        
        Args:
            translated_value: The translated string to match
            
        Returns:
            TranslationFilter: The matching enum value
        """
        if translated_value == _("All"):
            return cls.ALL
        elif translated_value == _("Missing"):
            return cls.MISSING
        elif translated_value == _("Invalid Unicode"):
            return cls.INVALID_UNICODE
        elif translated_value == _("Invalid Indices"):
            return cls.INVALID_INDICES
        elif translated_value == _("Invalid Braces"):
            return cls.INVALID_BRACES
        elif translated_value == _("Invalid Leading Space"):
            return cls.INVALID_LEADING_SPACE
        elif translated_value == _("Invalid Newline"):
            return cls.INVALID_NEWLINE
        elif translated_value == _("Invalid Character Set"):
            return cls.INVALID_CHARACTER_SET
        elif translated_value == _("Other Errors"):
            return cls.OTHER_ERRORS
        raise ValueError(f"Unknown translation filter: {translated_value}")

    def to_status(self) -> TranslationStatus:
        """Convert filter to status if applicable.
        
        Returns:
            TranslationStatus: The corresponding status, or None if ALL
        """
        if self == TranslationFilter.ALL:
            return None
        return TranslationStatus[self.name]


class QualityHeuristicKind(str, Enum):
    """Built-in quality-review heuristics; ``value`` is the stable id stored on :class:`QualityReviewFinding`."""

    IDENTICAL_TO_DEFAULT = "identical_to_default"
    IDENTICAL_TO_NONDEFAULT = "identical_to_nondefault"
    LATIN_IN_CJK_LOCALE = "latin_in_cjk_locale"
    LATIN_MIXED_SCRIPT_IN_NON_LATIN_LOCALE = "latin_mixed_script_in_non_latin_locale"
    HIGH_ENGLISH_RATIO = "high_english_ratio"
    STOP_CHARACTER_INCONSISTENCY = "stop_character_inconsistency"
    QUOTE_STYLE_MISMATCH = "quote_style_mismatch"
    PROTECTED_TEXT_CHANGED = "protected_text_changed"
    GLOSSARY_TERM = "glossary_term"
    CUSTOM_RULE = "custom_rule"
    NON_BREAKING_HYPHEN = "non_breaking_hyphen"
    PUNCTUATION_STYLE = "punctuation_style"
    LEADING_CASE_MISMATCH = "leading_case_mismatch"

    @classmethod
    def from_signal(cls, signal: str) -> Optional["QualityHeuristicKind"]:
        try:
            return cls(signal)
        except ValueError:
            return None

    def stable_detail_text(self) -> str:
        """English detail text persisted on findings (gettext msgid)."""
        if self is QualityHeuristicKind.IDENTICAL_TO_DEFAULT:
            return _("Translation equals default locale text.")
        if self is QualityHeuristicKind.IDENTICAL_TO_NONDEFAULT:
            return _("Translation equals another non-default locale's text.")
        if self is QualityHeuristicKind.LATIN_IN_CJK_LOCALE:
            return _(
                "Latin word/run (2+ chars) in a locale that primarily uses a non-Latin script."
            )
        if self is QualityHeuristicKind.LATIN_MIXED_SCRIPT_IN_NON_LATIN_LOCALE:
            return _(
                "Mixed-script leakage: a single Latin character appears inside non-Latin text or as a lone token."
            )
        if self is QualityHeuristicKind.HIGH_ENGLISH_RATIO:
            return _("English token ratio above threshold (heuristic not yet enabled).")
        if self is QualityHeuristicKind.STOP_CHARACTER_INCONSISTENCY:
            return _(
                "Trailing sentence stop does not match the default locale (missing, extra, or wrong character for this locale)."
            )
        if self is QualityHeuristicKind.QUOTE_STYLE_MISMATCH:
            return _(
                "Quote characters do not match the expected style for this locale "
                "(e.g. straight \" \" vs. locale-specific „ “ / « » / 「 」)."
            )
        if self is QualityHeuristicKind.PROTECTED_TEXT_CHANGED:
            return _(
                "An option, command, file name or environment variable from the default locale is missing, changed, or used a different number of times."
            )
        if self is QualityHeuristicKind.GLOSSARY_TERM:
            return _("A term is not translated as set in the project's rules file.")
        if self is QualityHeuristicKind.CUSTOM_RULE:
            return _("A rule from the project's rules file is not met.")
        if self is QualityHeuristicKind.NON_BREAKING_HYPHEN:
            return _("Contains a non-breaking hyphen (U+2011) that the default locale text does not have.")
        if self is QualityHeuristicKind.PUNCTUATION_STYLE:
            return _("The space before or the width of punctuation differs from the project's rules file.")
        if self is QualityHeuristicKind.LEADING_CASE_MISMATCH:
            return _("Starts with a capital letter where the default locale text starts with a small one, or vice versa.")
        raise AssertionError(f"unhandled heuristic: {self!r}")

    def get_display_name(self) -> str:
        if self is QualityHeuristicKind.IDENTICAL_TO_DEFAULT:
            return _("Identical to default")
        if self is QualityHeuristicKind.IDENTICAL_TO_NONDEFAULT:
            return _("Identical to non-default locale")
        if self is QualityHeuristicKind.LATIN_IN_CJK_LOCALE:
            return _("Latin in non-Latin locale")
        if self is QualityHeuristicKind.LATIN_MIXED_SCRIPT_IN_NON_LATIN_LOCALE:
            return _("Mixed-script Latin leakage")
        if self is QualityHeuristicKind.HIGH_ENGLISH_RATIO:
            return _("High English ratio")
        if self is QualityHeuristicKind.STOP_CHARACTER_INCONSISTENCY:
            return _("Stop character inconsistency")
        if self is QualityHeuristicKind.QUOTE_STYLE_MISMATCH:
            return _("Quote style mismatch")
        if self is QualityHeuristicKind.PROTECTED_TEXT_CHANGED:
            return _("Protected text changed")
        if self is QualityHeuristicKind.GLOSSARY_TERM:
            return _("Glossary term")
        if self is QualityHeuristicKind.CUSTOM_RULE:
            return _("Custom rule")
        if self is QualityHeuristicKind.NON_BREAKING_HYPHEN:
            return _("Non-breaking hyphen")
        if self is QualityHeuristicKind.PUNCTUATION_STYLE:
            return _("Punctuation style")
        if self is QualityHeuristicKind.LEADING_CASE_MISMATCH:
            return _("Leading letter case mismatch")
        raise AssertionError(f"unhandled heuristic: {self!r}")

    def get_display_details(self) -> str:
        return self.stable_detail_text()


# Common ISO 639-1 language codes
valid_language_codes = {
    # A
    'aa',  # Afar
    'ab',  # Abkhazian
    'af',  # Afrikaans
    'ak',  # Akan
    'am',  # Amharic
    'ar',  # Arabic
    'an',  # Aragonese
    'hy',  # Armenian
    'as',  # Assamese
    'av',  # Avaric
    'ae',  # Avestan
    'ay',  # Aymara
    'az',  # Azerbaijani
    
    # B
    'ba',  # Bashkir
    'bm',  # Bambara
    'eu',  # Basque
    'be',  # Belarusian
    'bn',  # Bengali
    'bh',  # Bihari languages
    'bi',  # Bislama
    'bs',  # Bosnian
    'br',  # Breton
    'bg',  # Bulgarian
    'my',  # Burmese
    
    # C
    'ca',  # Catalan; Valencian
    'ch',  # Chamorro
    'ce',  # Chechen
    'ny',  # Chichewa; Chewa; Nyanja
    'zh',  # Chinese
    'cv',  # Chuvash
    'kw',  # Cornish
    'co',  # Corsican
    'cr',  # Cree
    'hr',  # Croatian
    'cs',  # Czech
    
    # D
    'da',  # Danish
    'dv',  # Divehi; Dhivehi; Maldivian
    'nl',  # Dutch; Flemish
    'dz',  # Dzongkha
    
    # E
    'en',  # English
    'eo',  # Esperanto
    'et',  # Estonian
    'ee',  # Ewe
    
    # F
    'fo',  # Faroese
    'fj',  # Fijian
    'fi',  # Finnish
    'fr',  # French
    'ff',  # Fulah
    
    # G
    'gl',  # Galician
    'ka',  # Georgian
    'de',  # German
    'el',  # Greek, Modern
    'gn',  # Guarani
    'gu',  # Gujarati
    
    # H
    'ht',  # Haitian; Haitian Creole
    'ha',  # Hausa
    'he',  # Hebrew
    'hz',  # Herero
    'hi',  # Hindi
    'ho',  # Hiri Motu
    'hu',  # Hungarian
    
    # I
    'is',  # Icelandic
    'io',  # Ido
    'ig',  # Igbo
    'id',  # Indonesian
    'ia',  # Interlingua
    'ie',  # Interlingue
    'ga',  # Irish
    'it',  # Italian
    
    # J
    'ja',  # Japanese
    'jv',  # Javanese
    
    # K
    'kl',  # Kalaallisut; Greenlandic
    'kn',  # Kannada
    'kr',  # Kanuri
    'ks',  # Kashmiri
    'kk',  # Kazakh
    'km',  # Central Khmer
    'ki',  # Kikuyu; Gikuyu
    'rw',  # Kinyarwanda
    'ky',  # Kirghiz; Kyrgyz
    'kv',  # Komi
    'kg',  # Kongo
    'ko',  # Korean
    'ku',  # Kurdish
    'kj',  # Kuanyama; Kwanyama
    
    # L
    'la',  # Latin
    'lb',  # Luxembourgish; Letzeburgesch
    'lg',  # Ganda
    'li',  # Limburgan; Limburger; Limburgish
    'ln',  # Lingala
    'lo',  # Lao
    'lt',  # Lithuanian
    'lu',  # Luba-Katanga
    'lv',  # Latvian
    
    # M
    'gv',  # Manx
    'mk',  # Macedonian
    'mg',  # Malagasy
    'ms',  # Malay
    'ml',  # Malayalam
    'mt',  # Maltese
    'mi',  # Maori
    'mr',  # Marathi
    'mh',  # Marshallese
    'mn',  # Mongolian
    
    # N
    'na',  # Nauru
    'nv',  # Navajo; Navaho
    'nd',  # North Ndebele
    'ne',  # Nepali
    'ng',  # Ndonga
    'nb',  # Norwegian Bokmål
    'nn',  # Norwegian Nynorsk
    'no',  # Norwegian
    
    # O
    'ii',  # Sichuan Yi; Nuosu
    'nr',  # South Ndebele
    'oc',  # Occitan
    'oj',  # Ojibwa
    'or',  # Oriya
    'om',  # Oromo
    'os',  # Ossetian; Ossetic
    
    # P
    'pi',  # Pali
    'ps',  # Pashto; Pushto
    'fa',  # Persian
    'pl',  # Polish
    'pt',  # Portuguese
    'pa',  # Punjabi; Panjabi
    
    # Q
    'qu',  # Quechua
    
    # R
    'rm',  # Romansh
    'rn',  # Rundi
    'ro',  # Romanian; Moldavian; Moldovan
    'ru',  # Russian
    
    # S
    'sa',  # Sanskrit
    'sc',  # Sardinian
    'sd',  # Sindhi
    'se',  # Northern Sami
    'sm',  # Samoan
    'sg',  # Sango
    'sr',  # Serbian
    'gd',  # Gaelic; Scottish Gaelic
    'sn',  # Shona
    'si',  # Sinhala; Sinhalese
    'sk',  # Slovak
    'sl',  # Slovenian
    'so',  # Somali
    'st',  # Southern Sotho
    'es',  # Spanish; Castilian
    'su',  # Sundanese
    'sw',  # Swahili
    'ss',  # Swati
    'sv',  # Swedish
    
    # T
    'ta',  # Tamil
    'te',  # Telugu
    'tg',  # Tajik
    'th',  # Thai
    'ti',  # Tigrinya
    'bo',  # Tibetan
    'tk',  # Turkmen
    'tl',  # Tagalog
    'tn',  # Tswana
    'to',  # Tonga
    'tr',  # Turkish
    'ts',  # Tsonga
    'tt',  # Tatar
    'tw',  # Twi
    'ty',  # Tahitian
    
    # U
    'ug',  # Uighur; Uyghur
    'uk',  # Ukrainian
    'ur',  # Urdu
    'uz',  # Uzbek
    
    # V
    've',  # Venda
    'vi',  # Vietnamese
    'vo',  # Volapük
    
    # W
    'wa',  # Walloon
    'cy',  # Welsh
    'wo',  # Wolof
    
    # X
    'fy',  # Western Frisian
    'xh',  # Xhosa
    
    # Y
    'yi',  # Yiddish
    'yo',  # Yoruba
    
    # Z
    'za',  # Zhuang; Chuang
    'zu'   # Zulu
}

# Language codes shown in the locale picker when no cross-project locale history exists.
FALLBACK_SUGGESTED_LANGUAGE_CODES = (
    "en",
    "es",
    "fr",
    "de",
    "it",
    "pt",
    "ja",
    "ko",
    "zh",
    "ru",
)


# Common ISO 3166-1 country codes
valid_country_codes = {
    # A
    'AF',  # Afghanistan
    'AX',  # Åland Islands
    'AL',  # Albania
    'DZ',  # Algeria
    'AS',  # American Samoa
    'AD',  # Andorra
    'AO',  # Angola
    'AI',  # Anguilla
    'AQ',  # Antarctica
    'AG',  # Antigua and Barbuda
    'AR',  # Argentina
    'AM',  # Armenia
    'AW',  # Aruba
    'AU',  # Australia
    'AT',  # Austria
    'AZ',  # Azerbaijan
    
    # B
    'BS',  # Bahamas
    'BH',  # Bahrain
    'BD',  # Bangladesh
    'BB',  # Barbados
    'BY',  # Belarus
    'BE',  # Belgium
    'BZ',  # Belize
    'BJ',  # Benin
    'BM',  # Bermuda
    'BT',  # Bhutan
    'BO',  # Bolivia (Plurinational State of)
    'BQ',  # Bonaire, Sint Eustatius and Saba
    'BA',  # Bosnia and Herzegovina
    'BW',  # Botswana
    'BV',  # Bouvet Island
    'BR',  # Brazil
    'IO',  # British Indian Ocean Territory
    'BN',  # Brunei Darussalam
    'BG',  # Bulgaria
    'BF',  # Burkina Faso
    'BI',  # Burundi
    
    # C
    'CV',  # Cabo Verde
    'KH',  # Cambodia
    'CM',  # Cameroon
    'CA',  # Canada
    'KY',  # Cayman Islands
    'CF',  # Central African Republic
    'TD',  # Chad
    'CL',  # Chile
    'CN',  # China
    'CX',  # Christmas Island
    'CC',  # Cocos (Keeling) Islands
    'CO',  # Colombia
    'KM',  # Comoros
    'CG',  # Congo
    'CD',  # Congo (Democratic Republic of the)
    'CK',  # Cook Islands
    'CR',  # Costa Rica
    'CI',  # Côte d'Ivoire
    'HR',  # Croatia
    'CU',  # Cuba
    'CW',  # Curaçao
    'CY',  # Cyprus
    'CZ',  # Czech Republic
    
    # D
    'DK',  # Denmark
    'DJ',  # Djibouti
    'DM',  # Dominica
    'DO',  # Dominican Republic
    
    # E
    'EC',  # Ecuador
    'EG',  # Egypt
    'SV',  # El Salvador
    'GQ',  # Equatorial Guinea
    'ER',  # Eritrea
    'EE',  # Estonia
    'ET',  # Ethiopia
    
    # F
    'FK',  # Falkland Islands (Malvinas)
    'FO',  # Faroe Islands
    'FJ',  # Fiji
    'FI',  # Finland
    'FR',  # France
    'GF',  # French Guiana
    'PF',  # French Polynesia
    'TF',  # French Southern Territories
    
    # G
    'GA',  # Gabon
    'GM',  # Gambia
    'GE',  # Georgia
    'DE',  # Germany
    'GH',  # Ghana
    'GI',  # Gibraltar
    'GR',  # Greece
    'GL',  # Greenland
    'GD',  # Grenada
    'GP',  # Guadeloupe
    'GU',  # Guam
    'GT',  # Guatemala
    'GG',  # Guernsey
    'GN',  # Guinea
    'GW',  # Guinea-Bissau
    'GY',  # Guyana
    
    # H
    'HT',  # Haiti
    'HM',  # Heard Island and McDonald Islands
    'VA',  # Holy See
    'HN',  # Honduras
    'HK',  # Hong Kong
    'HU',  # Hungary
    
    # I
    'IS',  # Iceland
    'IN',  # India
    'ID',  # Indonesia
    'IR',  # Iran (Islamic Republic of)
    'IQ',  # Iraq
    'IE',  # Ireland
    'IM',  # Isle of Man
    'IL',  # Israel
    'IT',  # Italy
    
    # J
    'JM',  # Jamaica
    'JP',  # Japan
    'JE',  # Jersey
    'JO',  # Jordan
    
    # K
    'KZ',  # Kazakhstan
    'KE',  # Kenya
    'KI',  # Kiribati
    'KP',  # Korea (Democratic People's Republic of)
    'KR',  # Korea (Republic of)
    'KW',  # Kuwait
    'KG',  # Kyrgyzstan
    
    # L
    'LA',  # Lao People's Democratic Republic
    'LV',  # Latvia
    'LB',  # Lebanon
    'LS',  # Lesotho
    'LR',  # Liberia
    'LY',  # Libya
    'LI',  # Liechtenstein
    'LT',  # Lithuania
    'LU',  # Luxembourg
    
    # M
    'MO',  # Macao
    'MK',  # North Macedonia
    'MG',  # Madagascar
    'MW',  # Malawi
    'MY',  # Malaysia
    'MV',  # Maldives
    'ML',  # Mali
    'MT',  # Malta
    'MH',  # Marshall Islands
    'MQ',  # Martinique
    'MR',  # Mauritania
    'MU',  # Mauritius
    'YT',  # Mayotte
    'MX',  # Mexico
    'FM',  # Micronesia (Federated States of)
    'MD',  # Moldova (Republic of)
    'MC',  # Monaco
    'MN',  # Mongolia
    'ME',  # Montenegro
    'MS',  # Montserrat
    'MA',  # Morocco
    'MZ',  # Mozambique
    'MM',  # Myanmar
    
    # N
    'NA',  # Namibia
    'NR',  # Nauru
    'NP',  # Nepal
    'NL',  # Netherlands
    'NC',  # New Caledonia
    'NZ',  # New Zealand
    'NI',  # Nicaragua
    'NE',  # Niger
    'NG',  # Nigeria
    'NU',  # Niue
    'NF',  # Norfolk Island
    'MP',  # Northern Mariana Islands
    'NO',  # Norway
    
    # O
    'OM',  # Oman
    
    # P
    'PK',  # Pakistan
    'PW',  # Palau
    'PS',  # Palestine, State of
    'PA',  # Panama
    'PG',  # Papua New Guinea
    'PY',  # Paraguay
    'PE',  # Peru
    'PH',  # Philippines
    'PN',  # Pitcairn
    'PL',  # Poland
    'PT',  # Portugal
    'PR',  # Puerto Rico
    
    # Q
    'QA',  # Qatar
    
    # R
    'RE',  # Réunion
    'RO',  # Romania
    'RU',  # Russian Federation
    'RW',  # Rwanda
    
    # S
    'BL',  # Saint Barthélemy
    'SH',  # Saint Helena, Ascension and Tristan da Cunha
    'KN',  # Saint Kitts and Nevis
    'LC',  # Saint Lucia
    'MF',  # Saint Martin (French part)
    'PM',  # Saint Pierre and Miquelon
    'VC',  # Saint Vincent and the Grenadines
    'WS',  # Samoa
    'SM',  # San Marino
    'ST',  # Sao Tome and Principe
    'SA',  # Saudi Arabia
    'SN',  # Senegal
    'RS',  # Serbia
    'SC',  # Seychelles
    'SL',  # Sierra Leone
    'SG',  # Singapore
    'SX',  # Sint Maarten (Dutch part)
    'SK',  # Slovakia
    'SI',  # Slovenia
    'SB',  # Solomon Islands
    'SO',  # Somalia
    'ZA',  # South Africa
    'GS',  # South Georgia and the South Sandwich Islands
    'SS',  # South Sudan
    'ES',  # Spain
    'LK',  # Sri Lanka
    'SD',  # Sudan
    'SR',  # Suriname
    'SJ',  # Svalbard and Jan Mayen
    'SZ',  # Eswatini
    'SE',  # Sweden
    'CH',  # Switzerland
    'SY',  # Syrian Arab Republic
    
    # T
    'TW',  # Taiwan, Province of China
    'TJ',  # Tajikistan
    'TZ',  # Tanzania, United Republic of
    'TH',  # Thailand
    'TL',  # Timor-Leste
    'TG',  # Togo
    'TK',  # Tokelau
    'TO',  # Tonga
    'TT',  # Trinidad and Tobago
    'TN',  # Tunisia
    'TR',  # Turkey
    'TM',  # Turkmenistan
    'TC',  # Turks and Caicos Islands
    'TV',  # Tuvalu
    
    # U
    'UG',  # Uganda
    'UA',  # Ukraine
    'AE',  # United Arab Emirates
    'GB',  # United Kingdom of Great Britain and Northern Ireland
    'US',  # United States of America
    'UM',  # United States Minor Outlying Islands
    'UY',  # Uruguay
    'UZ',  # Uzbekistan
    
    # V
    'VU',  # Vanuatu
    'VE',  # Venezuela (Bolivarian Republic of)
    'VN',  # Viet Nam
    'VG',  # Virgin Islands (British)
    'VI',  # Virgin Islands (U.S.)
    
    # W
    'WF',  # Wallis and Futuna
    'EH',  # Western Sahara
    
    # Y
    'YE',  # Yemen
    
    # Z
    'ZM',  # Zambia
    'ZW'   # Zimbabwe
}


# Common script codes
valid_script_codes = {
    'Arab', 'Armn', 'Beng', 'Cans', 'Cher', 'Cyrl', 'Deva', 'Ethi', 'Geor', 'Grek', 'Gujr', 
    'Guru', 'Hang', 'Hani', 'Hans', 'Hant', 'Hebr', 'Hira', 'Jpan', 'Kana', 'Khmr', 'Knda', 
    'Kore', 'Laoo', 'Latn', 'Mlym', 'Mong', 'Mymr', 'Orya', 'Sinh', 'Taml', 'Telu', 'Thai', 
    'Tibt', 'Yiii', 'Zyyy', 'Zzzz'
}
