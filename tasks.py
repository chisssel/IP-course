import hashlib
import os
import re

import psycopg
from psycopg.rows import dict_row

PRIORITIES = {"low": 1, "normal": 2, "high": 3}
PRIORITY_NAMES = {value: name for name, value in PRIORITIES.items()}


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=5)


def process(task):
    text = task["input_text"]
    if task["operation"] == "text_stats":
        return {
            "characters": len(text),
            "words": len(text.split()),
            "lines": len(text.splitlines()),
        }
    if task["operation"] == "word_search":
        pattern = re.compile(r"(?<!\w)" + re.escape(task["search_word"]) + r"(?!\w)", re.IGNORECASE)
        occurrences = 0
        line_numbers = []
        for number, line in enumerate(text.splitlines(), start=1):
            count = sum(1 for _ in pattern.finditer(line))
            if count:
                line_numbers.append(number)
                occurrences += count
        return {"occurrences": occurrences, "line_numbers": line_numbers}
    return {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
