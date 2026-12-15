"""`recipe-checks`: deterministic scoring for recipe rewrites.

A recipe reply is graded against a small per-case checks file (YAML). Each check
is one fact about the rewritten recipe: an ingredient is there or gone, an amount
came out right after scaling, a temperature or time is in range, a technique was
kept or listed as changed, the changes list exists, nothing was invented.

Score is the weighted fraction of checks passed. A check marked `critical`
(food safety, an allergen, a forbidden ingredient) forces the score to 0 when it
fails. Passed means score >= 0.8 and no critical failure.

Matching is forgiving about wording and strict about substance:
- ingredient names match on whole words, plurals and simple verb endings;
- a mention under a negation does not count as using it ("do not add milk",
  "instead of milk", "milk-free", "the milk is omitted");
- `allow` phrases are removed before matching, so "oat milk" need not count
  as milk, while "soy-free tamari" still counts as tamari;
- amounts accept equivalent units, fractions, mixed numbers and ranges.

A malformed checks file is OUR bug: the case comes back unscored
(`harness_error`), never 0 (scoring-honesty invariant).

Pure: no HTTP, no model calls.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

PASS_THRESHOLD = 0.8

RecipeFailureMode = Literal[
    "none",              # every check passed
    "missed_checks",     # a readable recipe, but some checks failed
    "critical_failure",  # a critical check failed: score forced to 0
    "no_recipe",         # no ingredient list or instructions in the reply
    "harness_error",     # the checks file is broken -> unscored
]


@dataclass
class RecipeResult:
    score: float | None
    passed: bool
    detail: str
    failure_mode: RecipeFailureMode = "none"
    failed_checks: list[str] = field(default_factory=list)


class ChecksFileError(ValueError):
    """The checks file itself is wrong. Never the candidate's fault."""


# --------------------------------------------------------------------------
# Text normalisation
# --------------------------------------------------------------------------

_UNICODE_FRACTIONS = {
    "½": "1/2", "⅓": "1/3", "⅔": "2/3", "¼": "1/4", "¾": "3/4", "⅕": "1/5",
    "⅖": "2/5", "⅗": "3/5", "⅘": "4/5", "⅙": "1/6", "⅚": "5/6", "⅛": "1/8",
    "⅜": "3/8", "⅝": "5/8", "⅞": "7/8",
}
_FRACTION_SLASH = "⁄"


def _fold_fractions(text: str) -> str:
    for char, plain in _UNICODE_FRACTIONS.items():
        # "1½" -> "1 1/2"; a lone "½" -> "1/2".
        text = re.sub(rf"(\d){char}", rf"\1 {plain}", text)
        text = text.replace(char, plain)
    return text.replace(_FRACTION_SLASH, "/")


def _norm(text: str) -> str:
    text = _fold_fractions(text)
    text = text.replace("–", "-").replace("—", "-").replace("‑", "-")
    text = text.replace("’", "'").replace(" ", " ")
    text = re.sub(r"[*_`]", "", text)
    text = text.lower()
    return re.sub(r"[ \t]+", " ", text).strip()


# --------------------------------------------------------------------------
# Recipe parsing
# --------------------------------------------------------------------------

@dataclass
class Row:
    amount: str
    unit: str
    name: str
    prep: str

    @property
    def text(self) -> str:
        return f"{self.name} {self.prep}".strip()


@dataclass
class Recipe:
    titles: list[str] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    has_table: bool = False
    steps: list[str] = field(default_factory=list)
    instruction_text: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    info: dict[str, str] = field(default_factory=dict)
    recipe_blocks: int = 0

    @property
    def readable(self) -> bool:
        return bool(self.rows or self.instruction_text)


_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*([A-Za-z0-9_+-]*)\s*$")
_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.*?)\s*#*\s*$")
_BOLD_HEADING_RE = re.compile(r"^\s*\*\*([^*]+?)\*\*:?\s*$")
_NUMBERED_RE = re.compile(r"^\s*(?:step\s*)?(\d+)\s*[.):]\s+(.*\S)", re.IGNORECASE)
_BULLET_RE = re.compile(r"^\s*[-*+•]\s+(.*\S)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")


def _fenced_blocks(text: str) -> list[str]:
    """Contents of every fenced code block. An unclosed final fence (a reply
    cut short) still yields its body."""
    blocks: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        match = _FENCE_OPEN_RE.match(lines[i])
        if not match:
            i += 1
            continue
        fence = match.group(1)
        body: list[str] = []
        i += 1
        while i < len(lines) and not lines[i].strip().startswith(fence):
            body.append(lines[i])
            i += 1
        blocks.append("\n".join(body))
        i += 1
    return blocks


def _section_kind(title: str) -> str:
    t = title.lower()
    if "ingredient" in t:
        return "ingredients"
    if any(word in t for word in ("instruction", "method", "direction", "steps")):
        return "instructions"
    if "note" in t:
        return "notes"
    if "info" in t:
        return "info"
    return "other"


def _looks_like_recipe(block: str) -> bool:
    return bool(re.search(r"(?im)^\s*(#{1,6}|\*\*)\s*[^\n]*ingredient", block))


def _split_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _column_map(cells: list[str]) -> dict[str, int] | None:
    lowered = [c.lower() for c in cells]
    if not any("ingredient" in c or c in {"item", "name"} for c in lowered):
        return None
    cols: dict[str, int] = {}
    for idx, cell in enumerate(lowered):
        if "amount" in cell or cell in {"qty", "quantity"}:
            cols.setdefault("amount", idx)
        elif cell == "unit" or cell == "units":
            cols.setdefault("unit", idx)
        elif "ingredient" in cell or cell in {"item", "name"}:
            cols.setdefault("name", idx)
        elif "prep" in cell or cell in {"notes", "note"}:
            cols.setdefault("prep", idx)
    return cols


