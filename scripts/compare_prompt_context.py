"""Measures how much the context in LLM translation prompts helps.

Takes texts that are already translated, treats them as missing and has the configured LLM
translate them again with more and more context:

  none        the text alone
  facts       + comments and places of use
  source      + source code
  examples    + similar existing translations, chosen by shared words
  survey      + the request about terms and style
  embeddings  like examples, but chosen by shared words and by meaning

Every variant is a separate request for the same text. The app makes only one of them. As in the
app, a request asks for one locale ("single") or for all locales of a text ("group"); without
--mode the setting of the project counts.

embeddings needs an embedding model on a server with an OpenAI-compatible /v1/embeddings: name it
with --embedding-model, and give --embedding-url if it is not the LLM server.

    python scripts/compare_prompt_context.py run <project>
    python scripts/compare_prompt_context.py run <project> --locale de,fr --mode single
    python scripts/compare_prompt_context.py run <project> --dry-run
    python scripts/compare_prompt_context.py score <results folder>

"run" compares the answers with the existing translations and writes review.csv. "better" and
"worse" only mean that an answer uses more or fewer of the established terms. The numbers cannot
tell whether a translation is wrong: mark those in the "error" column of review.csv with an x,
then "score" counts them per variant. The file does not say which variant an answer is from.

The project is only read. The app's settings are used through a copy.
"""

import argparse
import copy
import csv
import difflib
import io
import json
import math
import operator
import os
import random
import re
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

VARIANTS = ("none", "facts", "source", "examples", "survey", "embeddings")
# These are compared with "examples" too, which they extend or replace.
COMPARED_WITH_EXAMPLES = ("survey", "embeddings")
RESULTS_FILE = "results.json"
REVIEW_FILE = "review.csv"
MAX_TEXT_LENGTH = 500

# When a target word counts as the established translation of a source word.
MIN_TERM_TEXTS = 3
MIN_TERM_ASSOCIATION = 0.5
_TARGET_WORDS = re.compile(r"[^\W\d_]{3,}")
# Endings up to this length count as inflection.
MAX_ENDING_LENGTH = 2

EMBEDDING_BATCH_SIZE = 32
# Servers can reject texts longer than their batch size in tokens.
MAX_EMBEDDED_LENGTH = 500


def use_settings_copy(folder: str) -> None:
    """Point the app at copies of its settings and config; to be called before app imports."""
    from utils.app_paths import CONFIG_DIR_ENV, SETTINGS_PATH_ENV, app_data_dir, env_override

    data_dir = Path(app_data_dir())
    settings = Path(env_override(SETTINGS_PATH_ENV) or data_dir / "settings.json")
    config = Path(env_override(CONFIG_DIR_ENV) or data_dir / "configs") / "user_config.json"
    for path in (settings, config):
        if path.is_file():
            shutil.copy(path, Path(folder) / path.name)
    os.environ[SETTINGS_PATH_ENV] = str(Path(folder) / settings.name)
    os.environ[CONFIG_DIR_ENV] = folder


def stored_project_path(project: str) -> str:
    """Spelling of the project path that the app's settings use, so that its overrides are found."""
    path = os.path.abspath(project)
    try:
        stored = json.loads(Path(os.environ["PY_I18N_MANAGER_SETTINGS_PATH"]).read_text(encoding="utf-8"))
        candidates = list(stored.get("project_settings", {}))
    except (OSError, ValueError, AttributeError):
        candidates = []
    wanted = os.path.normcase(path)
    return next((p for p in candidates if os.path.normcase(os.path.abspath(p)) == wanted), path)


# --- Choice of texts ----------------------------------------------------------------------


