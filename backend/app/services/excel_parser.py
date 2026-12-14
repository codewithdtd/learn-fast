from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import BinaryIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from app.services.excel_types import (
    ExcelParseError,
    ExcelValidationError,
    ParsedCard,
    ParsedSheet,
    ParsedWorkbook,
    ValidationErrorDetail,
)


HEADER_KEYS = {
    "phrase": "phrase",
    "meaning": "meaning",
    "example en": "example_en",
    "example vi": "example_vi",
}
REQUIRED_HEADERS = {"phrase": "Phrase", "meaning": "Meaning"}


def normalize_header(value: object) -> str:
    """Normalize Excel header casing and whitespace before matching known columns."""
    return " ".join(str(value or "").strip().lower().split())


def normalize_cell_text(value: object) -> str | None:
    """Return trimmed text while preserving non-empty numeric and boolean cell values."""
    if value is None:
        return None

    text = str(value).strip()
    return text or None


@contextmanager
def open_excel_workbook(source: BinaryIO) -> Iterator[Workbook]:
    """Close Excel resources after inspecting tabs or reading rows."""
    try:
        source.seek(0)
        workbook = load_workbook(source, read_only=True, data_only=True)
        try:
            yield workbook
        finally:
            workbook.close()
    except (BadZipFile, InvalidFileException, OSError, KeyError, ValueError, ParseError) as error:
        raise ExcelParseError("The uploaded file is not a readable .xlsx workbook.") from error


def parse_excel_workbook(source: BinaryIO) -> ParsedWorkbook:
    """Parse and validate an .xlsx workbook without writing to the database."""
    errors: list[ValidationErrorDetail] = []
    parsed_sheets: list[ParsedSheet] = []

    with open_excel_workbook(source) as workbook:
        for sheet_position, worksheet in enumerate(workbook.worksheets, start=1):
            if _is_sheet_empty(worksheet):
                continue

            parsed_sheets.append(parse_sheet_rows(
                worksheet.title, worksheet.iter_rows(values_only=True), errors, sheet_position
            ))

    if errors:
        # Returning all issues lets the import UI show every fix needed instead
        # of forcing the user to upload the same workbook repeatedly.
        raise ExcelValidationError(errors)

    return ParsedWorkbook(sheets=parsed_sheets)


def parse_sheet_rows(
    sheet_name: str,
    rows: Iterable[Iterable[object]],
    errors: list[ValidationErrorDetail],
    position: int = 1,
) -> ParsedSheet:
    # Excel and CSV use the same vocabulary columns and row validation.
    remaining_rows = (tuple(row) for row in rows)
    header = next(remaining_rows, ())
    mapping = _build_header_mapping(sheet_name, header, errors)
    cards = _parse_cards(sheet_name, remaining_rows, mapping, errors) if mapping is not None else []
    return ParsedSheet(sheet_name=sheet_name, position=position, cards=cards)


def _is_sheet_empty(worksheet: Worksheet) -> bool:
    return not any(
        normalize_cell_text(value) is not None
        for row in worksheet.iter_rows(values_only=True)
        for value in row
    )


def _build_header_mapping(
    sheet_name: str,
    header_row: tuple[object, ...],
    errors: list[ValidationErrorDetail],
) -> dict[str, int] | None:
    error_count = len(errors)
    mapping: dict[str, int] = {}

    for index, value in enumerate(header_row):
        known_key = HEADER_KEYS.get(normalize_header(value))
        if known_key is None:
            continue

        if known_key in mapping:
            errors.append(
                ValidationErrorDetail(
                    sheet_name=sheet_name,
                    row_number=1,
                    column=_display_column(known_key),
                    message="Duplicate recognized header after normalization.",
                )
            )
            continue

        mapping[known_key] = index

    for key, display_name in REQUIRED_HEADERS.items():
        if key not in mapping:
            errors.append(
                ValidationErrorDetail(
                    sheet_name=sheet_name,
                    row_number=1,
                    column=display_name,
                    message="Required header is missing.",
                )
            )

    return mapping if len(errors) == error_count else None


def _parse_cards(
    sheet_name: str,
    rows: Iterable[tuple[object, ...]],
    header_mapping: dict[str, int],
    errors: list[ValidationErrorDetail],
) -> list[ParsedCard]:
    cards: list[ParsedCard] = []

    for row_number, row in enumerate(rows, start=2):
        values = {
            key: normalize_cell_text(row[index]) if index < len(row) else None
            for key, index in header_mapping.items()
        }
        if not any(values.values()):
            continue

        missing_required = [key for key in REQUIRED_HEADERS if values.get(key) is None]
        for key in missing_required:
            errors.append(
                ValidationErrorDetail(
                    sheet_name=sheet_name,
                    row_number=row_number,
                    column=_display_column(key),
                    message="Required value is missing.",
                )
            )

        if missing_required:
            continue

        cards.append(
            ParsedCard(
                position=len(cards) + 1,
                phrase=values["phrase"],
                meaning=values["meaning"],
                example_en=values.get("example_en"),
                example_vi=values.get("example_vi"),
            )
        )

    return cards


def _display_column(key: str) -> str:
    return {
        "phrase": "Phrase",
        "meaning": "Meaning",
        "example_en": "Example EN",
        "example_vi": "Example VI",
    }[key]