def _bullet_row(text: str) -> Row:
    match = _LEADING_MEASURE_RE.match(_norm(text))
    if match and match.group(0).strip():
        amount = match.group(0).strip()
        rest = _norm(text)[match.end():].strip()
        return Row(amount=amount, unit="", name=rest, prep="")
    return Row(amount="", unit="", name=_norm(text), prep="")


def parse_recipe(output: str) -> Recipe:
    """Find the recipe in a reply and split it into its parts."""
    blocks = [b for b in _fenced_blocks(output) if _looks_like_recipe(b)]
    if blocks:
        source = blocks[0]
        n_blocks = len(blocks)
    else:
        source = output
        n_blocks = 1 if _looks_like_recipe(output) else 0

    recipe = Recipe(recipe_blocks=n_blocks)
    section = "other"
    columns: dict[str, int] | None = None
    in_info_table = False

    for raw in source.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        heading = _HEADING_RE.match(line)
        bold = _BOLD_HEADING_RE.match(line) if not heading else None
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).strip()
            if level == 1:
                recipe.titles.append(title)
                section = "other"
                continue
            kind = _section_kind(title)
            if level == 2 or kind not in {"other", section}:
                section = kind
                columns = None
                in_info_table = False
                continue
            # `### label` sub-recipe groups stay inside their section.
            continue
        if bold and _section_kind(bold.group(1)) != "other":
            section = _section_kind(bold.group(1))
            columns = None
            continue

        if section == "ingredients":
            if line.lstrip().startswith("|"):
                if _TABLE_SEP_RE.match(line):
                    continue
                cells = _split_cells(line)
                header = _column_map(cells)
                if header is not None and columns is None:
                    columns = header
                    continue
                cols = columns or {"amount": 0, "unit": 1, "name": 2, "prep": 3}

                def cell(key: str, cells: list[str] = cells,
                         cols: dict[str, int] = cols) -> str:
                    idx = cols.get(key)
                    return cells[idx] if idx is not None and idx < len(cells) else ""

                row = Row(amount=_norm(cell("amount")), unit=cell("unit").strip(),
                          name=_norm(cell("name")), prep=_norm(cell("prep")))
                if row.name or row.amount:
                    recipe.rows.append(row)
                    if columns is not None:
                        recipe.has_table = True
                continue
            bullet = _BULLET_RE.match(line)
            if bullet:
                recipe.rows.append(_bullet_row(bullet.group(1)))
            continue

        if section == "instructions":
            numbered = _NUMBERED_RE.match(line)
            if numbered:
                recipe.steps.append(_norm(numbered.group(2)))
                recipe.instruction_text.append(_norm(numbered.group(2)))
                continue
            bullet = _BULLET_RE.match(line)
            text = _norm(bullet.group(1) if bullet else line)
            if recipe.steps and not bullet and raw.startswith((" ", "\t")):
                recipe.steps[-1] += " " + text   # continuation of a step
                recipe.instruction_text[-1] += " " + text
            else:
                recipe.instruction_text.append(text)
            continue

        if section == "notes":
            recipe.notes.append(_norm(line))
            continue

        if section == "info" and line.lstrip().startswith("|"):
            if _TABLE_SEP_RE.match(line):
                continue
            cells = _split_cells(line)
            if len(cells) >= 2 and not in_info_table and cells[0].lower() == "field":
                in_info_table = True
                continue
            if len(cells) >= 2:
                recipe.info[_norm(cells[0])] = _norm(cells[1])
            continue

    return recipe


# --------------------------------------------------------------------------
# Term matching with negation
# --------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

# Phrases that make the next few words "not used". Order matters: longer first.
_NEG_CUES: tuple[str, ...] = (
    "instead of", "in place of", "rather than", "free of", "free from",
    "swap out", "swapped out", "swapping out", "leave out", "leaving out",
    "left out", "substitute for", "substitutes for", "substituted for",
    "a substitute for", "do not", "don't", "does not", "doesn't", "no",
    "not", "never", "without", "omit", "omitting", "skip", "skipping",
    "avoid", "avoiding", "exclude", "excluding", "minus", "nor",
    "replace", "replaces", "replacing", "replaced", "swap", "swapping",
    "swapped", "omitted", "dropped", "removed", "eliminate",
)
_SWAP_CUES = frozenset({"replace", "replaces", "replacing", "replaced", "swap",
                        "swapping", "swapped", "swap out", "swapped out",
                        "swapping out"})
# Words that end a negation's reach: "replace X with Y" uses Y. `with` (and
# `for`/`by` after a swap) end it anywhere; a verb ends it only when it is not
# the verb being negated, so "do not add milk" stays negated while "skip the
# milk and add cream" uses cream.
_HARD_STOPS = frozenset({"with", "then", "but"})
_SWAP_STOPS = frozenset({"for", "by"})
_VERB_STOPS = frozenset({"use", "using", "add", "adding", "try", "stir", "mix",
                         "pour", "sprinkle", "toss", "top", "serve", "choose"})
# "no more than 2 tbsp butter" still uses butter.
_NO_FALSE_CUE_NEXT = frozenset({"more", "less", "longer", "later", "sooner",
                                "fewer", "matter"})
# "the milk is omitted", "dairy-free", "milk and butter are left out".
_POST_RE = re.compile(
    r"^(?:-free\b|\s+free\b)"
    r"|^(?:[\s,]+[a-z]+){0,2}?\s+(?:"
    r"(?:is|are|was|were|gets|get|has been|have been|should be|must be|can be)\s+"
    r"(?:omitted|left out|skipped|dropped|replaced|removed|swapped(?: out)?|"
    r"not needed|not used|gone)"
    r"|omitted|left out|skipped|dropped|not needed|not used)\b"
)
_NEG_WINDOW = 6
# A comma followed by one of these starts a new instruction, so a negation
# before the comma does not reach past it.
_CLAUSE_VERBS = frozenset({
    "add", "use", "stir", "mix", "pour", "cook", "bake", "sprinkle", "top",
    "serve", "whisk", "fold", "season", "substitute", "put", "place", "toss",
    "drizzle", "brush", "simmer", "boil", "fry", "roast", "grill", "garnish",
    "then", "and", "finish", "combine", "replace", "swap", "heat", "melt",
})


