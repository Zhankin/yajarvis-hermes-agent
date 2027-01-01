"""Recognize narrowly scoped follow-ups without retaining the previous utterance."""

import re
import unicodedata


def _words(text: str) -> str:
    text = unicodedata.normalize("NFC", text).casefold().replace("ё", "е")
    return " ".join(text.replace(",", " ").split()).strip(" .!?…")


_STATUS = re.compile(
    r"(?:(?:ну что|ну|и|ты|уже) )*(?:готово|ответ (?:уже )?готов|есть (?:ли )?(?:уже )?ответ|"
    r"что удалось узнать|проверь ответ|(?:проверил|узнал|выяснил|нашел)(?: уже)?)"
    r"|check answer|is (?:it|the answer) ready|any update"
)


def status_only(text: str) -> bool:
    return bool(_STATUS.fullmatch(_words(text)))


# A second delegation can arrive halfway through the same spoken question.
# Only accept a full fragment that repeats the question's existing dimension.
# A new subject, name, date, action or other qualifier must not match.
_QUESTIONS = (
    (r"когда|какого числа|в какой день|с какой даты",
     r"когда|(?:с )?какого(?: числа| дня)?|с какой даты|в какой день|какая дата"),
    (r"во сколько|в какое время", r"во сколько(?: часов)?|в какое время"),
    (r"где|по какому адресу|в каком месте", r"где|по какому адресу|в каком месте"),
    (r"when|what date|which day|what day", r"when|what date|which day|what day|from when"),
    (r"what time|at what time", r"(?:at )?what time"),
    (r"where|what address", r"where|what address"),
)
_RULES = tuple(
    (re.compile(r"(?:(?:скажи|проверь|посмотри|узнай|please|tell me|check) )*(?:" + head + r")\b"),
     re.compile(r"(?:(?:а|ну|то есть|именно) )?(?:" + tail + r")(?: именно| точно| exactly)?"))
    for head, tail in _QUESTIONS
)


def question_type(text: str):
    words = _words(text)
    return next((tail for head, tail in _RULES if head.match(words)), None)


def is_continuation(question, text: str) -> bool:
    return question is not None and bool(question.fullmatch(_words(text)))
