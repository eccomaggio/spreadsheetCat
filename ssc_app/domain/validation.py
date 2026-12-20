import re

from pydantic import BaseModel, ConfigDict, field_validator


class MarcDraftRow(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    record_id: str
    title_245_a: str
    publication_year_264_c: str
    barcode_852_p: str = ""

    @field_validator("record_id")
    @classmethod
    def check_record_id(cls, v: str) -> str:
        if not v:
            raise ValueError("Record ID is required.")
        return v

    @field_validator("title_245_a")
    @classmethod
    def check_title(cls, v: str) -> str:
        if not v:
            raise ValueError("245 $a title cannot be empty.")
        return v

    @field_validator("publication_year_264_c")
    @classmethod
    def check_year(cls, v: str) -> str:
        if not re.fullmatch(r"\d{4}", v):
            raise ValueError("264 $c year must be a 4-digit year.")
        return v

    @field_validator("barcode_852_p")
    @classmethod
    def check_barcode(cls, v: str) -> str:
        if v and not re.fullmatch(r"\d{9}", v):
            raise ValueError("852 $p barcode must be 9 digits when provided.")
        return v