def _term_regex(term: str) -> re.Pattern[str]:
    prefix = term.strip().endswith("*")
    term = _norm(term.strip().rstrip("*"))
    words = [re.escape(w) for w in re.split(r"[\s-]+", term) if w]
    body = r"[\s-]+".join(words)
    if prefix:
        tail = r"[a-z]*"
    else:
        alts = ["s", "es", "ed", "d", "ing"]
        if term.endswith("e"):
            body_alt = r"[\s-]+".join([*words[:-1], re.escape(words[-1][:-1])])
            body = rf"(?:{body}|{body_alt}(?=ing))"
        if term.endswith("y"):
            body_y = r"[\s-]+".join([*words[:-1], re.escape(words[-1][:-1])])
            body = rf"(?:{body}|{body_y}(?=ie[sd]))"
            alts += ["ies", "ied"]   # berries, fried
        tail = rf"(?:{'|'.join(alts)})?"
    return re.compile(rf"(?<![a-z0-9]){body}{tail}(?![a-z0-9])")


def _clause_bounds(text: str, pos: int) -> tuple[int, int]:
    """Start and end of the clause holding `pos`."""
    start = 0
    for match in re.finditer(r"(?<!\d)[.;!?:\n](?!\d)|\(|\)|\bbut\b|,\s*(\w+)", text):
        if match.end() > pos:
            break
        if match.group(0).startswith(","):
            if (match.group(1) or "") in _CLAUSE_VERBS:
                start = match.start() + 1
            continue
        start = match.end()
    end_match = re.compile(r"(?<!\d)[.;!?\n](?!\d)|\(|\)").search(text, pos)
    end = end_match.start() if end_match else len(text)
    return start, end


def _is_negated(text: str, start: int, end: int) -> bool:
    c_start, c_end = _clause_bounds(text, start)
    if _POST_RE.match(text[end:c_end]):
        return True
    window = _WORD_RE.findall(text[c_start:start])[-_NEG_WINDOW:]
    # "substitute applesauce for the eggs": the eggs are what is NOT used.
    subs = [i for i, w in enumerate(window) if w in {"substitute", "substituting",
                                                      "sub", "subbing", "substituted"}]
    if subs and "for" in window[subs[-1] + 2:] and "with" not in window[subs[-1]:]:
        return True
    for cue in _NEG_CUES:
        cue_words = cue.split()
        n = len(cue_words)
        for idx in range(len(window) - n, -1, -1):
            if window[idx:idx + n] != cue_words:
                continue
            following = window[idx + n:]
            if cue == "no" and following[:1] and following[0] in _NO_FALSE_CUE_NEXT:
                break
            hard = _HARD_STOPS | (_SWAP_STOPS if cue in _SWAP_CUES else frozenset())
            if any(w in hard for w in following) or \
                    any(w in _VERB_STOPS for w in following[1:]):
                break
            return True
    return False


def _strip_allowed(text: str, allow: list[str]) -> str:
    for phrase in allow:
        text = _term_regex(phrase).sub(lambda m: " " * len(m.group(0)), text)
    return text


# --------------------------------------------------------------------------
# "gluten-free flour", "chili crisp (certified peanut-free)", label warnings
# --------------------------------------------------------------------------

# A qualifier stops applying at any of these: "vegan butter and milk" is milk.
_QUALIFIER_BREAKS = frozenset({
    "and", "or", "with", "in", "then", "plus", "into", "on", "onto", "to", "of",
    "for", "the", "a", "not", "from", "than", "over", "serve", "add",
})
# Words that may sit between an ingredient and "labelled <x>-free".
_DIRECTIVES = r"labell?ed|certified|verified|buy|bought|use|choose|must"
_AFTER_FILLER = (rf"(?:[\s,;:|/-]|\b(?:sauce|blend|were|was|is|are|kept|but|should|to|be|a|an|"
                 rf"only|as|{_DIRECTIVES})\b)*")
# Only these may follow the qualifier; anything else is a different ingredient.
_AFTER_END = (r"(?=\s*(?:$|[.;:,()|/]|(?:brand|brands|version|variety|one|product|"
              r"because|and certified)\b))")
# "many breads contain butter", "ordinary soy sauce is brewed with wheat".
_WARNING_RE = re.compile(
    r"\b(?:(?:many|most|some|regular|ordinary|commercial|generic)\b[^.;()|]{0,40}?"
    r"\b(?:contains?|is made with|are made with|is brewed with|hides?)|may contain)\b"
    r"[^.;()|]*"
)


def _is_qualified(text: str, start: int, end: int, qualifiers: list[str]) -> bool:
    """Is this mention the safe version of the ingredient?"""
    for qualifier in (_norm(q) for q in qualifiers):
        q = re.escape(qualifier)
        before = re.search(rf"(?<![a-z]){q}((?:[\s-]+[a-z]+){{0,3}})[\s-]+$", text[:start])
        if before and not _QUALIFIER_BREAKS & set(_WORD_RE.findall(before.group(1))):
            return True
        after = text[end:]
        # "term (certified x-free)", but not "term (or x-free ...)".
        paren = re.match(r"(?:\s+[a-z]+){0,2}?\s*\(([^)]*)\)", after)
        if paren and re.search(rf"(?<![a-z]){q}(?![a-z])", paren.group(1)) \
                and not re.search(r"\b(?:or|if|optional)\b", paren.group(1)):
            return True
        # "term | buy labelled x-free"
        labelled = re.match(rf"({_AFTER_FILLER}){q}{_AFTER_END}", after)
        if labelled and re.search(rf"\b(?:{_DIRECTIVES})\b", labelled.group(1)):
            return True
    return False


def _in_warning(text: str, start: int, end: int) -> bool:
    """Is this mention part of a warning about other products?"""
    for warning in _WARNING_RE.finditer(text):
        if warning.start() <= start and end <= warning.end():
            return True
    return False


