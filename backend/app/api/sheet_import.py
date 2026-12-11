from dataclasses import asdict
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_current_user
from app.core.database import get_db
from app.models import User
from app.schemas.sheet import SheetDetail
from app.schemas.workbook import WorkbookDetail
from app.services.excel_types import ExcelParseError, ExcelValidationError, ParsedSheet
from app.services.flashcards import FlashcardDuplicateError
from app.services.sheet_import import import_new_sheet, import_sheet_cards, list_excel_tabs, parse_sheet_file
from app.services.sheet_management import StudySheetNotFoundError, WorkbookNotFoundError


logger = logging.getLogger(__name__)
router = APIRouter(tags=["sheet import"])


@router.post("/sheet-import/tabs", response_model=list[str])
def inspect_excel_tabs(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> list[str]:
    try:
        return list_excel_tabs(file.file, file.filename)
    except ExcelParseError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def parse_sheet_upload(file: UploadFile = File(...), tab: str | None = Form(None)) -> ParsedSheet:
    try:
        return parse_sheet_file(file.file, file.filename, tab)
    except ExcelParseError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ExcelValidationError as error:
        raise HTTPException(status_code=422, detail=[asdict(item) for item in error.errors]) from error


@router.post(
    "/workbooks/{workbook_id}/sheets/import",
    response_model=WorkbookDetail,
    status_code=status.HTTP_201_CREATED,
)
def import_workbook_sheet(
    workbook_id: int,
    admin_user: User = Depends(get_current_admin),
    parsed: ParsedSheet = Depends(parse_sheet_upload),
    db: Session = Depends(get_db),
) -> WorkbookDetail:
    try:
        return WorkbookDetail.model_validate(import_new_sheet(db, workbook_id, parsed))
    except WorkbookNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except SQLAlchemyError as error:
        logger.exception("Workbook sheet import failed.")
        raise HTTPException(status_code=500, detail="The sheet could not be imported. Please try again.") from error


@router.post(
    "/sheets/{sheet_id}/cards/import",
    response_model=SheetDetail,
    status_code=status.HTTP_201_CREATED,
)
def import_cards(
    sheet_id: int,
    current_user: User = Depends(get_current_user),
    parsed: ParsedSheet = Depends(parse_sheet_upload),
    db: Session = Depends(get_db),
) -> SheetDetail:
    # Match the manual card permissions. Owners may append only to sheets in their own workbooks.
    owner_id = None if current_user.is_superuser else current_user.id
    try:
        return SheetDetail.model_validate(import_sheet_cards(db, sheet_id, parsed, owner_id=owner_id))
    except StudySheetNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except FlashcardDuplicateError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except SQLAlchemyError as error:
        logger.exception("Vocabulary import failed.")
        raise HTTPException(status_code=500, detail="Vocabulary could not be imported. Please try again.") from error
