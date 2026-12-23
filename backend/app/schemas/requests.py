"""Public request contracts."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, SecretStr, StringConstraints


class Credentials(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=8, max_length=128)


class Signup(Credentials):
    name: str = Field(min_length=1, max_length=80)


class Address(BaseModel):
    email: EmailStr


class Verification(Address):
    otp: SecretStr = Field(min_length=4, max_length=12)


class Refresh(BaseModel):
    refresh_token: SecretStr


class Rename(BaseModel):
    filename: str = Field(min_length=1, max_length=180, pattern=r"^[^/\\\x00-\x1f]+$")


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