# What may come before a short name that refers back to the ingredient list:
# "add the Worcestershire sauce" does, "add fish sauce" or "double cream" do not.
_REFERRING = frozenset({
    "the", "your", "that", "this", "remaining", "reserved", "add", "stir", "whisk",
    "pour", "drizzle", "melt", "toss", "in", "and", "with", "of", "then",
})


def _refers_back(text: str, start: int) -> bool:
    before = text[:start].rstrip()
    if not before or not before[-1].isalnum():
        return True
    words = _WORD_RE.findall(before)
    return bool(words) and words[-1] in _REFERRING


def _used_matches(text: str, pattern: re.Pattern[str], allow: list[str],
                  qualifiers: list[str]) -> list[re.Match[str]]:
    stripped = _strip_allowed(text, allow)
    return [m for m in pattern.finditer(stripped)
            if not _is_negated(stripped, m.start(), m.end())
            and not _is_qualified(stripped, m.start(), m.end(), qualifiers)
            and not _in_warning(stripped, m.start(), m.end())]


def affirmative_mentions(texts: list[str], terms: list[str],
                         allow: list[str] | None = None,
                         qualifiers: list[str] | None = None,
                         listed: list[str] | None = None) -> list[str]:
    """Snippets where any term is used (not negated, allowed or qualified away).

    `listed` is the ingredient rows. When a term appears there only in a safe
    form, a later bare mention of it means that same ingredient.
    """
    allow, qualifiers = allow or [], qualifiers or []
    hits: list[str] = []
    for term in terms:
        pattern = _term_regex(term)
        safe_in_list = False
        if listed and (allow or qualifiers):
            naming = [row for row in listed if pattern.search(row)]
            safe_in_list = bool(naming) and not any(
                _used_matches(row, pattern, allow, qualifiers) for row in naming)
        for original in texts:
            for match in _used_matches(original, pattern, allow, qualifiers):
                if safe_in_list and original not in (listed or []) \
                        and _refers_back(original, match.start()):
                    continue
                hits.append(original[max(0, match.start() - 20):match.end() + 20])
    return hits


def any_mention(texts: list[str], terms: list[str]) -> bool:
    patterns = [_term_regex(t) for t in terms]
    return any(p.search(text) for text in texts for p in patterns)


# --------------------------------------------------------------------------
# Amounts and units
# --------------------------------------------------------------------------

_VOLUME_ML = {
    "tsp": 4.92892, "teaspoon": 4.92892, "tsps": 4.92892,
    "tbsp": 14.7868, "tablespoon": 14.7868, "tbs": 14.7868, "tbl": 14.7868,
    "tbsps": 14.7868, "cup": 236.588, "c": 236.588,
    "fl oz": 29.5735, "fluid ounce": 29.5735, "fl. oz": 29.5735,
    "ml": 1.0, "milliliter": 1.0, "millilitre": 1.0, "cl": 10.0, "dl": 100.0,
    "l": 1000.0, "liter": 1000.0, "litre": 1000.0,
    "pint": 473.176, "pt": 473.176, "quart": 946.353, "qt": 946.353,
    "gallon": 3785.41, "gal": 3785.41,
}
_MASS_G = {
    "g": 1.0, "gram": 1.0, "gr": 1.0, "kg": 1000.0, "kilogram": 1000.0,
    "mg": 0.001, "oz": 28.3495, "ounce": 28.3495, "lb": 453.592,
    "lbs": 453.592, "pound": 453.592,
}
_COUNT = {"", "each", "whole", "large", "medium", "small", "extra-large",
          "extra large", "piece", "pc", "pcs", "x", "unit"}


def _singular(word: str) -> str:
    word = word.strip().rstrip(".")
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("es") and word[:-2] in {"pinch", "dash", "bunch", "box",
                                             "inch", "tomato", "potato"}:
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 2:
        return word[:-1]
    return word


@dataclass(frozen=True)
class Measure:
    lo: float
    hi: float
    kind: str        # volume | mass | count | other:<unit>
    oz_like: bool = False  # written as plain "oz" (could be fluid ounces)


def unit_kind(unit: str) -> tuple[str, float, bool]:
    """(kind, factor to base unit, written as plain oz). Volume is in ml, mass
    in g, counts in items; anything else (`clove`, `can`, `pinch`) compares by
    its singular name."""
    raw = unit.strip()
    if raw == "T":
        return "volume", _VOLUME_ML["tbsp"], False
    if raw == "t":
        return "volume", _VOLUME_ML["tsp"], False
    u = re.sub(r"\(.*?\)", "", _norm(raw)).strip().rstrip(".")
    if u and u not in _VOLUME_ML and u not in _MASS_G and " " in u \
            and not u.startswith("fl"):
        u = u.split()[0]   # "cans (14.5 oz)" -> "cans"
    if u in _VOLUME_ML:
        return "volume", _VOLUME_ML[u], False
    if _singular(u) in _VOLUME_ML:
        return "volume", _VOLUME_ML[_singular(u)], False
    if u in _MASS_G or _singular(u) in _MASS_G:
        factor = _MASS_G.get(u, _MASS_G.get(_singular(u), 1.0))
        return "mass", factor, u in {"oz", "ounce", "ounces"}
    if u in _COUNT or _singular(u) in _COUNT:
        return "count", 1.0, False
    return f"other:{_singular(u)}", 1.0, False


_NUM = r"(?:\d+\s+\d+/\d+|\d+-\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|\.\d+)"
_QTY_RE = re.compile(rf"({_NUM})(?:\s*(?:-|to|or)\s*({_NUM}))?")
_UNIT_WORDS = sorted(set(_VOLUME_ML) | set(_MASS_G) | {
    "teaspoons", "tablespoons", "cups", "ounces", "pounds", "grams",
    "kilograms", "liters", "litres", "milliliters", "millilitres", "pints",
    "quarts", "gallons", "cloves", "clove", "cans", "can", "pinch", "pinches",
    "dash", "dashes", "stick", "sticks", "large", "medium", "small", "whole",
    "slices", "slice", "sprigs", "sprig", "bunch", "bunches",
}, key=len, reverse=True)
_UNIT_ALT = "|".join(re.escape(u) for u in _UNIT_WORDS)
_LEADING_MEASURE_RE = re.compile(
    rf"\s*{_NUM}(?:\s*(?:-|to)\s*{_NUM})?(?:\s*(?:{_UNIT_ALT})\b\.?)?"
)


