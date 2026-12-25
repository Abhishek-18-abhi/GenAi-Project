"""Public request contracts."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
)


class Credentials(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=8, max_length=128)


class Signup(Credentials):
    name: str = Field(min_length=1, max_length=80)


class Address(BaseModel):
    email: EmailStr


class Verification(Address):
    otp: SecretStr = Field(min_length=4, max_length=12)


class PasswordReset(Credentials, Verification):
    """Change a password using a managed reset code."""


class Refresh(BaseModel):
    refresh_token: SecretStr


def pdf_filename(name: str) -> str:
    name = name.strip()
    if (
        not name.lower().endswith(".pdf")
        or not name[:-4].strip()
        or len(name) > 180
        or not name.isprintable()
        or "/" in name
        or chr(92) in name
    ):
        raise ValueError("Choose a PDF file.")
    return name


class Rename(BaseModel):
    filename: Annotated[str, AfterValidator(pdf_filename)]


MAX_TAGS = 15
MAX_TAG_LEN = 32


def sanitize_tags(tags: list[str]) -> list[str]:
    if len(tags) > MAX_TAGS:
        raise ValueError(f"Use at most {MAX_TAGS} tags.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        tag = raw.strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LEN or not tag.isprintable():
            raise ValueError(
                f"Tags must be printable and at most {MAX_TAG_LEN} characters."
            )
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(tag)
    return cleaned


class DocumentUpdate(BaseModel):
    filename: Annotated[str, AfterValidator(pdf_filename)] | None = None
    folder_id: UUID | None = None
    tags: Annotated[list[str], AfterValidator(sanitize_tags)] | None = None
    category: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)
        ]
        | None
    ) = None
    is_favorite: bool | None = None
    last_page: int | None = Field(default=None, ge=1)


class ChatRename(BaseModel):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)
    ]


class ChatUpdate(BaseModel):
    title: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)
        ]
        | None
    ) = None
    folder_id: UUID | None = None
    is_pinned: bool | None = None


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1200)
    document_id: UUID | None = None
    conversation_id: UUID | None = None
    language: str = Field(default="English", pattern="^[A-Za-z ]{2,32}$")
    question_language: Literal[
        "Original",
        "Hindi",
        "Gujarati",
        "Marathi",
        "Spanish",
        "French",
        "German",
        "Tamil",
        "Bengali",
        "Telugu",
        "Kannada",
        "Portuguese",
    ] = "Original"
    search_translation: str | None = Field(default=None, min_length=1, max_length=1200)
    beginner: bool = False


class Summary(BaseModel):
    regenerate: bool = False
    mode: Literal["short", "detailed", "bullets", "sections", "executive", "beginner"]