def translated_keys(translations, default_locale, locale, ignore_patterns=()):
    """Keys whose translation can serve as a reference."""
    from i18n.translation_examples import significant_words

    keys = []
    for key, group in translations.items():
        source, source_locale = group.get_source_text(default_locale)
        text = group.value_as_text(group.values.get(locale) or "")
        if (not group.is_in_base or source_locale == locale or not text.strip() or text == source
                or len(source) > MAX_TEXT_LENGTH or not significant_words(source)):
            continue
        if not mechanical_errors(group, source, source_locale, locale, text, ignore_patterns):
            keys.append(key)
    return keys


def keys_from_file(path, translations, default_locale):
    """Keys for the message ids or source texts in a file, one per line, and lines not found."""
    by_text = {}
    for key, group in translations.items():
        if group.is_in_base:
            for text in (group.get_source_text(default_locale)[0], key.msgid):
                by_text.setdefault(text.replace("\n", "\\n"), key)
    keys, unknown = {}, []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            key = by_text.get(line) or by_text.get(line.strip())
            if key is None:
                unknown.append(line)
            else:
                keys[key] = None
    return list(keys), unknown


def without_translations(translations, keys, default_locale, locales):
    """Copy of the catalog in which ``keys`` and entries with the same text are untranslated."""
    held_out = {translations[key].get_source_text(default_locale)[0].casefold() for key in keys}
    result = {}
    for key, group in translations.items():
        if group.get_source_text(default_locale)[0].casefold() in held_out:
            group = copy.copy(group)
            group.values = {loc: text for loc, text in group.values.items() if loc not in locales}
        result[key] = group
    return result


# --- Measures -----------------------------------------------------------------------------


def mechanical_errors(group, source, source_locale, locale, text, ignore_patterns=()):
    group = copy.copy(group)
    group.values = {source_locale: source, locale: text}
    group.default_locale = source_locale
    result = group.get_invalid_translations((), ignore_patterns=tuple(ignore_patterns))
    return locale in result.get_invalid_locales()


def _words(text):
    return set(_TARGET_WORDS.findall(text.casefold()))


def _is_form(word, other):
    """Whether two words differ at most in a short ending: Datei/Dateien, erstellt/erstellen."""
    if word == other:
        return True
    common = len(os.path.commonprefix([word, other]))
    shorter, longer = sorted((len(word), len(other)))
    return longer - common <= MAX_ENDING_LENGTH and common >= (4 if common == shorter else 6)


def _has_term(word, term):
    """Whether ``word`` is a form of ``term``, or a compound with it.

    Shorter terms can be part of any word, so they only count as a word or at its start or end.
    """
    if _is_form(word, term):
        return True
    if len(term) < 5 or len(word) < len(term) + 3:
        return False
    if len(term) >= 6 and term in word:
        return True
    return (word.startswith(term) and len(word) > len(term) + 3) or any(
        _is_form(word[-(len(term) + extra):], term) for extra in range(MAX_ENDING_LENGTH + 1)
    )


def uses_term(text, term):
    return any(_has_term(word, term) for word in _words(text))


def established_terms(pairs):
    """Source word stem -> target word that goes with it in most of ``pairs``.

    Derived by counting which words occur together, without the LLM.
    """
    from i18n.translation_examples import significant_words

    texts_with_stem, texts_with_word = defaultdict(set), defaultdict(set)
    for number, (source, text) in enumerate(pairs):
        for stem in significant_words(source):
            texts_with_stem[stem].add(number)
        for word in _words(text):
            texts_with_word[word].add(number)
    # Texts with any form of a word, for the words that are candidates.
    texts_with_term = {}
    terms = {}
    for stem, numbers in texts_with_stem.items():
        if len(numbers) < MIN_TERM_TEXTS:
            continue
        ranking = []
        for term, exact in texts_with_word.items():
            if exact.isdisjoint(numbers):
                continue
            if term not in texts_with_term:
                texts_with_term[term] = set().union(
                    *(found for word, found in texts_with_word.items() if _has_term(word, term))
                )
            found = texts_with_term[term]
            together = len(found & numbers)
            if together >= MIN_TERM_TEXTS:
                ranking.append((-2 * together / (len(numbers) + len(found)), -len(exact), term))
        if ranking and -min(ranking)[0] >= MIN_TERM_ASSOCIATION:
            terms[stem] = min(ranking)[2]
    return terms


