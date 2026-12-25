"""Text documents added to the vault through the workspace, then indexed."""
from __future__ import annotations

import logging
import re
from pathlib import Path

from config.settings import settings

logger = logging.getLogger(__name__)

FOLDER = "DAYWELL Uploads"
ALLOWED = {".md", ".txt", ".csv"}
MAX_BYTES = 2 * 1024 * 1024


class UploadError(ValueError):
    pass


def _index(path: Path) -> None:
    from api.services.indexer import IndexerService

    IndexerService(vault_path=str(settings.vault_path), db_path=str(settings.chroma_path)).index_file(
        str(path), skip_summaries=True, light_pass=True)


def save(filename: str, data: bytes) -> dict:
    """Store as a Markdown note, never overwriting, and index it for search."""
    name = Path((filename or "").replace("\\", "/")).name
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED:
        raise UploadError("Only .md, .txt and .csv files can be added.")
    if len(data) > MAX_BYTES:
        raise UploadError("The file is larger than 2 MB.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UploadError("The file is not UTF-8 text.") from None
    if not text.strip() or "\x00" in text:
        raise UploadError("The file has no readable text.")

    stem = re.sub(r"[^\w\- ]+", "_", Path(name).stem).strip(" _")[:80] or "document"
    folder = settings.vault_path / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    number = 1
    while True:
        target = folder / (f"{stem}.md" if number == 1 else f"{stem} {number}.md")
        try:
            with open(target, "x", encoding="utf-8") as handle:
                handle.write(text)
            break
        except FileExistsError:
            number += 1
    try:
        _index(target)
        indexed = True
    except Exception as e:  # noqa: BLE001
        logger.warning("Indexing an uploaded document failed: %s", type(e).__name__)
        indexed = False
    return {"name": target.name, "indexed": indexed}
