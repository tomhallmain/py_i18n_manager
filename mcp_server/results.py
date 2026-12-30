"""Results of the tools. The models give the tools their output schemas."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

State = Literal["translated", "missing", "fuzzy"]


class LocaleCounts(BaseModel):
    translated: int
    missing: int
    fuzzy: int = Field(description="Translations that nobody has confirmed yet.")


class ProjectStatus(BaseModel):
    project: str
    type: str
    default_locale: str = Field(description="Locale of the original texts.")
    pot_files: List[str] = Field(description="Names for the pot argument; empty for formats without POT files.")
    pot: Optional[str] = Field(description="The POT file whose translations are counted.")
    rules_file: Optional[str]
    entries: Optional[int] = Field(
        description="Null, like stale and locales, if there are several POT files and none was chosen."
    )
    stale: Optional[int] = Field(description="Entries that are no longer in the base file.")
    locales: Optional[Dict[str, LocaleCounts]]


class Page(BaseModel):
    total: int = Field(description="Number of all items that match, of which this result has a part.")
    offset: int


class CheckFinding(BaseModel):
    check: str
    severity: Literal["error", "hint"]
    locale: str
    msgctxt: str
    msgid: str
    text: str = Field(description="The translation.")
    description: str


class CheckResult(Page):
    errors: int
    hints: int
    findings: List[CheckFinding]


class QualityFinding(BaseModel):
    signal: str
    locales: List[str]
    stale: bool
    msgctxt: str
    msgid: str
    original: str
    texts: Dict[str, str] = Field(description="The translations by locale.")
    description: str
    detail: str


class QualityResult(Page):
    findings: List[QualityFinding]


class Translation(BaseModel):
    text: str
    state: State
    former_translation: str = Field(
        default="", description="Translation of a similar text that this one probably replaced."
    )


class Entry(BaseModel):
    msgctxt: str
    msgid: str
    source: str = Field(description="The original text; the same as msgid unless the project uses keys.")
    comment: str
    references: List[str]
    translations: Dict[str, Translation]


class EntryList(Page):
    entries: List[Entry]


class RulesResult(BaseModel):
    rules_file: Optional[str] = Field(description="Null if the project has no rules.")
    rules: Dict[str, Any]


class WriteResult(BaseModel):
    changed_files: List[str]
    notes: List[str] = Field(description="What to do next, or to look out for.")


class AppliedRow(BaseModel):
    locale: str
    msgctxt: str
    msgid: str
    status: str = Field(description=(
        "applied (in a dry run: would be applied), done (already the text), check_failed, "
        "differs (current is not the text in the file), conflicting, list_value, plural_forms, unknown_message, "
        "unknown_locale or no_proposal."
    ))
    reason: str
    catalog_text: Optional[str] = Field(description="The text before the call; null if there is no such entry.")


class ApplyResult(WriteResult):
    dry_run: bool
    applied: int = Field(description="Number of translations written; 0 in a dry run.")
    rows: List[AppliedRow] = Field(description="One for each translation of the call, in the same order.")