def expected_terms(source, reference, terms):
    """Established translations of words in ``source`` that ``reference`` uses as well."""
    from i18n.translation_examples import significant_words

    candidates = {terms[stem] for stem in significant_words(source) if stem in terms}
    return sorted(term for term in candidates if uses_term(reference, term))


def sign_test(better, worse):
    """Probability of a difference at least this uneven if there were no effect."""
    n = better + worse
    if not n:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(max(better, worse), n + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def compared_pairs(variants):
    """``(variant, reference variant)``: each with the first, some with "examples" too."""
    pairs = [(variant, variants[0]) for variant in variants[1:]]
    for variant in variants:
        if variant in COMPARED_WITH_EXAMPLES and "examples" in variants[1:]:
            pairs.append((variant, "examples"))
    return pairs


def rates_by_text(texts, rate):
    """Average of ``rate(text)`` over the locales of each text; None is left out."""
    values = defaultdict(list)
    for text in texts:
        value = rate(text)
        if value is not None:
            values[text["id"]].append(value)
    return {number: sum(found) / len(found) for number, found in values.items()}


def comparison(name, base_name, rates, base, higher_is_better=True):
    """Result of comparing two variants text by text, and the ids of the better and worse texts.

    A text counts once, however many locales it was translated into: their results depend on
    each other.
    """
    better, worse = [], []
    for number in sorted(rates.keys() & base.keys()):
        if rates[number] != base[number]:
            (better if (rates[number] > base[number]) == higher_is_better else worse).append(number)
    line = (f"{name} vs. {base_name}: {len(better)} better, {len(worse)} worse "
            f"(p={sign_test(len(better), len(worse)):.2f})")
    return line, better, worse


def term_changes(text, variant, base):
    """Terms that one variant uses in more of its answers than the other, as "de +a -b"."""
    changes = []
    for term in text["expected_terms"]:
        shares = [
            sum(uses_term(answer["text"], term) for answer in text["answers"][name]) / len(text["answers"][name])
            for name in (variant, base)
        ]
        if shares[0] != shares[1]:
            changes.append(("+" if shares[0] > shares[1] else "-") + term)
    return " ".join([text.get("locale", ""), *changes]).strip() if changes else ""


def terms_kept(texts, variant):
    """Number of expected terms that the answers use, and of all expected ones."""
    answers = [(text, answer) for text in texts for answer in text["answers"].get(variant, ())]
    kept = sum(term_hits(text, answer) for text, answer in answers)
    return kept, sum(len(text["expected_terms"]) for text, _answer in answers)


def summary(texts, variants):
    """Table with the measures per variant and the texts that make the difference.

    ``texts`` has one entry for each text and locale; those of one text share the id.
    """
    lines = [
        f"{'variant':<12}{'terms kept':>16}{'similarity':>12}{'identical':>11}{'errors':>8}{'empty':>7}"
        f"{'context':>9}{'seconds':>9}"
    ]
    rates = {}
    for variant in variants:
        answers = [(text, answer) for text in texts for answer in text["answers"].get(variant, ())]
        if not answers:
            continue
        kept, expected = terms_kept(texts, variant)
        similarity = sum(
            difflib.SequenceMatcher(None, text["reference"], answer["text"], autojunk=False).ratio()
            for text, answer in answers
        )
        count = len(answers)
        rates[variant] = rates_by_text(
            texts, lambda text: sum(term_hits(text, answer) for answer in text["answers"][variant])
            / len(text["answers"][variant]) if text["expected_terms"] and text["answers"].get(variant) else None
        )
        share = f"{kept}/{expected} {kept / expected:.0%}" if expected else "-"
        lines.append(
            f"{variant:<12}{share:>16}{similarity / count:>12.2f}"
            f"{sum(answer['text'] == text['reference'] for text, answer in answers):>11}"
            f"{sum(answer['error'] for _text, answer in answers):>8}"
            f"{sum(not answer['text'] for _text, answer in answers):>7}"
            f"{sum(len(text['contexts'][variant]) for text, _answer in answers) / count:>9.0f}"
            f"{sum(answer['seconds'] for _text, answer in answers) / count:>9.1f}"
        )
    locales = list(dict.fromkeys(text.get("locale", "") for text in texts))
    if len(locales) > 1:
        lines += ["", f"{'terms kept':<12}" + "".join(f"{locale:>14}" for locale in locales)]
        for variant in rates:
            shares = [terms_kept([t for t in texts if t["locale"] == locale], variant) for locale in locales]
            lines.append(f"{variant:<12}" + "".join(
                f"{f'{kept}/{expected}' if expected else '-':>14}" for kept, expected in shares
            ))
    lines += ["", "Established terms, with the ids of the texts that differ:"]
    for variant, base in compared_pairs(list(rates)):
        line, better, worse = comparison(variant, base, rates[variant], rates[base])
        lines.append(line)
        for label, numbers in (("better", better), ("worse", worse)):
            for number in numbers:
                changes = [term_changes(text, variant, base) for text in texts if text["id"] == number]
                lines.append(f"  {label:<7}{number:>4}  {'; '.join(filter(None, changes))}")
    lines += [
        "",
        "terms kept   established translations in the reference that the answer uses too; compared as",
        "             whole words, apart from short endings and compounds",
        "better       more of these terms than in the other variant, not a better translation",
        "similarity   to the existing translation, 0 to 1; other wording can be just as good",
        "errors       lost placeholders and other mechanical errors",
        "context      average length in characters",
        "seconds      per request",
        "p            below 0.05: unlikely to be chance; with few texts only large effects show",
    ]
    return "\n".join(lines)


def term_hits(text, answer):
    return sum(uses_term(answer["text"], term) for term in text["expected_terms"])


# --- Review by hand -----------------------------------------------------------------------


def write_review(path, texts, rng):
    """One row per different answer, in random order within a text."""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "locale", "error", "source", "translation", "existing translation", "used in"])
        for text in texts:
            answers = sorted({a["text"] for group in text["answers"].values() for a in group if a["text"]})
            rng.shuffle(answers)
            for answer in answers:
                writer.writerow([
                    text["id"], text["locale"], "", text["source"], answer, text["reference"], text["used_in"]
                ])


