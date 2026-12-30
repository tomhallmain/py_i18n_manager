"""Changes to the open project that the model of the chat asks for.

They are only collected and checked here. The user confirms them before anything is changed.
"""

from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .chat_queries import (
    QueryError, find_groups, get_skip, get_string, get_strings, known_locales, limited, project_name,
)
from .project_comparison import Catalog, ProjectCatalogs, ProjectReadError, references_of, search
from .project_rules import ProjectRules
from .prompt_context import build_prompt_context, build_rules_context
from .translation_checks import AnswerChecker
from .translation_group import TranslationGroup, TranslationKey

MAX_MESSAGES = 60
MAX_FILES = 50


@dataclass(frozen=True)
class ProposedChanges:
    """Rows of a correction list for one catalog of one project."""

    path: str
    pot_domain: Optional[str]
    rows: List[Dict[str, str]]


@dataclass
class _ReadMessage:
    """A message that the model has seen in full, with its texts by locale as stored then."""

    path: str
    pot_domain: Optional[str]
    key: TranslationKey
    texts: Dict[str, str] = field(default_factory=dict)


class ChangeCollector:
    """Runs the queries "read" and "change". Messages that were read are known for the whole conversation."""

    def __init__(self, catalogs: ProjectCatalogs):
        self._catalogs = catalogs
        self._catalog: Optional[Catalog] = None
        self._checker = AnswerChecker("en")
        self._proposals: Mapping[str, Mapping[str, str]] = {}
        self._read: Dict[str, _ReadMessage] = {}
        self._rows: Dict[Tuple[TranslationKey, str], Dict[str, str]] = {}

    def start(
        self, catalog: Optional[Catalog], checker: Optional[AnswerChecker],
        proposals: Mapping[str, Mapping[str, str]],
    ) -> None:
        """Begin a question. ``catalog`` is the copy of the open project; without it, nothing can be changed."""
        self._catalog = catalog
        self._checker = checker or self._checker
        self._proposals = proposals
        self._rows = {}

    def changes(self) -> Optional[ProposedChanges]:
        """The changes collected for the question."""
        if not self._rows or self._catalog is None:
            return None
        return ProposedChanges(self._catalog.path, self._catalog.pot_domain, list(self._rows.values()))

    def _require_catalog(self) -> Catalog:
        if self._catalog is None:
            raise QueryError("No project is open and loaded, so nothing can be changed.")
        return self._catalog

    def read(self, query: Mapping[str, Any]) -> dict:
        """Messages of the open project in full, with ids for changes."""
        catalog = self._require_catalog()
        locales = known_locales(catalog, get_strings(query, "locales")) or catalog.translated_locales
        msgids, place, skip = get_strings(query, "msgids"), get_string(query, "used_in").strip(), get_skip(query)
        text = get_string(query, "text")
        result: Dict[str, Any] = {}
        if msgids:
            groups, not_found = [], []
            for msgid in msgids:
                try:
                    groups.extend(find_groups(catalog, msgid))
                except QueryError:
                    not_found.append(msgid)
            if not_found:
                result["not_found"] = not_found
        else:
            groups = catalog.groups
        if place:
            groups = [group for group in groups if _is_used_in(catalog, group, place)]
            if not groups:
                return {**result, "error": f"No message is used in {place}.", "places": _places(catalog)}
        if text.strip():
            keys = {hit.key for hit in search("", catalog, text, locales)}
            groups = [group for group in groups if group.key in keys]
        groups = list({id(group): group for group in groups}.values())
        plural_count = sum(group.has_plural for group in groups)
        if plural_count:
            result["left_out_with_plural_forms"] = plural_count
        groups = [group for group in groups if not group.has_plural]
        rules = self._checker.rules
        items = [self._describe(catalog, group, locales) for group in groups[skip:skip + MAX_MESSAGES]]
        shown = limited(items, MAX_MESSAGES)
        result["found"] = len(groups)
        style = build_rules_context(ProjectRules(styles=rules.styles), "", locales)
        if style:
            result["rules"] = style
        result["messages"] = [
            {"id": self._remember(catalog, group, locales), **item}
            for group, item in zip(groups[skip:], shown)
        ]
        if skip + len(shown) < len(groups):
            result["continue_with_skip"] = skip + len(shown)
        return result

    def _describe(self, catalog: Catalog, group: TranslationGroup, locales: Sequence[str]) -> dict:
        source = catalog.source_text(group)
        # The form of address is the same for all messages, so it is in the result once.
        rules = build_rules_context(replace(self._checker.rules, styles={}), source, locales)
        context = build_prompt_context([group], source)
        unconfirmed = sorted(group.fuzzy_locales.intersection(locales))
        return {
            "source": source,
            **({"context": context} if context else {}),
            **({"rules": rules} if rules else {}),
            "translations": {
                locale: group.get_translation_unescaped_as_text(locale) for locale in locales
                if not isinstance(group.values.get(locale), list)
            },
            **({"not_confirmed": unconfirmed} if unconfirmed else {}),
        }

    def _remember(self, catalog: Catalog, group: TranslationGroup, locales: Sequence[str]) -> str:
        texts = {locale: group.get_translation_as_text(locale) for locale in locales}
        for number, known in self._read.items():
            if (known.path, known.pot_domain, known.key) == (catalog.path, catalog.pot_domain, group.key):
                known.texts.update(texts)
                return number
        number = f"m{len(self._read) + 1}"
        self._read[number] = _ReadMessage(catalog.path, catalog.pot_domain, group.key, texts)
        return number

    def change(self, query: Mapping[str, Any]) -> dict:
        """Collect changes. One that fails a check is kept as such until it is replaced."""
        self._require_catalog()
        items = query.get("changes")
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list) or not items or not all(isinstance(item, dict) for item in items):
            raise QueryError('"changes" must be a list of objects.')
        collected, rejected = 0, []
        for item in items:
            try:
                problems = self._collect(item, get_string(query, "reason"))
            except (QueryError, ProjectReadError) as e:
                problems = [str(e)]
            if problems:
                rejected.append({
                    **{name: item[name] for name in ("id", "proposal", "locale") if name in item},
                    "problems": problems,
                })
            else:
                collected += 1
        result: Dict[str, Any] = {"collected": collected, "waiting_for_confirmation": len(self._rows)}
        if rejected:
            result["rejected"] = rejected
            result["note"] = "Correct the rejected changes and send only these again."
        return result

    def _collect(self, item: Mapping[str, Any], common_reason: str) -> List[str]:
        """Add one change; returns the errors that the checks found. Raises QueryError if it is impossible."""
        catalog = self._require_catalog()
        reason = " ".join(get_string(item, "reason").split())
        common_reason = " ".join(common_reason.split())
        if number := get_string(item, "proposal").strip():
            row = self._proposals.get(number)
            if row is None:
                raise QueryError(f"Unknown proposal: {number}")
            key = TranslationKey(row["msgid"], context=row.get("msgctxt", ""))
            locale, shown, text = row["locale"], row["current"], row["proposed"]
            reason = reason or row.get("note", "")
        else:
            known = self._read.get(get_string(item, "id").strip(" []"))
            if known is None:
                raise QueryError('Unknown id. Read the message with "read" first.')
            if (known.path, known.pot_domain) != (catalog.path, catalog.pot_domain):
                raise QueryError("This message belongs to a project or POT file that is no longer open.")
            key, text = known.key, None
            locale, = known_locales(catalog, [get_string(item, "locale")])
            if locale not in known.texts:
                raise QueryError(f'Read the message with the language {locale} first.')
            shown = known.texts[locale]
        group = catalog.group_for(key)
        if group is None:
            raise QueryError("The message is no longer in the project.")
        known_locales(catalog, [locale])
        if group.has_plural or isinstance(group.values.get(locale), list):
            raise QueryError("Plural forms and lists of values cannot be changed.")
        current = group.get_translation_as_text(locale)
        if current != shown:
            raise QueryError('The text has changed since you read it. Read it again with "read".')
        if text is None:
            text = self._requested_text(catalog, group, locale, item)
        reason = reason or common_reason
        if not reason:
            raise QueryError('"reason" is missing.')
        source, source_locale = group.get_source_text(catalog.default_locale)
        source = source or group.key.msgid
        text = self._checker.repaired(source, text)
        if not text.strip():
            raise QueryError("The new text is empty. Translations cannot be deleted.")
        if text == group.get_translation_unescaped_as_text(locale):
            raise QueryError("The new text is the current one.")
        self._rows[key, locale] = {
            "locale": locale, "msgctxt": key.context, "msgid": key.msgid, "source": source,
            "current": current, "proposed": text, "severity": "", "note": reason,
        }
        return [error.description for error in self._checker.find_errors(source, locale, text, source_locale)]

    def _requested_text(
        self, catalog: Catalog, group: TranslationGroup, locale: str, item: Mapping[str, Any]
    ) -> str:
        """The text given by the model, or the one that another project has for the message."""
        if not (project := get_string(item, "from_project").strip()):
            return get_string(item, "text")
        name = project_name(self._catalogs, project)
        other = self._catalogs.get(name)
        groups = other.find(catalog.match_texts(group))
        groups = [found for found in groups if found.message_context == group.message_context] or groups
        texts = {reference.texts[locale] for reference in references_of(other, groups, [locale])}
        if not texts:
            raise QueryError(f"{name} has no confirmed translation of this message for {locale}.")
        if len(texts) > 1:
            raise QueryError(f"{name} has several translations of this message. Give the wanted one as text.")
        return texts.pop()


def _is_used_in(catalog: Catalog, group: TranslationGroup, place: str) -> bool:
    """Whether a file with the message has *place* in its path; without file references, its key counts."""
    places = [str(path) for path, _line in group.occurrences or ()]
    if not catalog.is_gettext:
        places += [group.key.msgid, group.key.context]
    return any(place.casefold() in text.replace("\\", "/").casefold() for text in places)


def _places(catalog: Catalog) -> List[str]:
    """Values for "used_in": files, or the first two parts of the keys."""
    if catalog.is_gettext:
        places = {str(path) for group in catalog.groups for path, _line in group.occurrences or ()}
    else:
        places = {".".join(group.key.msgid.split(".")[:2]) for group in catalog.groups}
    return sorted(places)[:MAX_FILES]