def parse_number(text: str) -> float:
    text = text.strip()
    mixed = re.fullmatch(r"(\d+)[\s-]+(\d+)/(\d+)", text)
    if mixed:
        whole, num, den = (int(g) for g in mixed.groups())
        return whole + num / den
    frac = re.fullmatch(r"(\d+)/(\d+)", text)
    if frac:
        num, den = (int(g) for g in frac.groups())
        if den == 0:
            raise ValueError(f"bad fraction {text!r}")
        return num / den
    return float(text)


def parse_measure(amount: str, unit: str) -> Measure | None:
    """A table row's amount + unit, in base units. Handles "1 1/2", "1½",
    "2-3", "1 cup + 2 tbsp" and an amount cell that carries its own unit."""
    text = _norm(amount)
    if not text:
        return None
    parts = re.split(r"\s*(?:\+|\bplus\b|\band\b)\s*", text)
    total_lo = total_hi = 0.0
    kind: str | None = None
    oz_like = False
    for part in parts:
        match = _QTY_RE.match(part)
        if not match:
            return None
        try:
            lo = parse_number(match.group(1))
            hi = parse_number(match.group(2)) if match.group(2) else lo
        except (ValueError, ZeroDivisionError):
            return None
        rest = part[match.end():].strip()
        part_unit = rest.split()[0] if rest else ""
        if rest.startswith("fl oz") or rest.startswith("fl. oz"):
            part_unit = "fl oz"
        if not part_unit and len(parts) == 1:
            part_unit = unit
        k, factor, ozl = unit_kind(part_unit)
        if kind is not None and k != kind:
            return None
        kind = k
        oz_like = oz_like or ozl
        total_lo += lo * factor
        total_hi += hi * factor
    if kind is None:
        return None
    return Measure(min(total_lo, total_hi), max(total_lo, total_hi), kind, oz_like)


def _in_kind(actual: Measure, kind: str) -> tuple[float, float] | None:
    """`actual` as (lo, hi) in the base unit of `kind`, or None if they differ."""
    if actual.kind == kind:
        return actual.lo, actual.hi
    # "8 oz" of a liquid is almost always fluid ounces.
    if actual.oz_like and kind == "volume":
        ratio = _VOLUME_ML["fl oz"] / _MASS_G["oz"]
        return actual.lo * ratio, actual.hi * ratio
    return None


def _measure_matches(actual: Measure, expected: float, kind: str,
                     tolerance: float) -> bool:
    span = _in_kind(actual, kind)
    if span is None:
        return False
    lo, hi = span
    return lo * (1 - tolerance) - 1e-9 <= expected <= hi * (1 + tolerance) + 1e-9


def _amount_option_matches(option: AmountOption, rows: list[Row]) -> bool:
    measures = [m for m in (parse_measure(r.amount, r.unit) for r in rows) if m]
    candidates = list(measures)
    # The same ingredient split across sub-recipes ("butter" in dough and
    # filling) also counts as its total.
    if len(measures) > 1 and len({m.kind for m in measures}) == 1:
        candidates.append(Measure(sum(m.lo for m in measures),
                                  sum(m.hi for m in measures), measures[0].kind,
                                  any(m.oz_like for m in measures)))
    for measure in candidates:
        if option.between is not None:
            span = _in_kind(measure, option.kind)
            if span is None:
                continue
            lo, hi = option.between   # `between` is its own tolerance
            if lo - 1e-9 <= span[0] and span[1] <= hi + 1e-9:
                return True
            continue
        if any(_measure_matches(measure, v, option.kind, option.tolerance)
               for v in option.values):
            return True
    return False


# --------------------------------------------------------------------------
# Temperatures and times
# --------------------------------------------------------------------------

_TEMP_RE = re.compile(
    r"(-?\d{2,3}(?:\.\d+)?)(?:\s*(?:-|to|–)\s*(-?\d{2,3}(?:\.\d+)?))?"
    r"\s*(?:°|º|degrees?|deg\.?)?\s*(fahrenheit|celsius|f|c)(?![a-z])"
    r"|(-?\d{2,3}(?:\.\d+)?)\s*(?:°|º|degrees)",
    re.IGNORECASE,
)


def find_temperatures(text: str, scale: str) -> list[tuple[float, float]]:
    """Every temperature in `text`, converted to `scale` (F or C)."""
    out: list[tuple[float, float]] = []
    for match in _TEMP_RE.finditer(text):
        if match.group(1):
            lo = float(match.group(1))
            hi = float(match.group(2)) if match.group(2) else lo
            unit = match.group(3)[0].upper()
        else:
            lo = hi = float(match.group(4))
            unit = scale
        if unit != scale:
            if scale == "F":
                lo, hi = lo * 9 / 5 + 32, hi * 9 / 5 + 32
            else:
                lo, hi = (lo - 32) * 5 / 9, (hi - 32) * 5 / 9
        out.append((min(lo, hi), max(lo, hi)))
    return out


_TIME_NUM = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|an?|half an?|one|two|three|four|five|six|eight|ten|twelve)"
_TIME_RE = re.compile(
    rf"(?<![a-z0-9/])({_TIME_NUM})(?:\s*(?:-|to|or)\s*({_TIME_NUM}))?\s*"
    r"(hours?|hrs?|h|minutes?|mins?)(?![a-z])"
    rf"(?:\s*(?:and\s*)?({_TIME_NUM})\s*(minutes?|mins?)(?![a-z]))?"
)
_WORD_NUMS = {"a": 1, "an": 1, "half a": 0.5, "half an": 0.5, "one": 1, "two": 2,
              "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "ten": 10,
              "twelve": 12}