def read_review(path):
    """Ids as in ``answer_id`` of the rows marked as wrong; accepts what spreadsheets save."""
    data = Path(path).read_bytes()
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp1252", errors="replace")
    header = content.splitlines()[0] if content else ""
    delimiter = max(",;\t", key=header.count)
    rows = csv.DictReader(io.StringIO(content, newline=""), delimiter=delimiter)
    return {
        (int(row["id"]), row.get("locale") or "", _normalized(row["translation"]))
        for row in rows if (row["error"] or "").strip()
    }


def answer_id(text, answer):
    return text["id"], text.get("locale", ""), _normalized(answer["text"])


def _normalized(text):
    return " ".join(text.split())


def score(folder):
    results = json.loads((Path(folder) / RESULTS_FILE).read_text(encoding="utf-8"))
    wrong = read_review(Path(folder) / REVIEW_FILE)
    texts = results["texts"]
    known = {answer_id(t, a) for t in texts for group in t["answers"].values() for a in group}
    print(f"{len(wrong)} answers marked as wrong")
    if wrong - known:
        print(f"Warning: {len(wrong - known)} of them were changed in the file and cannot be assigned")
    all_rates = {}
    for variant in results["variants"]:
        marks = {
            index: [answer_id(text, a) in wrong for a in text["answers"].get(variant, ()) if a["text"]]
            for index, text in enumerate(texts)
        }
        count = sum(map(len, marks.values()))
        if not count:
            continue
        total = sum(map(sum, marks.values()))
        by_text = iter(marks.values())
        all_rates[variant] = rates_by_text(
            texts, lambda _text: sum(found) / len(found) if (found := next(by_text)) else None
        )
        print(f"{variant:<12}{total:>4} of {count} wrong ({total / count:.0%})")
    for variant, base in compared_pairs(list(all_rates)):
        line, better, worse = comparison(variant, base, all_rates[variant], all_rates[base], higher_is_better=False)
        details = "; ".join(
            f"{label}: {', '.join(map(str, numbers))}"
            for label, numbers in (("better", better), ("worse", worse)) if numbers
        )
        print(line + (f"  {details}" if details else ""))
    return 0


