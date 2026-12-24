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


class ChatRename(BaseModel):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)
    ]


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