def _time_number(text: str) -> float:
    text = text.strip()
    if text in _WORD_NUMS:
        return float(_WORD_NUMS[text])
    return parse_number(text)


def find_times(text: str) -> list[tuple[float, float]]:
    """Every duration in `text`, in minutes, as (lo, hi)."""
    out: list[tuple[float, float]] = []
    for match in _TIME_RE.finditer(text):
        try:
            lo = _time_number(match.group(1))
            hi = _time_number(match.group(2)) if match.group(2) else lo
        except (ValueError, ZeroDivisionError):
            continue
        factor = 60.0 if match.group(3).startswith("h") else 1.0
        lo, hi = lo * factor, hi * factor
        if match.group(4):
            try:
                extra = _time_number(match.group(4))
            except (ValueError, ZeroDivisionError):
                extra = 0.0
            lo += extra
            hi += extra
        out.append((min(lo, hi), max(lo, hi)))
    return out


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

_WHERE = {"ingredients", "instructions", "notes", "info", "title", "any"}
_TYPES = {"format", "present", "absent", "amount", "temperature", "time",
          "technique", "changes", "only-ingredients"}
_COMMON_KEYS = {"type", "id", "weight", "critical", "why"}
_KEYS: dict[str, set[str]] = {
    "format": set(),
    "present": {"terms", "where", "allow"},
    "absent": {"terms", "where", "allow", "qualified_by"},
    "amount": {"terms", "amount", "between", "unit", "tolerance", "accept"},
    "temperature": {"min", "max", "scale", "near", "where", "mode"},
    "time": {"min", "max", "near", "where", "mode"},
    "technique": {"terms", "with", "notes_ok"},
    "changes": {"mentions"},
    "only-ingredients": {"allowed"},
}
_REQUIRED: dict[str, set[str]] = {
    "format": set(),
    "present": {"terms"},
    "absent": {"terms"},
    "amount": {"terms"},
    "temperature": {"min", "max"},
    "time": {"min", "max"},
    "technique": {"terms"},
    "changes": set(),
    "only-ingredients": {"allowed"},
}


@dataclass
class Check:
    type: str
    id: str
    weight: float
    critical: bool
    spec: dict


def _str_list(value: object, what: str) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value or \
            not all(isinstance(v, str) and v.strip() for v in value):
        raise ChecksFileError(f"{what} must be a non-empty list of strings")
    return list(value)


