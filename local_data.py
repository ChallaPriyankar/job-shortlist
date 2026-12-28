import json
import logging
from urllib.parse import urlsplit


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})") from exc


def saved_cards(path):
    rows = read_json(path, [])
    if not isinstance(rows, list):
        raise ValueError(f"{path}: expected a list")
    for number, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict):
                raise ValueError
            card = {key: row.get(key, "").strip() for key in
                    ("url", "title", "company", "location", "details")}
            url = urlsplit(card["url"])
            if (url.scheme != "https" or not url.hostname or url.username is not None
                    or not card["title"] or any(c.isspace() for c in card["url"])):
                raise ValueError
            card["company"] = card["company"] or "Unknown company"
            card["location"] = card["location"] or "Location unspecified"
            yield card
        except (AttributeError, ValueError, TypeError):
            logging.warning("%s: skipping malformed saved opening #%d", path, number)
