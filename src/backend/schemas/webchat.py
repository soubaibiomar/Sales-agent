"""
Public web chat request schemas (control 16). Anonymous input: every field is bounded and unknown
fields are refused, so a tenant or session ID in the body is an error instead of being ignored.
"""
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.backend.core.media_security import MAX_FILE_SIZE_BYTES, SecurityValidationError, validate_attachment_metadata


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*")
    @classmethod
    def _no_nul(cls, v):
        # PostgreSQL text columns cannot store NUL: refuse it here instead of failing with a 500.
        if isinstance(v, str) and "\x00" in v:
            raise ValueError("NUL characters are not allowed")
        return v


class WebChatSessionRequest(_StrictModel):
    widget_id: str = Field(..., min_length=1, max_length=255)


class WebChatAttachment(_StrictModel):
    """What the visitor declares about a file. Nothing here is verified: see WebChatAdapter."""
    file_name: str = Field(..., min_length=1, max_length=255)
    mime_type: str = Field(..., min_length=1, max_length=100)
    file_size: int = Field(..., ge=1, le=MAX_FILE_SIZE_BYTES)
    url: str = Field(..., max_length=500, pattern=r"^https://[^\s/]+")

    @model_validator(mode="after")
    def _allowed_type(self) -> "WebChatAttachment":
        try:
            _, self.file_name = validate_attachment_metadata(self.file_name, self.mime_type, self.file_size)
        except SecurityValidationError as exc:
            raise ValueError(str(exc)) from exc
        return self


class WebChatSendRequest(_StrictModel):
    message: str = Field(..., min_length=1, max_length=4000)
    # Client retry key: a repeated ID within one session is ignored as a duplicate.
    message_id: Optional[str] = Field(default=None, min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$")
    customer_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    attachments: List[WebChatAttachment] = Field(default_factory=list, max_length=5)
