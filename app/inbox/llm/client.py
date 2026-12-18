"""Inbox LLM operations: pseudonymise, render prompt, call provider, restore, validate.

Every text of a document (and the reply template, which carries extracted values) is
pseudonymised before it is put into a prompt (M18). The LLM only sees placeholders such as
`[NAME_1]`; the answer is restored inside the application before it is validated.
"""

import hashlib
import json

from pydantic import BaseModel, ValidationError

from app.core.llm.base import LLMProvider, LLMTask, VisualInput
from app.core.llm.calls import LLMCall, parse_json_object, short_error, timed_complete
from app.core.llm.prompts import NO_TEXT_MARKER, PromptTemplate, load_prompt
from app.core.pseudonymization import Pseudonymization, Pseudonymizer
from app.inbox.llm.schemas import ClassificationOutput, extraction_model
from app.inbox.profiles import DocumentType, Profile


class LLMClient:
    def __init__(
        self,
        provider: LLMProvider,
        prompts: dict[LLMTask, PromptTemplate] | None = None,
        pseudonymizer: Pseudonymizer | None = None,
    ) -> None:
        self.provider = provider
        self.prompts = prompts or {
            task: load_prompt(task) for task in ("classify", "extract", "draft", "ocr")
        }
        self.pseudonymizer = pseudonymizer or Pseudonymizer()

    def use_member_names(self, names: list[str]) -> None:
        """Also pseudonymise these names (exact match against the member list)."""
        self.pseudonymizer = self.pseudonymizer.with_member_names(names)

    @staticmethod
    def _unknown_placeholder_error(pseudo: Pseudonymization, answer: str) -> str | None:
        unknown = pseudo.unknown_placeholders(answer)
        if unknown:
            return f"invalid output: {len(unknown)} unknown placeholder(s)"
        return None

    def classify(self, text: str, profile: Profile) -> LLMCall[ClassificationOutput]:
        template = self.prompts["classify"]
        types = [
            {"typ": t.key, "beschreibung": t.description, "hinweise": t.keywords}
            for t in profile.document_types
        ]
        pseudo = self.pseudonymizer.pseudonymize(text)
        prompt = template.render(
            profile_name=profile.name,
            fallback_type=profile.fallback_type,
            document_types_json=json.dumps(types, ensure_ascii=False, indent=2),
            fallback_category=profile.fallback_category or "",
            categories_json=_categories_json(profile),
            text=pseudo.texts[0],
        )
        completion, error, duration = timed_complete(self.provider, "classify", prompt)
        call: LLMCall[ClassificationOutput] = LLMCall(
            "classify",
            template.prompt_id,
            prompt,
            duration,
            completion,
            error=error,
            pseudonymized=pseudo.counts,
        )
        if completion is None:
            return call
        try:
            output = ClassificationOutput.model_validate(parse_json_object(completion.text))
        except (ValueError, ValidationError) as exc:
            call.error = f"invalid output: {short_error(exc)}"
            return call
        if output.document_type not in profile.type_keys:
            call.error = f"invalid output: unknown document type {output.document_type!r}"
            return call
        call.error = _category_error(output, profile)
        if call.error is None:
            call.output = output
        return call

    def extract(self, text: str, doc_type: DocumentType) -> LLMCall[BaseModel]:
        template = self.prompts["extract"]
        fields = [
            {
                "name": spec.name,
                "typ": spec.type,
                "beschreibung": spec.description,
                **({"muster": spec.pattern} if spec.pattern else {}),
                **({"erlaubte_werte": spec.allowed_values} if spec.allowed_values else {}),
            }
            for spec in doc_type.fields
        ]
        pseudo = self.pseudonymizer.pseudonymize(text)
        prompt = template.render(
            type_label=doc_type.label,
            fields_json=json.dumps(fields, ensure_ascii=False, indent=2),
            text=pseudo.texts[0],
        )
        completion, error, duration = timed_complete(self.provider, "extract", prompt)
        call: LLMCall[BaseModel] = LLMCall(
            "extract",
            template.prompt_id,
            prompt,
            duration,
            completion,
            error=error,
            pseudonymized=pseudo.counts,
        )
        if completion is None:
            return call
        call.error = self._unknown_placeholder_error(pseudo, completion.text)
        if call.error:
            return call
        try:
            call.output = extraction_model(doc_type).model_validate(
                pseudo.restore_json(parse_json_object(completion.text))
            )
        except (ValueError, ValidationError) as exc:
            call.error = f"invalid output: {short_error(exc)}"
        return call

    def draft(self, template_text: str, text: str, profile: Profile) -> LLMCall[str]:
        template = self.prompts["draft"]
        pseudo = self.pseudonymizer.pseudonymize(template_text, text)
        prompt = template.render(
            profile_name=profile.name, template_text=pseudo.texts[0], text=pseudo.texts[1]
        )
        completion, error, duration = timed_complete(self.provider, "draft", prompt)
        call: LLMCall[str] = LLMCall(
            "draft",
            template.prompt_id,
            prompt,
            duration,
            completion,
            error=error,
            pseudonymized=pseudo.counts,
        )
        if completion is not None:
            call.error = self._unknown_placeholder_error(pseudo, completion.text)
            if call.error is None and completion.text.strip():
                call.output = pseudo.restore(completion.text.strip())
            elif call.error is None:
                call.error = "invalid output: empty draft"
        return call

    def ocr(self, visual: VisualInput) -> LLMCall[str]:
        """Transcribe the text of an image or scanned PDF (vision model).

        Output "" means: the model found no readable text. An empty answer is invalid.
        The image itself cannot be pseudonymised; the recognised text is pseudonymised in
        every later call (assumption, `docs/ENTSCHEIDUNGEN.md` 8.8).
        """
        template = self.prompts["ocr"]
        prompt = template.render()
        completion, error, duration = timed_complete(self.provider, "ocr", prompt, (visual,))
        call: LLMCall[str] = LLMCall(
            "ocr",
            template.prompt_id,
            prompt,
            duration,
            completion,
            error=error,
            visual_hash=hashlib.sha256(visual.data).hexdigest(),
        )
        if completion is not None:
            text = completion.text.strip()
            if text == NO_TEXT_MARKER:
                call.output = ""
            elif text:
                call.output = text
            else:
                call.error = "invalid output: empty transcription"
        return call


def _categories_json(profile: Profile) -> str:
    """Categories for the classify prompt; "" when the profile has none (M19)."""
    if not profile.categories:
        return ""
    categories = [
        {
            "kategorie": c.key,
            "beschreibung": c.description,
            "hinweise": c.keywords,
            "unterkategorien": [
                {"unterkategorie": s.key, "bezeichnung": s.label, "hinweise": s.keywords}
                for s in c.subcategories
            ],
        }
        for c in profile.categories
    ]
    return json.dumps(categories, ensure_ascii=False, indent=2)


def _category_error(output: ClassificationOutput, profile: Profile) -> str | None:
    """Category, subcategory and tone must fit the profile; nothing is guessed or repaired."""
    if not profile.categories:
        if output.category or output.subcategory or output.tone:
            return "invalid output: profile defines no categories"
        return None
    category = profile.category(output.category)
    if category is None:
        return f"invalid output: unknown category {output.category!r}"
    if output.tone is None:
        return "invalid output: tone missing"
    sub_keys = [s.key for s in category.subcategories]
    if output.subcategory is None:
        return None
    if output.subcategory not in sub_keys:
        return f"invalid output: unknown subcategory {output.subcategory!r}"
    return None