# --- Embeddings ---------------------------------------------------------------------------


class Embeddings:
    """Closeness in meaning of texts, from the vectors ``embed`` returns for a list of texts."""

    def __init__(self, embed):
        self._embed = embed
        self._vectors = {}

    def add(self, texts):
        """Get the vectors of the texts that have none yet."""
        new = [text for text in dict.fromkeys(texts) if text not in self._vectors]
        for start in range(0, len(new), EMBEDDING_BATCH_SIZE):
            batch = new[start:start + EMBEDDING_BATCH_SIZE]
            for text, vector in zip(batch, self._embed([t[:MAX_EMBEDDED_LENGTH] for t in batch]), strict=True):
                length = math.sqrt(math.fsum(x * x for x in vector))
                if not length:
                    raise ValueError("the server sent an empty embedding")
                self._vectors[text] = [x / length for x in vector]

    def closeness(self, text, others):
        self.add([text, *others])
        vector = self._vectors[text]
        return [sum(map(operator.mul, vector, self._vectors[other])) for other in others]


def embedding_request(model, url):
    """Function that sends texts to ``url``, by default the LLM server, and returns their vectors."""
    from lib.llm.settings import BACKEND_ANTHROPIC, BACKEND_OLLAMA, BACKEND_OPENAI_COMPATIBLE
    from lib.llm.transport import Transport, close_response, read_json
    from lib.llm.usage import record_request
    from utils.llm_config import STATE_TRANSLATION, llm_settings

    settings = llm_settings(STATE_TRANSLATION)
    if url:
        # The key belongs to the LLM server.
        if url.rstrip("/") != settings.resolved_base_url:
            settings.api_key = ""
    elif settings.backend == BACKEND_ANTHROPIC:
        raise ValueError("the configured server has no embeddings, --embedding-url is needed")
    else:
        url = settings.resolved_base_url + ("/v1" if settings.backend == BACKEND_OLLAMA else "")
    settings.backend, settings.base_url = BACKEND_OPENAI_COMPATIBLE, url
    transport = Transport(settings.resolved_base_url, settings.api_key, user_agent=settings.user_agent)

    def embed(texts):
        record_request(settings)
        address = transport.url("embeddings")
        response = transport.open(address, {"model": model, "input": texts}, timeout=settings.timeout_seconds)
        try:
            return vectors_from(read_json(response, address), len(texts))
        finally:
            close_response(response)

    return embed


def vectors_from(answer, count):
    """Vectors of an OpenAI-compatible answer in the order of the request."""
    try:
        vectors = {item["index"]: [float(x) for x in item["embedding"]] for item in answer["data"]}
        return [vectors[index] for index in range(count)]
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(f"unexpected answer from the embedding server: {e!r}") from e


# --- Run ----------------------------------------------------------------------------------


