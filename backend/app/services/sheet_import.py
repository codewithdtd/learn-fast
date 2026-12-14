import csv
from io import StringIO
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import Flashcard, StudySheet, Workbook
from app.repositories.flashcards import get_next_card_position, get_sheet_for_update, list_sheet_phrases
from app.repositories.workbooks import (
    get_next_sheet_position,
    lock_workbook_for_sheet_management,
    refresh_sheet_card_count,
    refresh_workbook_counts,
)
from app.services.excel_parser import open_excel_workbook, parse_sheet_rows
from app.services.excel_types import ExcelParseError, ExcelValidationError, ParsedSheet, ValidationErrorDetail
from app.services.flashcards import FlashcardDuplicateError, normalize_flashcard_phrase
from app.services.sheet_management import StudySheetNotFoundError, WorkbookNotFoundError


def _file_type_and_name(filename: str | None) -> tuple[str, str]:
    basename = (filename or "").replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    path = Path(basename)
    extension = path.suffix.lower()
    if extension not in {".xlsx", ".csv"}:
        raise ExcelParseError("Choose an Excel (.xlsx) or CSV file.")
    name = path.stem.strip()
    if not name or len(name) > 255:
        raise ExcelParseError("The file name must contain between 1 and 255 characters before the extension.")
    return extension, name


def list_excel_tabs(source: BinaryIO, filename: str | None) -> list[str]:
    extension, _ = _file_type_and_name(filename)
    if extension != ".xlsx":
        raise ExcelParseError("Only Excel files contain selectable tabs.")
    with open_excel_workbook(source) as workbook:
        tabs = [sheet.title for sheet in workbook.worksheets]
    if not tabs:
        raise ExcelParseError("This Excel file contains no worksheets.")
    return tabs


def parse_sheet_file(source: BinaryIO, filename: str | None, tab: str | None) -> ParsedSheet:
    extension, name = _file_type_and_name(filename)
    errors: list[ValidationErrorDetail] = []

    # Import only the chosen tab so a notes tab or another vocabulary list cannot affect this batch.
    if extension == ".xlsx":
        with open_excel_workbook(source) as workbook:
            tabs = {sheet.title: sheet for sheet in workbook.worksheets}
            if tab is None and len(tabs) == 1:
                tab = next(iter(tabs))
            if tab not in tabs:
                raise ExcelParseError("Choose a worksheet from the Excel file.")
            parsed = parse_sheet_rows(tab, tabs[tab].iter_rows(values_only=True), errors)
    else:
        try:
            source.seek(0)
            contents = source.read().decode("utf-8-sig")
            header = contents.splitlines()[0] if contents else ""
            try:
                delimiter = csv.Sniffer().sniff(header, delimiters=",;").delimiter
            except csv.Error:
                delimiter = ","
            rows = csv.reader(StringIO(contents, newline=""), delimiter=delimiter, strict=True)
            parsed = parse_sheet_rows(name, rows, errors)
        except (UnicodeDecodeError, csv.Error) as error:
            raise ExcelParseError("The CSV file could not be read. Save it as a UTF-8 CSV and try again.") from error

    if errors:
        raise ExcelValidationError(errors)
    if not parsed.cards:
        raise ExcelParseError("The selected sheet has no vocabulary rows to import.")
    return parsed


def _add_cards(db: Session, sheet: StudySheet, parsed: ParsedSheet, *, offset: int = 0) -> None:
    db.add_all([
        Flashcard(
            sheet=sheet,
            position=offset + card.position,
            phrase=card.phrase,
            meaning=card.meaning,
            example_en=card.example_en,
            example_vi=card.example_vi,
        )
        for card in parsed.cards
    ])


def import_new_sheet(db: Session, workbook_id: int, parsed: ParsedSheet) -> Workbook:
    try:
        workbook = lock_workbook_for_sheet_management(db, workbook_id)
        if workbook is None:
            raise WorkbookNotFoundError("Workbook not found.")

        # Lock the workbook while assigning the next position, then save the sheet and all its cards together.
        sheet = StudySheet(
            workbook_id=workbook_id,
            name=parsed.sheet_name,
            position=get_next_sheet_position(db, workbook_id),
            card_count=len(parsed.cards),
        )
        db.add(sheet)
        _add_cards(db, sheet, parsed)
        db.flush()
        refresh_workbook_counts(db, workbook_id)
        db.commit()
        return workbook
    except SQLAlchemyError:
        db.rollback()
        raise


def import_sheet_cards(
    db: Session, sheet_id: int, parsed: ParsedSheet, *, owner_id: int | None
) -> StudySheet:
    try:
        sheet = get_sheet_for_update(db, sheet_id, owner_id=owner_id)
        if sheet is None:
            raise StudySheetNotFoundError("Study sheet not found.")

        # Use the same duplicate rule as manual adding, including duplicates within the file.
        # Reject the entire batch so a corrected upload can be retried without partial inserts.
        phrases = {normalize_flashcard_phrase(phrase) for phrase in list_sheet_phrases(db, sheet_id)}
        for card in parsed.cards:
            normalized = normalize_flashcard_phrase(card.phrase)
            if normalized in phrases:
                raise FlashcardDuplicateError(f'Duplicate phrase "{card.phrase}". Remove the duplicate and try again.')
            phrases.add(normalized)

        # Append after the greatest position so gaps left by deleted cards do not cause collisions.
        _add_cards(db, sheet, parsed, offset=get_next_card_position(db, sheet_id) - 1)
        db.flush()
        refresh_sheet_card_count(db, sheet)
        refresh_workbook_counts(db, sheet.workbook_id)
        db.commit()
        return sheet
    except (SQLAlchemyError, FlashcardDuplicateError):
        db.rollback()
        raise
