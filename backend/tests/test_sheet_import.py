from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook as ExcelWorkbook
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.models import Flashcard, StudySheet, User, Workbook


CSV = (
    "Phrase;Meaning;Example EN;Example VI\r\n"
    'follow up;"theo dõi; tiếp tục";Follow up tomorrow.;\r\n'
    "look into;xem xét;;Tôi sẽ xem xét.\r\n"
).encode("utf-8-sig")


@pytest.fixture()
def xlsx() -> bytes:
    workbook = ExcelWorkbook()
    workbook.active.title = "Notes"
    workbook.active.append(["This tab does not have vocabulary columns."])
    vocabulary = workbook.create_sheet("Week 1")
    vocabulary.append(["Meaning", "Phrase"])
    vocabulary.append(["theo dõi", "follow up"])
    vocabulary.append(["xem xét", "look into"])
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def test_import_selected_excel_tab_into_existing_workbook(
    admin_api_client: TestClient, xlsx: bytes
) -> None:
    workbook = admin_api_client.post("/api/v1/workbooks", json={"name": "Vocabulary"}).json()
    endpoint = f"/api/v1/workbooks/{workbook['id']}/sheets"
    assert admin_api_client.post(endpoint, json={"name": "Existing"}).status_code == 201
    files = {"file": ("Vocabulary.xlsx", xlsx)}

    tabs = admin_api_client.post("/api/v1/sheet-import/tabs", files=files)
    assert tabs.json() == ["Notes", "Week 1"]
    assert admin_api_client.post(f"{endpoint}/import", files=files).status_code == 400
    response = admin_api_client.post(f"{endpoint}/import", files=files, data={"tab": "Week 1"})

    assert response.status_code == 201
    workbook = response.json()
    assert workbook["total_cards"] == 2
    assert workbook["sheet_count"] == 2
    assert [(sheet["name"], sheet["position"]) for sheet in workbook["sheets"]] == [
        ("Existing", 1), ("Week 1", 2),
    ]


def test_import_csv_into_existing_workbook(admin_api_client: TestClient) -> None:
    workbook = admin_api_client.post("/api/v1/workbooks", json={"name": "Vocabulary"}).json()
    response = admin_api_client.post(
        f"/api/v1/workbooks/{workbook['id']}/sheets/import",
        files={"file": ("Useful phrases.CSV", CSV)},
    )

    assert response.status_code == 201
    workbook = response.json()
    sheet = workbook["sheets"][0]
    assert (sheet["name"], sheet["card_count"], workbook["total_cards"]) == ("Useful phrases", 2, 2)
    cards = admin_api_client.get(f"/api/v1/sheets/{sheet['id']}/cards").json()
    assert cards[0]["meaning"] == "theo dõi; tiếp tục"
    assert cards[1]["example_vi"] == "Tôi sẽ xem xét."


@pytest.mark.parametrize("file_format", ["csv", "xlsx"])
def test_append_vocabulary_preserves_existing_cards_and_progress(
    admin_api_client: TestClient, db_session: Session, xlsx: bytes, file_format: str
) -> None:
    workbook = Workbook(name="Vocabulary", original_filename="Vocabulary.xlsx", sheet_count=1, total_cards=1)
    sheet = StudySheet(name="Existing", position=1, card_count=1, review_count=3, srs_level=2)
    sheet.flashcards = [Flashcard(position=4, phrase="Previous phrase", meaning="Previous meaning")]
    workbook.sheets = [sheet]
    db_session.add(workbook)
    db_session.commit()
    endpoint = f"/api/v1/sheets/{sheet.id}/cards"
    data = {"tab": "Week 1"} if file_format == "xlsx" else {}
    files = {"file": (f"Vocabulary.{file_format}", xlsx if file_format == "xlsx" else CSV)}

    response = admin_api_client.post(f"{endpoint}/import", files=files, data=data)

    assert response.status_code == 201
    assert response.json()["card_count"] == 3
    assert response.json()["review_count"] == 3
    assert response.json()["srs_level"] == 2
    assert workbook.total_cards == 3
    cards = admin_api_client.get(endpoint).json()
    assert [(card["position"], card["phrase"]) for card in cards] == [
        (4, "Previous phrase"), (5, "follow up"), (6, "look into"),
    ]


def test_owner_can_append_and_invalid_batches_are_atomic(api_client: TestClient, db_session: Session) -> None:
    owner = User(email="owner@example.com", username="owner", hashed_password="unused", is_active=True)
    other = User(email="other@example.com", username="other", hashed_password="unused", is_active=True)
    workbook = Workbook(name="Private", original_filename="Private.xlsx", sheet_count=1, user=owner)
    sheet = StudySheet(name="Existing", position=1)
    workbook.sheets = [sheet]
    db_session.add_all([workbook, other])
    db_session.commit()
    endpoint = f"/api/v1/sheets/{sheet.id}/cards/import"
    owner_headers = {"Authorization": f"Bearer {create_access_token(subject=owner.id)}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(subject=other.id)}"}
    files = {"file": ("words.csv", CSV)}

    assert api_client.post(endpoint, files=files).status_code == 401
    assert api_client.post(endpoint, headers=other_headers, files=files).status_code == 404
    assert api_client.post(
        f"/api/v1/workbooks/{workbook.id}/sheets/import", headers=owner_headers, files=files
    ).status_code == 403
    assert api_client.post(endpoint, headers=owner_headers, files=files).status_code == 201

    invalid = {"file": ("words.csv", b"Phrase,Meaning\nNew phrase,new meaning\nMissing meaning,\n")}
    response = api_client.post(endpoint, headers=owner_headers, files=invalid)
    assert response.status_code == 422
    assert response.json()["detail"][0]["row_number"] == 3

    duplicate = {"file": ("words.csv", b"Phrase,Meaning\nNew phrase,new meaning\nFollow  UP,another meaning\n")}
    assert api_client.post(endpoint, headers=owner_headers, files=duplicate).status_code == 409
    duplicate_in_file = {"file": ("words.csv", b"Phrase,Meaning\nNew phrase,new meaning\nNEW PHRASE,another meaning\n")}
    assert api_client.post(endpoint, headers=owner_headers, files=duplicate_in_file).status_code == 409
    assert sheet.card_count == 2
    assert workbook.total_cards == 2
    assert [card.phrase for card in sheet.flashcards] == ["follow up", "look into"]
