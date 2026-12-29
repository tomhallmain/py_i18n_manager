"""Checks the answers of a translation request and asks once more for those with errors."""

from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from i18n.prompt_context import build_correction_context
from i18n.translation_checks import AnswerChecker, Finding
from lib.llm import LLMBatchStoppingException
from utils.logging_setup import get_logger
from utils.translations import _

logger = get_logger("checked_translation")


class CheckedAnswer(NamedTuple):
    text: str
    errors: List[Finding]


def check_answers(
    checker: AnswerChecker,
    source_text: str,
    answers: Dict[str, str],
    source_locale: Optional[str] = None,
    ask_again: Optional[Callable[[Sequence[str], str], Dict[str, str]]] = None,
) -> Tuple[Dict[str, CheckedAnswer], Optional[LLMBatchStoppingException]]:
    """The non-empty ``answers`` (locale -> text) with their errors.

    ``ask_again(locales, correction)`` is called at most once, for the locales with errors;
    ``correction`` goes into the prompt context. A second answer is used unless it has more
    errors than the first.

    An error of the second request that stops a batch is returned, so that the caller can
    use the answers before it stops.
    """
    def check(locale, text):
        text = checker.repaired(source_text, text)
        return CheckedAnswer(text, checker.find_errors(source_text, locale, text, source_locale))

    checked = {locale: check(locale, text) for locale, text in answers.items() if text}
    failed = {locale: answer for locale, answer in checked.items() if answer.errors}
    if not failed or ask_again is None:
        return checked, None

    correction = build_correction_context({
        locale: (answer.text, [error.check_id for error in answer.errors]) for locale, answer in failed.items()
    })
    try:
        second = ask_again(list(failed), correction)
    except LLMBatchStoppingException as e:
        return checked, e
    except Exception as e:
        logger.warning(_("The second request failed, using the first answer: {0}").format(e))
        return checked, None
    for locale, first in failed.items():
        if second.get(locale):
            answer = check(locale, second[locale])
            if len(answer.errors) <= len(first.errors):
                checked[locale] = answer
    return checked, None