def build_contexts(variants, key, group, source, locales, excerpts, examples, survey, close_examples=None):
    """Context per variant, in the app's order."""
    from i18n.prompt_context import build_prompt_context, build_rules_context, join_context

    facts = join_context(
        build_prompt_context([group], source), build_rules_context(group.project_rules, source, locales)
    )
    code = excerpts.text_for(key) if excerpts else None
    similar = examples.text_for(key, source, locales)
    conventions = survey.text_for(source, locales) if survey else None
    parts = {
        "none": (),
        "facts": (facts,),
        "source": (facts, code),
        "examples": (facts, similar, code),
        "survey": (facts, conventions, similar, code),
        "embeddings": (facts, close_examples.text_for(key, source, locales) if close_examples else None, code),
    }
    return {variant: join_context(*parts[variant]) or "" for variant in variants}


def run(args):
    from i18n.catalog_survey import CatalogSurvey
    from i18n.i18n_manager import I18NManager
    from i18n.source_excerpts import SourceExcerpts, source_root
    from i18n.translation_examples import TranslationExamples
    from lib.llm import LLMBatchStoppingException
    from lib.translation_service import TranslationService
    from utils.app_paths import app_data_dir
    from utils.globals import LLMTranslationMode
    from utils.llm_config import source_excerpts_allowed
    from utils.settings_manager import SettingsManager

    project = stored_project_path(args.project)
    settings = SettingsManager()
    manager = I18NManager(project, settings_manager=settings)
    status = manager.manage_translations()
    translations = manager.translations
    if not translations:
        return f"No translations found in {project}. {status.error_message or ''}"
    default_locale = settings.get_project_default_locale(project)
    available = sorted(locale for locale in manager.locales if locale != default_locale)
    locales = args.locale or available
    unknown = [locale for locale in locales if locale not in available]
    if unknown or not locales:
        return f"No locale {', '.join(unknown)}; there are: {', '.join(available)}"
    mode = args.mode or (
        "group" if settings.get_llm_translation_mode(project) == LLMTranslationMode.PER_KEY_ALL_LOCALES else "single"
    )
    ignore_patterns = tuple(settings.get_quality_review_script_ignore_patterns(project))

    rng = random.Random(args.seed)
    if args.texts:
        keys, unknown = keys_from_file(args.texts, translations, default_locale)
        for line in unknown:
            print(f"Not in the catalog: {line}")
    else:
        candidates = translated_keys(translations, default_locale, locales[0], ignore_patterns)
        for locale in locales[1:]:
            translated = set(translated_keys(translations, default_locale, locale, ignore_patterns))
            candidates = [key for key in candidates if key in translated]
        keys = rng.sample(candidates, min(args.count, len(candidates)))
    if not keys:
        return f"No texts with a translation into {', '.join(locales)}"

    catalog = without_translations(translations, keys, default_locale, locales)
    examples = TranslationExamples(catalog, default_locale, ignore_patterns)
    terms = {locale: established_terms(examples.pairs(locale)) for locale in locales}
    service = TranslationService(
        default_locale=default_locale,
        prompt_template=settings.get_llm_prompt_template(project),
        project_path=project,
        llm_model=args.model,
        prompt_template_multi_locale=settings.get_llm_prompt_template_multi_locale(project),
        llm_model_multi_locale=args.model,
    )
    template, llm = (
        (service.prompt_template_multi_locale, service.llm_multi) if mode == "group"
        else (service.prompt_template, service.llm)
    )
    if "{context}" not in template:
        return "The prompt template has no {context} variable, so all variants would be the same"

    variants = list(args.variants)
    model = llm.model_name
    excerpts = None
    if source_excerpts_allowed(settings.get_llm_source_excerpt_mode(project), model):
        excerpts = SourceExcerpts(source_root(project), lambda: True)
        for key in keys:
            excerpts.add(key, [catalog[key]])
    else:
        print("Source code is left out: the settings do not allow sending it to this server")
        variants = [variant for variant in variants if variant != "source"]

    sources = {key: catalog[key].get_source_text(default_locale) for key in keys}
    survey = None
    if "survey" in variants:
        survey = CatalogSurvey(examples, {
            locale: [source for source, _locale in sources.values()] for locale in locales
        })
        if args.dry_run or not survey.locales:
            print("Variant survey is left out: " + (
                "it needs the LLM" if args.dry_run else "there are too few translations"
            ))
            survey = None
        else:
            print(f"Asking {model} about the existing translations ...", flush=True)
            try:
                for locale in survey.locales:
                    survey.run(locale, llm.generate_text)
            except Exception as e:
                print(f"Variant survey is left out: {e}")
                survey = None
        if survey is None:
            variants.remove("survey")
        else:
            print(survey.report() + "\n")
    close_examples = None
    if "embeddings" in variants:
        reason = "it needs --embedding-model" if not args.embedding_model else "it needs a server"
        if args.embedding_model and not args.dry_run:
            print(f"Getting embeddings from {args.embedding_model} ...", flush=True)
            try:
                embeddings = Embeddings(embedding_request(args.embedding_model, args.embedding_url))
                embeddings.add([source for source, _locale in sources.values()])
                close_examples = TranslationExamples(catalog, default_locale, ignore_patterns, embeddings.closeness)
                # Gets the vectors of the whole catalog, so that a failure shows before the translations.
                close_examples.text_for(keys[0], sources[keys[0]][0], locales)
            except Exception as e:
                reason, close_examples = e, None
        if close_examples is None:
            print(f"Variant embeddings is left out: {reason}")
            variants.remove("embeddings")
    if not variants:
        return "No variant left to run"

    texts = []
    # Key and the entries of ``texts`` that one request translates.
    requests = []
    for number, key in enumerate(keys, 1):
        group = catalog[key]
        source, _source_locale = sources[key]
        for request_locales in [locales] if mode == "group" else [[locale] for locale in locales]:
            contexts = build_contexts(
                variants, key, group, source, request_locales, excerpts, examples, survey, close_examples
            )
            entries = []
            for locale in request_locales:
                reference = group.value_as_text(translations[key].values.get(locale) or "")
                entries.append({
                    "id": number,
                    "locale": locale,
                    "source": source,
                    "reference": reference,
                    "used_in": ", ".join(f"{path}:{line}" for path, line in (group.occurrences or ())[:3]),
                    "expected_terms": expected_terms(source, reference, terms[locale]),
                    "contexts": contexts,
                    "answers": {},
                })
            requests.append((key, entries))
            texts.extend(entries)
    total = len(requests) * len(variants) * args.repeat
    plan = (
        f"{len(keys)} texts, {', '.join(locales)}, "
        + ("all locales in one request" if mode == "group" else "one request per locale")
        + f"\n{total} requests to {model}: each of the {len(variants)} variants translates every text"
        + (f" {args.repeat} times" if args.repeat > 1 else " once")
    )

    if args.dry_run:
        for _key, (text, *_others) in requests[:args.show]:
            print(f"\n=== {text['source']}\n{text['contexts'][variants[-1]] or '(no context)'}")
        print(f"\n{plan}")
        return 0

    output = Path(args.output or Path(app_data_dir()) / "prompt_context_comparison"
                  / datetime.now().strftime("%Y%m%d-%H%M%S"))
    output.mkdir(parents=True, exist_ok=True)

    print(f"{plan}\nCtrl+C stops and keeps what is done", flush=True)
    done = 0
    try:
        for key, entries in requests:
            source, source_locale = sources[key]
            for _attempt in range(args.repeat):
                # In random order, so that caching and load on the server do not favour a variant.
                for variant in rng.sample(variants, len(variants)):
                    context = entries[0]["contexts"][variant] or None
                    start = time.monotonic()
                    if mode == "group":
                        answers = service.translate_with_llm_multi_locale(source, locales, context, source_locale)
                    else:
                        locale = entries[0]["locale"]
                        answers = {locale: service.translate_with_llm(source, locale, context, source_locale)}
                    seconds = time.monotonic() - start
                    for text in entries:
                        answer = answers.get(text["locale"]) or ""
                        text["answers"].setdefault(variant, []).append({
                            "text": answer,
                            "seconds": seconds,
                            "error": bool(answer) and mechanical_errors(
                                catalog[key], source, source_locale, text["locale"], answer, ignore_patterns
                            ),
                        })
                    done += 1
            print(f"{done}/{total}  {_normalized(source)[:70]}", flush=True)
    except KeyboardInterrupt:
        print("Stopped")
    except LLMBatchStoppingException as e:
        print(f"Stopped: {e}")

    # A text without an answer from every variant would distort the comparison.
    texts = [t for t in texts if all(len(t["answers"].get(v, ())) == args.repeat for v in variants)]
    if not texts:
        return "No text was completed"
    results = {"project": project, "locales": locales, "mode": mode, "model": model, "seed": args.seed,
               "embedding_model": args.embedding_model if close_examples else None,
               "variants": variants, "texts": texts}
    (output / RESULTS_FILE).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    write_review(output / REVIEW_FILE, texts, rng)
    table = summary(texts, variants)
    (output / "summary.txt").write_text(f"{plan}\n\n{table}\n", encoding="utf-8")
    print(f"\n{table}\n")
    print(f"Results: {output}")
    print(f"Mark wrong translations in {REVIEW_FILE} with an x under \"error\", then run:")
    print(f'python scripts/compare_prompt_context.py score "{output}"')
    return 0