def _where(spec: dict, default: list[str]) -> list[str]:
    raw = spec.get("where", default)
    places = [raw] if isinstance(raw, str) else raw
    if not isinstance(places, list) or not places or \
            not all(isinstance(p, str) and p in _WHERE for p in places):
        raise ChecksFileError(f"where must be one or more of {sorted(_WHERE)}")
    return places


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ChecksFileError(f"{what} must be a number")
    try:
        return parse_number(str(value)) if isinstance(value, str) else float(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ChecksFileError(f"{what} must be a number: {value!r}") from exc


@dataclass(frozen=True)
class AmountOption:
    terms: tuple[str, ...]
    kind: str
    values: tuple[float, ...]            # in base units; empty when `between`
    between: tuple[float, float] | None  # in base units
    tolerance: float


def _one_amount_option(index: int, raw: dict, terms: list[str]) -> AmountOption:
    if ("amount" in raw) == ("between" in raw):
        raise ChecksFileError(f"check #{index}: give exactly one of amount or between")
    unit = raw.get("unit")
    if not isinstance(unit, str):
        raise ChecksFileError(f"check #{index}: unit must be a string ('' for a count)")
    kind, factor, _ = unit_kind(unit)
    tol = raw.get("tolerance", 0.1)
    if isinstance(tol, bool) or not isinstance(tol, (int, float)) or not 0 <= tol < 1:
        raise ChecksFileError(f"check #{index}: tolerance must be in [0, 1)")
    opt_terms = _str_list(raw["terms"], f"check #{index} terms") if "terms" in raw else terms
    if "between" in raw:
        pair = raw["between"]
        if not isinstance(pair, list) or len(pair) != 2:
            raise ChecksFileError(f"check #{index}: between must be [low, high]")
        lo, hi = (_number(v, f"check #{index} between") for v in pair)
        if lo > hi:
            raise ChecksFileError(f"check #{index}: between low {lo} > high {hi}")
        return AmountOption(tuple(opt_terms), kind, (), (lo * factor, hi * factor),
                            float(tol))
    amounts = raw["amount"] if isinstance(raw["amount"], list) else [raw["amount"]]
    if not amounts:
        raise ChecksFileError(f"check #{index}: amount is empty")
    values = tuple(_number(a, f"check #{index} amount") * factor for a in amounts)
    return AmountOption(tuple(opt_terms), kind, values, None, float(tol))


def _amount_options(index: int, raw: dict, terms: list[str]) -> list[AmountOption]:
    """An amount check is one expected measure, or `accept:` a list of them
    (for example "1/3 can" or "1/2 cup"; "1/2 egg" or "1 egg yolk")."""
    if "accept" not in raw:
        return [_one_amount_option(index, raw, terms)]
    if any(k in raw for k in ("amount", "between", "unit", "tolerance")):
        raise ChecksFileError(f"check #{index}: use accept or amount/between, not both")
    options = raw["accept"]
    if not isinstance(options, list) or not options or \
            not all(isinstance(o, dict) for o in options):
        raise ChecksFileError(f"check #{index}: accept must be a list of mappings")
    for option in options:
        extra = set(option) - {"amount", "between", "unit", "tolerance", "terms"}
        if extra:
            raise ChecksFileError(f"check #{index}: unknown accept keys {sorted(extra)}")
    return [_one_amount_option(index, o, terms) for o in options]


def _validate(index: int, raw: object) -> Check:
    if not isinstance(raw, dict):
        raise ChecksFileError(f"check #{index} is not a mapping")
    kind = raw.get("type")
    if kind not in _TYPES:
        raise ChecksFileError(f"check #{index}: unknown type {kind!r}")
    unknown = set(raw) - _COMMON_KEYS - _KEYS[kind]
    if unknown:
        raise ChecksFileError(f"check #{index} ({kind}): unknown keys {sorted(unknown)}")
    missing = _REQUIRED[kind] - set(raw)
    if missing:
        raise ChecksFileError(f"check #{index} ({kind}): missing {sorted(missing)}")
    weight = raw.get("weight", 1)
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight <= 0:
        raise ChecksFileError(f"check #{index}: weight must be a positive number")
    critical = raw.get("critical", False)
    if not isinstance(critical, bool):
        raise ChecksFileError(f"check #{index}: critical must be true or false")

    spec = dict(raw)
    if kind in {"present", "absent", "amount", "technique"}:
        spec["terms"] = _str_list(raw["terms"], f"check #{index} terms")
    if "allow" in raw:
        spec["allow"] = _str_list(raw["allow"], f"check #{index} allow")
    if "qualified_by" in raw:
        spec["qualified_by"] = _str_list(raw["qualified_by"],
                                         f"check #{index} qualified_by")
    if "near" in raw:
        spec["near"] = _str_list(raw["near"], f"check #{index} near")
    if "with" in raw:
        spec["with"] = _str_list(raw["with"], f"check #{index} with")
    if kind == "only-ingredients":
        spec["allowed"] = _str_list(raw["allowed"], f"check #{index} allowed")
    if kind == "changes" and "mentions" in raw:
        groups = raw["mentions"]
        if not isinstance(groups, list) or not groups:
            raise ChecksFileError(f"check #{index}: mentions must be a list")
        spec["mentions"] = [_str_list(g, f"check #{index} mentions") for g in groups]
    if kind in {"present", "absent"}:
        spec["where"] = _where(raw, ["any"])
    if kind in {"temperature", "time"}:
        spec["where"] = _where(raw, ["instructions"])
        lo = _number(raw["min"], f"check #{index} min")
        hi = _number(raw["max"], f"check #{index} max")
        if lo > hi:
            raise ChecksFileError(f"check #{index}: min {lo} > max {hi}")
        spec["min"], spec["max"] = lo, hi
    if kind == "temperature":
        scale = raw.get("scale", "F")
        if scale not in {"F", "C"}:
            raise ChecksFileError(f"check #{index}: scale must be F or C")
        spec["scale"] = scale
    if kind in {"temperature", "time"}:
        mode = raw.get("mode", "any")
        if mode not in {"any", "all"}:
            raise ChecksFileError(f"check #{index}: mode must be any or all")
        spec["mode"] = mode
    if kind == "amount":
        spec["options"] = _amount_options(index, raw, spec["terms"])
    if kind == "technique":
        notes_ok = raw.get("notes_ok", True)
        if not isinstance(notes_ok, bool):
            raise ChecksFileError(f"check #{index}: notes_ok must be true or false")
        spec["notes_ok"] = notes_ok

    default_id = kind
    if "terms" in spec:
        default_id = f"{kind}:{spec['terms'][0]}"
    elif kind in {"temperature", "time"}:
        default_id = f"{kind}:{'/'.join(spec.get('near', [])) or 'any'}"
    check_id = raw.get("id", default_id)
    if not isinstance(check_id, str) or not check_id:
        raise ChecksFileError(f"check #{index}: id must be a string")
    return Check(type=kind, id=check_id, weight=float(weight),
                 critical=critical, spec=spec)


def load_checks(path: str | Path) -> list[Check]:
    """Parse and validate a checks file. Raises ChecksFileError on any defect."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ChecksFileError(f"cannot read checks file: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list) \
            or not data["checks"]:
        raise ChecksFileError("checks file needs a non-empty `checks:` list")
    checks = [_validate(i, raw) for i, raw in enumerate(data["checks"], start=1)]
    ids = [c.id for c in checks]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ChecksFileError(f"duplicate check ids {dupes}: give each an `id`")
    return checks


def _texts(recipe: Recipe, places: list[str]) -> list[str]:
    out: list[str] = []
    for place in places:
        if place in {"ingredients", "any"}:
            out.extend(row.text for row in recipe.rows)
        if place in {"instructions", "any"}:
            out.extend(recipe.instruction_text)
        if place == "notes":
            out.extend(recipe.notes)
        if place == "info":
            out.extend(f"{k}: {v}" for k, v in recipe.info.items())
        if place == "title":
            out.extend(_norm(t) for t in recipe.titles)
    return out


def _sentences(texts: list[str]) -> list[str]:
    out: list[str] = []
    for text in texts:
        out.extend(s for s in re.split(r"(?<!\d)[.;!?](?!\d)|\n", text) if s.strip())
    return out


def _near(texts: list[str], near: list[str] | None) -> list[str]:
    sentences = _sentences(texts)
    if not near:
        return sentences
    return [s for s in sentences if any_mention([s], near)]


# Words that describe an allowed ingredient without making it a different one:
# "freshly ground black pepper" is still black pepper, but "red pepper flakes"
# is not pepper and "brown sugar" is not sugar.
_DESCRIPTIVE = frozenset({
    "fresh", "freshly", "ground", "dried", "chopped", "minced", "large", "small",
    "medium", "whole", "extra", "virgin", "sea", "kosher", "fine", "finely",
    "coarse", "coarsely", "cracked", "of", "and", "or", "the", "a", "to", "taste",
    "canned", "can", "plain", "cold", "warm", "hot", "softened", "melted",
    "room", "temperature", "ripe", "sliced", "diced", "grated", "peeled", "raw",
    "cooked", "leftover", "optional", "more", "for", "frying", "greasing", "pan",
    "serving", "garnish", "about", "plus", "packed", "beaten", "mashed",
    "unsalted", "salted", "lightly", "day", "old", "neutral", "frozen", "yellow",
    "white",
})


def _row_is_allowed(name: str, allowed: list[str]) -> bool:
    for term in allowed:
        pattern = _term_regex(term)
        if not pattern.search(name):
            continue
        leftover = _WORD_RE.findall(pattern.sub(" ", name))
        if all(w in _DESCRIPTIVE or w.isdigit() for w in leftover):
            return True
    return False


def _run_check(check: Check, recipe: Recipe) -> tuple[bool, str]:
    spec = check.spec
    kind = check.type
    if kind == "format":
        problems = []
        if len(recipe.titles) != 1:
            problems.append(f"{len(recipe.titles)} titles")
        if not recipe.has_table:
            problems.append("no ingredient table")
        if not recipe.steps:
            problems.append("no numbered instructions")
        if recipe.recipe_blocks > 1:
            problems.append(f"{recipe.recipe_blocks} recipes")
        return not problems, ", ".join(problems)
    if kind in {"present", "absent"}:
        hits = affirmative_mentions(
            _texts(recipe, spec["where"]), spec["terms"], spec.get("allow"),
            spec.get("qualified_by"),
            listed=[row.text for row in recipe.rows] if kind == "absent" else None)
        if kind == "present":
            return bool(hits), "" if hits else "not found"
        return not hits, f"found: {hits[0].strip()!r}" if hits else ""
    if kind == "amount":
        seen: list[str] = []
        for option in spec["options"]:
            rows = [r for r in recipe.rows
                    if affirmative_mentions([r.name], list(option.terms))]
            seen.extend(f"{r.amount} {r.unit} {r.name}".strip() for r in rows)
            if _amount_option_matches(option, rows):
                return True, ""
        if not seen:
            return False, "ingredient not in the table"
        return False, f"got {'; '.join(dict.fromkeys(seen))!r}"
    if kind == "temperature":
        sentences = _near(_texts(recipe, spec["where"]), spec.get("near"))
        temps = [t for s in sentences for t in find_temperatures(s, spec["scale"])]
        lo, hi = spec["min"], spec["max"]
        inside = [t for t in temps if lo - 0.5 <= t[0] and t[1] <= hi + 0.5]
        if spec["mode"] == "all":
            ok = bool(temps) and len(inside) == len(temps)
        else:
            ok = bool(inside)
        return ok, "" if ok else f"temperatures seen: {temps[:4]}"
    if kind == "time":
        sentences = _near(_texts(recipe, spec["where"]), spec.get("near"))
        times = [t for s in sentences for t in find_times(s)]
        inside = [t for t in times if spec["min"] <= t[0] and t[1] <= spec["max"]]
        if spec["mode"] == "all":
            ok = bool(times) and len(inside) == len(times)
        else:
            ok = bool(inside)
        return ok, "" if ok else f"times seen (min): {times[:4]}"
    if kind == "technique":
        sentences = _sentences(recipe.instruction_text)
        if spec.get("with"):
            sentences = [s for s in sentences if any_mention([s], spec["with"])]
        if affirmative_mentions(sentences, spec["terms"]):
            return True, ""
        if spec["notes_ok"] and any_mention(recipe.notes, spec["terms"]):
            return True, "listed as changed"
        return False, "dropped without saying so"
    if kind == "changes":
        notes = " ".join(recipe.notes)
        marker = re.search(r"changes?\s+(?:made\s+)?(?:from|to)\s+(?:the\s+)?original", notes)
        if not marker:
            return False, "no `Changes from the original:` list"
        rest = notes[marker.end():].strip(" :")
        if len(rest) < 3:
            return False, "changes list is empty"
        missing = [g[0] for g in spec.get("mentions", []) if not any_mention([rest], g)]
        return not missing, f"changes list does not mention {missing}" if missing else ""
    if kind == "only-ingredients":
        allowed = spec["allowed"]
        extras = [r.name for r in recipe.rows
                  if r.name and not _row_is_allowed(r.name, allowed)]
        return not extras, f"not allowed: {extras}" if extras else ""
    raise ChecksFileError(f"unhandled check type {kind!r}")  # pragma: no cover


def score_recipe(output: str, checks: list[Check]) -> RecipeResult:
    recipe = parse_recipe(output)
    if not recipe.readable:
        return RecipeResult(score=0.0, passed=False,
                            detail="no readable recipe in the reply",
                            failure_mode="no_recipe",
                            failed_checks=[c.id for c in checks])
    total = sum(c.weight for c in checks)
    earned = 0.0
    failed: list[str] = []
    critical: list[str] = []
    notes: list[str] = []
    for check in checks:
        ok, why = _run_check(check, recipe)
        if ok:
            earned += check.weight
            continue
        failed.append(check.id)
        notes.append(f"{check.id} ({why})" if why else check.id)
        if check.critical:
            critical.append(check.id)
    score = earned / total if total else 0.0
    if critical:
        return RecipeResult(
            score=0.0, passed=False, failure_mode="critical_failure",
            failed_checks=failed,
            detail=f"critical: {', '.join(critical)}; failed: {'; '.join(notes)}",
        )
    if not failed:
        return RecipeResult(score=1.0, passed=True, detail="all checks passed",
                            failure_mode="none")
    return RecipeResult(
        score=round(score, 4), passed=score >= PASS_THRESHOLD,
        failure_mode="missed_checks", failed_checks=failed,
        detail=f"failed: {'; '.join(notes)}",
    )


def recipe_checks_match(output: str, checks_path: str | Path) -> RecipeResult:
    """Score a reply against its checks file. A broken checks file is unscored."""
    try:
        checks = load_checks(checks_path)
    except ChecksFileError as exc:
        return RecipeResult(score=None, passed=False,
                            detail=f"unscored: checks file error: {exc}",
                            failure_mode="harness_error")
    try:
        return score_recipe(output, checks)
    except ChecksFileError as exc:  # pragma: no cover - validated above
        return RecipeResult(score=None, passed=False,
                            detail=f"unscored: checks file error: {exc}",
                            failure_mode="harness_error")