def _names(value):
    return list(dict.fromkeys(name.strip() for name in value.split(",") if name.strip()))


def _variants(value):
    names = _names(value)
    unknown = set(names) - set(VARIANTS)
    if unknown or not names:
        raise argparse.ArgumentTypeError(f"choose from {', '.join(VARIANTS)}")
    return [variant for variant in VARIANTS if variant in names]


def _positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("run", help="translate with each variant and compare")
    p.add_argument("project", help="folder of a project with existing translations")
    p.add_argument("--locale", type=_names, help="target locales, e.g. de or de,fr (default: all)")
    p.add_argument("--mode", choices=("single", "group"),
                   help="one locale or all locales per request (default: as set for the project)")
    p.add_argument("--count", type=_positive, default=40, help="number of random texts (default: 40)")
    p.add_argument("--texts", help="file with the message ids to use, one per line, in place of random ones")
    p.add_argument("--variants", type=_variants, default=list(VARIANTS),
                   help=f"comma-separated (default: {','.join(VARIANTS)})")
    p.add_argument("--repeat", type=_positive, default=1, help="how often each variant translates a text (default: 1)")
    p.add_argument("--seed", type=int, default=1, help="choice of the random texts (default: 1)")
    p.add_argument("--model", help="model name (default: the one in the settings)")
    p.add_argument("--embedding-model", help="embedding model for the variant embeddings")
    p.add_argument("--embedding-url", help="its server, e.g. http://127.0.0.1:8081/v1 (default: the LLM server)")
    p.add_argument("--output", help="results folder (default: in the app data folder)")
    p.add_argument("--dry-run", action="store_true", help="show contexts without contacting the LLM")
    p.add_argument("--show", type=_positive, default=3, help="contexts to show with --dry-run (default: 3)")
    p = commands.add_parser("score", help="count the translations marked as wrong in review.csv")
    p.add_argument("folder", help="results folder of a run")
    return parser.parse_args(argv)


def main():
    args = parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    if args.command == "score":
        return score(args.folder)
    with tempfile.TemporaryDirectory(prefix="compare_prompt_context_", ignore_cleanup_errors=True) as folder:
        use_settings_copy(folder)
        return run(args)


if __name__ == "__main__":
    sys.exit(main())
